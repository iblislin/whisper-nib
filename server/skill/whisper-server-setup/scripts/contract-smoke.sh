#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Run the repository's black-box contract suite (tools/contract_check.py) against a running
# WhisperNib server without cloning the repository: fetch the release's source zip, unpack only
# the files the suite needs into a fresh directory, give it a private virtual environment with
# PyYAML and jsonschema, and run it.
#
#   contract-smoke.sh <version> <server url> <key file> <wav with speech> [workdir]
#   contract-smoke.sh 0.3.0 http://127.0.0.1:18180 /srv/whispernib/secrets/smoke-key jfk.wav
#
# <server url> has no /v1. <key file> holds one API key (never printed). The audio must contain
# the word "country" (whisper.cpp's samples/jfk.wav does; its sha256 is
# 59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e). <workdir> defaults to a new
# temporary directory that is removed on exit; give one to keep the download. Set the
# environment variable MAX_UPLOAD_BYTES if the server's upload limit is not the default 26214400.
#
# Needs: curl, unzip, python3 with the venv module. Exit code is the suite's: 0 = all passed,
# 1 = a case failed, 2 = misconfigured. The last line is the summary
# ("12 passed, 0 failed, 0 errors, 0 skipped").
set -euo pipefail

if [ "$#" -lt 4 ] || [ "$#" -gt 5 ]; then
    echo "usage: $0 <version> <server url> <key file> <wav> [workdir]" >&2
    exit 2
fi
version=$1
url=$2
keyfile=$3
audio=$4
[ -r "$keyfile" ] || { echo "$0: key file not readable: $keyfile" >&2; exit 2; }
[ -r "$audio" ] || { echo "$0: audio not readable: $audio" >&2; exit 2; }

if [ "$#" -eq 5 ]; then
    work=$5
    mkdir -p "$work"
else
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
fi

# The asset is whisper-nib-<version>-src.zip but its top-level folder is whisper-nib-<version>.
top=whisper-nib-$version
zip=$work/$top-src.zip
if [ ! -s "$zip" ]; then
    curl -fsSL -o "$zip" \
        "https://github.com/iblislin/whisper-nib/releases/download/v$version/$top-src.zip"
fi
# tests/__init__.py imports tests/user_dirs_sandbox.py; leave either out and the suite dies with
# a circular-import error before it runs one case.
unzip -q -o "$zip" \
    "$top/tools/contract_check.py" \
    "$top/tests/__init__.py" \
    "$top/tests/user_dirs_sandbox.py" \
    "$top/tests/contract/*" \
    "$top/docs/api/openapi.yaml" \
    -d "$work/src"

if [ ! -x "$work/venv/bin/python" ]; then
    python3 -m venv "$work/venv"
    "$work/venv/bin/pip" install -q --disable-pip-version-check pyyaml jsonschema
fi

exec "$work/venv/bin/python" -I "$work/src/$top/tools/contract_check.py" \
    --url "$url" --key-file "$keyfile" --audio "$audio" \
    --expect-capability post_processing --max-upload-bytes "${MAX_UPLOAD_BYTES:-26214400}"
