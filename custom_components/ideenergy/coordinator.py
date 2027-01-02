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


from __future__ import annotations

import asyncio
import contextlib
import enum
from dataclasses import dataclass
from datetime import datetime, timedelta
from logging import getLogger

import ideenergy
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, dt_util
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant_historical_sensor import HistoricalState

from .auth import IDeEnergyLogin
from .const import UPDATE_INTERVAL
from .store import IDeEnergyConfigEntryState

LOGGER = getLogger(__name__)

# Consecutive failed fetches of a dataset before backing off for as long as after
# a success. i-DE may block accounts that insist.
MAX_ATTEMPTS = 3

# Keys of the DIRECT_READING dataset


##
# IDeEnergyCoordinatorDataSet: types of data that can be registered in the
# coordinator to be fetched
class IDeEnergyCoordinatorDataSet(enum.Enum):
    DIRECT_READING = enum.auto()
    HISTORICAL_CONSUMPTION = enum.auto()
    HISTORICAL_GENERATION = enum.auto()
    POWER_DEMAND_PEAKS = enum.auto()


##
# Data returned by each dataset. Change a dataset's type here; a new dataset
# adds its own alias and joins DatasetData.


@dataclass(frozen=True, slots=True)
class DirectReadingData:
    """A meter reading."""

    accumulated_energy: float  # Total energy consumed, kWh
    instant_power: float  # Power demanded at that moment (unit: ideenergy#89)


type HistoricalConsumptionData = list[HistoricalState]
type HistoricalGenerationData = list[HistoricalState]
type PowerDemandPeaksData = list[HistoricalState]

type DatasetData = (
    DirectReadingData
    | HistoricalConsumptionData
    | HistoricalGenerationData
    | PowerDemandPeaksData
)

##
# IDeEnergyDataCoordinatorData: data stored inside the coordinator
type IDeEnergyDataCoordinatorData = dict[
    IDeEnergyCoordinatorDataSet, DatasetData | None
]


class IDeEnergyDataCoordinator(DataUpdateCoordinator[IDeEnergyDataCoordinatorData]):
    def __init__(
        self,
        *,
        hass: HomeAssistant,
        client: ideenergy.Client,
        config_entry_state: IDeEnergyConfigEntryState,
        update_interval: timedelta = UPDATE_INTERVAL,
        config_entry: ConfigEntry | None = None,
    ):
        name = f"{client} coordinator" if client else "i-de coordinator"
        super().__init__(
            hass,
            LOGGER,
            config_entry=config_entry,
            name=name,
            update_interval=update_interval,
        )
        self.login = IDeEnergyLogin(
            hass=hass,
            client=client,
            config_entry_state=config_entry_state,
            entry_id=config_entry.entry_id if config_entry else "unknown",
        )

        # Use dataset names as keys so all counter accesses are consistent.
        self.dataset_counter = {ds.name: 0 for ds in IDeEnergyCoordinatorDataSet}
        self.data = {k: None for k in IDeEnergyCoordinatorDataSet}

        self._client = client
        # Serialises the dataset fetches: see async_update_dataset_data
        self._fetch_lock = asyncio.Lock()
        self._dataset_controllers = {
            IDeEnergyCoordinatorDataSet.HISTORICAL_CONSUMPTION: _HistoricalConsumptionDatasetController(
                client=client,
                config_entry_state=config_entry_state,
                login=self.login,
            ),
            IDeEnergyCoordinatorDataSet.HISTORICAL_GENERATION: _HistoricalGenerationDatasetController(
                client=client,
                config_entry_state=config_entry_state,
                login=self.login,
            ),
            IDeEnergyCoordinatorDataSet.POWER_DEMAND_PEAKS: _PowerDemandPeaksDatasetController(
                client=client,
                config_entry_state=config_entry_state,
                login=self.login,
            ),
            IDeEnergyCoordinatorDataSet.DIRECT_READING: _DirectReadingDatasetController(
                client=client,
                config_entry_state=config_entry_state,
                login=self.login,
            ),
        }

    def activate_dataset(self, dataset: IDeEnergyCoordinatorDataSet) -> None:
        self.dataset_counter[dataset.name] += 1
        if self.dataset_counter[dataset.name] == 1:
            LOGGER.info(f"[{self._client}] dataset {dataset.name} enabled")
            # Fix a better place for this call, it's sub-optimal
            self.hass.async_create_task(self.async_request_refresh())

        LOGGER.debug(
            f"[{self._client}] dataset {dataset.name} ref_count incremented"
            + f" (count={self.dataset_counter[dataset.name]})"
        )

    def deactivate_dataset(self, dataset: IDeEnergyCoordinatorDataSet) -> None:
        if self.dataset_counter[dataset.name] > 0:
            self.dataset_counter[dataset.name] -= 1

        LOGGER.debug(
            f"[{self._client}] dataset {dataset.name} ref_count decremented"
            + f" (count={self.dataset_counter[dataset.name]})"
        )
        if self.dataset_counter[dataset.name] == 0:
            LOGGER.info(f"[{self._client}] dataset {dataset.name} disabled")

    async def _async_setup(self) -> None:
        """Set up the coordinator

        This is the place to set up your coordinator,
        or to load data, that only needs to be loaded once.

        This method will be called automatically during
        coordinator.async_config_entry_first_refresh.
        """
        # await self._client.login()

    async def _async_update_data(self) -> IDeEnergyDataCoordinatorData:
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.

        See: https://developers.home-assistant.io/docs/integration_fetching_data/
        """

        # Raising 'asyncio.TimeoutError' or 'aiohttp.ClientError' are already
        # handled by the data update coordinator.

        # Raising ConfigEntryAuthFailed will cancel future updates
        # and start a config flow with SOURCE_REAUTH (async_step_reauth)

        # Raise UpdateFailed is something were wrong

        active_datasets = [k for k, v in self.dataset_counter.items() if v > 0]
        dsstr = ", ".join(active_datasets)
        LOGGER.debug(f"[{self._client}] datasets enabled: {dsstr}")

        for ds in self._dataset_controllers:
            if self.dataset_counter[ds.name] == 0:
                continue

            try:
                await self.async_update_dataset_data(ds)
            except ConfigEntryAuthFailed:
                # Stops the updates and asks the user to authenticate
                raise
            # Any error: letting it out would discard the datasets already
            # fetched, which are not requested again for hours
            except Exception as e:
                message = f"[{self._client}] error updating dataset '{ds.name}'"
                if ds is IDeEnergyCoordinatorDataSet.DIRECT_READING:
                    # The meter is read remotely and often fails
                    LOGGER.warning(f"{message}: {type(e).__name__}: {e}")
                else:
                    LOGGER.exception(message)

        return self.data

    async def async_update_dataset_data(
        self,
        dataset: IDeEnergyCoordinatorDataSet,
        *,
        force: bool = False,
        ignore_failure: bool = False,
    ) -> DatasetData | None:
        """Fetch one dataset and store it in the coordinator data.

        Returns the fetched data, or None if the dataset was not refreshed
        (not due yet, or login not possible). Errors are let out.

        Listeners are not notified: inside a refresh the coordinator does it
        at the end; other callers must call async_update_listeners().
        """
        controller = self._dataset_controllers[dataset]

        # Every dataset fetch, scheduled or forced by an action, goes through
        # here: the lock keeps them from overlapping (a meter reading takes a
        # minute or more). The keepalive and the setup requests do not take it.
        # get_data runs inside it on purpose: a scheduled fetch that waited for
        # a forced one checks the timestamps again and skips the dataset just
        # fetched.
        async with self._fetch_lock:
            data = await controller.get_data(force=force, ignore_failure=ignore_failure)

        if data is None:
            LOGGER.info(f"[{self._client}] {dataset.name}: dataset was not refreshed")
        else:
            # New dict, never mutate the coordinator data
            self.data = self.data | {dataset: data}
            LOGGER.info(f"[{self._client}] {dataset.name}: dataset updated")

        return data

    async def async_renew_session(self, _now: datetime | None = None) -> None:
        """Keep the session open. Runs every SESSION_RENEW_INTERVAL.

        A rejected data request (i.e. 403 on a meter reading) is not a reason to
        log in again: ideenergy checks the session itself.
        """
        if not self.login.ready():
            return

        try:
            await self.login.async_renew()
        except ConfigEntryAuthFailed:
            if self.config_entry:
                self.config_entry.async_start_reauth(self.hass)
        except Exception as e:  # noqa: BLE001
            LOGGER.warning(
                f"[{self._client}] unable to renew session: {type(e).__name__}: {e}"
            )
        else:
            LOGGER.debug(f"[{self._client}] session renewed")


class _DatasetController[T: DatasetData]:
    DATASET: IDeEnergyCoordinatorDataSet
    LAST_SUCCESS_STATE_KEY: str
    LAST_ATTEMPT_STATE_KEY: str
    FAILURES_STATE_KEY: str
    LAST_SUCCESS_MAX_AGE: timedelta
    LAST_ATTEMPT_MAX_AGE: timedelta

    def __init__(
        self,
        *,
        client: ideenergy.Client,
        config_entry_state: IDeEnergyConfigEntryState,
        login: IDeEnergyLogin | None = None,
    ) -> None:
        self._client = client
        self._config_entry_state = config_entry_state
        self._login = login

    async def get_data(
        self, *, force: bool = False, ignore_failure: bool = False
    ) -> T | None:
        """Fetch the dataset if it is due.

        force: skip the waits after a success or a failure (login is still
            required).
        ignore_failure: a failure is neither recorded as an attempt nor counted,
            so it does not delay the scheduled fetches. A success is recorded.
        """
        # Two checks because there are two timestamps, written in different
        # cases by _track_state_timestamps: a success writes only the success
        # key, a failure only the attempt key. Neither one alone covers both
        # waits.
        if not force:
            # Wait after a success: the data is fresh, do not ask i-DE again
            # until it is due (6 h for the meter, 12 h for historical data)
            if self._state_is_too_recent_with_debug(
                key=self.LAST_SUCCESS_STATE_KEY,
                max_age=self.LAST_SUCCESS_MAX_AGE,
                label=f"{self.DATASET.name} success check",
            ):
                return None

            # Wait after a failure: a short one to retry soon, or, after
            # MAX_ATTEMPTS failures in a row, a long cooldown so a failing
            # dataset (usually the meter) does not hammer i-DE and get the
            # account blocked
            if self._state_is_too_recent_with_debug(
                key=self.LAST_ATTEMPT_STATE_KEY,
                max_age=(
                    self.LAST_SUCCESS_MAX_AGE
                    if self._failures >= MAX_ATTEMPTS
                    else self.LAST_ATTEMPT_MAX_AGE
                ),
                label=f"{self.DATASET.name} attempt check",
            ):
                return None

        if self._login and not self._client.is_logged and not self._login.ready():
            return None

        async with self._track_state_timestamps(
            success_key=self.LAST_SUCCESS_STATE_KEY,
            attempt_key=self.LAST_ATTEMPT_STATE_KEY,
            ignore_failure=ignore_failure,
        ):
            if self._login:
                await self._login.async_login()
            return await self._async_fetch_data()

    async def _async_fetch_data(self) -> T:
        raise NotImplementedError

    async def _async_save_state_timestamp(
        self, key: str, timestamp: float | None = None
    ) -> None:
        ts = (
            dt_util.as_timestamp(dt_util.now())
            if timestamp is None
            else float(timestamp)
        )
        self._config_entry_state.data[key] = ts
        await self._config_entry_state.async_save()

    @property
    def _failures(self) -> int:
        """Failed attempts in the current round."""
        try:
            return int(self._config_entry_state.data[self.FAILURES_STATE_KEY])
        except TypeError, ValueError, KeyError:
            return 0

    @contextlib.asynccontextmanager
    async def _track_state_timestamps(
        self, *, success_key: str, attempt_key: str, ignore_failure: bool
    ):
        """Context manager to track state timestamps on success/failure."""
        try:
            yield
        except Exception:
            if ignore_failure:
                raise
            # Failing again after the cooldown starts a new round
            failures = self._failures % MAX_ATTEMPTS + 1
            self._config_entry_state.data[self.FAILURES_STATE_KEY] = failures
            if failures == MAX_ATTEMPTS:
                LOGGER.warning(
                    f"[{self._client}] {self.DATASET.name}: {failures} failed "
                    + f"attempts, next one in {self.LAST_SUCCESS_MAX_AGE}"
                )
            await self._async_save_state_timestamp(attempt_key)
            raise
        else:
            self._config_entry_state.data[self.FAILURES_STATE_KEY] = 0
            await self._async_save_state_timestamp(success_key)

    def _state_is_too_recent_with_debug(
        self, *, key: str, max_age: timedelta, label: str
    ) -> bool:
        now_ts = dt_util.as_timestamp(dt_util.now())
        now_dt = dt_util.as_local(dt_util.utc_from_timestamp(now_ts))
        max_age_seconds = max_age.total_seconds()

        try:
            prev_ts = float(self._config_entry_state.data[key])
        except TypeError, ValueError, KeyError:
            LOGGER.debug(f"[{self._client}] {label}: no previous timestamp found")
            return False

        elapsed_seconds = now_ts - prev_ts
        if elapsed_seconds < 0:
            prev_dt = dt_util.as_local(dt_util.utc_from_timestamp(prev_ts))
            skew_seconds = abs(elapsed_seconds)
            LOGGER.warning(
                f"[{self._client}] {label}: stored timestamp is in the future "
                + f"(key={key!r}, now={now_dt}, prev={prev_dt}); "
                + f"clock skew: {skew_seconds:.0f}s; allowing refresh"
            )
            return False

        prev_dt = dt_util.as_local(dt_util.utc_from_timestamp(prev_ts))
        is_too_recent = elapsed_seconds <= max_age_seconds

        if is_too_recent:
            fulfillment_dt = prev_dt + max_age
            remaining_seconds = max_age_seconds - elapsed_seconds

            LOGGER.debug(
                f"[{self._client}] {label}: too recent - "
                + f"last check: {prev_dt}, "
                + f"required interval: {max_age_seconds:.0f}s, "
                + f"remaining time: {remaining_seconds:.0f}s "
                + f"(will be ready at {fulfillment_dt})"
            )

        return is_too_recent


class _DirectReadingDatasetController(_DatasetController[DirectReadingData]):
    DATASET = IDeEnergyCoordinatorDataSet.DIRECT_READING
    LAST_SUCCESS_STATE_KEY = "direct_reading_last_success"
    LAST_ATTEMPT_STATE_KEY = "direct_reading_last_attempt"
    FAILURES_STATE_KEY = "direct_reading_failures"
    LAST_SUCCESS_MAX_AGE = timedelta(hours=6)
    LAST_ATTEMPT_MAX_AGE = timedelta(minutes=5)

    async def _async_fetch_data(self) -> DirectReadingData:
        data = await self._client.get_measure()

        return DirectReadingData(
            accumulated_energy=data.accumulate, instant_power=data.instant
        )


# Consumption and generation share the fetch code below; both aliases are the
# same list[HistoricalState]
class _HistoricalDatasetController(
    _DatasetController[HistoricalConsumptionData | HistoricalGenerationData]
):
    HISTORICAL_PERIOD_LENGTH = timedelta(days=7)

    async def _async_fetch_data(
        self,
    ) -> HistoricalConsumptionData | HistoricalGenerationData:
        # ideenergy >= 3.0 requires timezone-aware datetimes
        end = dt_util.now()
        start = end - self.HISTORICAL_PERIOD_LENGTH
        data = await self._async_fetch_historical_periods(start=start, end=end)

        def as_historical_state(
            pv: ideenergy.PeriodValue,
        ) -> HistoricalState | None:
            # ideenergy >= 3.0 returns timezone-aware datetimes (Europe/Madrid)
            dt = pv.end
            last_reset = pv.start

            try:
                return HistoricalState(
                    # Missing values are reported and discarded by the sensor
                    state=None if pv.value is None else pv.value / 1000,
                    timestamp=dt_util.as_timestamp(dt),
                    attributes={"last_reset": last_reset},
                )
            except Exception:  # noqa: BLE001
                LOGGER.error(f"[{self._client}] invalid PeriodValue '{pv!r}'")
                return None

        hist_states = [as_historical_state(pv) for pv in data.periods]
        return [hs for hs in hist_states if hs is not None]

    async def _async_fetch_historical_periods(self, *, start: datetime, end: datetime):
        raise NotImplementedError


class _HistoricalConsumptionDatasetController(_HistoricalDatasetController):
    DATASET = IDeEnergyCoordinatorDataSet.HISTORICAL_CONSUMPTION
    LAST_SUCCESS_STATE_KEY = "historical_consumption_last_success"
    LAST_ATTEMPT_STATE_KEY = "historical_consumption_last_attempt"
    FAILURES_STATE_KEY = "historical_consumption_failures"
    LAST_SUCCESS_MAX_AGE = timedelta(hours=12)
    LAST_ATTEMPT_MAX_AGE = timedelta(minutes=5)

    async def _async_fetch_historical_periods(self, *, start: datetime, end: datetime):
        return await self._client.get_historical_consumption(start=start, end=end)


class _HistoricalGenerationDatasetController(_HistoricalDatasetController):
    DATASET = IDeEnergyCoordinatorDataSet.HISTORICAL_GENERATION
    LAST_SUCCESS_STATE_KEY = "historical_generation_last_success"
    LAST_ATTEMPT_STATE_KEY = "historical_generation_last_attempt"
    FAILURES_STATE_KEY = "historical_generation_failures"
    LAST_SUCCESS_MAX_AGE = timedelta(hours=12)
    LAST_ATTEMPT_MAX_AGE = timedelta(minutes=5)

    async def _async_fetch_historical_periods(self, *, start: datetime, end: datetime):
        return await self._client.get_historical_generation(start=start, end=end)


class _PowerDemandPeaksDatasetController(_DatasetController[PowerDemandPeaksData]):
    DATASET = IDeEnergyCoordinatorDataSet.POWER_DEMAND_PEAKS
    LAST_SUCCESS_STATE_KEY = "power_demand_peaks_last_success"
    LAST_ATTEMPT_STATE_KEY = "power_demand_peaks_last_attempt"
    FAILURES_STATE_KEY = "power_demand_peaks_failures"
    LAST_SUCCESS_MAX_AGE = timedelta(hours=12)
    LAST_ATTEMPT_MAX_AGE = timedelta(minutes=5)

    async def _async_fetch_data(self) -> PowerDemandPeaksData:
        def historical_power_demand_as_historical_state(
            dai: ideenergy.DemandAtInstant,
        ) -> HistoricalState | None:
            # ideenergy >= 3.0 returns timezone-aware datetimes (Europe/Madrid)
            dt = dai.dt

            try:
                return HistoricalState(
                    state=dai.value / 1000,
                    timestamp=dt_util.as_timestamp(dt),
                )
            except Exception:
                LOGGER.exception(f"[{self._client}] invalid DemandAtInstant '{dai!r}'")
                return None

        data = await self._client.get_historical_power_demand()
        hist_states = [
            historical_power_demand_as_historical_state(dai) for dai in data.demands
        ]

        return [hs for hs in hist_states if hs is not None]
