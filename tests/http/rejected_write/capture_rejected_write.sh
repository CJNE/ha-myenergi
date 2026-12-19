#!/usr/bin/env bash
# Capture the answer to a charge mode command the cloud refuses.
# It is for a serial that does not exist, so no device is touched.
# Fill in the four variables, then run:  bash capture_rejected_write.sh
# It writes command.txt here.
# The API key is never saved. Your serials become 10000001 and 10000002.

HUB="<hub serial>"
KEY="<API key>"
ZAPPI="<zappi serial>"
MODE=1   # the mode the Zappi has now: 1 Fast, 2 Eco, 3 Eco+, 4 Stopped

UA="Wget/1.14 (linux-gnu)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# capture URL FILE: send a request and save the reply in FILE as the request
#   line, the status, the server header, an empty line and the body.
capture() {
  curl -s --digest -u "$HUB:$KEY" -A "$UA" -D "$TMP/headers" -o "$TMP/body" "$1"
  {
    echo "GET $1"
    # Digest login sends a 401 first; the last status and server are the reply.
    tr -d '\r' < "$TMP/headers" | grep -iE '^(HTTP|x_myenergi-asn)' | tail -2
    echo
    cat "$TMP/body"; echo
  } | sed "s/$HUB/10000001/g; s/$ZAPPI/10000002/g" > "$2"
}

# 1. The director tells which server holds your account.
curl -s --digest -u "$HUB:$KEY" -A "$UA" -D "$TMP/headers" -o /dev/null \
  https://director.myenergi.net/cgi-jstatus-E
SERVER=$(tr -d '\r' < "$TMP/headers" \
  | awk -F': ' 'tolower($1)=="x_myenergi-asn"{print $2}' | tail -1)

# 2. Send the command to that server.
capture "https://$SERVER/cgi-zappi-mode-Z00000000-$MODE-0-0-0000" command.txt
