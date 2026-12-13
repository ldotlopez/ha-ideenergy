# i-DE Energy Monitor for Home Assistant

<!-- Home Assistant badges -->
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/custom-components/hacs)
[![hassfest validation](https://github.com/ldotlopez/ha-ideenergy/workflows/Validate%20with%20hassfest/badge.svg)](https://github.com/ldotlopez/ha-ideenergy/actions/workflows/hassfest.yml)
[![HACS validation](https://github.com/ldotlopez/ha-ideenergy/workflows/Validate%20with%20HACS/badge.svg)](https://github.com/ldotlopez/ha-ideenergy/actions/workflows/hacs.yml)

<!-- Code and releases -->
![GitHub Release (latest SemVer including pre-releases)](https://img.shields.io/github/v/release/ldotlopez/ha-ideenergy?include_prereleases)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/ambv/black)

This is a Home Assistant custom integration for [i-DE](https://i-de.es) (Iberdrola Distribución). It connects to the i-DE customer portal and exposes energy sensors that can be used in the Home Assistant Energy Dashboard.

The integration requires an i-DE account with an **Advanced User** profile.

Read the [FAQ](FAQ.md) before installing if you want the operational caveats, rate-limit details, and historical-sensor limitations up front.

## Features

- Accumulated consumption sensor for the Energy Dashboard.
- Historical consumption sensor with sub-kWh precision.
- Historical generation sensor with sub-kWh precision.
- Support for multiple contracts by running the configuration flow more than once.
- Fully asynchronous Home Assistant integration.
- Configuration through the Home Assistant UI, without YAML.

Historical data is not realtime. In practice it usually arrives with a delay of about 24 to 48 hours.

## Requirements

- An i-DE customer account with access to the client portal.
- An i-DE profile set to **Advanced User**.
- Home Assistant with either HACS or manual access to the `custom_components` folder.

You can register or manage your profile here:

- [Área Clientes | I-DE - Grupo Iberdrola](https://www.i-de.es/consumidores/web/guest/login)
- [Profile area](https://www.i-de.es/consumidores/web/home/personal-area/userData)

Home Assistant 2026.3.0 or later is required. Releases use calendar versions like Home Assistant (e.g. `2026.12.0`), replacing the previous `3.0.0aN` alphas.

## Installation

### Using HACS

1. In HACS, add this repository as a custom integration: [https://github.com/ldotlopez/ha-ideenergy](https://github.com/ldotlopez/ha-ideenergy)
2. Set the category to `Integration` and download the latest version.
3. Restart Home Assistant.
4. Open the integration flow from [My Home Assistant](https://my.home-assistant.io/redirect/config_flow_start/?domain=ideenergy) or from **Settings > Devices & Services > Add Integration**.
5. Enter your i-DE credentials and select the contract you want to monitor.

### Manual installation

1. Download or clone this repository: [https://github.com/ldotlopez/ha-ideenergy](https://github.com/ldotlopez/ha-ideenergy)
2. Copy `custom_components/ideenergy` into the `custom_components` directory of your Home Assistant installation.
3. Restart Home Assistant.
4. Open the integration flow from [My Home Assistant](https://my.home-assistant.io/redirect/config_flow_start/?domain=ideenergy) or from **Settings > Devices & Services > Add Integration**.
5. Enter your i-DE credentials and select the contract you want to monitor.

Repeat the configuration flow if you want to add more contracts.

## Sensors

- **Accumulated Consumption**: direct meter reading, intended for the Energy Dashboard.
- **Historical Consumption**: energy usage history with better precision than the direct reading sensor.
- **Historical Generation**: historical solar generation data with the same delayed availability.

Historical sensors write Home Assistant statistics rather than a live state. That is expected. Use the History and Energy views to inspect their data.

## Actions

### `ideenergy.fetch_dataset`

Fetches now what the schedule would fetch, and returns it. Sensors are updated as with a scheduled fetch, and a failed call does not delay the scheduled fetches.

Fields: `config_entry_id` (the contract) and `dataset`: `direct_reading`, `historical_consumption`, `historical_generation` or `power_demand_peaks`.

> **Warning:** the meter reading (`direct_reading`) takes about a minute and often fails (an immediate HTTP 403 is common). Calling it repeatedly can get your i-DE account blocked.

Responses (dates are ISO 8601 in the local time zone):

```yaml
# direct_reading
accumulated_energy: 1234   # kWh
instant_power: 250.0       # unit not verified yet, see ldotlopez/ideenergy#89

# historical_consumption / historical_generation
periods:
  - start: "2026-06-01T00:00:00+02:00"
    end: "2026-06-01T01:00:00+02:00"
    value: 1.5             # kWh, null if i-DE has no value

# power_demand_peaks
peaks:
  - at: "2026-06-01T00:00:00+02:00"
    value: 3.3             # kW
```

Example: a template sensor with the instant power demand. **Use it at your own risk: polling the meter this way may get your i-DE account blocked.** The unit of `instant_power` is not verified yet ([ldotlopez/ideenergy#89](https://github.com/ldotlopez/ideenergy/issues/89)), so no `unit_of_measurement` is set.

To get the config entry id, pick the contract in the action editor (Developer tools > Actions) and switch to YAML mode: it shows the id.

```yaml
template:
  - triggers:
      - trigger: time_pattern
        hours: "/1"
    actions:
      - action: ideenergy.fetch_dataset
        data:
          config_entry_id: YOUR_CONFIG_ENTRY_ID
          dataset: direct_reading
        response_variable: reading
    sensor:
      - name: Instant power demand
        state: "{{ reading.instant_power }}"
        # unit_of_measurement: set it once the unit is verified
```

## Screenshots

**Accumulated energy sensor**

![Accumulated energy sensor](screenshots/accumulated.png)

**Historical energy sensor**

![Historical energy sensor](screenshots/historical.png)

**Configuration wizard**

![Configuration wizard step 1](screenshots/configuration-1.png)
![Configuration wizard step 2](screenshots/configuration-2.png)

## Warnings

Using historical sensors with multiple contracts can hit i-DE rate limits. If you run into bans or missing readings, review the [FAQ](FAQ.md) before changing the setup.

## License

This project is licensed under the GNU General Public License v3.0. See [LICENSE](LICENSE) for details.

## Disclaimer

This project is not affiliated with the Iberdrola Group or any related company. It is provided for educational and resource purposes only.
