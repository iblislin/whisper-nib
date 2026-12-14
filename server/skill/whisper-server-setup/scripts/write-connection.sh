#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Write the connection file the WhisperNib app imports (Settings, API, "Import connection...").
# POSIX sh, no dependencies: it has to run on the host that was just set up.
#
#   write-connection.sh [--out FILE] SERVER_URL (sign-in|no-sign-in) [MODEL ...]
#
#   SERVER_URL   the Base URL for the app, e.g. https://whisper.example.com/v1 or
#                http://localhost:18182/v1 (http only for this machine or a private network)
#   sign-in      the server has the account service, so the app can offer "Sign in..."
#   MODEL        model names the server serves (optional)
#   --out FILE   where to write it (default: ./whispernib-connection.json)
#
# The file NEVER holds a key, token, secret or password, and this script refuses arguments that
# would put one in: a URL with user:password@, a query string, and anything else it does not
# recognise. The app refuses a file with such a name in it as well. Format and rules:
# docs/server-connection-file.md of the WhisperNib repository (the skill's SKILL.md repeats them).
set -eu

OUT=whispernib-connection.json
if [ "${1:-}" = "--out" ]; then
    [ $# -ge 2 ] || { echo "write-connection: --out needs a file name" >&2; exit 2; }
    OUT=$2
    shift 2
fi
if [ $# -lt 2 ]; then
    echo "usage: write-connection.sh [--out FILE] SERVER_URL (sign-in|no-sign-in) [MODEL ...]" >&2
    exit 2
fi
URL=$1
SIGN=$2
shift 2

case $URL in
    http://?* | https://?*) ;;
    *) echo "write-connection: SERVER_URL must start with http:// or https://" >&2; exit 2 ;;
esac
HOSTPART=${URL#*://}
HOSTPART=${HOSTPART%%/*}
case $HOSTPART in
    *@*) echo "write-connection: SERVER_URL must not hold a user name or password" >&2; exit 2 ;;
esac
# anything else that would need JSON escaping, or that carries a credential (?token=...)
case $URL in
    *[!A-Za-z0-9._~:/%-]*)
        echo "write-connection: SERVER_URL has a character that does not belong in a Base URL" >&2
        exit 2 ;;
esac

case $SIGN in
    sign-in) SIGN_JSON=true ;;
    no-sign-in) SIGN_JSON=false ;;
    *) echo "write-connection: the second argument is sign-in or no-sign-in" >&2; exit 2 ;;
esac

MODELS=
for model in "$@"; do
    case $model in
        "" | *[!A-Za-z0-9._:/-]*)
            echo "write-connection: a model name may only hold letters, digits and . _ : / -" >&2
            exit 2 ;;
    esac
    if [ -z "$MODELS" ]; then MODELS="\"$model\""; else MODELS="$MODELS, \"$model\""; fi
done

CREATED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
TMP="$OUT.part.$$"
trap 'rm -f "$TMP"' EXIT
{
    printf '{\n'
    printf '  "format": "whispernib-connection",\n'
    printf '  "version": 1,\n'
    printf '  "server_url": "%s",\n' "$URL"
    printf '  "sign_in": %s,\n' "$SIGN_JSON"
    if [ -n "$MODELS" ]; then printf '  "models": [%s],\n' "$MODELS"; fi
    printf '  "created": "%s"\n' "$CREATED"
    printf '}\n'
} > "$TMP"
mv "$TMP" "$OUT"
trap - EXIT
echo "wrote $OUT (no secret in it): in the WhisperNib app, Settings, API, \"Import connection...\""
