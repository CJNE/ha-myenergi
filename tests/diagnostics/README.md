# Diagnostics files

A diagnostics file contains real world data, taken from a installation. 
It can be used for testing as if the myenergi cloud had sent that data. 
One file is one combination of devices (for example two Eddis, and a Zappi).

## Files

| File | Source | Devices | What is special | Used by |
| --- | --- | --- | --- | --- |
| `eddi2_harvi2_zappi2` | Built from issue #618 plus devices from #611 and the maintainer's Zappi (below) | 2 Eddi, 2 Harvi, 2 Zappi | Every device type twice, each set up differently | Most tests, and the entity snapshots |
| `eddi2_harvi2_zappi1` | Issue #618, Jan 2025 | 2 Eddi, 2 Harvi, 1 Zappi | Three-phase, Eddi boosting | Nothing yet |
| `harvi1_zappi1` | Issue #611, Jan 2025 | 1 Harvi, 1 Zappi | Single phase, Zappi stopped | Nothing yet |
| `libbi1` | Hand-made from the test data of PR #749 (issue #727) | 1 Libbi | 20 kWh battery (`mbc` 20400) | `test_number.py` |
| `zappi1` | Maintainer's own Zappi, Dec 2026 | 1 Zappi | Fast mode, charging on one phase, grid on three | Nothing yet |
| `zappi1__zappi3_charge_now` | Issue #944, Dec 2026 | 1 Zappi 3 | "Charge now" from the myenergi app, three phases | `test_devices.py` |
| `zappi1__zappi3_idle` | Issue #944, Dec 2026 | 1 Zappi 3 | "Smart charge", car connected and waiting | `test_devices.py` |
| `zappi1__zappi3_smart_charge` | Issue #944, Dec 2026 | 1 Zappi 3 | "Smart charge" from solar and a Libbi, one phase | `test_devices.py` |
| `zappi1__ct6_missing` | Issue #786, Aug 2026 | 1 Zappi | Three-phase setting; the cloud leaves out clamp 6 (`ectp6`) | `test_sensor.py` |

In `eddi2_harvi2_zappi2`: Eddi 2 has heater 2 active with priority 2 and real
tank readings (48 and 61) instead of 127 (no probe fitted). Zappi 2 is the
maintainer's Zappi with its grid clamps set to `None`, so the site has one grid
measurement, on Zappi 1 (both Zappis report the same `grd` and `gen`, which
are site totals). Harvi 2 is the single-phase Harvi from #611 with clamp
1 changed from `Grid` to `Generation` for the same reason.

### What a file contains

The diagnostics download that Home Assistant offers for the integration
(Settings → Devices & services → myenergi → ⋮ → Download diagnostics), used as
it is. Only the `data` section is needed; the other sections (`home_assistant`,
`custom_components`, `integration_manifest`, `setup_times`, `issues`) may be left
in or out:

```json
{ "data": { "devices": [ { "deviceClass": "ZAPPI", "sno": 90000001, "dat": "17-01-2025", ... } ] } }
```

Each device is the status the cloud sends for it. `deviceClass` says what it is
(`EDDI`, `HARVI`, `LIBBI` or `ZAPPI`). Downloads from older releases key the
devices by serial (`"data": { "17062286": { ... } }`); that works too. The
download has no hub entry and no device names. Tests add those (see below).

The download shows each device with a mock serial (`90000001`, `90000002`, ...)
instead of the real one, because the serial is also an entity and is tested.

### How to add a file

<img width="476" height="361" alt="image" src="https://github.com/user-attachments/assets/f3502a0f-ee8a-4ee8-af1b-ecb30011421b" />

1. Ask the user for their diagnostics file, or download your own.
2. Check there is nothing personal left (names, addresses, email, the list of
   other custom components). Delete the sections you don't need.
3. Save it as `<devices>[__<case>].json` (naming below) and add it to the table.

A download from a recent release will have a mock serial number. 
From an older release, replace each real serial with mock one: 
a number starting with `90000` or `1000`, different for each device. 

### Naming convention

`<devices>[__<case>].json`

- **Devices:** full product name plus how many, in alphabetical order
  (`eddi`, `harvi`, `libbi`, `zappi`). Kinds the site doesn't have are left
  out: `eddi2_harvi2_zappi2`, `harvi1_zappi1`.
- **Case:** only when the data is unusual, after a double underscore, in
  snake_case: `zappi1__ct6_missing`. One phase or three phases is not a case.
- Issue numbers and dates go in the table below, not in the name.

## Tests

A test chooses a file with `@pytest.mark.parametrize("site", ["<name>"])` and the
`mock_myenergi` fixture, or calls `load_diagnostics("<name>")` to change it
inside a test. The default site is `eddi2_harvi2_zappi2`.

`load_diagnostics(name)` in `tests/__init__.py` turns a file into the reply the
cloud sends (`diagnostics_to_site` does the same for a download already in memory):

- the standard hub entry: hub serial `10000000`, server `s18.myenergi.net`,
  firmware `3401S5.007`, site name `Test Site`;
- device names `Test Eddi 1`, `Test Eddi 2`, `Test Zappi 1`, ... numbered per
  kind in file order.

## Expected output (snapshots)

Home Assistant tests entities and devices with snapshots (the `syrupy` test
tool): the test stores what Home Assistant shows in an `.ambr` file and fails
when it differs. The snapshots are in `tests/snapshots/`, one file per test file:

- `test_init.ambr`: every device in the device registry (identifiers, name,
  manufacturer, model, firmware).
- `test_sensor.ambr`, `test_binary_sensor.ambr`, `test_select.ambr`,
  `test_number.ambr`: for every entity of that platform in the default site, the
  entity registry entry (name, unique_id, device class, unit, category) and its
  state. A test fails if an entity is disabled by default.

### Who specifies the expected output

**The person who changes a snapshot does.** A snapshot only records what the
integration shows; it does not prove it is right.

- Generate the file once with `pytest <test file> --snapshot-update`, only to get
  the formatting right. Commit it, so the expected output is under change
  control like code.
- Before committing, read every changed line and check it against the device or
  the myenergi app. A wrong value that goes in unread becomes the expected value.
- A later change to a snapshot is a change users see. Update it only on purpose,
  read the diff, and say in the pull request what users will notice.

### Add or change a snapshot

- A new entity or a changed name, unit or class: run the platform's `test_entities`
  with `--snapshot-update` and read the diff.
- A new site: add the `.json` file here. The snapshots only cover the default
  site, so a new site needs a snapshot test only when it has entities the
  default site lacks.

## Tests in this folder

| File | What it tests |
| --- | --- |
| `test_diagnostics_files.py` | Each diagnostics file follows this README: name, mock serials, download shapes |
| `test_diagnostics.py` | The download Home Assistant offers replaces real serials with mock ones, so it is safe to post and can be added here unchanged |
