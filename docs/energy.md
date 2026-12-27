# Energy tracking with myenergi

How to set up the Home Assistant Energy dashboard, what the energy sensors count, and how to work with electricity prices. Back to the [README](../README.md).

- [Energy dashboard](#setting-up-the-energy-dashboard)
- [How the energy sensors fit together](#how-the-energy-sensors-fit-together)
- [Solar from another integration](#solar-from-another-integration)
- [Home and House energy](#how-home-and-house-energy-are-calculated)
- [Green energy](#green-energy)
- [Electricity prices](#electricity-prices), with a template helper and a price graph

## Setting up the Energy dashboard

To set up the [Energy dashboard](https://www.home-assistant.io/docs/energy/), go to **Settings** > **Dashboards** > **Energy**. New sensors can take up to 2 hours to show data there.

Field names below are from Home Assistant 2026.12. Older versions have fewer fields: power sensors need 2025.12, state of charge 2026.6, battery capacity 2026.8 and **Home consumption** 2026.11.

| Section | What Home Assistant expects | Match with myenergi |
| --- | --- | --- |
| **Electricity grid** | Energy in and out through your electricity meter | Yes |
| **Solar panels** | Everything your panels make | Yes, with a "Generation" CT clamp |
| **Home battery storage** | Energy into and out of the battery | Yes, for a Libbi |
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

For **Cost tracking**, select **Use an entity with current price** and pick `Import price`. It needs the myenergi app login, see [electricity prices](#electricity-prices). There is no export price sensor. To track what you earn, choose a static rate or your own sensor under **Export compensation**.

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

- **Inverted** is needed because `Battery power` is positive when the battery charges. Home Assistant expects the opposite. If charging shows as discharging, change it to **Standard**.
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

## How the energy sensors fit together

See the [overview picture](../README.md). All sensors are in kWh.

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

## Solar from another integration

If myenergi has no CT clamp on your solar panels, it does not know what they make. `Home power` is then too low. If another integration has a solar power sensor (W or kW), open **Configure** on the myenergi integration and choose it under **Solar power sensor**. `House power (corrected)` then uses it.

Also choose the total energy (kWh) sensor of the same panels under **Solar energy sensor**, so that `House energy (corrected)` uses it too. Without it, House energy is estimated from House power. The sensor needs the state class `total` or `total_increasing`, and Home Assistant must record it: a sensor that you exclude from the recorder counts as 0 kWh. Its value can be 5 minutes behind. If the integration cannot read its history, `House energy (corrected)` is unknown.

**This is for energy tracking only.** The value stays in Home Assistant and is not sent to myenergi. Your Zappi, Eddi and Libbi cannot see it and will not change how they charge or heat. For that, myenergi needs its own CT clamp on the solar system.

- The sensor replaces myenergi's own solar value, it is not added to it. For two solar systems, add them up with a Home Assistant helper first and choose that.
- Does a "Generation & Battery" clamp measure your hybrid inverter? It always counts, also next to a solar sensor. Choose a sensor for your other panels only, otherwise the same panels count twice.
- For a hybrid inverter without that clamp, choose the sensor of its AC output, not of the panels. Otherwise the battery is left out.
- When the sensor is unavailable, `House power (corrected)` is unknown. At night, and in the hour after sunrise and before sunset, it counts as 0 W, because many inverters switch off when there is no sun.
- Did you rename a solar sensor's entity ID? Then choose it again.

## How Home and House energy are calculated

Both are grid import - grid export + solar - Zappi - Eddi, from today's energy totals, so they add up with the other energy sensors. Only House energy uses a solar energy sensor that you choose. The value changes when those are read, and it can go down a little, for example while you export. After a restart it is right again at once.

The totals have no energy for battery clamps. In these cases Home Assistant adds up the power over time instead:

- `Home energy today`: with a Libbi or an "AC Battery" clamp.
- `House energy (corrected)`: with a Libbi, an "AC Battery", "Storage" or "Generation & Battery" clamp, or with a solar power sensor without a solar energy sensor.

That is an estimate. Short peaks between two updates are missed, and so is the time Home Assistant is off.

## Green energy

**`Green energy today` does not show how much solar or other green energy you really used.** It can include a lot of grid energy.

myenergi splits what a Zappi or Eddi used into two parts: boosted energy, and the rest, which it calls green. Home Assistant adds up the green part that myenergi sends for today. It does not check where the energy came from. For example, a Zappi that charges at night in Fast mode takes everything from the grid, and myenergi still counts it as green.

For this reason the `Green energy today` sensors are disabled by default. To use one, select it on the device page and enable it. Installs that already have these sensors keep them enabled.

## Electricity prices

The integration shows what electricity costs you: the price now, the next
price, and today's lowest, highest, and average price. You can use these prices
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

The integration reads the tariff once an hour and never changes it. It needs the [myenergi app login](../README.md#changing-a-login).

The price sensors work the same for a single, time of use, and dynamic tariff.
Their `start` and `end` attributes give the whole period with that price, such
as a night rate from 23:00 to 07:00. When a lowest or highest price occurs more
than once a day, they show the current or next period. The average has today's
start and end. If a price never changes, `start` and `end` are empty and
`Next import price` is unknown. With a dynamic tariff, the integration reads
prices for today and tomorrow only, so a period can start or end where they do.

The `tariff_type` attribute of `Energy tariff` is `single`, `time_of_use`, or
`dynamic`. The integration reads the times as the local time of Home Assistant,
because myenergi sends no time zone.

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
   - Replace `sensor.home_electricity_tariff_import_price` with your `Import price` sensor.
5. In **Unit of measurement**, enter your unit, such as `EUR/kWh`.
6. Under **Additional options**, in **Availability**, enter
   `{{ has_value('sensor.home_electricity_tariff_import_price') }}`.
7. Select **Submit**.

```jinja
{% set fee = 0.02 %}
{% set energy_tax = 0.11 %}
{% set vat = 1.21 %}
{% set price = states('sensor.home_electricity_tariff_import_price') | float %}
{{ ((price + fee + energy_tax) * vat) | round(4) }}
```

To use the result for costs, choose the new sensor as the current price in the
[Energy dashboard](#electricity-grid). A standing charge is not a price per kWh,
so leave it out of the template.

### Showing the price forecast in a graph

This graph uses the third-party
[ApexCharts Card](https://github.com/RomRider/apexcharts-card), which you can
install with HACS. The card asks for the prices of today and tomorrow itself, so
you don't need an extra sensor.

1. Install ApexCharts Card.
2. On your dashboard, select **Edit dashboard** > **Add card** > **Manual**.
3. Paste the code below and select **Save**.
   - Replace `sensor.home_electricity_tariff_import_price` with your `Import price` sensor.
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
  - entity: sensor.home_electricity_tariff_import_price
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
