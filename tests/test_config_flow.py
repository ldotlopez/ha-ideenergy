from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import ideenergy
import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ideenergy.const import CONF_CONTRACT, DOMAIN

from .conftest import CONTRACT_ID, CUPS, ENTRY_DATA

CREDENTIALS = {CONF_USERNAME: "user", CONF_PASSWORD: "password"}


@pytest.fixture(autouse=True)
def skip_setup() -> Iterator[None]:
    """Only the flow is under test, not the setup of the created entry."""
    with patch("custom_components.ideenergy.async_setup_entry", return_value=True):
        yield


async def submit_credentials(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    return await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )


async def choose_contract(
    hass: HomeAssistant, result: ConfigFlowResult
) -> ConfigFlowResult:
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "contract"

    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONTRACT: f"{CUPS} (Calle Falsa 1)"}
    )


async def test_creates_entry_for_chosen_contract(
    recorder_mock: Recorder, hass: HomeAssistant, client: MagicMock
) -> None:
    result = await choose_contract(hass, await submit_credentials(hass))

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"CUPS {CUPS}"
    assert result["data"] == ENTRY_DATA
    assert result["data"][CONF_CONTRACT] == CONTRACT_ID
    client.login.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "code"),
    [(ideenergy.ClientError(), "invalid_auth"), (RuntimeError(), "unknown")],
)
async def test_login_error_is_shown_and_can_be_retried(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    client: MagicMock,
    error: Exception,
    code: str,
) -> None:
    client.login.side_effect = error
    result = await submit_credentials(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": code}

    client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    result = await choose_contract(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
