#!/usr/bin/env bash
# Capture the four replies the integration needs to read a Zappi.
# Fill in the three variables, then run:  bash capture_read.sh
# It writes director.txt, keys.txt, status.txt and history.txt here.
# The API key is never saved. Your serials become 10000001 and 10000002,
# and the phones in the keys reply (pn_...) are left out.

HUB="<hub serial>"
KEY="<API key>"
ZAPPI="<zappi serial>"

UA="Wget/1.14 (linux-gnu)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# capture URL FILE [drop_phones]: send a request and save the reply in FILE as
#   the request line, the status, the server header, an empty line and the body.
capture() {
  curl -s --digest -u "$HUB:$KEY" -A "$UA" -D "$TMP/headers" -o "$TMP/body" "$1"
  {
    echo "GET $1"
    # Digest login sends a 401 first; the last status and server are the reply.
    tr -d '\r' < "$TMP/headers" | grep -iE '^(HTTP|x_myenergi-asn)' | tail -2
    echo
    if [ "${3:-}" = drop_phones ]; then
      python3 - "$TMP/body" <<'PY'
import json, sys

keys = json.load(open(sys.argv[1]))
for entries in keys.values():
    entries[:] = [e for e in entries if not e["key"].startswith("pn_")]
print(json.dumps(keys, separators=(",", ":")))
PY
    else
      cat "$TMP/body"; echo
    fi
  } | sed "s/$HUB/10000001/g; s/$ZAPPI/10000002/g" > "$2"
}

# 1. The director tells which server holds your account.
capture https://director.myenergi.net/cgi-jstatus-E director.txt
SERVER=$(awk -F': ' 'tolower($1)=="x_myenergi-asn"{print $2}' director.txt)

# 2. The server has the key list, the status of the devices and the day history.
capture "https://$SERVER/cgi-get-app-key-" keys.txt drop_phones
capture "https://$SERVER/cgi-jstatus-*" status.txt
# The history starts at midnight local time, written in UTC.
capture "https://$SERVER/cgi-jdayhour-Z$ZAPPI-$(date -u -d 'today 00:00' +%Y-%m-%d-%H)-24" history.txt
