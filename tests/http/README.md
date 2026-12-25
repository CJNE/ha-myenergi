# HTTP tests

The tests here run the real pymyenergi against a fake myenergi cloud. Only the
HTTP replies are faked, so a pymyenergi release that breaks Home Assistant is
caught here. Each test in `test_http.py` checks what a user sees: the state of the config entry,
one entity (the Zappi's "Last seen"), the error and the log.

Every scenario has a folder. The folder `read/` holds the capture that the
others start from; a scenario swaps one reply of it.

| Folder | What it proves | Reply files |
| --- | --- | --- |
| `read/` | The integration sets up and polls from the captured replies | `director.txt`, `keys.txt`, `status.txt`, `history.txt`, made by `capture_read.sh` |
| `write/` | A charge mode command the cloud accepts changes the mode | `command.txt`, made by `capture_write.sh` |
| `rejected_write/` | A command the cloud refuses shows an error and keeps the old mode | `command.txt`, made by `capture_rejected_write.sh` |
| `no_devices/` | An account without devices loads with the hub's entities only | `status.json` (made by hand from the captured status) |
| `failed_write/` | A command that fails on the server shows an error and keeps the old mode | none (the test sets a 503) |
| `unexpected_reply/` | A reply that is not a device status is an outage, not a crash | `error_object.json`, `maintenance.html` (written by hand) |
| `server_unavailable/` | Errors, timeouts and no connection are retried at setup and recovered from | none (the tests set them) |

The errors (404, 503, timeouts) have no file: the tests set them.

Serials are anonymous: hub `10000001`, Zappi `10000002`. Never commit the API
key, a real serial or an address.

## Test files without a scenario folder

These change the replies of `read/` in the test itself, so they need no folder.
The source says how far to trust the data:

| Source | Meaning |
| --- | --- |
| `zappi_live_sanitized` | Captured from a real Zappi, serials replaced |
| `app_derived` | Worked out from the myenergi app, not captured |
| `partial_payload` | A captured reply with fields left out or set to null |
| `malformed_or_missing` | A captured reply with values or shapes myenergi never sent |

| File | Source | What it proves |
| --- | --- | --- |
| `test_zappi.py` | `zappi_live_sanitized`; the charging reply is `app_derived` | A lone Zappi: snapshot of its devices and entities, reload, unload, unchanged and changed polls |
| `test_payloads.py` | `partial_payload`, `malformed_or_missing` | Missing, null, wrong, new and old values, and a setup with almost nothing |
| `test_errors.py` | status codes set by the test, account replies `app_derived` | Rate limits, a refused API key, private data kept out of diagnostics |

The `read/` replies are `zappi_live_sanitized`. The replies in `rejected_write/`
and `write/` say in their own README how they were captured.

Snapshots are in `snapshots/`. After a change you meant to make, update them with
`pytest tests/http --snapshot-update --no-cov`.

## Run

```bash
pytest tests/http --no-cov
```

## Add a scenario

Make a folder, put the reply in it (a capture script, its output and a README
if the scenario can be captured), and add a test to `test_http.py` that swaps the
reply. Add a row to the table above.
