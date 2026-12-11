"""Shared fixtures for the ideenergy tests.

No test may reach the i-DE API: ``ideenergy.Client`` is replaced for every test.
"""

from collections.abc import AsyncGenerator, Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import ideenergy
import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ideenergy.const import (
    CONF_CONTRACT,
    CONF_USER_TOKEN,
    CONFIG_ENTRY_VERSION,
    DOMAIN,
    LOCAL_TZ,
)

CUPS = "ES0000000000000000AB"
CONTRACT_ID = "123456789"
USER_TOKEN = "user-token"
ENTRY_DATA = {
    CONF_USERNAME: "user",
    CONF_PASSWORD: "password",
    CONF_CONTRACT: CONTRACT_ID,
    CONF_USER_TOKEN: USER_TOKEN,
}


def hourly_periods(
    *values_wh: float,
    first: datetime = datetime(2026, 6, 1),  # noqa: DTZ001
) -> list[ideenergy.types.ConsumptionForPeriod]:
    """Consecutive elapsed hours as Madrid aware datetimes, like ideenergy returns.

    ``first`` is the naive local start of the first period.
    """
    origin = first.replace(tzinfo=LOCAL_TZ).astimezone(UTC)

    def boundary(hour: int) -> datetime:
        return (origin + timedelta(hours=hour)).astimezone(LOCAL_TZ)

    return [
        ideenergy.types.ConsumptionForPeriod(
            start=boundary(hour), end=boundary(hour + 1), value=value
        )
        for hour, value in enumerate(values_wh)
    ]


@pytest.fixture(autouse=True)
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Fake i-DE client with the signatures of the real one."""
    monkeypatch.delenv("HASS_I_DE_MOCK", raising=False)

    with patch("ideenergy.Client", autospec=True) as client_class:
        fake = client_class.return_value
        fake.__str__.return_value = "fake-client"
        fake.is_logged = True
        fake.user_token = USER_TOKEN
        fake.renew_session.return_value = None
        fake.get_contracts.return_value = [
            {"cups": CUPS, "direccion": "Calle Falsa 1", "codContrato": CONTRACT_ID}
        ]
        fake.get_contract_details.return_value = {
            "cups": CUPS,
            "codContrato": CONTRACT_ID,
            "listContador": [{"tipMarca": "ACME"}],
        }
        fake.get_measure.return_value = ideenergy.types.Measure(
            accumulate=1234, instant=250.0
        )
        fake.get_historical_consumption.return_value = (
            ideenergy.types.HistoricalConsumption(
                periods=hourly_periods(1000, 2000, 3000)
            )
        )
        fake.get_historical_generation.return_value = (
            ideenergy.types.HistoricalGeneration()
        )
        fake.get_historical_power_demand.return_value = (
            ideenergy.types.HistoricalPowerDemand()
        )
        yield fake


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data=ENTRY_DATA,
        version=CONFIG_ENTRY_VERSION,
        entry_id="test_entry",
    )


async def run_debounced_refresh(hass: HomeAssistant) -> None:
    """Let the coordinator's debounced refresh run."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
async def integration(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
) -> AsyncGenerator[MockConfigEntry]:
    """A loaded config entry with all its enabled datasets fetched."""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await run_debounced_refresh(hass)

    yield config_entry

    await hass.config_entries.async_unload(config_entry.entry_id)
