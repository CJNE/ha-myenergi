#!/usr/bin/env bash
# Capture the cloud's answer to a charge mode command it refuses.
# The command is for a serial that does not exist, so no device is touched.
#
# Fill in the four variables, then run:  bash capture_rejected_write.sh > capture.txt
# Nothing is installed. The API key is never printed. The hub and Zappi serials
# are replaced by 10000001 and 10000002, so the output can be committed.

HUB="<hub serial>"
KEY="<API key>"
ZAPPI="<zappi serial>"
MODE=1   # the mode the Zappi has now: 1 Fast, 2 Eco, 3 Eco+, 4 Stopped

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
  cat "$TMP/body"
  echo
}

# The director names the server that holds the account.
curl -s --digest -u "$HUB:$KEY" -A "$UA" -D "$TMP/headers" -o /dev/null \
  https://director.myenergi.net/cgi-jstatus-E
SERVER=$(tr -d '\r' < "$TMP/headers" \
  | awk -F': ' 'tolower($1)=="x_myenergi-asn"{print $2}' | tail -1)

{
  echo "captured_at: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo
  capture "https://$SERVER/cgi-zappi-mode-Z00000000-$MODE-0-0-0000"
} | sed "s/$HUB/10000001/g; s/$ZAPPI/10000002/g"
