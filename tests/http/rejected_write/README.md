# rejected_write

The cloud refuses a charge mode command. It answers HTTP **200** with
`{"status":"-12"}`. pymyenergi checks the status, so the user gets an error and
the select keeps its mode.

| File | Request | Reply |
| --- | --- | --- |
| `command.txt` | `/cgi-zappi-mode-Z00000000-<mode>-0-0-0000` | `{"status":"-12",...}`: the command is refused |

Each file is the request, the status, the server header, an empty line and the
body, as `capture_rejected_write.sh` wrote it.

## Capture

1. Fill in `HUB`, `KEY`, `ZAPPI` and `MODE` at the top of
   `capture_rejected_write.sh`. The command is for the serial `00000000`, which
   does not exist, so no device is touched.
2. Run it in this folder: `bash capture_rejected_write.sh`

The API key is never saved. Your serials become `10000001` and `10000002`.

## Test

```bash
pytest tests/http --no-cov -k test_rejected_write
```

`test_rejected_write` sends this reply to the Zappi's own command and checks:

- the select keeps the old mode;
- the user gets an error.
