# Diagnostics files

A diagnostics file contains real world data, taken from a installation. 
It can be used for testing as if the myenergi cloud had sent that data. 
One file is one combination of devices (for example two Eddis, and a Zappi).

## Files

| File | Source | Devices | What is special | Used by |
| --- | --- | --- | --- | --- |
| `eddi2_harvi2_zappi2` | Built from issue #618 plus devices from #611 and the maintainer's Zappi (below) | 2 Eddi, 2 Harvi, 2 Zappi | Every device type twice, each set up differently | Entity test and most other tests |
| `eddi2_harvi2_zappi1` | Issue #618, Jan 2025 | 2 Eddi, 2 Harvi, 1 Zappi | Three-phase, Eddi boosting | Entity test |
| `harvi1_zappi1` | Issue #611, Jan 2025 | 1 Harvi, 1 Zappi | Single phase, Zappi stopped | Entity test |
| `zappi1` | Maintainer's own Zappi, Dec 2026 | 1 Zappi | Fast mode, charging on one phase, grid on three | Entity test |
| `zappi1__ct6_missing` | Issue #786, Aug 2026 | 1 Zappi | Three-phase setting; the cloud leaves out clamp 6 (`ectp6`) | Entity test and missing-value test |

In `eddi2_harvi2_zappi2`: Eddi 2 has heater 2 active with priority 2 and real
tank readings (48 and 61) instead of 127 (no probe fitted). Zappi 2 is the
maintainer's Zappi with its grid clamps set to `None`, so the site has one grid
measurement, on Zappi 1. Harvi 2 is the single-phase Harvi from #611 with clamp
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

A diagnostics test sets up the integration with a file, reads what Home Assistant
shows for every entity, and compares it with the expected output stored in the
`.ambr` file of that scenario (see "Expected output" below).

### What the test adds

`load_diagnostics(name)` in `tests/__init__.py` turns a file into the reply the
cloud sends (`diagnostics_to_site` does the same for a download already in memory):

- the standard hub entry: hub serial `10000000`, server `s18.myenergi.net`,
  firmware `3401S5.007`, site name `Test Site`;
- device names `Test Eddi 1`, `Test Eddi 2`, `Test Zappi 1`, ... numbered per
  kind in file order.

Tests choose a file with `@pytest.mark.parametrize("site", ["<name>"])` and
the `mock_myenergi` fixture, or call `load_diagnostics("<name>")` to change it
inside a test.

## Expected output

The expected output of a file is a snapshot: a text file in the `.ambr` format
(from the `syrupy` test tool) with one table per device. Each row is one entity:
unique_id, platform, device class, unit, state class, category and state. The
test compares it with what the integration shows now. If anything differs, it
fails and shows the stored row and the new one:

```
E         -     '10000321-status | sensor |  |  |  |  | Boosted',
E         +     '10000321-status | sensor |  |  |  |  | Boosting',
```

### Who specifies the expected output

**The person who adds the file does.** The snapshot is not a proof of correctness
by itself. It only records what the integration shows. These are the rules:

- The `.ambr` file is generated once with `--snapshot-update`, only to get the
  formatting right without typing it by hand. It is then committed, so the
  expected output is under change control like code.
- Before committing, read every line and check it against the device or the
  myenergi app. A wrong value that goes in unread becomes the expected value.
- A later change to the file is a change users see. Update it only on purpose,
  read the diff, and say in the pull request what users will notice.

### Where the files are

In `tests/diagnostics/snapshots/`, with the same name as the diagnostics file:
`zappi1.json` has `snapshots/zappi1.ambr`. The test is
`tests/diagnostics/test_entities.py`. It runs every `.json` file in this folder.

`snapshots/` holds only these files. A test in this folder that uses Home
Assistant's standard `snapshot` fixture would store its output there too, and
`--snapshot-update` could then delete the scenario files. Give such a test its
own snapshot location, as `test_entities.py` does.

One Zappi gives about 50 lines: one table for the site and one for the Zappi.

### Add or change a scenario

1. Add the `.json` file to this folder. The test picks it up by itself.
2. Run `pytest tests/diagnostics/test_entities.py --snapshot-update`. Delete the
   old `snapshots/<name>.ambr` first when you change an existing one, so entities that no
   longer exist go too.
3. Read the whole diff against the device or the myenergi app (see above), then
   commit the `.json` and the `.ambr` together.

A row that is missing, extra or different fails the test.

## Tests in this folder

| File | What it tests |
| --- | --- |
| `test_entities.py` | Every entity of each diagnostics file matches its `.ambr` file |
| `test_diagnostics_files.py` | Each diagnostics file follows this README: name, mock serials, download shapes |
| `test_diagnostics.py` | The download Home Assistant offers replaces real serials with mock ones, so it is safe to post and can be added here unchanged |
