from datetime import UTC
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import ideenergy
import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.util import dt as dt_util
from homeassistant_historical_sensor import HistoricalState
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.ideenergy.const import DOMAIN
from custom_components.ideenergy.coordinator import (
    MEASURE_ACCUMULATED_KEY,
    MEASURE_INSTANT_KEY,
    IDeEnergyCoordinatorDataSet,
)
from custom_components.ideenergy.services import serialize_dataset

from .conftest import CUPS, hourly_periods
from .test_statistics import read_statistics

ACCUMULATED = f"sensor.{CUPS.lower()}_accumulated_consumption"


async def use_madrid_time_zone(hass: HomeAssistant) -> None:
    """Local time zone of the responses (the tests run in another one)."""
    await hass.config.async_set_time_zone("Europe/Madrid")


async def fetch(hass: HomeAssistant, entry_id: str, dataset: str, *, response=True):
    return await hass.services.async_call(
        DOMAIN,
        "fetch_dataset",
        {"config_entry_id": entry_id, "dataset": dataset},
        blocking=True,
        return_response=response,
    )


async def test_direct_reading_response_and_sensor_update(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    client.get_measure.return_value = ideenergy.types.Measure(
        accumulate=2000, instant=300.5
    )
    assert hass.states.get(ACCUMULATED).state == "1234"

    response = await fetch(hass, integration.entry_id, "direct_reading")

    assert response == {"accumulated_energy": 2000, "instant_power": 300.5}
    assert hass.states.get(ACCUMULATED).state == "2000"


async def test_historical_consumption_response(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    await use_madrid_time_zone(hass)
    client.get_historical_consumption.return_value = (
        ideenergy.types.HistoricalConsumption(periods=hourly_periods(1500))
    )

    response = await fetch(hass, integration.entry_id, "historical_consumption")

    assert response == {
        "periods": [
            {
                "start": "2026-06-01T00:00:00+02:00",
                "end": "2026-06-01T01:00:00+02:00",
                "value": 1.5,
            }
        ]
    }


async def test_historical_generation_response(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    client.get_historical_generation.return_value = (
        ideenergy.types.HistoricalGeneration(periods=hourly_periods(500, None))
    )

    response = await fetch(hass, integration.entry_id, "historical_generation")

    assert [p["value"] for p in response["periods"]] == [0.5, None]


async def test_power_demand_peaks_response(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    await use_madrid_time_zone(hass)
    instant = hourly_periods(0)[0].start
    client.get_historical_power_demand.return_value = (
        ideenergy.types.HistoricalPowerDemand(
            demands=[ideenergy.types.DemandAtInstant(dt=instant, value=3300)]
        )
    )

    response = await fetch(hass, integration.entry_id, "power_demand_peaks")

    assert response == {"peaks": [{"at": "2026-06-01T00:00:00+02:00", "value": 3.3}]}


async def test_call_without_response(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    assert (
        await fetch(hass, integration.entry_id, "direct_reading", response=False)
        is None
    )


async def test_error_is_reported_and_not_recorded(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    coordinator = integration.runtime_data.coordinator
    state_data = coordinator._dataset_controllers[
        IDeEnergyCoordinatorDataSet.DIRECT_READING
    ]._config_entry_state.data
    before = dict(state_data)
    client.get_measure.side_effect = ideenergy.ClientError("boom")

    with pytest.raises(HomeAssistantError, match="boom"):
        await fetch(hass, integration.entry_id, "direct_reading")

    assert state_data == before
    assert hass.states.get(ACCUMULATED).state == "1234"


async def test_auth_failure_starts_reauth(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    coordinator = integration.runtime_data.coordinator
    with (
        patch.object(
            coordinator,
            "async_update_dataset_data",
            AsyncMock(side_effect=ConfigEntryAuthFailed("nope")),
        ),
        patch.object(integration, "async_start_reauth") as reauth,
        pytest.raises(HomeAssistantError),
    ):
        await fetch(hass, integration.entry_id, "direct_reading")

    reauth.assert_called_once()


async def test_not_refreshed_is_an_error(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    coordinator = integration.runtime_data.coordinator
    with (
        patch.object(
            coordinator, "async_update_dataset_data", AsyncMock(return_value=None)
        ),
        pytest.raises(HomeAssistantError),
    ):
        await fetch(hass, integration.entry_id, "direct_reading")


async def test_unknown_entry(integration: MockConfigEntry, hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError):
        await fetch(hass, "nope", "direct_reading")


async def test_other_domain_entry(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    with pytest.raises(ServiceValidationError):
        await fetch(hass, other.entry_id, "direct_reading")


async def test_unloaded_entry(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    await hass.config_entries.async_unload(integration.entry_id)
    assert integration.state is ConfigEntryState.NOT_LOADED

    with pytest.raises(ServiceValidationError):
        await fetch(hass, integration.entry_id, "direct_reading")


async def test_invalid_dataset(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    with pytest.raises(vol.MultipleInvalid):
        await fetch(hass, integration.entry_id, "bogus")


def test_serialize_direct_reading() -> None:
    data = {MEASURE_ACCUMULATED_KEY: 10, MEASURE_INSTANT_KEY: 1.5}
    assert serialize_dataset(IDeEnergyCoordinatorDataSet.DIRECT_READING, data) == {
        "accumulated_energy": 10,
        "instant_power": 1.5,
    }


def test_serialize_periods_and_peaks() -> None:
    dt_util.set_default_time_zone(ZoneInfo("Europe/Madrid"))
    try:
        check_serialize_periods_and_peaks()
    finally:
        dt_util.set_default_time_zone(UTC)


def check_serialize_periods_and_peaks() -> None:
    period = hourly_periods(None)[0]
    states = [
        HistoricalState(
            state=None,
            timestamp=period.end.timestamp(),
            attributes={"last_reset": period.start},
        )
    ]
    assert serialize_dataset(
        IDeEnergyCoordinatorDataSet.HISTORICAL_CONSUMPTION, states
    ) == {
        "periods": [
            {
                "start": "2026-06-01T00:00:00+02:00",
                "end": "2026-06-01T01:00:00+02:00",
                "value": None,
            }
        ]
    }
    peaks = [HistoricalState(state=2.0, timestamp=period.end.timestamp())]
    assert serialize_dataset(IDeEnergyCoordinatorDataSet.POWER_DEMAND_PEAKS, peaks) == {
        "peaks": [{"at": "2026-06-01T01:00:00+02:00", "value": 2.0}]
    }


async def test_forced_fetch_records_success_and_scheduled_fetch_skips_it(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    coordinator = integration.runtime_data.coordinator
    controller = coordinator._dataset_controllers[
        IDeEnergyCoordinatorDataSet.DIRECT_READING
    ]
    state_data = controller._config_entry_state.data
    state_data[controller.FAILURES_STATE_KEY] = 2
    state_data.pop(controller.LAST_SUCCESS_STATE_KEY, None)

    await fetch(hass, integration.entry_id, "direct_reading")

    assert state_data[controller.FAILURES_STATE_KEY] == 0
    assert controller.LAST_SUCCESS_STATE_KEY in state_data

    client.get_measure.reset_mock()
    await coordinator._async_update_data()
    client.get_measure.assert_not_awaited()


async def test_forced_historical_fetch_reaches_the_sensor(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    await async_wait_recording_done(hass)
    client.get_historical_consumption.return_value = (
        ideenergy.types.HistoricalConsumption(
            periods=hourly_periods(1000, 2000, 3000, 4000)
        )
    )

    await fetch(hass, integration.entry_id, "historical_consumption")
    await hass.async_block_till_done()

    rows = await read_statistics(hass)
    assert [(state, total) for _, state, total in rows] == [
        (1.0, 1.0),
        (2.0, 3.0),
        (3.0, 6.0),
        (4.0, 10.0),
    ]
