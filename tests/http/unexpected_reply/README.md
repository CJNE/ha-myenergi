# unexpected_reply

The cloud answers a status request with something that is not a status.

| File | Request | Reply |
| --- | --- | --- |
| none | `/cgi-jstatus-*` | HTTP 404, set by the test |
| `error_object.json` | `/cgi-jstatus-*` | HTTP 200 with an error object (as in #806) |
| `maintenance.html` | `/cgi-jstatus-*` | HTTP 200 with a maintenance page |

## Capture

Not captured: the two files are examples written by hand.

## Test

```bash
pytest tests/http --no-cov -k test_unexpected_reply
```

`test_unexpected_reply` makes the status fail for three polls, then answer
again, and checks that:

- the config entry stays loaded and the "Last update" sensor is unavailable;
- one line is logged, with the cause and no traceback;
- the sensor shows the new time after the cloud answers again, and the log says
  the integration recovered.
