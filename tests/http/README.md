# HTTP tests

`test_http.py` runs the real pymyenergi against a fake myenergi cloud. The
scenario folders here hold the replies the fake cloud sends. Each file is the
body of one reply, as pretty JSON (or HTML for a maintenance page), with anonymous serials:
hub `10000001`, Zappi `10000002`.

| Folder | Replies | Origin |
| --- | --- | --- |
| `recorded/` | director, keys, status of one Zappi, day history | Recorded on 18 Dec 2026, serials replaced, push-notification entries removed from keys |
| `happy_write/` | the answer to a charge mode command | Recorded on 19 Dec 2026 (setting the mode the Zappi already had), server name changed to s99 |
| `rejected_write/` | the cloud's refusal of a command | Recorded on 19 Dec 2026, for a serial that does not exist |
| `no_devices/` | a status without devices | The recorded status with every list emptied |
| `unexpected_reply/` | a 200 with an error object, a 200 with an HTML page | Generated (the error object is the one in #806) |

The error statuses (404, 429, 5xx, timeouts) have no file: the test sets them.

## Add a reply

Capture it with curl, replace the serials, save the body here and use it in the
test. The cloud answers a request without a login with a 401 challenge, so give
curl `--digest`:

```bash
curl --digest -u "$HUB_SERIAL:$API_KEY" -A "Wget/1.14 (linux-gnu)" -i \
  "https://director.myenergi.net/cgi-jstatus-E"
```

`-i` shows the status and the `X_MYENERGI-asn` header; the server named there
answers the other requests (`/cgi-jstatus-*`, `/cgi-get-app-key-`,
`/cgi-jdayhour-Z<serial>-<year>-<month>-<day>-<hour>-24`). The hour is the
start of the local day in UTC. Never commit the API key, a real serial or an
address.
