# Recorded myenergi sites

The integration tests use `two_of_each.json`. The other files are kept as
real-world data for later unit and edge-case tests.

Each file is a `cgi-jstatus-*` response from a real install, in the shape
`MyenergiClient.fetch_data` returns (`keys` and `devices`). Serial numbers are
replaced with fake ones (`1000xxxx`), and device names are generic.

| File | Source | Devices | Covers |
| --- | --- | --- | --- |
| `zappi_fast_charging.json` | Maintainer's own site, Dec 2026 | Zappi | Fast mode, charging on one phase, grid on CT4-6 |
| `zappi_ct6_missing.json` | Issue #786, Aug 2026 | Zappi | Three-phase setting, API leaves out `ectp6` |
| `eddi_zappi_harvi_three_phase.json` | Issue #618, Jan 2025 | 2 Eddi, Zappi, 2 Harvi | Three-phase site, Eddi boosting |
| `zappi_harvi_single_phase.json` | Issue #611, Jan 2025 | Zappi, Harvi | Single phase, Zappi stopped |
| `two_of_each.json` | Combined, see below | 2 Eddi, 2 Zappi, 2 Harvi | Two of each device, each set up differently |

Issues #611 and #786 returned only some device types, so the hub entry
(`asn`, `fwv`) from issue #618 is added to them.

## two_of_each.json

Built from issue #618, with devices from other sites so each one differs:

- Eddi 1 and 2, Zappi 1 and Harvi 1: issue #618 as recorded.
- Eddi 2: heater 2 active with priority 2 and real tank readings (48 and 61)
  instead of 127 (no probe fitted).
- Zappi 2: the maintainer's Zappi (Fast, single phase), with its grid CTs set
  to `None` so the site has one grid measurement, on Zappi 1.
- Harvi 2: the Harvi from issue #611 (single phase), with CT1 changed from
  `Grid` to `Generation` for the same reason.

## Adding a site

Take the `data` section of a Home Assistant diagnostics download, or the
output of `cgi-jstatus-*`. Replace every serial number (`sno`, and the
`keys` entries that start with `E`, `Z`, `H` or `L` followed by it), remove
names and anything personal.
