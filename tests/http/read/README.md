# read

What the myenergi cloud sends when the integration reads the status of a Zappi.
This capture is the base of every HTTP test: the director, the keys, the status
and the history of the day.

## Capture

`capture_read.sh` sends the four requests the integration sends and prints each
reply. Nothing is installed (curl and python3 are on Ubuntu).

1. Fill in `HUB`, `KEY` and `ZAPPI` at the top of the script.
2. Run it and keep the output:

   ```bash
   bash capture_read.sh > capture.txt
   ```

`capture.txt` is that output as it was printed. The script never prints the API
key. It replaces your hub and Zappi serials with `10000001` and `10000002` and
leaves out the phones in the keys reply (entries starting with `pn_`), so the
file can be committed. The first lines hold the time of the capture and the
time zone: the test freezes the clock at that time, because the request for
the history names the start of that local day in UTC.

## Run

```bash
pytest tests/http --no-cov -k read
```

`test_read` sets up the integration with these replies and checks that:

- the config entry loads and the "Last update" sensor shows the time in the
  captured status;
- no warning or error is logged;
- the cloud was asked for the director, the keys, the status and the history,
  and a second poll goes straight to the server without asking the director.
