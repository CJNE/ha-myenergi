# Tests

Every test file belongs to one category. Each category answers one question.

## Layout

```
tests/
  README.md                this file
  __init__.py, conftest.py,
  const.py, fixtures/      8. shared test facilities
  test_*.py                categories 3 to 6: Home Assistant tests that need no files of their own
  diagnostics/             1. diagnostics tests, with the downloads they replay
  http/                    2. HTTP tests, with the replies they send
  unit/                    7. unit and tooling tests, which need no Home Assistant
```

A test that needs files of its own (data, expected output) gets a folder, with
a `README.md` that explains those files. A test that needs no Home Assistant at
all goes in `unit/`. Every other test is one file in `tests/`, named after the
module it tests where there is one, as in Home Assistant core
(`test_config_flow.py` tests `config_flow.py`).

## Categories

| # | Category | Question | Files |
| --- | --- | --- | --- |
| 1 | Diagnostics | Does every entity show the right value for real installs, and is the download safe to share? | `diagnostics/test_entities.py`, `diagnostics/test_diagnostics_files.py`, `diagnostics/test_diagnostics.py` |
| 2 | HTTP | Does the real pymyenergi together with the integration handle real replies and status codes? | `http/test_http.py` |
| 3 | Setup, configuration and login | Can users set up, change options, replace the API key (reauth, reconfigure), reload and log in? | `test_config_flow.py`, `test_init.py`, `test_setup_failures.py`, `test_reload.py` |
| 4 | Entity values | Is each value shown and named right, also when the cloud leaves data out? | `test_sensor.py`, `test_entity_names.py`, `test_data_timestamp.py`, `test_missing_values.py`, `test_missing_devices.py`, `test_new_device.py` |
| 5 | Controls and actions | Does each control or action send the right command, and fail cleanly? | `test_controls.py`, `test_command_failures.py`, `test_tariff_services.py` |
| 6 | Cloud failures | What do users see when the cloud fails, and do entities recover? | `test_unavailable.py`, `test_unexpected_reply.py` |
| 7 | Unit and tooling | Do helpers that need no Home Assistant work? | `unit/test_tariff.py`, `unit/test_tariff_api.py`, `unit/test_claude_hooks.py` |
| 8 | Shared test facilities | (not tests) What every test uses | see below |

Categories 3 to 6 mock pymyenergi (see `conftest.py`). Category 2 runs the real
pymyenergi and fakes HTTP one level lower. The pymyenergi library has its own
tests in its repository.

## Shared test facilities

These stay where Home Assistant expects them, so pytest and Home Assistant's
test tools find them:

| File | What it holds |
| --- | --- |
| `conftest.py` | Fixtures every test can use: `mock_myenergi` (pymyenergi returns a recorded site), `site`, `mock_config_entry`, `init_integration`, and the error fixtures |
| `__init__.py` | Helpers to import: `get_entity_id`, `load_diagnostics`, `load_site`, `next_update`, `states`, `logged_problems`, `create_mock_myenergi_config_entry` |
| `const.py` | `MOCK_CONFIG`, the login a test entry uses |
| `fixtures/` | Older recorded replies (`client.json`, history) used by the default `site` |

## CI jobs

| Job | Runs |
| --- | --- |
| Run tests | All of `tests/`, with the coverage gate |
| Diagnostics tests | `diagnostics/` |
| HTTP tests | `http/` |
| Unit tests | Everything except `diagnostics/` and `http/`: categories 3 to 7 |
| Run tests (minimum Home Assistant) | All of `tests/` on the oldest supported Home Assistant; skips the snapshot tests |

The "Unit tests" job covers more than `unit/`: it runs every test that is not
in the two folders above.

## Where does a new test go?

1. It replays a diagnostics download: add the download to `diagnostics/` (see its README).
2. It needs a recorded HTTP reply: add the reply to `http/` (see its README).
3. It tests a helper or tool without Home Assistant: add it to `unit/`.
4. Otherwise: find the category above and add the test to one of its files, or
   start a new `test_<subject>.py` in `tests/` and add it to the table.
