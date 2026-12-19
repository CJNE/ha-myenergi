# server_unavailable

The cloud does not answer, or answers with an error.

| File | Request | Reply |
| --- | --- | --- |
| none | `/cgi-jstatus-*` | a 503 with or without the server header, a timeout, or no connection; set by the test |

## Capture

Not captured: the test makes the status fail.

## Test

```bash
pytest tests/http --no-cov -k test_server_unavailable
```

- `test_server_unavailable_at_setup`: the setup is retried later, and Home
  Assistant shows the cause.
- `test_server_unavailable_while_polling`: the "Last update" sensor is
  unavailable until the cloud answers again; one line is logged, with the cause
  and no traceback.
- `test_server_unavailable_asks_the_director_again`: after an error the next
  poll asks the director again and follows it to another server.

A reply without the header that names the server (an error page of a proxy) is
shown as `WrongCredentials` today. That is misleading and changes with the
pymyenergi fix. The causes of the other statuses (429, 500, 502, 504) are tested
in pymyenergi.
