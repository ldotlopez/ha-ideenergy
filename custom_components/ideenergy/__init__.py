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


import logging
import os

import ideenergy
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_loaded_integration

from .const import (
    CONF_CONTRACT,
    CONF_USER_TOKEN,
    DOMAIN,
    SESSION_RENEW_INTERVAL,
    UPDATE_INTERVAL,
)
from .coordinator import IDeEnergyDataCoordinator
from .data import IntegrationIDeEnergyConfigEntry, IntegrationIDeEnergyRunTimeData
from .services import async_setup_services
from .store import IDeEnergyConfigEntryState

PLATFORMS: list[str] = ["sensor"]

LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def setup_domain_data(hass: HomeAssistant) -> None:
    """Set up shared data for all config entries."""
    if DOMAIN not in hass.data:
        hass.data[DOMAIN] = {}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions of the integration."""
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IntegrationIDeEnergyConfigEntry,
) -> bool:
    """Set up this integration using UI."""
    setup_domain_data(hass)

    ##
    # Setup API
    client = get_i_de_energy_api(hass, entry)

    ##
    # Setup config entry state
    config_entry_state = IDeEnergyConfigEntryState(hass, entry)
    await config_entry_state.async_load()

    ##
    # Setup coordinator
    # https://developers.home-assistant.io/docs/integration_fetching_data
    coordinator = IDeEnergyDataCoordinator(
        hass=hass,
        client=client,
        config_entry_state=config_entry_state,
        update_interval=UPDATE_INTERVAL,
        config_entry=entry,
    )

    if not client.is_logged and not coordinator.login.ready():
        raise ConfigEntryNotReady("Waiting before logging in again")

    try:
        await coordinator.login.async_login()
        contract_details = await client.get_contract_details()
    except ConfigEntryAuthFailed:
        raise
    except ideenergy.InvalidContractError as e:
        # Retrying can't help, the user has to reconfigure
        raise ConfigEntryError(f"{e}") from e
    except Exception as e:
        # Every retry of the setup logs in again: space them out
        await coordinator.login.async_postpone()
        raise ConfigEntryNotReady(f"Unable to initialize integration: {e}") from e

    device_info = get_i_de_energy_device_info(contract_details)

    # Keep the session open between updates: logging in less often makes a
    # two-factor authentication request less likely
    entry.async_on_unload(
        async_track_time_interval(
            hass, coordinator.async_renew_session, SESSION_RENEW_INTERVAL
        )
    )

    await coordinator.async_config_entry_first_refresh()
    if not coordinator.last_update_success:
        raise ConfigEntryNotReady

    ##
    # Setup integration runtime data
    entry.runtime_data = IntegrationIDeEnergyRunTimeData(
        coordinator=coordinator,
        # config_entry_state=config_entry_state,
        integration=async_get_loaded_integration(hass, entry.domain),
        device_info=device_info,
    )

    ##
    # Forward setups
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: IntegrationIDeEnergyConfigEntry,
) -> bool:
    """Handle removal of an entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


# async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry):
#     raise NotImplementedError()
#
#     api = get_i_de_energy_api(hass, entry)
#
#     try:
#         contract_details = await api.get_contract_details()
#     except ideenergy.ClientError as e:
#         LOGGER.debug(f"Unable to initialize integration: {e}")
#         return False
#
#     # update_integration(hass, entry, get_i_de_energy_device_info(contract_details))
#     return True


def get_i_de_energy_api(hass: HomeAssistant, entry: ConfigEntry):

    if bool(os.environ.get("HASS_I_DE_MOCK", "")):
        ClientCls = ideenergy.MockClient
    else:
        ClientCls = ideenergy.Client

    return ClientCls(
        session=async_get_clientsession(hass),
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        contract=entry.data[CONF_CONTRACT],
        user_token=entry.data.get(CONF_USER_TOKEN),
        # Logins go through the integration (IDeEnergyLogin): it spaces out
        # retries and asks the user to authenticate when needed
        session_auto_refresh=False,
    )


def get_i_de_energy_device_info(contract_details):
    return DeviceInfo(
        identifiers={
            ("cups", contract_details["cups"]),
        },
        name=contract_details["cups"],
        manufacturer=contract_details["listContador"][0]["tipMarca"],
    )
