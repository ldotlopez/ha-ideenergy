"""Login failures, reauthentication and reconfiguration."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import ideenergy
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ideenergy import get_i_de_energy_api
from custom_components.ideenergy.auth import LOGIN_RETRY_DELAY, IDeEnergyLogin
from custom_components.ideenergy.const import CONF_CONTRACT, CONF_USER_TOKEN, DOMAIN

from .conftest import CONTRACT_ID, CUPS, USER_TOKEN, run_debounced_refresh

NEW_CREDENTIALS = {"username": "other-user", "password": "new-password"}
OTHER_CONTRACT = {"cups": "ES9", "direccion": "Elsewhere", "codContrato": "999"}


@pytest.fixture
def state() -> SimpleNamespace:
    return SimpleNamespace(data={}, async_save=AsyncMock())


def make_login(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> IDeEnergyLogin:
    client.is_logged = False
    return IDeEnergyLogin(
        hass=hass, client=client, config_entry_state=state, entry_id="entry"
    )


def login_issue(hass: HomeAssistant) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, "login_failing_entry")


async def test_two_factor_asks_to_authenticate_at_once(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    client.renew_session.side_effect = ideenergy.UserExpiredError({})

    with pytest.raises(ConfigEntryAuthFailed):
        await make_login(hass, client, state).async_login()


async def test_third_rejection_asks_to_authenticate(
    hass: HomeAssistant,
    client: MagicMock,
    state: SimpleNamespace,
    freezer: FrozenDateTimeFactory,
) -> None:
    client.renew_session.side_effect = ideenergy.CommandError({})

    for _ in range(2):
        login = make_login(hass, client, state)  # The count survives restarts
        with pytest.raises(ideenergy.CommandError):
            await login.async_login()
        assert not login.ready()
        freezer.tick(LOGIN_RETRY_DELAY + timedelta(seconds=1))
        assert login.ready()

    with pytest.raises(ConfigEntryAuthFailed):
        await make_login(hass, client, state).async_login()


async def test_success_resets_the_count(
    hass: HomeAssistant, client: MagicMock, state: SimpleNamespace
) -> None:
    login = make_login(hass, client, state)
    client.renew_session.side_effect = [ideenergy.CommandError({})] * 2 + [None]
    for _ in range(2):
        with pytest.raises(ideenergy.CommandError):
            await login.async_login()

    await login.async_login()

    assert state.data == {}


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError(),
        aiohttp.ClientConnectionError(),
        ideenergy.RequestFailedError(MagicMock(status=503)),
        ideenergy.InvalidData("maintenance"),
    ],
)
async def test_service_errors_are_reported_in_repairs(
    hass: HomeAssistant,
    client: MagicMock,
    state: SimpleNamespace,
    error: Exception,
) -> None:
    login = make_login(hass, client, state)
    client.renew_session.side_effect = error

    for attempt in range(1, 5):
        with pytest.raises(type(error)):
            await login.async_login()
        assert (login_issue(hass) is not None) is (attempt >= 3)

    client.renew_session.side_effect = None
    await login.async_login()

    assert login_issue(hass) is None


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def reauth_flows(hass: HomeAssistant) -> list:
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_two_factor_at_startup_starts_reauth(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
) -> None:
    client.is_logged = False
    client.renew_session.side_effect = ideenergy.UserExpiredError({})

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reauth_flows(hass)) == 1
    client.renew_session.assert_awaited_once()


@pytest.mark.parametrize("failing", ["renew_session", "get_contract_details"])
async def test_startup_retries_do_not_hammer_the_login(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
    failing: str,
) -> None:
    client.is_logged = False
    getattr(client, failing).side_effect = ideenergy.ClientError
    await setup_entry(hass, config_entry)

    await hass.config_entries.async_reload(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    client.renew_session.assert_awaited_once()
    await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ideenergy.CommandError({}), "invalid_auth"),
        (ideenergy.UserExpiredError({}), "two_factor_required"),
    ],
)
async def test_reauth_shows_login_errors(
    integration: MockConfigEntry,
    hass: HomeAssistant,
    client: MagicMock,
    error: Exception,
    reason: str,
) -> None:
    result = await integration.start_reauth_flow(hass)
    client.login.side_effect = error

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )

    assert result["errors"] == {"base": reason}


async def test_reauth_updates_the_credentials(
    integration: MockConfigEntry,
    hass: HomeAssistant,
    client: MagicMock,
) -> None:
    result = await integration.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert integration.data == NEW_CREDENTIALS | {
        CONF_CONTRACT: CONTRACT_ID,
        CONF_USER_TOKEN: USER_TOKEN,
    }
    assert integration.state is ConfigEntryState.LOADED
    # Throttling is kept: reloading must not read the meter again
    await run_debounced_refresh(hass)
    client.get_measure.assert_awaited_once()


async def test_reauth_rejects_an_account_without_the_contract(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    result = await integration.start_reauth_flow(hass)
    client.get_contracts.return_value = [OTHER_CONTRACT]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )

    assert result["reason"] == "contract_not_found"
    assert integration.data["username"] == "user"


async def test_reconfigure_accepts_a_new_contract_of_the_same_cups(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    client.get_contracts.return_value = [
        OTHER_CONTRACT,
        {"cups": CUPS, "direccion": "Calle Falsa 1", "codContrato": "555"},
    ]
    result = await integration.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )
    [option] = result["data_schema"].schema[CONF_CONTRACT].container
    assert option.startswith(CUPS)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONTRACT: option}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert integration.data == NEW_CREDENTIALS | {
        CONF_CONTRACT: "555",
        CONF_USER_TOKEN: USER_TOKEN,
    }
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_cannot_change_the_cups(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    client.get_contracts.return_value = [OTHER_CONTRACT]
    result = await integration.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )

    assert result["reason"] == "contract_not_found"


async def test_two_factor_while_running_starts_reauth(
    integration: MockConfigEntry,
    hass: HomeAssistant,
    client: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    client.is_logged = False
    client.renew_session.side_effect = ideenergy.UserExpiredError({})

    freezer.tick(timedelta(hours=13))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(reauth_flows(hass)) == 1


@pytest.mark.parametrize(
    ("error", "attempts"),
    [(ideenergy.UserExpiredError({}), 1), (ideenergy.CommandError({}), 3)],
)
async def test_no_more_logins_until_the_user_authenticates(
    hass: HomeAssistant,
    client: MagicMock,
    state: SimpleNamespace,
    error: Exception,
    attempts: int,
) -> None:
    client.renew_session.side_effect = error
    for _ in range(attempts):
        with pytest.raises((ConfigEntryAuthFailed, ideenergy.CommandError)):
            await make_login(hass, client, state).async_login()

    with pytest.raises(ConfigEntryAuthFailed):
        await make_login(hass, client, state).async_login()  # Restart

    assert client.renew_session.await_count == attempts


async def test_invalid_contract_is_not_retried(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
) -> None:
    client.is_logged = False
    client.renew_session.side_effect = ideenergy.InvalidContractError(CONTRACT_ID)

    await setup_entry(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert not reauth_flows(hass)


async def test_reauth_follows_a_new_contract_code(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    result = await integration.start_reauth_flow(hass)
    client.get_contracts.return_value = [
        {"cups": CUPS, "direccion": "Calle Falsa 1", "codContrato": "555"}
    ]

    await hass.config_entries.flow.async_configure(result["flow_id"], NEW_CREDENTIALS)
    await hass.async_block_till_done()

    assert integration.data[CONF_CONTRACT] == "555"


async def test_reauth_survives_a_failure_listing_contracts(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    result = await integration.start_reauth_flow(hass)
    client.get_contracts.side_effect = ideenergy.ClientError

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )

    assert result["errors"] == {"base": "unknown"}


async def test_reauth_with_two_factor(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    challenge = ideenergy.TwoFactorChallenge(num="1", masked_phone="******123")
    client.is_logged = False
    client.login.side_effect = ideenergy.TwoFactorRequiredError({}, challenge)
    client.request_two_factor_code.return_value = challenge
    client.user_token = "new-token"
    result = await integration.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )
    assert result["step_id"] == "two_factor"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    async def accept_code(code: str) -> None:
        client.is_logged = True

    client.submit_two_factor_code.side_effect = accept_code
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"code": "123456"}
    )
    await hass.async_block_till_done()

    client.submit_two_factor_code.assert_awaited_once_with("123456")

    assert result["reason"] == "reauth_successful"
    assert integration.data == NEW_CREDENTIALS | {
        CONF_CONTRACT: CONTRACT_ID,
        CONF_USER_TOKEN: "new-token",
    }
    assert integration.state is ConfigEntryState.LOADED


async def test_client_logs_in_with_the_stored_user_token(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    get_i_de_energy_api(hass, config_entry)

    assert ideenergy.Client.call_args.kwargs["user_token"] == USER_TOKEN


async def test_login_stores_a_new_user_token(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    client: MagicMock,
    state: SimpleNamespace,
) -> None:
    config_entry.add_to_hass(hass)
    client.is_logged = False
    client.user_token = "new-token"
    login = IDeEnergyLogin(
        hass=hass,
        client=client,
        config_entry_state=state,
        entry_id=config_entry.entry_id,
    )

    await login.async_login()

    assert config_entry.data[CONF_USER_TOKEN] == "new-token"
    assert config_entry.data[CONF_CONTRACT] == CONTRACT_ID


async def test_reauth_drops_the_token_of_the_old_credentials(
    integration: MockConfigEntry, hass: HomeAssistant, client: MagicMock
) -> None:
    client.user_token = None
    result = await integration.start_reauth_flow(hass)

    await hass.config_entries.flow.async_configure(result["flow_id"], NEW_CREDENTIALS)
    await hass.async_block_till_done()

    assert integration.data[CONF_USER_TOKEN] is None
