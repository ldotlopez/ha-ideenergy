"""Long term statistics written by the historical consumption sensor."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import ideenergy
import pytest
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant_historical_sensor import HistoricalState
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.ideenergy.coordinator import (
    IDeEnergyCoordinatorDataSet as DataSet,
)

from .conftest import CUPS, hourly_periods, run_debounced_refresh

STATISTIC_ID = f"sensor:{CUPS.lower()}_historical_consumption"


async def read_statistics(hass: HomeAssistant) -> list[tuple[datetime, float, float]]:
    """Return (start, state, sum) rows."""
    await async_wait_recording_done(hass)
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 1, 1, tzinfo=UTC),
        None,
        {STATISTIC_ID},
        "hour",
        None,
        {"state", "sum"},
    )
    return [
        (dt_util.utc_from_timestamp(row["start"]), row["state"], row["sum"])
        for row in result.get(STATISTIC_ID, [])
    ]


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await run_debounced_refresh(hass)


async def test_hourly_values_and_running_sum(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    # Local midnight in June is 22:00 UTC of the previous day
    first = datetime(2026, 5, 31, 22, tzinfo=UTC)

    assert await read_statistics(hass) == [
        (first, 1.0, 1.0),
        (first + timedelta(hours=1), 2.0, 3.0),
        (first + timedelta(hours=2), 3.0, 6.0),
    ]


async def test_new_data_continues_the_sum_without_double_counting(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    await async_wait_recording_done(hass)
    coordinator = integration.runtime_data.coordinator
    hist_states = [
        HistoricalState(state=period.value / 1000, timestamp=period.end.timestamp())
        for period in hourly_periods(1000, 2000, 3000, 4000)
    ]

    coordinator.async_set_updated_data(
        coordinator.data | {DataSet.HISTORICAL_CONSUMPTION: hist_states}
    )
    await hass.async_block_till_done()

    rows = await read_statistics(hass)
    assert [(state, total) for _, state, total in rows] == [
        (1.0, 1.0),
        (2.0, 3.0),
        (3.0, 6.0),
        (4.0, 10.0),
    ]


async def test_zero_values_are_skipped(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
) -> None:
    client.get_historical_consumption.return_value.periods = hourly_periods(
        1000, 0, 3000
    )

    await setup_entry(hass, config_entry)

    rows = await read_statistics(hass)
    assert [(state, total) for _, state, total in rows] == [(1.0, 1.0), (3.0, 4.0)]
    await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    ("local_day", "first_utc"),
    [
        pytest.param(
            datetime(2026, 3, 29),
            datetime(2026, 3, 28, 23, tzinfo=UTC),
            id="spring-forward",
        ),
        pytest.param(
            datetime(2026, 10, 25),
            datetime(2026, 10, 24, 22, tzinfo=UTC),
            id="fall-back",
        ),
    ],
)
async def test_daylight_saving_changes_keep_one_row_per_hour(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
    local_day: datetime,
    first_utc: datetime,
) -> None:
    client.get_historical_consumption.return_value.periods = hourly_periods(
        1000, 1000, 1000, 1000, first=local_day
    )

    await setup_entry(hass, config_entry)

    rows = await read_statistics(hass)
    assert [start for start, _, _ in rows] == [
        first_utc + timedelta(hours=hour) for hour in range(4)
    ]
    assert rows[-1][2] == 4.0
    await hass.config_entries.async_unload(config_entry.entry_id)


async def test_sum_is_based_on_the_statistic_given_by_the_caller(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    """The caller already dropped the periods covered by ``latest``.

    Reading it again would count them twice if another write finished meanwhile.
    """
    await async_wait_recording_done(hass)
    sensor = hass.data["entity_components"]["sensor"].get_entity(
        f"sensor.{CUPS.lower()}_historical_consumption"
    )
    hist_states = [
        HistoricalState(state=period.value / 1000, timestamp=period.end.timestamp())
        for period in hourly_periods(1000, 2000, 3000)
    ]

    result = await sensor.async_calculate_statistic_data(hist_states, latest=None)

    assert [row["sum"] for row in result] == [1.0, 3.0, 6.0]


async def test_no_warning_while_there_is_no_data_yet(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """After a restart there is no data until the next fetch is due."""
    client.get_historical_consumption.side_effect = ideenergy.ClientError

    await setup_entry(hass, config_entry)

    assert "no historical states available" not in caplog.text
    await hass.config_entries.async_unload(config_entry.entry_id)
