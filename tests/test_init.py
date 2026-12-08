from unittest.mock import MagicMock

import ideenergy
import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

# Tests using ``integration`` must request it before ``hass``: the recorder has to
# be set up first.


async def test_setup_unload_and_reload(
    integration: MockConfigEntry, hass: HomeAssistant
) -> None:
    assert integration.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_reload(integration.entry_id)
    await hass.async_block_till_done()
    assert integration.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(integration.entry_id)
    assert integration.state is ConfigEntryState.NOT_LOADED


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_failed_keepalive_does_not_prevent_setup(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
) -> None:
    client.renew_session.side_effect = ideenergy.ClientError

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="async_setup_entry returns False, so HA never retries",
)
async def test_failed_contract_details_is_retried(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
) -> None:
    client.get_contract_details.side_effect = ideenergy.ClientError

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
