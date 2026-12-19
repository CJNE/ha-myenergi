# read

What the myenergi cloud sends when the integration reads a Zappi. These four
replies are the base of every HTTP test.

| File | Request | Reply |
| --- | --- | --- |
| `director.txt` | `/cgi-jstatus-E` on the director | the server that holds the account |
| `keys.txt` | `/cgi-get-app-key-` | the names of the hub and the devices |
| `status.txt` | `/cgi-jstatus-*` | the status of every device |
| `history.txt` | `/cgi-jdayhour-Z<serial>-<date>-24` | the energy of the day, per hour |

Each file is the request, the status, the server header, an empty line and the
body, as `capture_read.sh` wrote it.

## Capture

1. Fill in `HUB`, `KEY` and `ZAPPI` at the top of `capture_read.sh`.
2. Run it in this folder: `bash capture_read.sh`

The API key is never saved. Your serials become `10000001` and `10000002`, and
the phones in the keys reply are left out.

## Test

```bash
pytest tests/http --no-cov -k test_read
```

`test_read` sets up the integration with these replies and checks that:

- the config entry loads, the "Last update" sensor shows the time in
  `status.txt`, and nothing wrong is logged;
- the integration asked the director first, then the server for the keys, the
  status and the history, logged in as the user of the config entry;
- the next poll asks the server for the status, not the director.
