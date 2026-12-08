from unittest.mock import MagicMock

import ideenergy
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)

from .conftest import CUPS, run_debounced_refresh

ACCUMULATED = f"sensor.{CUPS.lower()}_accumulated_consumption"


async def test_entities_and_unique_ids(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), integration.entry_id
    )
    disabled = {entry.unique_id: entry.disabled_by for entry in entries}

    assert disabled == {
        f"{CUPS.lower()}-accumulated-consumption": None,
        f"{CUPS.lower()}-historical-consumption": None,
        f"{CUPS.lower()}-historical-generation": er.RegistryEntryDisabler.INTEGRATION,
    }


async def test_accumulated_consumption_state(
    integration: MockConfigEntry,
    hass: HomeAssistant,
    client: MagicMock,
) -> None:
    state = hass.states.get(ACCUMULATED)

    assert state.state == "1234"
    assert state.attributes["unit_of_measurement"] == "kWh"
    assert state.attributes["state_class"] == "total_increasing"
    client.get_historical_generation.assert_not_awaited()


def restore_accumulated(hass: HomeAssistant, value: int) -> None:
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(ACCUMULATED, str(value)),
                {"native_value": value, "native_unit_of_measurement": "kWh"},
            )
        ],
    )


async def test_restores_previous_value_when_reading_fails(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
) -> None:
    client.get_measure.side_effect = ideenergy.ClientError
    restore_accumulated(hass, 999)
    config_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await run_debounced_refresh(hass)

    assert hass.states.get(ACCUMULATED).state == "999"
    await hass.config_entries.async_unload(config_entry.entry_id)


async def test_fresh_reading_wins_over_restored_value(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> None:
    restore_accumulated(hass, 999)
    config_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await run_debounced_refresh(hass)

    assert hass.states.get(ACCUMULATED).state == "1234"
    await hass.config_entries.async_unload(config_entry.entry_id)
