"""Tests for refresh throttling, data conversion and dataset handling."""

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import ideenergy
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.ideenergy.const import LOCAL_TZ
from custom_components.ideenergy.coordinator import (
    DirectReadingData,
)
from custom_components.ideenergy.coordinator import (
    IDeEnergyCoordinatorDataSet as DataSet,
)
from custom_components.ideenergy.coordinator import (
    IDeEnergyDataCoordinator,
    _DirectReadingDatasetController,
    _HistoricalConsumptionDatasetController,
    _PowerDemandPeaksDatasetController,
)

from .conftest import hourly_periods

NOW = 1_780_000_000.0


@pytest.fixture
def state() -> SimpleNamespace:
    """In memory replacement of IDeEnergyConfigEntryState."""
    return SimpleNamespace(data={}, async_save=AsyncMock())


@pytest.mark.parametrize(
    ("stored", "too_recent"),
    [
        pytest.param({}, False, id="missing"),
        pytest.param({"key": "garbage"}, False, id="invalid"),
        pytest.param({"key": NOW - 3600}, False, id="old"),
        pytest.param({"key": NOW - 120}, True, id="recent"),
        pytest.param({"key": NOW - 300}, True, id="boundary"),
        pytest.param({"key": NOW + 60}, False, id="clock-skew"),
    ],
)
def test_state_is_too_recent(
    freezer: FrozenDateTimeFactory,
    client: MagicMock,
    state: SimpleNamespace,
    stored: dict,
    too_recent: bool,
) -> None:
    freezer.move_to(dt_util.utc_from_timestamp(NOW))
    state.data = stored
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    result = controller._state_is_too_recent_with_debug(
        key="key", max_age=timedelta(minutes=5), label="test"
    )

    assert result is too_recent


async def test_success_throttles_until_max_age(
    freezer: FrozenDateTimeFactory, client: MagicMock, state: SimpleNamespace
) -> None:
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    assert await controller.get_data() == DirectReadingData(
        accumulated_energy=1234, instant_power=250.0
    )
    assert "direct_reading_last_success" in state.data
    state.async_save.assert_awaited()

    freezer.tick(timedelta(hours=5))
    assert await controller.get_data() is None

    freezer.tick(timedelta(hours=2))
    assert await controller.get_data() is not None
    assert client.get_measure.await_count == 2


async def test_failure_is_retried_after_attempt_max_age(
    freezer: FrozenDateTimeFactory, client: MagicMock, state: SimpleNamespace
) -> None:
    client.get_measure.side_effect = ideenergy.ClientError
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    with pytest.raises(ideenergy.ClientError):
        await controller.get_data()

    assert "direct_reading_last_attempt" in state.data
    assert "direct_reading_last_success" not in state.data

    freezer.tick(timedelta(minutes=4))
    assert await controller.get_data() is None

    freezer.tick(timedelta(minutes=2))
    with pytest.raises(ideenergy.ClientError):
        await controller.get_data()


async def test_historical_periods_become_historical_states(
    client: MagicMock, state: SimpleNamespace
) -> None:
    periods = hourly_periods(1500, None)
    client.get_historical_consumption.return_value.periods = periods
    controller = _HistoricalConsumptionDatasetController(
        client=client, config_entry_state=state
    )

    hist_state, missing = await controller.get_data()

    assert missing.state is None
    assert hist_state.state == 1.5
    assert hist_state.timestamp == periods[0].end.timestamp()
    assert hist_state.attributes == {"last_reset": periods[0].start}


async def test_power_demand_becomes_historical_states(
    client: MagicMock, state: SimpleNamespace
) -> None:
    instant = datetime(2026, 6, 1, 12, tzinfo=LOCAL_TZ)
    client.get_historical_power_demand.return_value.demands = [
        ideenergy.types.DemandAtInstant(dt=instant, value=3300)
    ]
    controller = _PowerDemandPeaksDatasetController(
        client=client, config_entry_state=state
    )

    [hist_state] = await controller.get_data()

    assert hist_state.state == 3.3
    assert hist_state.timestamp == instant.timestamp()


async def test_historical_range_is_timezone_aware(
    client: MagicMock, state: SimpleNamespace
) -> None:
    controller = _HistoricalConsumptionDatasetController(
        client=client, config_entry_state=state
    )

    await controller.get_data()

    kwargs = client.get_historical_consumption.await_args.kwargs
    assert kwargs["start"].utcoffset() is not None
    assert kwargs["end"].utcoffset() is not None


async def test_only_active_datasets_are_fetched(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.DIRECT_READING.name] = 1

    result = await coordinator._async_update_data()

    assert result[DataSet.DIRECT_READING].accumulated_energy == 1234
    assert result[DataSet.HISTORICAL_CONSUMPTION] is None
    client.get_historical_consumption.assert_not_awaited()
    client.get_historical_generation.assert_not_awaited()
    client.get_historical_power_demand.assert_not_awaited()


async def test_failing_dataset_does_not_stop_the_others(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    client.get_measure.side_effect = ideenergy.ClientError
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.DIRECT_READING.name] = 1
    coordinator.dataset_counter[DataSet.HISTORICAL_CONSUMPTION.name] = 1

    result = await coordinator._async_update_data()

    assert result[DataSet.DIRECT_READING] is None
    assert len(result[DataSet.HISTORICAL_CONSUMPTION]) == 3


async def test_datasets_are_reference_counted(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    name = DataSet.DIRECT_READING.name

    coordinator.activate_dataset(DataSet.DIRECT_READING)
    coordinator.activate_dataset(DataSet.DIRECT_READING)
    assert coordinator.dataset_counter[name] == 2

    for _ in range(3):
        coordinator.deactivate_dataset(DataSet.DIRECT_READING)
    assert coordinator.dataset_counter[name] == 0

    await hass.async_block_till_done()
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "dataset", [DataSet.DIRECT_READING, DataSet.HISTORICAL_CONSUMPTION]
)
async def test_rejected_request_does_not_log_in_again(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace, dataset: DataSet
) -> None:
    forbidden = ideenergy.RequestFailedError(MagicMock(status=403))
    client.get_measure.side_effect = forbidden
    client.get_historical_consumption.side_effect = forbidden
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[dataset.name] = 1

    await coordinator._async_update_data()

    client.login.assert_not_awaited()


async def test_updates_do_not_renew_a_live_session(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.HISTORICAL_CONSUMPTION.name] = 1

    await coordinator._async_update_data()

    client.renew_session.assert_not_awaited()
    client.login.assert_not_awaited()


async def test_request_without_session_renews_it_first(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    # ideenergy reports no session after a failed request or once it expires
    client.is_logged = False
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.HISTORICAL_CONSUMPTION.name] = 1

    result = await coordinator._async_update_data()

    client.renew_session.assert_awaited_once()
    client.login.assert_not_awaited()
    assert len(result[DataSet.HISTORICAL_CONSUMPTION]) == 3


async def test_periodic_renewal(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )

    await coordinator.async_renew_session()

    client.renew_session.assert_awaited_once()


async def test_failed_periodic_renewal_is_only_logged(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    client.renew_session.side_effect = ideenergy.RequestFailedError(
        MagicMock(status=503)
    )
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )

    await coordinator.async_renew_session()
    # Retries are spaced out
    await coordinator.async_renew_session()

    client.renew_session.assert_awaited_once()


async def test_two_factor_on_periodic_renewal_starts_reauth(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    client.renew_session.side_effect = ideenergy.UserExpiredError({})
    entry = MagicMock(entry_id="entry")
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state, config_entry=entry
    )

    await coordinator.async_renew_session()

    entry.async_start_reauth.assert_called_once_with(hass)


async def fetch_after(
    freezer: FrozenDateTimeFactory, controller: _DirectReadingDatasetController, **delta
) -> bool:
    """Advance the clock and tell whether the API was called."""
    freezer.tick(timedelta(**delta))
    calls = controller._client.get_measure.await_count
    with contextlib.suppress(ideenergy.ClientError):
        await controller.get_data()

    return controller._client.get_measure.await_count > calls


async def test_retries_stop_after_three_consecutive_failures(
    freezer: FrozenDateTimeFactory, client: MagicMock, state: SimpleNamespace
) -> None:
    client.get_measure.side_effect = ideenergy.ClientError
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    assert await fetch_after(freezer, controller, seconds=0)
    assert await fetch_after(freezer, controller, minutes=6)
    assert await fetch_after(freezer, controller, minutes=6)

    # Cooldown: as long as after a success
    assert not await fetch_after(freezer, controller, minutes=6)
    assert not await fetch_after(freezer, controller, hours=5)

    # A new round of three attempts
    assert await fetch_after(freezer, controller, hours=1)
    assert await fetch_after(freezer, controller, minutes=6)
    assert await fetch_after(freezer, controller, minutes=6)
    assert not await fetch_after(freezer, controller, minutes=6)


async def test_cooldown_depends_on_the_dataset(
    freezer: FrozenDateTimeFactory, client: MagicMock, state: SimpleNamespace
) -> None:
    client.get_historical_consumption.side_effect = ideenergy.ClientError
    controller = _HistoricalConsumptionDatasetController(
        client=client, config_entry_state=state
    )
    for _ in range(3):
        with pytest.raises(ideenergy.ClientError):
            await controller.get_data()
        freezer.tick(timedelta(minutes=6))

    freezer.tick(timedelta(hours=11))
    assert await controller.get_data() is None

    freezer.tick(timedelta(hours=1))
    with pytest.raises(ideenergy.ClientError):
        await controller.get_data()


async def test_failure_count_survives_a_restart(
    freezer: FrozenDateTimeFactory, client: MagicMock, state: SimpleNamespace
) -> None:
    client.get_measure.side_effect = ideenergy.ClientError

    for delay in (0, 6, 6):
        # A new controller each time, only the stored state is kept
        controller = _DirectReadingDatasetController(
            client=client, config_entry_state=state
        )
        assert await fetch_after(freezer, controller, minutes=delay)

    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )
    assert not await fetch_after(freezer, controller, minutes=6)


async def test_success_resets_the_failure_count(
    freezer: FrozenDateTimeFactory, client: MagicMock, state: SimpleNamespace
) -> None:
    measure = client.get_measure.return_value
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    client.get_measure.side_effect = ideenergy.ClientError
    assert await fetch_after(freezer, controller, seconds=0)
    assert await fetch_after(freezer, controller, minutes=6)

    client.get_measure.side_effect = None
    client.get_measure.return_value = measure
    assert await fetch_after(freezer, controller, minutes=6)

    client.get_measure.side_effect = ideenergy.ClientError
    assert await fetch_after(freezer, controller, hours=7)
    assert await fetch_after(freezer, controller, minutes=6)
    assert await fetch_after(freezer, controller, minutes=6)
    assert not await fetch_after(freezer, controller, minutes=6)


@pytest.mark.parametrize(
    ("dataset", "method", "level"),
    [
        (DataSet.DIRECT_READING, "get_measure", logging.WARNING),
        (DataSet.HISTORICAL_CONSUMPTION, "get_historical_consumption", logging.ERROR),
    ],
)
async def test_only_meter_failures_are_expected(
    hass: HomeAssistant,
    client: MagicMock,
    state: SimpleNamespace,
    caplog: pytest.LogCaptureFixture,
    dataset: DataSet,
    method: str,
    level: int,
) -> None:
    getattr(client, method).side_effect = ideenergy.ClientError
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[dataset.name] = 1

    await coordinator._async_update_data()

    [record] = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert record.levelno == level
    assert bool(record.exc_info) is (level == logging.ERROR)


@pytest.mark.parametrize(
    "error", [TimeoutError(), aiohttp.ClientConnectionError(), ValueError("bad json")]
)
async def test_unexpected_error_does_not_discard_other_datasets(
    hass: HomeAssistant,
    client: MagicMock,
    state: SimpleNamespace,
    error: Exception,
) -> None:
    """Historical data is already marked as fetched when the meter reading fails."""
    client.get_measure.side_effect = error
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.DIRECT_READING.name] = 1
    coordinator.dataset_counter[DataSet.HISTORICAL_CONSUMPTION.name] = 1

    result = await coordinator._async_update_data()

    assert len(result[DataSet.HISTORICAL_CONSUMPTION]) == 3
    assert state.data["direct_reading_failures"] == 1
    client.login.assert_not_awaited()


async def test_rejected_login_is_not_repeated(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    client.is_logged = False
    client.renew_session.side_effect = ideenergy.RequestFailedError(
        MagicMock(status=403)
    )
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.HISTORICAL_CONSUMPTION.name] = 1

    await coordinator._async_update_data()
    await coordinator._async_update_data()

    client.renew_session.assert_awaited_once()
    client.get_historical_consumption.assert_not_awaited()


async def test_force_skips_the_waits(client: MagicMock, state: SimpleNamespace) -> None:
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )
    await controller.get_data()

    # Wait after a success
    assert await controller.get_data() is None
    assert await controller.get_data(force=True) is not None

    # Wait after a failure
    client.get_measure.side_effect = ideenergy.ClientError
    with pytest.raises(ideenergy.ClientError):
        await controller.get_data(force=True)
    client.get_measure.side_effect = None
    assert await controller.get_data() is None
    assert await controller.get_data(force=True) is not None

    assert client.get_measure.await_count == 4


async def test_force_still_needs_a_possible_login(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    client.is_logged = False
    client.renew_session.side_effect = ideenergy.RequestFailedError(
        MagicMock(status=403)
    )
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.HISTORICAL_CONSUMPTION.name] = 1
    await coordinator._async_update_data()

    result = await coordinator.async_update_dataset_data(
        DataSet.HISTORICAL_CONSUMPTION, force=True
    )

    assert result is None
    client.renew_session.assert_awaited_once()
    client.get_historical_consumption.assert_not_awaited()


async def test_ignored_failure_is_not_recorded(
    client: MagicMock, state: SimpleNamespace
) -> None:
    client.get_measure.side_effect = ideenergy.ClientError
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    with pytest.raises(ideenergy.ClientError):
        await controller.get_data(ignore_failure=True)

    assert "direct_reading_last_attempt" not in state.data
    assert "direct_reading_failures" not in state.data
    # The scheduled fetch is not delayed
    with pytest.raises(ideenergy.ClientError):
        await controller.get_data()
    assert client.get_measure.await_count == 2


async def test_ignored_failure_still_records_a_success(
    client: MagicMock, state: SimpleNamespace
) -> None:
    state.data["direct_reading_failures"] = 2
    controller = _DirectReadingDatasetController(
        client=client, config_entry_state=state
    )

    await controller.get_data(force=True, ignore_failure=True)

    assert "direct_reading_last_success" in state.data
    assert state.data["direct_reading_failures"] == 0
    assert await controller.get_data() is None


async def test_dataset_data_is_stored_only_when_fetched(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )

    fetched = await coordinator.async_update_dataset_data(DataSet.DIRECT_READING)
    skipped = await coordinator.async_update_dataset_data(DataSet.DIRECT_READING)

    assert fetched == DirectReadingData(accumulated_energy=1234, instant_power=250.0)
    assert skipped is None
    assert coordinator.data[DataSet.DIRECT_READING] == fetched
    assert coordinator.data[DataSet.HISTORICAL_CONSUMPTION] is None


async def test_scheduled_fetch_waiting_for_a_forced_one_skips_it(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    release = asyncio.Event()
    measure = client.get_measure.return_value

    async def slow_measure():
        await release.wait()
        return measure

    client.get_measure.side_effect = slow_measure
    coordinator = IDeEnergyDataCoordinator(
        hass=hass, client=client, config_entry_state=state
    )
    coordinator.dataset_counter[DataSet.DIRECT_READING.name] = 1

    forced = asyncio.create_task(
        coordinator.async_update_dataset_data(
            DataSet.DIRECT_READING, force=True, ignore_failure=True
        )
    )
    await asyncio.sleep(0)
    scheduled = asyncio.create_task(coordinator._async_update_data())
    await asyncio.sleep(0)
    release.set()

    assert await forced is not None
    await scheduled
    client.get_measure.assert_awaited_once()
