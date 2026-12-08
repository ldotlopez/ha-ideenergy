from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ideenergy.store import IDeEnergyConfigEntryState

KEY = "ideenergy_test_entry"


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        pytest.param(None, {}, id="empty"),
        pytest.param({"a": 1.0}, {"a": 1.0}, id="valid"),
        pytest.param(["not", "a", "dict"], {}, id="invalid"),
    ],
)
async def test_load(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    config_entry: MockConfigEntry,
    stored: Any,
    expected: dict,
) -> None:
    if stored is not None:
        hass_storage[KEY] = {"version": 1, "key": KEY, "data": stored}

    assert await IDeEnergyConfigEntryState(hass, config_entry).async_load() == expected


async def test_save(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    config_entry: MockConfigEntry,
) -> None:
    state = IDeEnergyConfigEntryState(hass, config_entry)
    await state.async_load()
    state.data["a"] = 1.0

    await state.async_save()

    assert hass_storage[KEY]["data"] == {"a": 1.0}
