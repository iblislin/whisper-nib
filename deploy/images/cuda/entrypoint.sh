#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Entrypoint of the whisper-server CUDA backend image (#21, server plan Task 17).
#
# speaches reads its one API key from the environment variable API_KEY only. A key in a Compose
# or Kubernetes `environment:` / `env:` value would sit in the project file, `docker inspect` and
# the process listing of the orchestrator, so this wrapper takes it from a mounted file instead
# (WHISPERNIB_BACKEND_KEY_FILE, the same name the gateway's backend_key_file setting uses on its
# side) and exports it just for the server process. The key is never printed.
#
# Then it hands over to the upstream entrypoint (NVIDIA's, which sets up the CUDA environment
# and execs the command).
set -eu

key_file="${WHISPERNIB_BACKEND_KEY_FILE:-}"
if [ -n "$key_file" ]; then
    if [ ! -r "$key_file" ]; then
        echo "whisper-server backend: WHISPERNIB_BACKEND_KEY_FILE is set but not readable" >&2
        exit 1
    fi
    API_KEY="$(cat "$key_file")"
    if [ -z "$API_KEY" ]; then
        echo "whisper-server backend: the key file is empty" >&2
        exit 1
    fi
    export API_KEY
elif [ -z "${API_KEY:-}" ]; then
    echo "whisper-server backend: no API key configured; the backend must stay on a private" \
         "network, reachable only by the gateway" >&2
fi

# The upstream entrypoint; overridable so the wrapper can be tested without the CUDA image.
exec "${WHISPERNIB_UPSTREAM_ENTRYPOINT:-/opt/nvidia/nvidia_entrypoint.sh}" "$@"
