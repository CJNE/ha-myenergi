# rejected_write

The cloud's answer to a charge mode command it refuses. `test_rejected_write`
sends that answer to the Zappi's own command.

The cloud refuses with HTTP **200** and `{"status":"-12"}`. pymyenergi counts
every 200 as success, so the select shows the new mode and the user gets no
error. That is a known bug. The test records today's behaviour, and the fix
changes it: the user will get an error and the select will keep its mode.

## Capture

`capture_rejected_write.sh` sends the same command for the serial `00000000`,
which does not exist, so no device is touched.

1. Fill in `HUB`, `KEY`, `ZAPPI` and `MODE` at the top of the script. `ZAPPI`
   is only used to hide your serial in the output.
2. Run it and keep the output:

   ```bash
   bash capture_rejected_write.sh > capture.txt
   ```

`capture.txt` is that output as it was printed. The API key is never printed
and your serials are replaced by `10000001` and `10000002`.

## Run

```bash
pytest tests/http --no-cov -k rejected_write
```
