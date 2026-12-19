# rejected_write

The cloud's answer to a charge mode command it refuses: HTTP **200** with
`{"status":"-12"}`. pymyenergi counts every 200 as success, so the select shows
the new mode and the user gets no error. That is a known bug.

## Capture

1. Fill in `HUB`, `KEY`, `ZAPPI` and `MODE` at the top of
   `capture_rejected_write.sh`. The command is for the serial `00000000`, which
   does not exist, so no device is touched.
2. Run it in this folder: `bash capture_rejected_write.sh`

`command.txt` is the reply, in the same format as the other captures. The API
key is never saved and your serials become `10000001` and `10000002`.

## Test

```bash
pytest tests/http --no-cov -k test_rejected_write
```

`test_rejected_write` sends this answer to the Zappi's own command and records
today's behaviour: the select shows Eco and no error. When pymyenergi checks the
status, the test changes: the user gets an error and the select keeps its mode.
