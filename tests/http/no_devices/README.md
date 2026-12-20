# no_devices

The account has no devices.

| File | Request | Reply |
| --- | --- | --- |
| `status.json` | `/cgi-jstatus-*` | the status of `read/status.txt` with every device list empty |

## Capture

Not captured: the file was made by hand from `read/status.txt`.

## Test

```bash
pytest tests/http --no-cov -k test_no_devices
```

`test_no_devices` sets up the integration with this status and checks that:

- the config entry loads;
- only the hub's entities exist;
- nothing wrong is logged.
