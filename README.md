# Myenergi for Home Assistant

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)

[![pre-commit][pre-commit-shield]][pre-commit]
[![Ruff][ruff-shield]][ruff]

<!-- ha-marketplace:exclude-start -->

[![Home Assistant Marketplace][marketplacebadge]](#installation)

<!-- ha-marketplace:exclude-end -->

[![Community Forum][forum-shield]](https://community.home-assistant.io/t/myenergi-zappi-eddi-harvi/908261)

Myenergi custom component for [Home Assistant](https://home-assistant.io).
This component will make all supported [myenergi](https://myenergi.com) devices connected to your myenergi hub accessible in Home Assistant.
The energy sensors are fully compatible with the energy dashboard in Home Assistant.

It will create HA devices depending on what you have installed:

- Hub

  - Grid power sensor (W)
  - Grid voltage sensor (V)
  - Grid frequency sensor (Hz)
  - Solar generation power sensor (W)
  - Total charging power sensor (W); car charging and Eddi heating together
  - Home power sensor (W); consumed power that is not charging, heating, generation and export
  - Home energy today (kWh); an estimate, `Home power` added up over time. Short peaks between two updates and the time Home Assistant is off are missed
  - House power - corrected (W) and House energy - corrected (kWh); like `Home power` and `Home energy today`, but they also count hybrid inverters ("Generation & Battery" clamps) and "Storage" clamps, and can use a [solar sensor from another integration](#solar-from-another-integration)
  - Solar generation energy today sensor (kWh)
  - Grid export energy today sensor (kWh)
  - Grid import energy today sensor (kWh)
  - Green energy today sensor (kWh); this is the amount of generated energy that was used for charging or heating instead of being exported

- Zappi

  - Charging mode selector (Stopped, Fast, Eco and Eco+)
  - Phase switching (Automatic, 1 phase, 3 phase); Used in Eco+ charging mode
  - Charge added session sensor (kWh)
  - Consumed energy today sensor (kWh)
  - Green energy today sensor (kWh)
  - Power sensors for internal CT clamps (W)
  - EV status sensor (EV Connected, Waiting for EV, Charging, EV Disconnected)
  - Status sensor: Disconnected, Paused, Charging, Completed or Fault, from the plug and the charger together
  - Charger status sensor (diagnostic): Paused, Charging, Boosting or Completed
  - Status detailed sensor (diagnostic): the myenergi app's name for the detailed status code (`zsh`), such as Waiting for surplus or EV is full
  - Manual boost, Smart boost and Timed boost binary sensors
  - Smart boost ready by sensor: the time a smart boost must be finished
  - Problem binary sensor (diagnostic): on while the Zappi reports a fault, such as a tripped RCD, a wrong cable or a lost grid CT
  - Last error sensor (diagnostic): the last fault, with the time it appeared, kept until you press the Clear last error button. A fault that starts and ends between two polls is missed
  - Plugged in and Charging binary sensors. These replace the template helpers this page used to describe; helpers you already made keep working
  - Minimum green level number input (%); how much power must be sourced from green sources (local generation) to do diversion charging
  - Service to start boost (provide boost amount in kWh as parameter)
  - Service to start smart boost (provide boost amount in kWh and desired finished time as parameters)
  - Service to stop boost
  - Service to unlock the Zappi
  - Locked sensor (this is not very useful in the real world)
  - Charge when locked sensor (this is the sensor that relates to the "unlock" service call and is the one you will want to use)
  - Lock when plugged in sensor
  - Lock when unplugged sensor

- Eddi

  - Operating mode selector that lets you switch between Stopped (no heating will take place) and Normal modes
  - Power sensors for internal CT clamps (W); an Eddi+ can also have external clamps CT4 to CT6
  - Temperature sensors if fitted
  - Service to start boost (`myenergi.myenergi_eddi_boost`): select the Eddi operating mode entity, specify `target` (`Heater 1`, `Heater 2`, `Relay 1` or `Relay 2`) and `time` in minutes (the action selector offers 1–240 minutes)
  - Heater priority; whether the first or second heater should be used first

- Zappi, Eddi or Libbi clamps, for example "Zappi clamps"; only if external CT clamps are wired to that device

  - Power sensors for each external CT clamp, such as `CT4 grid power` (W)

- Harvi

  - Power sensors for internal and external CT clamps (W)

- Libbi
  - With API Key only
    - Battery discharge energy today (kWh)
    - Battery size (kWh)
    - Frequency (Hz)
    - CT1 internal load power (W)
    - Inverter size (kW)
    - Operating mode
    - DCPV power (W)
    - Internal load power (W)
    - State of charge (%)
    - Status (Charging, Discharging, Idle, Stopped, Full, Empty, Maintenance or Fault)
    - Status detailed (diagnostic): the Libbi's own status, such as Duration Charging or Grid CT Lost
    - Voltage (V)
  - With the myenergi app login
    - Battery charge energy today (kWh)
    - Charge target energy (kWh)
  - Charging from the grid switch; turns charging the battery from the grid on and off
  - Charge target number (%); sets the battery charge target as a percentage of battery size (setting it needs app credentials)
  - Service to set charge target (`myenergi.myenergi_libbi_charge_target`): provide `chargetarget` in Wh (not kWh)

Common sensor entities may also include:

- Serial number
- Firmware version
- Device priority; used for deciding which gets power first
- Last seen (diagnostic, was "Last update"; existing installs keep the `..._last_update` entity ID): when the myenergi cloud last received a status from the device. If it stops moving, the device has stopped reporting. A device that the cloud leaves out altogether shows as unavailable after 5 minutes; Last seen then still shows when it was last heard from. If you removed the device for good, you can then delete it from its device page. If it comes back later, reload the integration to get it again.

### CT clamp numbers

A sensor such as `CT4 grid power` uses the number from the myenergi data, where a built-in clamp counts first. It can differ from the number in the device's **CT Config** menu:

| Device | Built-in clamps in Home Assistant | CT1, CT2, CT3 in the device menu |
| --- | --- | --- |
| Zappi, single-phase | CT1 | CT2, CT3, CT4 |
| Zappi, three-phase | CT1, CT2, CT3 | CT4, CT5, CT6 |
| Eddi | CT1 | CT2, CT3 |
| Harvi | none | CT1, CT2, CT3 |

This Home Assistant integration talks to the myenergi API using the [pymyenergi python library](https://github.com/cjne/pymyenergi).

**This component will set up the following platforms.**

| Platform        | Description                                         |
| --------------- | --------------------------------------------------- |
| `sensor`        | Provides various readings for your myenergi devices |
| `binary_sensor` | Lock, relay and update-available states             |
| `select`        | Configure devices                                   |
| `number`        | Configure devices                                   |
| `switch`        | Charge the Libbi from the grid                      |

![example][logo]

<!-- ha-marketplace:exclude-start -->

## Installation

### Marketplace (Home Assistant 2026.11 or newer)

The Marketplace is built into Home Assistant and replaces HACS.

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=CJNE&repository=ha-myenergi&category=integration)

1. Go to **Settings** > **Marketplace** and search for **myenergi**, or use the button above.
2. Select **Install**.
3. Add the integration under **Settings** > **Devices & services**.

If you installed myenergi through HACS before, Home Assistant moves it to the Marketplace when you upgrade to 2026.11. You do not need to install it again.

### HACS (Home Assistant 2026.10 or older)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=CJNE&repository=ha-myenergi&category=integration)

1. Search for myenergi in [HACS](https://hacs.xyz/).
2. Install.
3. Restart Home Assistant.
4. Add the integration under **Settings** > **Devices & services**.

<!-- ha-marketplace:exclude-end -->

## Configuration

This integration is not made or supported by myenergi. It uses cloud APIs that are not officially documented and can change without warning.

### Logins

| Login | What you need | Needed for |
| --- | --- | --- |
| Hub login (required) | Hub serial number and API key | All devices and most controls |
| myenergi app login (optional) | Email and password of the myenergi app (the same as for [myaccount](https://myaccount.myenergi.com)) | Tariff sensors, Libbi charge target and charge from grid |

The API key is not your app password, and neither is the "ecosystem password" you may have set when registering.

### Hub serial number

This is the serial number of your hub, or of the device that acts as your gateway (vHub). Find it in [myaccount](https://myaccount.myenergi.com) under Products, or on a device with a screen under Menu > Information > Page 2 as "Reg S/N". It is not the registration code. See [myenergi's article on serial numbers](https://support.myenergi.com/hc/en-gb/articles/4420098391953-How-do-I-find-my-serial-number-and-registration-code).

### API key

1. Sign in to [myaccount](https://myaccount.myenergi.com) with the account that registered your devices. Guest or shared accounts cannot create a key.
2. Open Products. On your gateway device, choose **Advanced** (key icon).
3. Choose **Generate new API key** and confirm.
4. Copy the key. It is shown only once.

A new key cancels the previous one, so anything else that uses the old key stops working. If the Advanced button is missing, sign out and sign in again with the email address you registered with. See [How do I get an API key?](https://support.myenergi.com/hc/en-gb/articles/5069627351185-How-do-I-get-an-API-key-).

### Add the integration

1. Go to `Settings` > `Devices & services` and choose `+ Add integration`.
2. Search for `myenergi` and select it.
3. Enter the hub serial number and API key.
4. Enter your myenergi app email and password, or leave both empty to skip.

To change the API key, or to add, change or remove the app login later, see [Changing a login](#changing-a-login).

### Login errors

| Message | What to do |
| --- | --- |
| Hub serial number or API key is wrong | Check the serial number. If in doubt, generate a new API key |
| App email or password is wrong | Sign in to myaccount with the same email and password to check them |
| Enter both the app email and the app password, or leave both empty | Fill in both fields, or clear both to continue without the app login |
| Could not connect to myenergi / Connection timed out | Try again later |

If the app login stops working later, your devices keep working. Only the tariff and the Libbi app settings are unavailable until it works again. If myenergi refuses the app password, Home Assistant asks for the new one.

## Energy dashboard

Add these sensors under **Settings** > **Dashboards** > **Energy**. The hub's sensors are on the device named after your myenergi site.

| Energy dashboard field | Sensor (kWh) |
| --- | --- |
| Electricity grid: energy imported from grid | Hub: `Grid import energy today` |
| Electricity grid: energy exported to grid | Hub: `Grid export energy today` |
| Solar panels | Hub: `Solar generation energy today` |
| Home battery storage: energy charged into the battery | Libbi: `Battery charge energy today` |
| Home battery storage: energy discharged from the battery | Libbi: `Battery discharge energy today` |
| Individual devices | Zappi or Eddi: `Consumed energy today` |

Use each kind of energy once. Installs from before 0.4.0 can have grid and solar counters on the Zappi, Eddi or Libbi too; they measure the same as the hub's. `Internal load energy today` measures the same use as `Consumed energy today`; adding both counts it twice.

Solar needs a generation CT clamp. The battery sensors have not been tested with a real Libbi.

### How the energy sensors fit together

All sensors below are in kWh. "Today" counters start again at local midnight.

**The whole home**

```text
                                        ┌───────────────┐
                                        │     Solar     │
                                        └───────┬───────┘
                                                │ Solar generation energy today
                                                ▼
                                        ┌───────────────┐
                                        │               │                           ┌───────┐
                                        │               │── Consumed energy today ─►│ Zappi │
┌────────┐                              │               │                           └───────┘
│        │                              │               │
│        │── Grid import energy today ─►│               │                           ┌───────┐
│  Grid  │                              │               │── Consumed energy today ─►│  Eddi │
│        │◄─ Grid export energy today ──│               │                           └───────┘
│        │                              │               │
└────────┘                              │               │                           ┌───────┐
                                        │               │── no energy sensor ──────►│ House │
                                        │               │                           └───────┘
                                        └───┬───────────┘
                                            │       ▲
                Battery charge energy today │       │ Battery discharge energy today
                                            ▼       │
                                        ┌───────────┴───┐
                                        │ Libbi battery │
                                        └───────────────┘
```

The empty box is the point where all energy comes together. "House" is everything except Zappi, Eddi and Libbi. The hub's `Home power` shows it in W; there is no kWh sensor for it.

**Inside a Zappi or Eddi**

```mermaid
flowchart TB
    green["Green energy today<br/>(Zappi or Eddi)"] -- "part of" --> consumed["Consumed energy today"]
    boost["Boosted energy<br/>(no sensor)"] -- "part of" --> consumed
    green -. "one device only, not a sum" .-> hubgreen["Green energy today<br/>(Hub)"]
    consumed -. "same use, measured by the clamp" .- load["Internal load energy today"]
```

**Totals from CT clamps** (only for clamps that are set up)

```mermaid
flowchart LR
    imp["Grid import energy today"] -- "plus" --> net["Grid net energy today"]
    exp["Grid export energy today"] -- "minus" --> net
    sol["Solar generation energy today"] -. "same flow" .- gen["Generation energy today"]
```

The clamp totals can show 0.0, because the hourly history from myenergi may not include clamp energy.

**Per session, not part of the daily totals**

| Sensor | Device | Counts |
| --- | --- | --- |
| `Charge added session` | Zappi | The current charging session |
| `Consumed energy session` | Eddi | The current session |

`Boost amount`, `Smart boost amount` and the Libbi's `Charge target energy` are settings, not meters.

`Green energy today` can include grid energy, for example when a Zappi charges in Fast mode.

### Power sensors (live view)

Power sensors are optional. They show what is happening now and need Home Assistant 2025.12 or newer. The names below are from the latest release; older ones lay out these dialogs differently. On the same **Energy** settings page, edit the entry you added above and pick the sensor:

| Entry to edit | Field | Sensor (W) |
| --- | --- | --- |
| Grid connection | **Type of power measurement**: **Standard**, then **Power sensor** | Hub: `Grid power` |
| Solar panels | **Solar production power** | Hub: `Solar generation power` |
| Home battery | **Type of power measurement**: **Standard**, then **Battery power** | Hub: `Battery power` |
| Individual device | **Device power consumption** | Zappi or Eddi: `Internal load power` |

Then select **Save**. `Grid power` is positive when importing, which is what **Standard** expects. If you prefer **Two sensors**, use `Grid import power` and `Grid export power` instead.

The hub's `Home power` leaves out what your Zappi and Eddi use; the dashboard's own Home figure includes it.

`Battery power` only exists if your system reports a battery CT, and has not been tested with a real Libbi. If charging shows as discharging, change the type to **Inverted**.

### Costs

The hub's `Import price` needs the myenergi app login, see [Account electricity tariff](#account-electricity-tariff). Edit the grid connection, and under **Cost tracking** select **Use an entity with current price** and pick `Import price`.

The integration has no export price sensor. To track what you earn by exporting, choose a static rate or your own sensor under **Export compensation**.

## Account electricity tariff

Entering your myenergi **app email and password** (the optional fields when you
set up the integration, or later under **Reconfigure**) adds the account
electricity tariff. These need the app login specifically; the serial number and
API key alone are not enough.

Three extra sensors appear on a separate device, named after your site with "account" added:

| Sensor            | Value                                                              |
| ----------------- | ------------------------------------------------------------------ |
| `Energy supplier` | The supplier set on the account, e.g. `Octopus Energy`             |
| `Energy tariff`   | The tariff set on the account, with the schedule in its attributes |
| `Import price`    | The import price in effect now, per kWh (see below)                |

`Import price` reads the account's half-hourly schedule. Without a saved
schedule, as with a dynamic tariff, it shows the half-hour price myenergi
publishes for your tariff. Tomorrow's prices are published in the early
afternoon; until then only today's are used. Both are read as local wall-clock time, because they
carry no timezone.

The price is shown as myenergi gives it. Taxes and supplier costs may not be
included, so compare it with your supplier before using it for costs.

The price is per kWh in the currency set in Home Assistant, for example
`GBP/kWh` or `EUR/kWh`, so the Energy dashboard can use it. The integration does
not convert currencies.

Earlier versions showed pence or cents by default. After updating, Home
Assistant shows a repair under **Settings > System > Repairs** saying the unit of
`Import price` changed. Delete the old statistics there, or keep them. Change
automations that compare `Import price` with a number: what was 10 pence is now
0.10.

To change your supplier, tariff or prices, use the myenergi app or website. The
integration only reads them.

## Troubleshooting

Perform all of the following steps before submitting an issue:

#### Pick up the phone

1. Check the MyEnergi app first to ensure everything works in the MyEnergi eco system.
2. No support can be provided when Octopus is used. Maybe it works, but it can cause unexpected issues which cannot be fixed.

#### Have you tried turning it off and on again?

3. Update the integration to the latest (beta) version
4. Restart Home Assistant.

#### Have you tried forcing an unexpected reboot?

5. Disconnect the Zappi from the car.
6. Force a device reboot: https://support.myenergi.com/hc/en-gb/articles/26093410495121-How-do-I-Reboot-zappi

#### If all else fails

7. Check the (closed) issues and [Community Forum](https://community.home-assistant.io/t/myenergi-zappi-eddi-harvi/908261)
8. Still stuck? [Send us debug information](#send-us-debug-information).

### Send us debug information

This helps us fix problems and learn what the myenergi values mean.

**Normally this is all we need: the diagnostics file**

1. Note when the problem happened and what the myenergi app showed.
2. Go to **Settings** > **Devices & services** > **myenergi**.
3. Open the three-dot menu of the entry and choose **Download diagnostics**. Do this before restarting Home Assistant, as a restart clears the history of changed values.

**If we ask for a debug log**

1. On the same page, open the menu and choose **Enable debug logging**.
2. Make the problem happen, then wait at least two minutes.
3. Choose **Disable debug logging**. Your browser downloads a `.log` file.

**Send it**

Open an [issue](https://github.com/CJNE/ha-myenergi/issues/new/choose), or comment on yours. Drag the file into the text box and add the time and what you saw.

**Check the file first**, as issues are public. The diagnostics file only holds myenergi data, with stand-in serial numbers. The log file holds messages from all of Home Assistant and can contain your serial numbers. Open it in a text editor, search for your serial numbers and remove anything private.

### Installing a beta version

In the Marketplace (Home Assistant 2026.11 or newer):

1. Go to **Settings** > **Marketplace** and open **myenergi**.
2. From the three-dot menu, select **Include pre-releases**. New betas then show up under **Settings** > **Updates**.

To pick one version instead, select **Install another version** from the same menu.

In HACS (Home Assistant 2026.10 or older):

1. Open **myenergi** in HACS.
2. From the three-dot menu, select **Redownload**, then **Need a different version**.
3. Choose the beta version.

Restart Home Assistant after the update.

### Changing a login

Open the integration under Settings > Devices & services, open the three-dot menu of the entry and choose **Reconfigure**. Then choose **Hub API key**, **myenergi app login** or **I replaced my hub or gateway**. To remove the app login, clear both fields. Your entities, history and automations stay as they are. The tariff sensors then stay unavailable; if you no longer want them, delete the account device from its device page.

If the hub or gateway is changed or replaced, create a new API key on the new one and choose **I replaced my hub or gateway**. Do not remove the integration first: that loses your entity settings.

If an additional device is added, it can take a few hours before it shows up.

This integration is incompatible with Octopus. If Octopus controls your devices, this integration will no longer function correctly.

### Solar from another integration

If myenergi has no CT clamp on your solar panels, it does not know what they make. `Home power` is then too low. If another integration has a solar power sensor (W or kW), open **Configure** on the myenergi integration and choose it under **Solar power sensor**. `House power - corrected` and `House energy - corrected` then use it.

**This is for energy tracking only.** The value stays in Home Assistant and is not sent to myenergi. Your Zappi, Eddi and Libbi cannot see it and will not change how they charge or heat. For that, myenergi needs its own CT clamp on the solar system.

- The sensor replaces myenergi's own solar value, it is not added to it. For two solar systems, add them up with a Home Assistant helper first and choose that.
- Does a "Generation & Battery" clamp measure your hybrid inverter? It always counts, also next to a solar sensor. Choose a sensor for your other panels only, otherwise the same panels count twice.
- For a hybrid inverter without that clamp, choose the sensor of its AC output, not of the panels. Otherwise the battery is left out.
- When the sensor is unavailable, `House power - corrected` is unknown. At night, and in the hour after sunrise and before sunset, it counts as 0 W, because many inverters switch off when there is no sun.
- `House energy - corrected` is an estimate, just like `Home energy today`.
- Did you rename the solar sensor's entity ID? Then choose it again.

### Update interval

The integration reads your devices every 60 seconds, and the "today" energy totals every 5 minutes. To change it, open the integration under Settings > Devices & services and choose **Configure**. The account tariff is read once an hour. With the app login, the Libbi charge target and charge from grid are read every 5 minutes, so a change made in the myenergi app can take that long to show. If reading the totals fails, they keep their last value while the other data carries on.

### Actions

After an action or a changed setting, the devices are read again after 5, 10 and 15 seconds.

Zappi, Eddi and Libbi actions target one of the device's select entities, for example the Zappi's **Charging mode**.

| Action | Device | Fields |
| --- | --- | --- |
| `myenergi.myenergi_boost` | Zappi, in Eco or Eco+ mode | `amount`: kWh |
| `myenergi.myenergi_smart_boost` | Zappi | `amount`: kWh, `when`: time the charge must be done |
| `myenergi.myenergi_stop_boost` | Zappi | none |
| `myenergi.myenergi_unlock` | Zappi | none |
| `myenergi.myenergi_eddi_boost` | Eddi | `target`: `Heater 1`, `Heater 2`, `Relay 1` or `Relay 2`, `time`: minutes |
| `myenergi.myenergi_libbi_charge_target` | Libbi, needs the myenergi app login | `chargetarget`: Wh |

A **Zappi 3** can be read but not yet controlled. **Charging mode** offers only `Fast` and `Eco+`, its two modes. Changing the mode or **Phase switching**, and the boost actions, show an error; use the myenergi app for these. See [issue 944](https://github.com/CJNE/ha-myenergi/issues/944).

### Removing the integration

1. Go to Settings > Devices & services and open **myenergi**.
2. Open the three-dot menu of the entry and choose **Delete**.
3. If you no longer use the API key elsewhere, you can generate a new one at [myaccount.myenergi.com](https://myaccount.myenergi.com), which cancels the old one.
4. To remove the files too, remove **myenergi** in the Marketplace (or HACS on older versions) and restart Home Assistant.

<!---->

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md).

## Credits

This project was generated from [@oncleben31](https://github.com/oncleben31)'s [Home Assistant Custom Component Cookiecutter](https://github.com/oncleben31/cookiecutter-homeassistant-custom-component) template.

Code template was mainly taken from [@Ludeeus](https://github.com/ludeeus)'s [integration_blueprint][integration_blueprint] template.

---

[integration_blueprint]: https://github.com/custom-components/integration_blueprint
[ruff]: https://github.com/astral-sh/ruff
[ruff-shield]: https://img.shields.io/badge/code%20style-ruff-D7FF64.svg?style=for-the-badge
[buymecoffee]: https://www.buymeacoffee.com/cjne.coffee
[buymecoffeebadge]: https://img.shields.io/badge/buy%20me%20a%20coffee-donate-yellow.svg?style=for-the-badge
[commits-shield]: https://img.shields.io/github/commit-activity/y/cjne/ha-myenergi.svg?style=for-the-badge
[commits]: https://github.com/cjne/ha-myenergi/commits/main
[marketplacebadge]: https://img.shields.io/badge/Marketplace-Default-41BDF5.svg?style=for-the-badge
[discord]: https://discord.gg/Qa5fW2R
[discord-shield]: https://img.shields.io/discord/330944238910963714.svg?style=for-the-badge
[logo]: logo@2x.png
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen.svg?style=for-the-badge
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/cjne/ha-myenergi.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-%40cjne-blue.svg?style=for-the-badge
[pre-commit]: https://github.com/pre-commit/pre-commit
[pre-commit-shield]: https://img.shields.io/badge/pre--commit-enabled-brightgreen?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/cjne/ha-myenergi.svg?style=for-the-badge
[releases]: https://github.com/cjne/ha-myenergi/releases
[user_profile]: https://github.com/cjne
[myenergi_library]: https://github.com/cjne/pymyenergi
