# Tests

Tests follow Home Assistant core: each file of the integration has one test
file, named after it with `test_` in front (`test_select.py` tests
`select.py`). To find or add a test, ask which module the behaviour lives in.

## Layout

```
tests/
  README.md                this file
  __init__.py, conftest.py,
  const.py, fixtures/      shared test facilities
  test_*.py                Home Assistant tests, one file per module (below)
  diagnostics/             diagnostics tests, with the downloads they replay
  http/                    HTTP tests, with the replies they send
  unit/                    unit and tooling tests, which need no Home Assistant
```

A test that needs files of its own (data, expected output) gets a folder, with
a `README.md` that explains those files. A test that needs no Home Assistant at
all goes in `unit/`.

## Test files

| File | Tests | What it proves |
| --- | --- | --- |
| `test_init.py` | `__init__.py` | Device snapshot, setup, unload and reload; entities only for devices that exist; setup failures are retried, a refused API key asks for a new one; saving options reloads with the new interval; a new app login is used after reconfigure; old entries get a unique id and at least a 10 second update interval; a replaced hub keeps its entities |
| `test_coordinator.py` | the coordinators in `coordinator.py` | During an outage or an unexpected reply entities go unavailable, it is logged once, and they recover; a device missing for five minutes is unavailable until it is back and causes no errors; the account tariff waits for the account API and recovers |
| `test_history.py` | `history.py` | Changed device values are kept for diagnostics and the debug log, without real serials |
| `test_config_flow.py` | `config_flow.py` | Setup steps (hub login, app login), options, reauth, reconfigure (API key, app login), errors and retry. Re-login for a refused app password is in `test_coordinator.py` |
| `test_entity.py` | `entity.py` | An entity_id from an older version is kept, tariff sensor names, the polls after a command |
| `test_setting.py` | `setting.py` | A chosen mode or level stays visible until the device reports it; when it is sent again, once, and when Home Assistant stops waiting |
| `test_sensor.py` | `sensor.py` | Entity snapshot, values, status codes (value tables), boost amounts, missing values, Last seen, tariff and price forecast sensors |
| `test_house.py` | `house.py`, `sensor.py` | Home and House: energy added up from power, energy as a balance of the cloud totals, power corrected for a hybrid inverter, storage and a solar sensor from another integration |
| `test_devices.py` | each kind of device alone | A lone Zappi, Eddi, Harvi and Libbi: values, fields left out, wrong or new, setup with only a serial, and the commands of a Libbi |
| `test_energy_dashboard.py` | `sensor.py`, `house.py` | Sensors in Home Assistant's Energy dashboard: grid, solar, power sensors, devices and Libbi battery pass its validation, "today" counters over midnight, net counters that go down, Import price cost and statistics, House energy with a solar energy sensor (needs the recorder) |
| `test_binary_sensor.py` | `binary_sensor.py` | Entity snapshot, Zappi manual, smart and timed boost, plugged in, charging and problem, connection of the cloud and of a device, prices for tomorrow |
| `test_button.py` | `button.py` | Entity snapshot, clearing the Zappi "Last error" sensor, and how that sensor keeps an error |
| `test_select.py` | `select.py` | Entity snapshot, values (value tables), commands, failed commands |
| `test_number.py` | `number.py` | Entity snapshot, commands, failed commands, Libbi charge target as percent of usable capacity |
| `test_switch.py` | `switch.py` | Entity snapshot, turning charge from grid on and off, a failed command, a missing app login |
| `test_services.py` | actions | Device actions (boost, unlock), the prices of `get_prices`, and that every action is registered at startup |
| `diagnostics/test_diagnostics_files.py` | test data | Each diagnostics file follows its README |
| `diagnostics/test_diagnostics.py` | `diagnostics.py` | The download hides real serials, shows the state and last error, and works after a failed setup |
| `http/test_http.py` | with real pymyenergi | Real replies and status codes, from setup to commands |
| `http/test_zappi.py` | with real pymyenergi | A lone real Zappi: values and device snapshots, unchanged and changed polls |
| `http/test_errors.py` | with real pymyenergi | Rate limits, a refused API key, private data in diagnostics |
| `unit/test_tariff.py` | `tariff.py` | Tariff helpers, without Home Assistant |
| `unit/test_claude_hooks.py` | `.claude/hooks/` | Repository tooling |
| `unit/test_pymyenergi_pin.py` | `manifest.json`, `requirements_test.txt`, `tests.yaml` | All three pin the same pymyenergi version |

The `test_*.py` files in `tests/` run the real pymyenergi against a fake hub
(`hub_api.py`), which answers the requests the library makes. So a strange reply
goes through the library's own checks, as it does for a user. To let the cloud
fail, patch `pymyenergi.connection.Connection.get` with an error. `http/` fakes
HTTP, one level lower: logins, servers and status codes. The pymyenergi library
has its own tests in its repository.

A docstring that starts with `BRITTLE` or `GAP` records behaviour that is wrong
or missing. The test passes today. When the behaviour is fixed, change the test.

## Shared test facilities

These stay where Home Assistant expects them, so pytest and Home Assistant's
test tools find them:

| File | What it holds |
| --- | --- |
| `conftest.py` | Fixtures every test can use: `mock_myenergi` (a fake hub with a recorded site, a `HubApi`), `site` (a diagnostics file; default `eddi2_harvi2_zappi2`), `mock_config_entry`, `init_integration` and `account_api` (a fake myenergi account API, for entries with an app login) |
| `__init__.py` | Helpers to import: `get_entity_id`, `load_diagnostics`, `create_mock_myenergi_config_entry`, `set_up`, `next_poll`, `poll_changed_site`, `states`, `logged_problems`, and the command checks |
| `hub_api.py` | The fake hub behind `mock_myenergi`: devices, names, energy of today, and the requests it got. `fake_hub(site)` does the same for another site inside a `with` |
| `account_api.py` | The fake account API behind the `account_api` fixture: tariff data and failures to trigger |
| `const.py` | `MOCK_CONFIG`, the login a test entry uses, and `MOCK_APP_CONFIG`, the same with the app login |
| `fixtures/` | The rows of a day of energy, in joules, that every polled site gets: made-up round numbers for the Zappi and Eddi, and an empty day for the Libbi. They have the fields of a real Zappi reply, so no energy per clamp |

## CI jobs

| Job | Runs |
| --- | --- |
| Run tests | All of `tests/`, with the coverage gate |
| Diagnostics tests | `diagnostics/` |
| HTTP tests | `http/` |
| Integration tests | Everything except `diagnostics/` and `http/` |
| Run tests (minimum Home Assistant) | All of `tests/` on the oldest supported Home Assistant; skips the snapshot tests |
| Tests on Home Assistant beta | All of `tests/` on the newest Home Assistant, betas included. Every Friday, not on pull requests; you can also start it by hand |

The "Integration tests" job runs the Home Assistant tests of every module, and
also `unit/`: it runs every test that is not in the two folders above.

## Where does a new test go?

1. It replays a diagnostics download: add the download to `diagnostics/` (see its README).
2. It needs a recorded HTTP reply: add the reply to `http/` (see its README).
3. It tests a helper or tool without Home Assistant: add it to `unit/`.
4. Otherwise: add it to `test_<module>.py` for the module the behaviour lives
   in. Inside a platform file, values come first, then commands, then failed
   commands. A new test file gets a row in the table above.

Do not write a test for a name, unit, icon, category or device class. The entity
snapshots (`test_entities` and `test_libbi_entities`) already compare those for
every entity, and the changed line shows up in the pull request.
