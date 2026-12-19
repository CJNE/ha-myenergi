#!/usr/bin/env bash
# Capture what the myenergi cloud sends when the integration reads the status
# of a Zappi: the director, the keys, the status and the day history.
#
# Fill in the three variables, then run:  bash capture_read.sh > capture.txt
# Nothing is installed. The API key is never printed. The hub and Zappi serials
# are replaced by 10000001 and 10000002, and the phones listed in the keys reply
# (entries starting with pn_) are left out, so the output can be committed.

HUB="<hub serial>"
KEY="<API key>"
ZAPPI="<zappi serial>"

UA="Wget/1.14 (linux-gnu)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# Print one request and its reply: the status, the server header and the body.
capture() {
  local url="$1"
  curl -s --digest -u "$HUB:$KEY" -A "$UA" -D "$TMP/headers" -o "$TMP/body" "$url"
  echo "=== GET $url"
  tr -d '\r' < "$TMP/headers" | grep -iE '^(HTTP|x_myenergi-asn)' | tail -2
  echo "--- body"
  python3 - "$TMP/body" <<'PY'
import json, sys

text = open(sys.argv[1]).read().strip()
try:
    keys = json.loads(text)
    for entries in keys.values():
        entries[:] = [e for e in entries if not e["key"].startswith("pn_")]
    text = json.dumps(keys, separators=(",", ":"))
except (ValueError, AttributeError, TypeError, KeyError):
    pass  # not the keys reply: print it as it is
print(text)
PY
  echo
}

{
  echo "captured_at: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "time_zone: $(timedatectl show -p Timezone --value)"
  echo

  # The director names the server that holds the account.
  capture https://director.myenergi.net/cgi-jstatus-E
  SERVER=$(tr -d '\r' < "$TMP/headers" \
    | awk -F': ' 'tolower($1)=="x_myenergi-asn"{print $2}' | tail -1)

  capture "https://$SERVER/cgi-get-app-key-"
  capture "https://$SERVER/cgi-jstatus-*"
  # The history starts at midnight local time, written in UTC.
  capture "https://$SERVER/cgi-jdayhour-Z$ZAPPI-$(date -u -d 'today 00:00' +%Y-%m-%d-%H)-24"
} | sed "s/$HUB/10000001/g; s/$ZAPPI/10000002/g"
