# write

The cloud accepts a charge mode command.

| File | Request | Reply |
| --- | --- | --- |
| `command.txt` | `/cgi-zappi-mode-Z<serial>-<mode>-0-0-0000` | `{"status":0,...}`: the command is accepted |

Each file is the request, the status, the server header, an empty line and the
body, as `capture_write.sh` wrote it.

## Capture

1. Fill in `HUB`, `KEY`, `ZAPPI` and `MODE` at the top of `capture_write.sh`.
   `MODE` is the mode the Zappi has now (see the myenergi app), so the command
   changes nothing.
2. Run it in this folder: `bash capture_write.sh`

The API key is never saved. Your serials become `10000001` and `10000002`.

## Test

```bash
pytest tests/http --no-cov -k test_write
```

`test_write` picks Eco in the charge mode select (the Zappi has Fast) and
checks that:

- the select shows Eco;
- nothing wrong is logged.

Only the body of `command.txt` is used; the test sends its own command.
