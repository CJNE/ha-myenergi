# myenergi for Home Assistant

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)

[![pre-commit][pre-commit-shield]][pre-commit]
[![Ruff][ruff-shield]][ruff]

<!-- ha-marketplace:exclude-start -->

[![Home Assistant Marketplace][marketplacebadge]](#installation)

<!-- ha-marketplace:exclude-end -->

[![Community Forum][forum-shield]](https://community.home-assistant.io/t/myenergi-zappi-eddi-harvi/908261)

The myenergi integration connects Home Assistant to the [myenergi](https://myenergi.com) devices on your hub: the Zappi car charger, the Eddi hot water diverter, the Libbi home battery, and the Harvi clamp sensor.
It reads them from the myenergi cloud.

With it, you can:

- Follow grid, solar, battery, and device energy in the [Energy dashboard](https://www.home-assistant.io/docs/energy/).
- See whether your car is charging, and change the charging mode.
- Boost charging or water heating from an automation.
- Get a message when a device reports a fault or loses its connection.
- Use your electricity prices to decide when to charge.

![myenergi logo][logo]

```text
                                        ┌───────────────┐
                                        │     Solar     │
                                        └───────┬───────┘
                                                │ Solar generation energy today
                                                ▼
                                        ┌───────────────┐
                                        │               │                              ┌───────┐
                                        │               │── Charge energy today ──────►│ Zappi │
┌────────┐                              │               │                              └───────┘
│        │                              │               │
│        │── Grid import energy today ─►│               │                              ┌───────┐
│  Grid  │                              │               │── Charge energy today ──────►│  Eddi │
│        │◄─ Grid export energy today ──│               │                              └───────┘
│        │                              │               │
└────────┘                              │               │                              ┌───────┐
                                        │               │── House energy (corrected) ─►│ House │
                                        │               │                              └───────┘
                                        └───┬───────────┘
                                            │       ▲
                        Charge energy today │       │ Discharge energy today
                                            ▼       │
                                        ┌───────────┴───┐
                                        │ Libbi battery │
                                        └───────────────┘
```

*How the energy sensors fit together. All energy comes together in the empty box. "House" is everything except Zappi, Eddi, and Libbi. See [energy tracking](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md).*

Contents: [Supported devices](#supported-devices), [Prerequisites](#prerequisites), [Installation](#installation), [Configuration](#configuration), [Entities](#supported-functionality), [Actions](#actions), [Automation examples](#myenergi-automation-examples), [Data updates](#data-updates), [Known limitations](#known-limitations), [Troubleshooting](#troubleshooting), [Removal](#removing-the-integration)

## Supported devices

- Zappi (car charger)
- Eddi and Eddi+ (hot water diverter)
- Libbi (home battery)
- Harvi (wireless clamp sensor)
- A hub, or a device that acts as your gateway (vHub)

A Zappi 3 is only partly supported, see [Known limitations](#known-limitations).

## Prerequisites

- Home Assistant 2025.10 or newer.
- Your devices are online in the myenergi app.
- Your hub serial number and an API key, see below.
- Optional: the email and password of the myenergi app (the same as for [myaccount](https://myaccount.myenergi.com)). You need them for electricity prices, and for the Libbi charge target and charging from the grid.

### Finding your hub serial number

This is the serial number of your hub, or of the device that acts as your gateway (vHub).
Find it in [myaccount](https://myaccount.myenergi.com) under **Products**, or on a device with a screen under **Menu** > **Information** > page 2 as **Reg S/N**.
It is not the registration code.
See [myenergi's article on serial numbers](https://support.myenergi.com/hc/en-gb/articles/4420098391953-How-do-I-find-my-serial-number-and-registration-code).

### Getting an API key

1. Sign in to [myaccount](https://myaccount.myenergi.com) with the account that registered your devices. Guest or shared accounts can't create a key.
2. Open **Products**. On your gateway device, select **Advanced** (key icon).
3. Select **Generate new API key** and confirm.
4. Copy the key. It is shown only once.

A new key cancels the previous one, so anything else that uses the old key stops working.
The API key is not your app password, and not the "ecosystem password".
If the **Advanced** button is missing, sign out and sign in again with the email address you registered with.
See [How do I get an API key?](https://support.myenergi.com/hc/en-gb/articles/5069627351185-How-do-I-get-an-API-key-).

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

This integration is not made or supported by myenergi.
It uses cloud interfaces that are not officially documented and can change without warning.

1. Go to **Settings** > **Devices & services** and select **Add integration**.
2. Search for **myenergi** and select it.
3. Fill in the fields:
   - **Hub serial number** (required)
   - **API key** (required)
4. Fill in the app login, or leave both fields empty to skip it:
   - **myenergi app email**
   - **myenergi app password**

### Configuration options

To change them, go to **Settings** > **Devices & services** > **myenergi** and select **Configure**.

- **Update interval (seconds)**: how often your devices are read. 10 to 300, default 60.
- **Energy totals interval (minutes)**: how often the "today" energy totals are read. 1 to 15, default 5. Never more often than the update interval.
- **Dynamic updates while charging**: reads the totals every minute while a Zappi, Eddi, or Libbi charges, heats, or discharges. On by default.
- **Solar power sensor (optional)**: a solar sensor from another integration, for panels that myenergi does not measure. See [solar from another integration](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#solar-from-another-integration).
- **Solar energy sensor (optional)**: the total energy of the same panels, in kWh.

### Changing a login

1. Go to **Settings** > **Devices & services** > **myenergi**.
2. Open the three-dot menu of the entry and select **Reconfigure**.
3. Choose what to change:
   - **Hub API key**
   - **myenergi app login**: clear both fields to remove it. Then you can delete the account device from its device page.
   - **I replaced my hub or gateway**: create a new API key on the new one first. Don't remove the integration, or you lose your entity settings.

Your entities, history, and automations stay as they are.

## Supported functionality

Home Assistant shows one device for your hub and one for each Zappi, Eddi, Harvi, and Libbi.

- **Power (W)** is what flows now. **Energy (kWh)** is what was used or made so far.
- Energy sensors with "today" in the name start again at local midnight.
- An entity is unknown when myenergi does not send the value.
- You only get the entities that fit your devices and CT clamps.

### Hub

The hub device has the name of your myenergi site. It shows the figures of the whole home.

Energy (kWh):

- `Grid import energy today`: taken from the grid.
- `Grid export energy today`: sent to the grid.
- `Grid net energy today`: import minus export, like `Grid power`. Negative when you exported more than you imported. Do not use it in the Energy dashboard, which needs import and export apart.
- `Solar generation energy today`: made by your solar panels. Needs a "Generation" CT clamp.
- `Green energy today`: [green energy](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#green-energy) used by one of your devices. Disabled by default. With more than one Zappi or Eddi it is not a total, so use the sensor of each device instead.
- `Home energy today`: the energy of `Home power`. See [How Home and House energy are calculated](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#how-home-and-house-energy-are-calculated).
- `House energy (corrected)`: what the rest of the home used, without Zappi and Eddi. See [How Home and House energy are calculated](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#how-home-and-house-energy-are-calculated).

Power (W):

- `Grid power`: positive when you import, negative when you export.
- `Grid import power` and `Grid export power`: the same value, split into two sensors that are never negative.
- `Solar generation power`: measured by your "Generation" clamps.
- `Battery power`: measured by "AC Battery" clamps, positive when the battery discharges. A Libbi is not included. You only get this sensor if you have such a clamp.
- `Total charging power`: everything your Zappi, Eddi and Libbi use together. A Libbi that discharges lowers it.
- `Home power`: what the rest of the home uses, without Zappi, Eddi and Libbi. myenergi does not send this. It is calculated as grid + solar + battery - total charging.
- `House power (corrected)`: `Home power`, plus what your "Generation & Battery" clamps (hybrid inverter) and "Storage" clamps measure. It can also use a [solar sensor from another integration](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#solar-from-another-integration).

Which one to use? Take the two **House** sensors. The two **Home** sensors stay for existing dashboards and show the same value if you have no such clamps and no solar sensor chosen.

Also: `Grid voltage`, `Grid frequency`, `Firmware`, `Serial number`, and `Cloud connection`, which shows whether the myenergi cloud answers Home Assistant.

### Zappi

Energy and power:

- `Charge energy today` (kWh): what the Zappi used, from grid and solar together.
- `Green energy today` (kWh): the part of `Charge energy today` that myenergi counts as [green](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#green-energy). Disabled by default.
- `Charge energy session` (kWh): added to the car in the current charging session.
- `Charge power` (W): what the Zappi uses now.
- `CT1 internal load power` and similar (W): the same, for each built-in clamp.

Status:

- `Status`: Disconnected, Paused, Charging, Completed or Fault, from the plug and the charger together.
- `EV status`: what the plug reports, such as EV Connected, Waiting for EV or EV Disconnected.
- `Charger status`: Paused, Charging, Boosting or Completed.
- `Status detailed`: the myenergi app's name for the detailed status code (`zsh`), such as Waiting for surplus or EV is full.
- `Plugged in` and `Charging`: on or off.
- `Manual boost`, `Smart boost` and `Timed boost`: on while that boost runs.
- `Boost amount` and `Smart boost amount` (kWh): the amount set for the boost. These are settings, not meters.
- `Smart boost ready by`: the time a smart boost must be finished.
- `Number of phases`: the phase setting of the Zappi.
- `PWM` (%): the charge signal from the Zappi to the car.
- `Problem`: on while the Zappi reports a fault, such as a tripped RCD, a wrong cable or a lost grid CT.
- `Last error`: the last fault and when it appeared, kept until you press `Clear last error`. A fault that starts and ends between two updates is missed.
- `Locked`: whether the Zappi is locked now.
- `Charge when locked`: whether the Zappi charges while locked. This is the one that belongs to the unlock action.
- `Lock when plugged in` and `Lock when unplugged`: the lock settings.
- `Update available`: on when myenergi has new firmware.

Controls:

- `Charging mode`: Stopped, Fast, Eco or Eco+.
- `Phase switching`: Automatic, 1 or 3 phases. Used in Eco+ mode.
- `Minimum green level` (%): how much of the power must be green before the Zappi charges.
- `Device priority`: which device gets surplus power first.

See [Changing a setting](#changing-a-setting) for what happens after you select a value.

### Eddi

- `Charge energy today` (kWh): what the Eddi used, from grid and solar together.
- `Green energy today` (kWh): the part that myenergi counts as [green](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#green-energy). Disabled by default.
- `Charge energy session` (kWh): used in the current session.
- `Charge power` (W): what the Eddi uses now. An Eddi heats, but it counts as charging here.
- `Status`: what the Eddi is doing.
- `Active heater`: the heater in use, 1 or 2.
- `Tank 1 temperature` and `Tank 2 temperature`: only if temperature sensors are fitted.
- `Relay 1` and `Relay 2`: on or off.
- `Operating mode` (control): Stopped (no heating) or Normal.
- `Heater priority` (control): which heater goes first.
- `Device priority` (control): which device gets surplus power first.

### Libbi

- `Charge energy today` (kWh): went into the battery.
- `Discharge energy today` (kWh): came out of the battery.
- `Battery power` (W): positive when the battery charges, negative when it discharges. That is the opposite of the hub's `Battery power`.
- `Battery charge power` and `Battery discharge power` (W): the same value, split into two sensors that are never negative.
- `DCPV power` (W): solar panels connected directly to the Libbi.
- `State of charge` (%): how full the battery is.
- `Battery size` (kWh) and `Inverter size` (kW): the size the Libbi reports. The usable capacity is a bit smaller than `Battery size`.
- `Status`: Charging, Discharging, Idle, Stopped, Full, Empty, Maintenance or Fault.
- `Status detailed`: the Libbi's own status, such as Duration Charging or Grid CT Lost.
- `Voltage` (V) and `Frequency` (Hz).
- `Charge target energy` (kWh): the charge target. A setting, not a meter. Needs the app login.
- `Operating mode` (control): the mode of the Libbi.
- `Charge target` (control, %): the charge target as a percentage of the usable capacity. Needs the app login.
- `Charging from the grid` (control): lets the battery charge from the grid. Needs the app login.

### Harvi and external CT clamps

- A Harvi has a power sensor (W) for each clamp and a total for each kind of clamp.
- External clamps wired to a Zappi, Eddi or Libbi are on their own device, for example "Zappi clamps", with sensors such as `CT4 grid power` (W). An Eddi+ can have clamps up to CT6.

### On every device

- `Serial number` and `Firmware`.
- `Last seen`: when the myenergi cloud last received data from the device. If it stops moving, the device has stopped reporting.
- `Connection`: disconnected when `Last seen` is 10 minutes old or more. Use it to get a message when a device loses contact. It is unavailable while the cloud does not answer, as nobody then knows.
- `Last command` (not on a Harvi): what became of the last command, also one from the myenergi app. Sending: on its way to the device. Done: the device confirmed it. Failed: the device did not confirm it. A quick command can go to Done without showing Sending.

A device that the cloud leaves out altogether shows as unavailable after 5 minutes. `Last seen` then still shows when it was last heard from, and `Connection` shows disconnected after 10 minutes. If you removed the device for good, you can delete it from its device page. If it comes back later, reload the integration.

### Electricity prices

With the app login, a separate device named after your site with "account" added has:

- `Energy supplier`: The supplier set on the account
- `Energy tariff`: The tariff set on the account, with the schedule in its attributes
- `Import price`: The import price in effect now, per kWh
- `Next import price`: The price of the next half hour
- `Lowest import price today`: Today's cheapest half hour
- `Highest import price today`: Today's most expensive half hour
- `Average import price today`: The average of today's half hours
- `Import prices for tomorrow`: On when tomorrow's prices are known

Set up your tariff at myenergi first, see [electricity prices](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#electricity-prices).

### Changing a setting

This is about `Charging mode`, `Phase switching`, `Minimum green level` and `Device priority` of the Zappi, `Operating mode`, `Heater priority` and `Device priority` of the Eddi, and `Operating mode` and `Device priority` of the Libbi.

myenergi passes a new value on to the device, which takes seconds and sometimes minutes. Until the device reports it, Home Assistant shows the value you selected. The attribute `reported_value` is there during that time and holds what the device still reports.

If myenergi does not answer a command, the integration sends it once more right away. If that gets no answer either, you see an error.

If myenergi says within 6 minutes that the command failed, the integration sends it once more. If that fails too, if myenergi does not start on the command within 2 minutes, or if it is still sending after 6 minutes, the entity shows the real value again and there is one warning in the Home Assistant log. Boosts are never sent again.

A boost needs the Zappi itself to be in Eco or Eco+. An automation that changes the mode and then starts a boost should wait until `reported_value` is gone.

### CT clamp numbers

A sensor such as `CT4 grid power` uses the number from the myenergi data, where a built-in clamp counts first. It can differ from the number in the device's **CT Config** menu:

| Device | Built-in clamps in Home Assistant | CT1, CT2, CT3 in the device menu |
| --- | --- | --- |
| Zappi, single-phase | CT1 | CT2, CT3, CT4 |
| Zappi, three-phase | CT1, CT2, CT3 | CT4, CT5, CT6 |
| Eddi | CT1 | CT2, CT3 |
| Harvi | none | CT1, CT2, CT3 |

## Actions

Find them in the automation editor under **Then do** > **Add action**, by searching for **myenergi**.
For all but **Get prices**, pick a select entity of the device as target, for example the Zappi's **Charging mode**.

- **Boost** (Zappi), `myenergi.myenergi_boost`: needs Eco or Eco+ mode.
  - **Amount**: 1 to 99 kWh.
- **Smart boost**, `myenergi.myenergi_smart_boost`:
  - **Amount**: 1 to 99 kWh.
  - **Done by**: when the charge must be finished.
- **Stop boost** (Zappi only), `myenergi.myenergi_stop_boost`.
- **Unlock** (Zappi), `myenergi.myenergi_unlock`.
- **Boost** (Eddi), `myenergi.myenergi_eddi_boost`:
  - **Target**: Heater 1, Heater 2, Relay 1, or Relay 2.
  - **Time**: 1 to 240 minutes. To stop an Eddi boost, switch the action editor to YAML and set `time: 0`.
- **Charge target** (Libbi, needs the app login), `myenergi.myenergi_libbi_charge_target`:
  - **Charge Target**: 0 to 20400 Wh.
- **Get prices** (needs the app login), `myenergi.get_prices`: returns the half-hour prices of one day.
  - **Date**: leave empty for today.
  - **Account**: only needed with more than one myenergi account.

Both boost actions are called **Boost** in the list. Check the fields: the Zappi one has **Amount**, the Eddi one has **Target** and **Time**.

<details>
<summary>YAML examples</summary>

```yaml
action: myenergi.myenergi_eddi_boost
target:
  entity_id: select.eddi_operating_mode
data:
  target: "Heater 1"
  time: 30
```

```yaml
action: myenergi.get_prices
data:
  date: "2026-12-24"
response_variable: tariff
```

The reply has one row per half hour, with the price per kWh as myenergi gives it. A day without published prices gives an empty list.

```yaml
prices:
  - start: "2026-12-24T00:00:00+01:00"
    end: "2026-12-24T00:30:00+01:00"
    price: 0.2451
```

</details>

## myenergi automation examples

Create these under **Settings** > **Automations & scenes**.
Entity IDs below are examples: pick your own entities.

### Automation: Message when a device loses contact

- **Trigger**: the **Connection** sensor of the device changes to **Disconnected**.
- **Action**: send a notification.

<details>
<summary>YAML</summary>

```yaml
alias: "Zappi lost contact"
triggers:
  - trigger: state
    entity_id: binary_sensor.zappi_connection
    to: "off"
actions:
  - action: notify.notify
    data:
      message: "The Zappi stopped reporting to myenergi."
```

</details>

### Automation: Message on a Zappi fault

- **Trigger**: the Zappi's **Problem** sensor changes to **Problem**.
- **Action**: send a notification.

<details>
<summary>YAML</summary>

```yaml
alias: "Zappi fault"
triggers:
  - trigger: state
    entity_id: binary_sensor.zappi_problem
    to: "on"
actions:
  - action: notify.notify
    data:
      message: "The Zappi reports a fault."
```

</details>

### Automation: Charge fast while electricity is cheap

Needs the app login.

- **Trigger**: **Import price** drops below your limit.
- **Action**: set the Zappi's **Charging mode** to **Fast**.
- Add a second automation that sets it back to **Eco+** when the price rises above the limit.

<details>
<summary>YAML</summary>

```yaml
alias: "Charge fast when cheap"
triggers:
  - trigger: numeric_state
    entity_id: sensor.home_account_import_price
    below: 0.10
actions:
  - action: select.select_option
    target:
      entity_id: select.zappi_charging_mode
    data:
      option: "Fast"
```

</details>

### Dashboard button for a boost

1. Edit a dashboard, select **Add card** > **Button**, and pick the Zappi's **Charging mode** entity.
2. Under **Interactions**, set **Tap behavior** to **Perform action**.
3. Select the **myenergi: Boost** action, the target, and the amount.

## Data updates

The integration polls the myenergi cloud.

- Devices: every 60 seconds by default.
- "Today" energy totals: every 5 minutes, and every minute while a device is busy.
- Libbi charge target and charging from the grid: every 5 minutes.
- Electricity prices: once an hour.
- After an action or a changed setting: again after 5, 10, and 15 seconds.

A change made in the myenergi app shows up after the next read. If reading the energy totals fails, they keep their last value.

## Known limitations

- Don't let Home Assistant and your energy supplier (for example Octopus) both control a device. Their commands conflict.
- Everything goes through the myenergi cloud. There is no local control, and nothing updates during an outage.
- A **Zappi 3** can be read but not yet controlled. **Charging mode** offers only **Fast** and **Eco+**. Changing the mode or **Phase switching**, and the boost actions, show an error. Use the myenergi app. See [issue 944](https://github.com/CJNE/ha-myenergi/issues/944).
- `Green energy today` can include grid energy, see [green energy](https://github.com/CJNE/ha-myenergi/blob/main/docs/energy.md#green-energy).
- There is no export price sensor. Prices from a dynamic tariff can leave out taxes and supplier costs.
- A new device can take a few hours to show up.

## Troubleshooting

First check that the myenergi app shows what you expect. If the app is wrong too, the problem is not in Home Assistant.
Then update the integration and Home Assistant, and restart.

<details>
<summary>Setup shows an error</summary>

- "Hub serial number or API key is wrong": check the serial number. If in doubt, generate a new API key.
- "App email or password is wrong": sign in to myaccount with the same email and password.
- "Enter both the app email and the app password, or leave both empty": fill in both, or clear both.
- "Could not connect to myenergi" or "Connection timed out": try again later.
- "This serial number shows none of your current devices": you entered a hub of another system. To add that one, use **Add integration**.
- "Unexpected error": see the [debug log](#capture-a-debug-log) and [submit an issue](#submit-an-issue).

</details>

<details>
<summary>All entities are unavailable</summary>

Check the **Cloud connection** sensor. When it is disconnected, the myenergi cloud does not answer. Home Assistant tries again by itself.
If Home Assistant asks you to sign in again, your API key was changed. Enter the current one.

</details>

<details>
<summary>One device is unavailable or not updating</summary>

Check its **Last seen** sensor. If it stopped moving, the device no longer reaches myenergi: check its power and network. You can [reboot a Zappi](https://support.myenergi.com/hc/en-gb/articles/26093410495121-How-do-I-Reboot-zappi).
If you removed the device for good, delete it from its device page. If it comes back, reload the integration.

</details>

<details>
<summary>A sensor is missing or unknown</summary>

You only get entities that fit your devices and CT clamps, and myenergi must send the value.
`Green energy today` is disabled by default: enable it on the device page.

</details>

<details>
<summary>A setting jumps back to its old value</summary>

The device did not confirm the change. Check **Last command**, then try again. See [Changing a setting](#changing-a-setting).

</details>

<details>
<summary>A boost gives an error</summary>

A Zappi only boosts in Eco or Eco+. Change **Charging mode** first.

</details>

<details>
<summary>Prices or Libbi charge settings are unavailable</summary>

The app login failed or was not added. Add or fix it with [Reconfigure](#changing-a-login). Your devices keep working meanwhile.

</details>

### Send us debug information

To report a problem: note the time and what the myenergi app showed, download the diagnostics file, and [submit an issue](#submit-an-issue). Add a debug log if we ask for one.

#### Download the diagnostics file

1. Go to **Settings** > **Devices & services** > **myenergi**.
2. Open the three-dot menu of the entry and select **Download diagnostics**.
   - Do this before you restart Home Assistant: a restart clears the history of changed values.
   - If the option is missing, open one of your myenergi devices and download it there.

#### Read the diagnostics file

Open the `.json` file in a text editor. The part under `data` has:

- `status`: whether the integration loaded (`entry_state`), whether the last read worked (`last_update_success`), the error if not (`setup_error`, `last_error`, `tariff_error`), and your options.
- `devices`: the values myenergi sends for each device, under myenergi's own short names. For example `dat` and `tim` are the last report (UTC), `grd` is grid power and `gen` is generated power in watts, `sta` is the status, and on a Zappi `zmo` is the charging mode and `pst` the plug state.
- `history`: the latest changes of those values, oldest first, as `[old, new]`, with the power at that moment.

#### Capture a debug log

1. Go to **Settings** > **Devices & services** > **myenergi**.
2. Open the three-dot menu at the top right (not the one of the entry) and select **Enable debug logging**.
3. Make the problem happen, then wait at least two minutes.
4. Select **Disable debug logging**. Your browser downloads a `.log` file.

#### Read the debug log

Open the file in a text editor and search for `myenergi`.
Lines with `ERROR` or `WARNING` show what failed.
A line such as `zappi 90000001 changed: sta 1 -> 3` shows a value that changed.

#### Submit an issue

1. Search the [existing issues](https://github.com/CJNE/ha-myenergi/issues?q=is%3Aissue) and the [community forum](https://community.home-assistant.io/t/myenergi-zappi-eddi-harvi/908261).
2. Check your files, as issues are public. The diagnostics file uses stand-in serial numbers. The log holds messages from all of Home Assistant and can contain your serial numbers: remove them and anything private.
3. Open a [new issue](https://github.com/CJNE/ha-myenergi/issues/new/choose).
4. Say what you did, what you expected, what happened and when, and your integration and Home Assistant versions.
5. Drag the files into the text box.

### Installing a beta version

We may ask you to try a fix in a beta.

In the Marketplace (Home Assistant 2026.11 or newer):

1. Go to **Settings** > **Marketplace** and open **myenergi**.
2. From the three-dot menu, select **Include pre-releases**. New betas then show up under **Settings** > **Updates**.

To pick one version instead, select **Install another version** from the same menu.

In HACS (Home Assistant 2026.10 or older):

1. Open **myenergi** in HACS.
2. From the three-dot menu, select **Redownload**, then **Need a different version**.
3. Choose the beta version.

Restart Home Assistant after the update.

## Removing the integration

1. Go to **Settings** > **Devices & services** and open **myenergi**.
2. Open the three-dot menu of the entry and choose **Delete**.
3. If you no longer use the API key elsewhere, you can generate a new one at [myaccount.myenergi.com](https://myaccount.myenergi.com), which cancels the old one.
4. To remove the files too, remove **myenergi** in the Marketplace (or HACS on older versions) and restart Home Assistant.

## Contributing

See the [contribution guidelines](CONTRIBUTING.md). The integration uses the [pymyenergi](https://github.com/CJNE/pymyenergi) library.

This project was generated from [@oncleben31](https://github.com/oncleben31)'s [Home Assistant Custom Component Cookiecutter](https://github.com/oncleben31/cookiecutter-homeassistant-custom-component) template, with code from [@Ludeeus](https://github.com/ludeeus)'s [integration_blueprint][integration_blueprint].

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
