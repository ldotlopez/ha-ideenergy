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
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlowResult,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .auth import async_forget_login_failures
from .const import CONF_CONTRACT, CONFIG_ENTRY_VERSION, DOMAIN
from .store import IDeEnergyConfigEntryState

LOGGER = getLogger(__name__)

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
                return await self.async_step_contract()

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
        entry = self._get_reauth_entry()
        errors = {}

        if user_input is not None:
            errors = await self._async_try_login(user_input)
            if not errors:
                try:
                    contracts = await self.api.get_contracts()
                except Exception:  # pylint: disable=broad-except
                    LOGGER.exception("Unable to get the contracts")
                    errors = {"base": "unknown"}
                else:
                    codes = [
                        x["codContrato"]
                        for x in _entry_contracts(self.hass, entry, contracts)
                    ]
                    if not codes:
                        return self.async_abort(reason="contract_not_found")

                    # Same CUPS under a new contract code
                    if entry.data[CONF_CONTRACT] not in codes:
                        self.info[CONF_CONTRACT] = codes[0]

                    return await self._async_update_entry(entry)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_credentials_schema(entry),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}

        if user_input is not None:
            errors = await self._async_try_login(user_input)
            if not errors:
                return await self.async_step_contract()

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_credentials_schema(self._get_reconfigure_entry()),
            errors=errors,
        )

    async def _async_try_login(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Check the credentials, returning the errors to show."""
        username = user_input[CONF_USERNAME]
        password = user_input[CONF_PASSWORD]

        try:
            self.api = await create_api(self.hass, username, password)

        except ideenergy.UserExpiredError:
            return {"base": "two_factor_required"}

        except ideenergy.ClientError:
            return {"base": "invalid_auth"}

        except Exception:  # pylint: disable=broad-except
            LOGGER.exception("Unexpected exception")
            return {"base": "unknown"}

        self.info.update({CONF_USERNAME: username, CONF_PASSWORD: password})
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


async def create_api(hass, username, password):
    sess = async_create_clientsession(hass)
    client = ideenergy.Client(sess, username, password)

    await client.login()
    return client
