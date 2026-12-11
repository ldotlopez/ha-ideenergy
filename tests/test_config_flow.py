from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import ideenergy
import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_CODE, CONF_PASSWORD, CONF_USERNAME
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
    [
        (ideenergy.ClientError(), "invalid_auth"),
        (RuntimeError(), "unknown"),
        # i-DE asks to renew the access but offers no SMS code
        (ideenergy.UserExpiredError({}), "two_factor_required"),
    ],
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


CHALLENGE = ideenergy.TwoFactorChallenge(num="1", masked_phone="******123")
NEW_CHALLENGE = ideenergy.TwoFactorChallenge(num="2", masked_phone="******123")


@pytest.fixture
def two_factor(client: MagicMock) -> MagicMock:
    """i-DE asks for an SMS code at login."""
    client.is_logged = False
    client.login.side_effect = ideenergy.TwoFactorRequiredError({}, CHALLENGE)
    client.request_two_factor_code.return_value = NEW_CHALLENGE
    return client


async def request_code(hass: HomeAssistant) -> ConfigFlowResult:
    result = await submit_credentials(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "two_factor"
    assert result["description_placeholders"]["phone"] == "******123"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "two_factor_code"
    return result


async def submit_code(
    hass: HomeAssistant, result: ConfigFlowResult, code: str = "123456"
) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CODE: code}
    )


async def test_two_factor_creates_entry_with_the_user_token(
    recorder_mock: Recorder, hass: HomeAssistant, two_factor: MagicMock
) -> None:
    result = await request_code(hass)
    two_factor.request_two_factor_code.assert_awaited_once_with(CHALLENGE)

    result = await choose_contract(hass, await submit_code(hass, result))

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA
    two_factor.submit_two_factor_code.assert_awaited_once_with("123456")


@pytest.mark.parametrize(
    ("accesses", "error", "attempts"),
    [
        ("1", "invalid_code", "2"),
        (None, "invalid_code", "unknown"),
        # Not verified against i-DE: the user decides whether to go on
        ("0", "invalid_code_no_attempts", "unknown"),
    ],
)
async def test_rejected_code_can_be_retried(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    two_factor: MagicMock,
    accesses: str | None,
    error: str,
    attempts: str,
) -> None:
    two_factor.submit_two_factor_code.side_effect = ideenergy.InvalidTwoFactorCodeError(
        {"numAccesos": accesses}
    )
    result = await submit_code(hass, await request_code(hass))

    assert result["step_id"] == "two_factor_code"
    assert result["errors"] == {"base": error}
    if error == "invalid_code":
        assert result["description_placeholders"]["attempts"] == attempts

    two_factor.submit_two_factor_code.side_effect = None
    result = await choose_contract(hass, await submit_code(hass, result))

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_malformed_code_is_not_sent(
    recorder_mock: Recorder, hass: HomeAssistant, two_factor: MagicMock
) -> None:
    two_factor.submit_two_factor_code.side_effect = ValueError
    result = await submit_code(hass, await request_code(hass), "12")

    assert result["step_id"] == "two_factor_code"
    assert result["errors"] == {CONF_CODE: "invalid_code_format"}


async def test_resend_uses_the_last_challenge(
    recorder_mock: Recorder, hass: HomeAssistant, two_factor: MagicMock
) -> None:
    result = await request_code(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"resend": True}
    )

    assert result["step_id"] == "two_factor_code"
    assert not result["errors"]
    assert two_factor.request_two_factor_code.await_args_list[-1].args == (
        NEW_CHALLENGE,
    )
    assert two_factor.request_two_factor_code.await_count == 2
    two_factor.submit_two_factor_code.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ideenergy.UserExpiredError({}), "two_factor_required"),
        (ideenergy.ClientError(), "cannot_connect"),
        (RuntimeError(), "unknown"),
    ],
)
async def test_code_request_error_is_shown(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    two_factor: MagicMock,
    error: Exception,
    code: str,
) -> None:
    two_factor.request_two_factor_code.side_effect = error
    result = await submit_credentials(hass)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["step_id"] == "two_factor"
    assert result["errors"] == {"base": code}


async def test_no_code_needed_if_i_de_logs_in_on_request(
    recorder_mock: Recorder, hass: HomeAssistant, two_factor: MagicMock
) -> None:
    async def log_in(
        challenge: ideenergy.TwoFactorChallenge,
    ) -> ideenergy.TwoFactorChallenge:
        two_factor.is_logged = True
        return challenge

    two_factor.request_two_factor_code.side_effect = log_in
    result = await submit_credentials(hass)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    assert result["step_id"] == "contract"


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ideenergy.UserExpiredError({}), "two_factor_required"),
        (ideenergy.ClientError(), "cannot_connect"),
        (RuntimeError(), "unknown"),
    ],
)
async def test_code_check_error_is_shown(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    two_factor: MagicMock,
    error: Exception,
    code: str,
) -> None:
    two_factor.submit_two_factor_code.side_effect = error
    result = await submit_code(hass, await request_code(hass))

    assert result["step_id"] == "two_factor_code"
    assert result["errors"] == {"base": code}
