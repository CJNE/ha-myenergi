# HTTP tests

`test_http.py` runs the real pymyenergi against a fake myenergi cloud. Only the
HTTP replies are faked, so a pymyenergi release that breaks Home Assistant is
caught here. Each test checks what a user sees: the state of the config entry,
one entity (the Zappi's "Last update"), the error and the log.

Every scenario has a folder. The folder `read/` holds the capture that the
others start from; a scenario swaps one reply of it.

| Folder | What it proves | Reply files |
| --- | --- | --- |
| `read/` | The integration sets up and polls from the captured replies | `director.txt`, `keys.txt`, `status.txt`, `history.txt`, made by `capture_read.sh` |
| `write/` | A charge mode command the cloud accepts changes the mode | `command.txt`, made by `capture_write.sh` |
| `rejected_write/` | A command the cloud refuses is shown as accepted (known bug) | `command.txt`, made by `capture_rejected_write.sh` |
| `no_devices/` | An account without devices loads with the hub's entities only | `status.json` (the captured status with every list emptied) |
| `unexpected_reply/` | A 200 that is not a device status is an outage, not a crash | `error_object.json` (generated, as in #806), `maintenance.html` (generated) |

The error statuses (404, 429, 5xx, timeouts) have no file: the tests set them.
`failed_write/` and `server_unavailable/` are only these tests, so they have no
folder yet.

Serials are anonymous: hub `10000001`, Zappi `10000002`. Never commit the API
key, a real serial or an address.

## Run

```bash
pytest tests/http --no-cov
```

## Add a scenario

Make a folder, put the reply in it (a capture script, its output and a README
if the scenario can be captured), and add a test to `test_http.py` that swaps the
reply. Add a row to the table above.
