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


"""Logging in to i-DE, and what to do when it fails."""

from datetime import timedelta

import ideenergy
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import CONF_USER_TOKEN, DOMAIN
from .store import IDeEnergyConfigEntryState

LOGIN_RETRY_DELAY = timedelta(minutes=5)
MAX_LOGIN_FAILURES = 3

_FAILED_AT_KEY = "login_failed_at"
_REJECTIONS_KEY = "login_rejections"
_ERRORS_KEY = "login_errors"
_AUTH_REQUIRED_KEY = "login_auth_required"
_STATE_KEYS = (_FAILED_AT_KEY, _REJECTIONS_KEY, _ERRORS_KEY, _AUTH_REQUIRED_KEY)


def _issue_id(entry_id: str) -> str:
    return f"login_failing_{entry_id}"


async def async_forget_login_failures(
    hass: HomeAssistant, state: IDeEnergyConfigEntryState, entry_id: str
) -> None:
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry_id))

    if any(key in state.data for key in _STATE_KEYS):
        for key in _STATE_KEYS:
            state.data.pop(key, None)
        await state.async_save()


class IDeEnergyLogin:
    def __init__(
        self,
        *,
        hass: HomeAssistant,
        client: ideenergy.Client,
        config_entry_state: IDeEnergyConfigEntryState,
        entry_id: str,
    ) -> None:
        self._hass = hass
        self._client = client
        self._state = config_entry_state
        self._entry_id = entry_id

    def ready(self) -> bool:
        """Whether enough time has passed since the last failed login."""
        failed_at = self._state.data.get(_FAILED_AT_KEY)
        if failed_at is None:
            return True

        elapsed = dt_util.utcnow().timestamp() - failed_at
        return not 0 <= elapsed <= LOGIN_RETRY_DELAY.total_seconds()

    async def async_login(self) -> None:
        """Make sure there is a session, unless there is already one.

        Raises ConfigEntryAuthFailed when the user has to step in.
        """
        if self._client.is_logged:
            return

        await self.async_renew()

    async def async_renew(self) -> None:
        """Renew the session: ideenergy keeps it alive or logs in again.

        Every login goes through here, so that failures are handled once.
        Raises ConfigEntryAuthFailed when the user has to step in.
        """
        # Not even after a restart: only the user can solve it
        if self._state.data.get(_AUTH_REQUIRED_KEY):
            raise ConfigEntryAuthFailed("Waiting for the user to authenticate")

        try:
            await self._client.renew_session()

        except ideenergy.UserExpiredError as e:
            # Two-factor authentication required, retrying can't solve it
            await self._async_require_auth()
            raise ConfigEntryAuthFailed("i-DE requires authenticating again") from e

        except ideenergy.InvalidContractError:
            # Logged in, but the contract is gone: not a problem of the service
            raise

        except ideenergy.CommandError as e:
            # Credentials rejected
            rejections = self._state.data.get(_REJECTIONS_KEY, 0) + 1
            self._state.data[_REJECTIONS_KEY] = rejections
            if rejections >= MAX_LOGIN_FAILURES:
                await self._async_require_auth()
                raise ConfigEntryAuthFailed("i-DE rejects the credentials") from e

            await self.async_postpone()
            raise

        except Exception:
            # Network or server problem: asking for credentials would not help
            errors = self._state.data.get(_ERRORS_KEY, 0) + 1
            self._state.data[_ERRORS_KEY] = errors
            if errors >= MAX_LOGIN_FAILURES:
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    _issue_id(self._entry_id),
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="login_failing",
                )
            await self.async_postpone()
            raise

        self._save_user_token()
        await async_forget_login_failures(self._hass, self._state, self._entry_id)

    def _save_user_token(self) -> None:
        """Store the token of the last login, which later logins use."""
        token = self._client.user_token
        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        if entry and token and token != entry.data.get(CONF_USER_TOKEN):
            self._hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_USER_TOKEN: token}
            )

    async def _async_require_auth(self) -> None:
        self._state.data[_AUTH_REQUIRED_KEY] = True
        self._state.data.pop(_FAILED_AT_KEY, None)
        await self._state.async_save()

    async def async_postpone(self) -> None:
        """Don't log in again for a while."""
        self._state.data[_FAILED_AT_KEY] = dt_util.utcnow().timestamp()
        await self._state.async_save()
