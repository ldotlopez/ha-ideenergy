# Copyright (C) 2021-2026 Luis López <luis@cuarentaydos.com>
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301,
# USA.


import os
from collections.abc import Mapping
from logging import getLogger
from typing import Any

import ideenergy
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlowResult,
)
from homeassistant.const import CONF_CODE, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .auth import async_forget_login_failures
from .const import CONF_CONTRACT, CONF_USER_TOKEN, CONFIG_ENTRY_VERSION, DOMAIN
from .store import IDeEnergyConfigEntryState

LOGGER = getLogger(__name__)

CONF_RESEND = "resend"

# The code is optional so that the user can ask for a new SMS without typing one
TWO_FACTOR_CODE_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_CODE): str,
        vol.Optional(CONF_RESEND, default=False): bool,
    }
)

AUTH_SCHEMA = vol.Schema(
    {
        vol.Required(
            CONF_USERNAME, default=os.environ.get("I_DE_ENERYGY_USERNAME")
        ): str,
        vol.Required(
            CONF_PASSWORD, default=os.environ.get("I_DE_ENERYGY_PASSWORD")
        ): str,
    }
)


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    VERSION = CONFIG_ENTRY_VERSION

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.info = {}
        self.api: ideenergy.Client | None = None
        # Pending SMS login: the same client must request and check the code
        self._challenge: ideenergy.TwoFactorChallenge | None = None
        self._attempts_left: int | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow initialized by the user."""
        errors = {}

        if user_input is not None:
            # Not used correctly, check
            # https://developers.home-assistant.io/docs/config_entries_config_flow_handler/#unique-ids
            #
            # await self.async_set_unique_id(user_input[CONF_NAME])
            # self._abort_if_unique_id_configured()

            errors = await self._async_try_login(user_input)
            if not errors:
                return await self._async_next_step()

        return self.async_show_form(
            step_id="user",
            data_schema=AUTH_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The credentials stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}

        if user_input is not None:
            errors = await self._async_try_login(user_input)
            if not errors:
                return await self._async_next_step()

        return self._show_reauth_form(errors)

    def _show_reauth_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_credentials_schema(self._get_reauth_entry()),
            errors=errors,
        )

    async def _async_finish_reauth(self) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        try:
            contracts = await self.api.get_contracts()
        except Exception:  # pylint: disable=broad-except
            LOGGER.exception("Unable to get the contracts")
            return self._show_reauth_form({"base": "unknown"})

        codes = [
            x["codContrato"] for x in _entry_contracts(self.hass, entry, contracts)
        ]
        if not codes:
            return self.async_abort(reason="contract_not_found")

        # Same CUPS under a new contract code
        if entry.data[CONF_CONTRACT] not in codes:
            self.info[CONF_CONTRACT] = codes[0]

        return await self._async_update_entry(entry)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}

        if user_input is not None:
            errors = await self._async_try_login(user_input)
            if not errors:
                return await self._async_next_step()

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_credentials_schema(self._get_reconfigure_entry()),
            errors=errors,
        )

    async def _async_try_login(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Check the credentials, returning the errors to show."""
        username = user_input[CONF_USERNAME]
        password = user_input[CONF_PASSWORD]
        self.api = create_api(self.hass, username, password)
        self._challenge = None
        self._attempts_left = None

        try:
            await self.api.login()

        except ideenergy.TwoFactorRequiredError as e:
            # Not an error: _async_next_step() asks for the SMS code
            self._challenge = e.challenge

        except ideenergy.UserExpiredError:
            return {"base": "two_factor_required"}

        except ideenergy.ClientError:
            return {"base": "invalid_auth"}

        except Exception:  # pylint: disable=broad-except
            LOGGER.exception("Unexpected exception")
            return {"base": "unknown"}

        self.info.update({CONF_USERNAME: username, CONF_PASSWORD: password})
        return {}

    async def _async_next_step(self) -> ConfigFlowResult:
        """After the credentials: the SMS code if i-DE asks for it, else go on."""
        if self._challenge is not None:
            return await self.async_step_two_factor()

        return await self._async_logged_in()

    async def _async_logged_in(self) -> ConfigFlowResult:
        """Go on once i-DE accepted the login."""
        # Also when None: a token of the previous credentials must not stay
        self.info[CONF_USER_TOKEN] = self.api.user_token

        if self.source == SOURCE_REAUTH:
            return await self._async_finish_reauth()

        return await self.async_step_contract()

    async def async_step_two_factor(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """i-DE asks for an SMS code: send it only when the user asks for it."""
        errors = {}

        if user_input is not None:
            errors = await self._async_send_code()
            if not errors and self.api.is_logged:
                # Not seen: i-DE logged in without sending the SMS
                return await self._async_logged_in()
            if not errors:
                return await self.async_step_two_factor_code()

        return self.async_show_form(
            step_id="two_factor",
            errors=errors,
            description_placeholders={"phone": self._challenge.masked_phone},
        )

    async def async_step_two_factor_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}

        if user_input is not None:
            if user_input[CONF_RESEND]:
                errors = await self._async_send_code()
            else:
                errors = await self._async_check_code(user_input.get(CONF_CODE, ""))
                if not errors:
                    return await self._async_logged_in()

        return self.async_show_form(
            step_id="two_factor_code",
            data_schema=TWO_FACTOR_CODE_SCHEMA,
            errors=errors,
            description_placeholders={
                "phone": self._challenge.masked_phone,
                "attempts": (
                    "unknown"
                    if self._attempts_left is None
                    else str(self._attempts_left)
                ),
            },
        )

    async def _async_send_code(self) -> dict[str, str]:
        """Ask i-DE to send (or resend) the SMS code."""
        try:
            self._challenge = await self.api.request_two_factor_code(self._challenge)

        except ideenergy.UserExpiredError:
            # i-DE no longer offers the SMS
            return {"base": "two_factor_required"}

        except ideenergy.ClientError:
            return {"base": "cannot_connect"}

        except Exception:  # pylint: disable=broad-except
            LOGGER.exception("Unexpected exception")
            return {"base": "unknown"}

        return {}

    async def _async_check_code(self, code: str) -> dict[str, str]:
        """Send the SMS code to i-DE, completing the login."""
        try:
            await self.api.submit_two_factor_code(code)

        except ValueError:
            return {CONF_CODE: "invalid_code_format"}

        except ideenergy.InvalidTwoFactorCodeError as e:
            # The user decides whether to retry: i-DE's count is not verified
            self._attempts_left = e.attempts_left
            if e.attempts_left == 0:
                return {"base": "invalid_code_no_attempts"}
            return {"base": "invalid_code"}

        except ideenergy.UserExpiredError:
            return {"base": "two_factor_required"}

        except ideenergy.ClientError:
            return {"base": "cannot_connect"}

        except Exception:  # pylint: disable=broad-except
            LOGGER.exception("Unexpected exception")
            return {"base": "unknown"}

        return {}

    async def _async_update_entry(self, entry: ConfigEntry) -> ConfigFlowResult:
        # So the new settings are used at once
        state = IDeEnergyConfigEntryState(self.hass, entry)
        await state.async_load()
        await async_forget_login_failures(self.hass, state, entry.entry_id)

        return self.async_update_reload_and_abort(entry, data_updates=self.info)

    async def async_step_contract(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        contracts = await self.api.get_contracts()
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            contracts = _entry_contracts(self.hass, entry, contracts)
            if not contracts:
                return self.async_abort(reason="contract_not_found")
        contracts = {f"{x['cups']} ({x['direccion']})": x for x in contracts}

        schema = vol.Schema({vol.Required(CONF_CONTRACT): vol.In(contracts.keys())})

        if not user_input:
            return self.async_show_form(step_id="contract", data_schema=schema)

        contract = contracts[user_input["contract"]]
        self.info.update(
            {
                CONF_CONTRACT: contract["codContrato"],
            }
        )

        if self.source == SOURCE_RECONFIGURE:
            return await self._async_update_entry(self._get_reconfigure_entry())

        title = "CUPS " + contract["cups"]
        return self.async_create_entry(title=title, data=self.info)


# class OptionsFlowHandler(config_entries.OptionsFlow):
#     def __init__(self, config_entry):
#         """Initialize options flow."""
#         self.config_entry = config_entry
#
#     async def async_step_init(self, user_input=None):
#         if user_input is not None:
#             return self.async_create_entry(title="", data=user_input)
#
#         OPTIONS_SCHEMA = vol.Schema({})
#
#         return self.async_show_form(step_id="init", data_schema=OPTIONS_SCHEMA)


def _credentials_schema(entry: ConfigEntry) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
            vol.Required(CONF_PASSWORD): str,
        }
    )


def _entry_contracts(
    hass: HomeAssistant, entry: ConfigEntry, contracts: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Contracts usable by an entry: entities and statistics are tied to the CUPS."""
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    cups = {
        value
        for device in devices
        for kind, value in device.identifiers
        if kind == "cups"
    }

    return [
        contract
        for contract in contracts
        if contract["cups"] in cups
        or contract["codContrato"] == entry.data[CONF_CONTRACT]
    ]


def create_api(hass: HomeAssistant, username: str, password: str) -> ideenergy.Client:
    return ideenergy.Client(async_create_clientsession(hass), username, password)
