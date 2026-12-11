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


from datetime import timedelta
from zoneinfo import ZoneInfo

CONF_CONTRACT = "contract"
# Replaces the password in logins, so that i-DE does not ask for the SMS code
CONF_USER_TOKEN = "user_token"
CONFIG_ENTRY_VERSION = (
    3  # v2.1.3 2025-02-14
    # Change to 4 after v3 release, No migration provided, intentional
    # 4 v3.0.0a0
)
DOMAIN = "ideenergy"
LOCAL_TZ = ZoneInfo("Europe/Madrid")
UPDATE_INTERVAL = timedelta(seconds=180)
# An idle i-DE session lives 12 to 15 minutes (docs/api.md in ideenergy): renew
# it well before that, so that it stays open and no new login is needed
SESSION_RENEW_INTERVAL = timedelta(seconds=600)
