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


"""Actions of the integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import (
    MEASURE_ACCUMULATED_KEY,
    MEASURE_INSTANT_KEY,
    DatasetData,
    IDeEnergyCoordinatorDataSet,
)

SERVICE_FETCH_DATASET = "fetch_dataset"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DATASET = "dataset"

# External names of the datasets
DATASETS: dict[str, IDeEnergyCoordinatorDataSet] = {
    "direct_reading": IDeEnergyCoordinatorDataSet.DIRECT_READING,
    "historical_consumption": IDeEnergyCoordinatorDataSet.HISTORICAL_CONSUMPTION,
    "historical_generation": IDeEnergyCoordinatorDataSet.HISTORICAL_GENERATION,
    "power_demand_peaks": IDeEnergyCoordinatorDataSet.POWER_DEMAND_PEAKS,
}

FETCH_DATASET_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_DATASET): vol.In(DATASETS),
    }
)


def _iso(value: Any) -> str:
    """ISO 8601 in the local time zone from a datetime or epoch seconds."""
    if not hasattr(value, "isoformat"):
        value = dt_util.utc_from_timestamp(value)
    return dt_util.as_local(value).isoformat()


def serialize_dataset(
    dataset: IDeEnergyCoordinatorDataSet, data: DatasetData
) -> dict[str, Any]:
    """Turn the data of a dataset into a JSON-serialisable response."""
    match dataset:
        case IDeEnergyCoordinatorDataSet.DIRECT_READING:
            return {
                "accumulated_energy": data[MEASURE_ACCUMULATED_KEY],  # type: ignore[call-overload]
                "instant_power": data[MEASURE_INSTANT_KEY],  # type: ignore[call-overload]
            }
        case (
            IDeEnergyCoordinatorDataSet.HISTORICAL_CONSUMPTION
            | IDeEnergyCoordinatorDataSet.HISTORICAL_GENERATION
        ):
            return {
                "periods": [
                    {
                        "start": _iso(item.attributes["last_reset"]),
                        "end": _iso(item.timestamp),
                        "value": item.state,
                    }
                    for item in data  # type: ignore[union-attr]
                ]
            }
        case IDeEnergyCoordinatorDataSet.POWER_DEMAND_PEAKS:
            return {
                "peaks": [
                    {"at": _iso(item.timestamp), "value": item.state}
                    for item in data  # type: ignore[union-attr]
                ]
            }
    raise ValueError(f"unknown dataset: {dataset!r}")  # pragma: no cover


async def _async_fetch_dataset(hass: HomeAssistant, call: ServiceCall):
    entry_id = call.data[ATTR_CONFIG_ENTRY_ID]
    dataset_name = call.data[ATTR_DATASET]

    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
            translation_placeholders={"entry_id": entry_id},
        )
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"title": entry.title},
        )

    dataset = DATASETS[dataset_name]
    coordinator = entry.runtime_data.coordinator

    try:
        data = await coordinator.async_update_dataset_data(
            dataset, force=True, ignore_failure=True
        )
    except ConfigEntryAuthFailed as err:
        entry.async_start_reauth(hass)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="auth_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    except Exception as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="fetch_failed",
            translation_placeholders={
                "dataset": dataset_name,
                "error": f"{type(err).__name__}: {err}",
            },
        ) from err

    if data is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="login_not_possible",
            translation_placeholders={"dataset": dataset_name},
        )

    coordinator.async_update_listeners()

    if call.return_response:
        return serialize_dataset(dataset, data)
    return None


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""

    async def fetch_dataset(call: ServiceCall):
        return await _async_fetch_dataset(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_FETCH_DATASET,
        fetch_dataset,
        schema=FETCH_DATASET_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
