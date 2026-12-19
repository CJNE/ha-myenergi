# failed_write

The server fails while the integration sends a charge mode command.

| File | Request | Reply |
| --- | --- | --- |
| none | `/cgi-zappi-mode-Z<serial>-2-0-0-0000` | HTTP 503, set by the test |

## Capture

Not captured: the test makes the command answer with a 503, as a server does
during maintenance.

## Test

```bash
pytest tests/http --no-cov -k test_failed_write
```

`test_failed_write` picks Eco in the charge mode select and checks that:

- the user gets an error that names the cause (`SERVICE_MAINTENANCE`);
- the config entry stays loaded and the select keeps its mode;
- no traceback is logged.
