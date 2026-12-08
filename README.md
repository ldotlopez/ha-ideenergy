# i-DE Energy Monitor for Home Assistant

<!-- Home Assistant badges -->
[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/custom-components/hacs)
[![hassfest validation](https://github.com/ldotlopez/ha-ideenergy/workflows/Validate%20with%20hassfest/badge.svg)](https://github.com/ldotlopez/ha-ideenergy/actions/workflows/hassfest.yml)
[![HACS validation](https://github.com/ldotlopez/ha-ideenergy/workflows/Validate%20with%20HACS/badge.svg)](https://github.com/ldotlopez/ha-ideenergy/actions/workflows/hacs.yml)

<!-- Code and releases -->
![GitHub Release (latest SemVer including pre-releases)](https://img.shields.io/github/v/release/ldotlopez/ha-ideenergy?include_prereleases)
[![CodeQL](https://github.com/ldotlopez/ha-ideenergy/actions/workflows/codeql-analysis.yml/badge.svg)](https://github.com/ldotlopez/ha-ideenergy/actions/workflows/codeql-analysis.yml)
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

- **Accumulated Consumption**: direct meter reading, intended for the Energy Dashboard. Disabled by default, because the i-DE meter reading API is slow, unstable and can get your account blocked.
- **Historical Consumption**: energy usage history with better precision than the direct reading sensor.
- **Historical Generation**: historical solar generation data with the same delayed availability.

Historical sensors write Home Assistant statistics rather than a live state. That is expected. Use the History and Energy views to inspect their data.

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
