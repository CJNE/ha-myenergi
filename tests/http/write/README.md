# write

The cloud's answer to a charge mode command it accepts. `test_write` switches
the Zappi's charge mode select and checks that the mode changes and no problem
is logged.

## Capture

`capture_write.sh` sends the charge mode command for your Zappi. It sets the
mode the Zappi already has, so nothing changes.

1. Fill in `HUB`, `KEY`, `ZAPPI` and `MODE` at the top of the script. `MODE` is
   the mode the Zappi has now: 1 Fast, 2 Eco, 3 Eco+, 4 Stopped. Check it in the
   myenergi app first.
2. Run it and keep the output:

   ```bash
   bash capture_write.sh > capture.txt
   ```

`capture.txt` is that output as it was printed. The API key is never printed
and your serials are replaced by `10000001` and `10000002`.

The test sends only the reply from this capture. It answers its own command,
which switches to Eco, so the mode in the captured URL does not matter.

## Run

```bash
pytest tests/http --no-cov -k test_write
```
