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

Home Assistant shows one device for your hub and one for each Zappi, Eddi, Harvi and Libbi. Jump to:

- [Installation](#installation)
- [Configuration](#configuration)
- [What each entity means](#what-each-entity-means)
- [Energy dashboard](#energy-dashboard)
- [Account electricity tariff](#account-electricity-tariff)
- [Actions](#actions)
- [Troubleshooting](#troubleshooting)

This Home Assistant integration talks to the myenergi API using the [pymyenergi python library](https://github.com/cjne/pymyenergi).

**This component will set up the following platforms.**

| Platform        | Description                                         |
| --------------- | --------------------------------------------------- |
| `sensor`        | Provides various readings for your myenergi devices |
| `binary_sensor` | Plug, charging, boost, lock, relay, fault, and connection states |
| `select`        | Configure devices                                   |
| `number`        | Configure devices                                   |
| `switch`        | Libbi grid charging, and Libbi power for a Zappi    |
| `button`        | Clear the last error of a Zappi                     |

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

### Options

All options have a default, so you can skip this step. To change them:

1. Go to **Settings** > **Devices & services** and select **myenergi**.
2. Select **Configure**.
3. Change the options and save.

- **Update interval (seconds)**: how often the integration reads your devices. The default is 60 seconds, the minimum 10 and the maximum 300.
- **Energy totals interval (minutes)**: how often the "today" energy totals are read, from 1 to 15. The default is 5. It is never more often than the update interval.
- **Dynamic updates while charging**: when on, the totals are read every minute while your Zappi, Eddi or Libbi charges, heats or discharges. When off, only the interval above is used. It is on by default.
- **Solar power sensor (optional)**: a solar sensor from another integration, for when myenergi does not measure your solar panels. See [Solar from another integration](#solar-from-another-integration).
- **Solar energy sensor (optional)**: the total energy of the same panels, in kWh. `House energy (corrected)` then uses it.

Some values have their own pace, whatever interval you set:

- If reading the "today" energy totals fails, they keep their last value while the other data carries on.
- With the app login, the Libbi charge target and charging from the grid are read every 5 minutes. A change made in the myenergi app can take that long to show.
- The account tariff is read once an hour.

### Solar from another integration

If myenergi has no CT clamp on your solar panels, it does not know what they make. `Home power` is then too low. If another integration has a solar power sensor (W or kW), open **Configure** on the myenergi integration and choose it under **Solar power sensor**. `House power (corrected)` then uses it.

Also choose the total energy (kWh) sensor of the same panels under **Solar energy sensor**, so that `House energy (corrected)` uses it too. Without it, House energy is estimated from House power. The sensor needs the state class `total` or `total_increasing`, and Home Assistant must record it: a sensor that you exclude from the recorder counts as 0 kWh. Its value can be 5 minutes behind. If the integration cannot read its history, `House energy (corrected)` is unknown.

**This is for energy tracking only.** The value stays in Home Assistant and is not sent to myenergi. Your Zappi, Eddi and Libbi cannot see it and will not change how they charge or heat. For that, myenergi needs its own CT clamp on the solar system.

- The sensor replaces myenergi's own solar value, it is not added to it. For two solar systems, add them up with a Home Assistant helper first and choose that.
- Does a "Generation & Battery" clamp measure your hybrid inverter? It always counts, also next to a solar sensor. Choose a sensor for your other panels only, otherwise the same panels count twice.
- For a hybrid inverter without that clamp, choose the sensor of its AC output, not of the panels. Otherwise the battery is left out.
- When the sensor is unavailable, `House power (corrected)` is unknown. At night, and in the hour after sunrise and before sunset, it counts as 0 W, because many inverters switch off when there is no sun.
- Did you rename a solar sensor's entity ID? Then choose it again.

## What each entity means

- **Power (W)** is what flows at this moment. **Energy (kWh)** is what has been used or made so far.
- Energy sensors with "today" in the name start again at local midnight.
- An entity is unknown when myenergi does not send the value.
- You only get the entities that fit your devices and CT clamps.

### Hub

The hub's device has the name of your myenergi site. It shows the figures of the whole home.

Energy (kWh):

- `Grid import energy today`: taken from the grid.
- `Grid export energy today`: sent to the grid.
- `Grid net energy today`: import minus export, like `Grid power`. Negative when you exported more than you imported. Do not use it in the Energy dashboard, which needs import and export apart.
- `Solar generation energy today`: made by your solar panels. Needs a "Generation" CT clamp.
- `Green energy today`: [green energy](#green-energy) used by one of your devices. Disabled by default. With more than one Zappi or Eddi it is not a total, so use the sensor of each device instead.
- `Home energy today`: the energy of `Home power`. See [How Home and House energy are calculated](#how-home-and-house-energy-are-calculated).
- `House energy (corrected)`: what the rest of the home used, without Zappi and Eddi. See [How Home and House energy are calculated](#how-home-and-house-energy-are-calculated).

Power (W):

- `Grid power`: positive when you import, negative when you export.
- `Grid import power` and `Grid export power`: the same value, split into two sensors that are never negative.
- `Solar generation power`: measured by your "Generation" clamps.
- `Battery power`: measured by "AC Battery" clamps, positive when the battery discharges. A Libbi is not included. You only get this sensor if you have such a clamp.
- `Total charging power`: everything your Zappi, Eddi and Libbi use together. A Libbi that discharges lowers it.
- `Home power`: what the rest of the home uses, without Zappi, Eddi and Libbi. myenergi does not send this. It is calculated as grid + solar + battery - total charging.
- `House power (corrected)`: `Home power`, plus what your "Generation & Battery" clamps (hybrid inverter) and "Storage" clamps measure. It can also use a [solar sensor from another integration](#solar-from-another-integration).

Which one to use? Take the two **House** sensors. The two **Home** sensors stay for existing dashboards and show the same value if you have no such clamps and no solar sensor chosen.

#### How Home and House energy are calculated

Both are grid import - grid export + solar - Zappi - Eddi, from today's energy totals, so they add up with the other energy sensors. Only House energy uses a solar energy sensor that you choose. The value changes when those are read, and it can go down a little, for example while you export. After a restart it is right again at once.

The totals have no energy for battery clamps. In these cases Home Assistant adds up the power over time instead:

- `Home energy today`: with a Libbi or an "AC Battery" clamp.
- `House energy (corrected)`: with a Libbi, an "AC Battery", "Storage" or "Generation & Battery" clamp, or with a solar power sensor without a solar energy sensor.

That is an estimate. Short peaks between two updates are missed, and so is the time Home Assistant is off.

The hub also has `Grid voltage`, `Grid frequency`, `Firmware` and `Serial number`.

`Cloud connection` is connected while the myenergi cloud answers Home Assistant. During an outage it shows disconnected, and your other myenergi entities are unavailable.

### Green energy

**`Green energy today` does not show how much solar or other green energy you really used.** It can include a lot of grid energy.

myenergi splits what a Zappi or Eddi used into two parts: boosted energy, and the rest, which it calls green. Home Assistant adds up the green part that myenergi sends for today. It does not check where the energy came from. For example, a Zappi that charges at night in Fast mode takes everything from the grid, and myenergi still counts it as green.

For this reason the `Green energy today` sensors are disabled by default. To use one, select it on the device page and enable it. Installs that already have these sensors keep them enabled.

### Zappi

Energy and power:

- `Charge energy today` (kWh): what the Zappi used, from grid and solar together.
- `Green energy today` (kWh): the part of `Charge energy today` that myenergi counts as [green](#green-energy). Disabled by default.
- `Charge energy session` (kWh): added to the car in the current charging session.
- `Charge power` (W): what the Zappi uses now.
- `CT1 internal load power` and similar (W): the same, for each built-in clamp.

Status:

- `Status`: Disconnected, Paused, Charging, Completed or Fault, from the plug and the charger together.
- `EV status`: what the plug reports, such as EV Connected, Waiting for EV or EV Disconnected.
- `Charger status`: Paused, Charging, Boosting or Completed.
- `Status detailed`: the myenergi app's name for the detailed status code (`zsh`), such as Waiting for surplus or EV is full.
- `Plugged in` and `Charging`: on or off. They replace the template helpers this page used to describe. Helpers you already made keep working.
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
- `Powered by Libbi`: whether a Libbi may supply the Zappi (`Powered devices` in the myenergi app). Disabled if you have no Libbi.

See [Changing a setting](#changing-a-setting) for what happens after you choose a value.

### Eddi

- `Charge energy today` (kWh): what the Eddi used, from grid and solar together.
- `Green energy today` (kWh): the part that myenergi counts as [green](#green-energy). Disabled by default.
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

- `Battery charge energy today` (kWh): went into the battery.
- `Battery discharge energy today` (kWh): came out of the battery.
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
- Each clamp of a Zappi, Eddi or Libbi has a diagnostic sensor on that device, such as `CT4 grid power` (W). An Eddi+ can have clamps up to CT6.
- Totals of external clamps are on their own device, for example "Zappi clamps".

### On every device

- `Serial number` and `Firmware`.
- `Last seen` (was "Last update"; existing installs keep the `..._last_update` entity ID): when the myenergi cloud last received data from the device. If it stops moving, the device has stopped reporting.
- `Connection`: disconnected when `Last seen` is 10 minutes old or more. Use it to get a message when a device loses contact. It is unavailable while the cloud does not answer, as nobody then knows.
- `Last command` (not on a Harvi): what became of the last command, also one from the myenergi app. Sending: on its way to the device. Done: the device confirmed it. Failed: the device did not confirm it. A quick command can go to Done without showing Sending.

A device that the cloud leaves out altogether shows as unavailable after 5 minutes. `Last seen` then still shows when it was last heard from, and `Connection` shows disconnected after 10 minutes. If you removed the device for good, you can delete it from its device page. If it comes back later, reload the integration.

To start or stop a boost, unlock a Zappi or set the Libbi charge target from an automation, see [Actions](#actions).

### Changing a setting

This is about `Charging mode`, `Phase switching`, `Minimum green level`, `Device priority` and `Powered by Libbi` of the Zappi, `Operating mode`, `Heater priority` and `Device priority` of the Eddi, and `Operating mode` and `Device priority` of the Libbi.

myenergi passes a new value on to the device, which takes seconds and sometimes minutes. Until the device reports it, Home Assistant shows the value you chose. The attribute `reported_value` is there during that time and holds what the device still reports.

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

## Energy dashboard

To set up the [Energy dashboard](https://www.home-assistant.io/docs/energy/), go to **Settings** > **Dashboards** > **Energy**. New sensors can take up to 2 hours to show data there.

Field names below are from Home Assistant 2026.12. Older versions have fewer fields: power sensors need 2025.12, state of charge 2026.6, battery capacity 2026.8 and **Home consumption** 2026.11.

| Section | What Home Assistant expects | Match with myenergi |
| --- | --- | --- |
| **Electricity grid** | Energy in and out through your electricity meter | Yes |
| **Solar panels** | Everything your panels make | Yes, with a "Generation" CT clamp |
| **Home battery storage** | Energy into and out of the battery | Yes for a Libbi, not tested on a real one |
| **Home consumption** | Everything your home uses, including car and heating | No, leave empty |
| **Individual electrical devices** | What one device uses, as part of the home | Yes: Zappi, Eddi and House |

### Electricity grid

Select **Add grid connection**:

| Field | Sensor (hub) |
| --- | --- |
| **Energy imported from grid** | `Grid import energy today` |
| **Energy exported to grid** | `Grid export energy today` |
| **Type of power measurement** | **Standard** |
| **Power sensor** | `Grid power` |

**Standard** expects a positive value when you import, and that is how `Grid power` works. For **Two sensors**, use `Grid import power` and `Grid export power`.

For **Cost tracking**, select **Use an entity with current price** and pick `Import price`. It needs the myenergi app login, see [Account electricity tariff](#account-electricity-tariff). There is no export price sensor. To track what you earn, choose a static rate or your own sensor under **Export compensation**.

### Solar panels

Select **Add solar production**:

| Field | Sensor (hub) |
| --- | --- |
| **Solar production energy** | `Solar generation energy today` |
| **Solar production power** | `Solar generation power` |

These only match if a "Generation" clamp measures all your panels. In other cases:

- **Panels measured by another integration**: pick the energy and power sensors of that integration here. The **Solar power sensor** option of myenergi does not change the two sensors above.
- **Hybrid inverter with a "Generation & Battery" clamp**: this clamp measures solar and battery as one value, so it fits neither **Solar panels** nor **Home battery storage**. Use the sensors of your inverter's own integration for both.

### Home battery storage

Select **Add battery system**, then **Only total in and out**:

| Field | Sensor (Libbi) |
| --- | --- |
| **Energy charged into the battery** | `Battery charge energy today` |
| **Energy discharged from the battery** | `Battery discharge energy today` |
| **Type of power measurement** | **Inverted** |
| **Battery power** | `Battery power` |
| **Battery state of charge sensor** | `State of charge` |
| **Battery capacity** | Select **Enter manually** and enter the usable capacity |

- **Inverted** is needed because `Battery power` is positive when the battery charges. Home Assistant expects the opposite. This comes from one recording of a Libbi. If charging shows as discharging, change it to **Standard**.
- Do not use `Battery size` as capacity. Home Assistant asks for the usable capacity, which is smaller: about 18.4 kWh for a 20 kWh Libbi. It only matters if you have more than one battery.
- With solar panels connected directly to the Libbi (DCPV), `Battery power` includes that solar power, so it is not the power of the battery alone.
- For a battery of another brand, use the energy sensors of its own integration. If an "AC Battery" clamp measures it, the hub's `Battery power` fits with type **Standard**.

### Home consumption

Leave this section empty. It is for a meter that measures the whole home. Home Assistant then uses that meter instead of its own calculation:

```text
home = grid import + solar + battery discharge - grid export - battery charge
```

That calculation already gives the right total, with your Zappi and Eddi included. `House energy (corrected)` and `Home energy today` leave them out, so your home's total would be too low.

### Individual electrical devices

Select **Add device** for each one:

| Device | **Device energy consumption** | **Device power consumption** |
| --- | --- | --- |
| Zappi | `Charge energy today` | `Charge power` |
| Eddi | `Charge energy today` | `Charge power` |
| House, the rest of the home (optional) | Hub: `House energy (corrected)` | Hub: `House power (corrected)` |

- Do not add a Libbi here. It belongs under **Home battery storage**.
- Without House, the dashboard shows the rest of the home as untracked consumption.
- If you add House and also devices such as a washing machine, set House as **Upstream device** of those devices. Otherwise they count twice.
- The devices may not add up exactly to the total.

### Use each kind of energy once

- Installs from before 0.4.0 can have grid and solar counters on the Zappi, Eddi or Libbi too. They measure the same as the hub's.
- `Internal load energy today` of a Zappi or Eddi, on installs from before 0.4.0, is always unknown. Use `Charge energy today`. You can disable the old sensor.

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
                Battery charge energy today │       │ Battery discharge energy today
                                            ▼       │
                                        ┌───────────┴───┐
                                        │ Libbi battery │
                                        └───────────────┘
```

The empty box is the point where all energy comes together. "House" is everything except Zappi, Eddi and Libbi.

**Inside a Zappi or Eddi**

```mermaid
flowchart TB
    green["Green energy today<br/>(Zappi or Eddi, disabled by default)"] -- "part of" --> consumed["Charge energy today"]
    boost["Boosted energy<br/>(no sensor)"] -- "part of" --> consumed
    green -. "one device only, not a sum" .-> hubgreen["Green energy today<br/>(Hub)"]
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
| `Charge energy session` | Zappi, Eddi | The current session |

## Account electricity tariff

The integration shows what electricity costs you: the price now, the next half
hour, and today's lowest, highest, and average price. You can use these prices
in the Energy dashboard, in graphs, and in automations.

The prices come from your myenergi account, based on your tariff. With a saved
half-hourly schedule, they come from that schedule. With a dynamic tariff, they
are the half-hour prices that myenergi publishes. Tomorrow's prices appear in
the early afternoon.

Dynamic prices can leave out VAT, energy tax, and supplier costs. Compare them
with your supplier before you use them to calculate costs.

### Setting up your tariff at myenergi

1. Sign in to [myaccount](https://myaccount.myenergi.com) with your app email
   and password.
2. Open **Location Settings**, edit the details, choose your supplier and
   tariff, and save.
3. Open **Tariff** and check the prices.

If your supplier is listed but your tariff is not, and you have a cheaper
period, myenergi advises **Dual rate economy 7**. See
[how to set up your electricity tariff](https://support.myenergi.com/hc/en-gb/articles/13030242074897-How-to-Set-up-your-Electricity-Tariff).

The integration reads the tariff once an hour and never changes it.

### Tariff entities

Prerequisite:

- The myenergi app login. It is an optional step when you add the integration.
  To add it later, see [Changing a login](#changing-a-login).

The entities appear on a separate device, named after your site with "account"
added:

| Entity                             | Value                                                              |
| ---------------------------------- | ------------------------------------------------------------------ |
| `Energy supplier`                  | The supplier set on the account, such as `Octopus Energy`           |
| `Energy tariff`                    | The tariff set on the account, with the schedule in its attributes |
| `Import price`                     | The import price in effect now, per kWh (see below)                |
| `Next import price`                | The price of the next half hour                                    |
| `Lowest import price today`        | Today's cheapest half hour                                         |
| `Highest import price today`       | Today's most expensive half hour                                   |
| `Average import price today`       | The average of today's half hours                                  |
| `Import prices for tomorrow`       | On when tomorrow's prices are known                                |

The price sensors have the `start` and `end` of their half hour as attributes.
The average has none. The integration reads the times as the local time of Home
Assistant, because myenergi sends no time zone.

Prices are per kWh in the currency set in Home Assistant, for example `GBP/kWh`
or `EUR/kWh`. The integration does not convert currencies.

Earlier versions showed pence or cents by default. After updating, Home
Assistant shows a repair under **Settings** > **System** > **Repairs** saying
that the unit of `Import price` changed. There, you can delete the old
statistics or keep them. Change automations that compare `Import price` with a
number: what was 10 pence is now 0.10.

### Adding tax and extra costs

The Energy dashboard has no field for VAT or a surcharge per kWh. To include
them, create a template helper:

1. Go to **Settings** > **Devices & services** > **Helpers** and select
   **Create helper**.
2. Select **Template**, then **Sensor**.
3. In **Name**, enter `Import price incl tax`.
4. In **State**, paste the template below.
   - The numbers are examples. Use the ones on your bill.
   - Replace `sensor.home_account_import_price` with your `Import price` sensor.
5. In **Unit of measurement**, enter your unit, such as `EUR/kWh`.
6. Under **Additional options**, in **Availability**, enter
   `{{ has_value('sensor.home_account_import_price') }}`.
7. Select **Submit**.

```jinja
{% set fee = 0.02 %}
{% set energy_tax = 0.11 %}
{% set vat = 1.21 %}
{% set price = states('sensor.home_account_import_price') | float %}
{{ ((price + fee + energy_tax) * vat) | round(4) }}
```

To use the result for costs, choose the new sensor as the current price in the
[Energy dashboard](#electricity-grid). A standing charge is not a price per kWh,
so leave it out of the template.

### Showing the price forecast in a graph

This graph uses the
[ApexCharts Card](https://github.com/RomRider/apexcharts-card), which you can
install with HACS. The card asks for the prices of today and tomorrow itself, so
you don't need an extra sensor.

1. Install ApexCharts Card.
2. On your dashboard, select **Edit dashboard** > **Add card** > **Manual**.
3. Paste the code below and select **Save**.
   - Replace `sensor.home_account_import_price` with your `Import price` sensor.
   - Use the same costs as in your template helper, or remove them.

```yaml
type: custom:apexcharts-card
graph_span: 48h
span:
  start: day
now:
  show: true
  label: Now
header:
  show: true
  title: Import price
series:
  - entity: sensor.home_account_import_price
    name: Price per kWh
    type: column
    float_precision: 3
    show:
      in_header: false
    data_generator: |
      const points = [];
      for (const day of [moment(), moment().add(1, "day")]) {
        const reply = await hass.callWS({
          type: "call_service",
          domain: "myenergi",
          service: "get_prices",
          service_data: { date: day.format("YYYY-MM-DD") },
          return_response: true,
        });
        for (const p of reply.response.prices) {
          points.push([p.start, (p.price + 0.02 + 0.11) * 1.21]);
        }
      }
      return points;
```

### Price forecast

The action `myenergi.get_prices` returns the half-hour prices of a day. Choose
`date`, or leave it out for today. With more than one myenergi account, also
give `config_entry_id`. You can use the action in your own automations.

```yaml
action: myenergi.get_prices
data:
  date: "2026-12-24"
response_variable: tariff
```

The reply has one row per half hour:

```yaml
prices:
  - start: "2026-12-24T00:00:00+01:00"
    end: "2026-12-24T00:30:00+01:00"
    price: 0.2451
```

A day without published prices gives an empty list.

The action returns the prices as myenergi gives them, per kWh, without the costs
you added above.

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
3. Open the three-dot menu of the entry and choose **Download diagnostics**. Do this before restarting Home Assistant, as a restart clears the history of changed values. If the menu does not have it, for example because the integration could not start, open one of your myenergi devices and download it there.

**If we ask for a debug log**

1. On the same page, open the three-dot menu at the top right (not the one of the entry) and choose **Enable debug logging**.
2. Make the problem happen, then wait at least two minutes.
3. Choose **Disable debug logging**. Your browser downloads a `.log` file.

**Send it**

Open an [issue](https://github.com/CJNE/ha-myenergi/issues/new/choose), or comment on yours. Drag the file into the text box and add the time and what you saw.

**Check the file first**, as issues are public. The diagnostics file holds myenergi data, with stand-in serial numbers, and the settings you chose for this integration. The log file holds messages from all of Home Assistant and can contain your serial numbers. Open it in a text editor, search for your serial numbers and remove anything private.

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

## Actions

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
| `myenergi.get_prices` | None, needs the myenergi app login | `date`, `config_entry_id`: see [Price forecast](#price-forecast) |

A **Zappi 3** can be read but not yet controlled. **Charging mode** offers only `Fast` and `Eco+`, its two modes. Changing the mode or **Phase switching**, and the boost actions, show an error; use the myenergi app for these. See [issue 944](https://github.com/CJNE/ha-myenergi/issues/944).

## Removing the integration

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
