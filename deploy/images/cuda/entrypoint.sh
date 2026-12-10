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

# Visible and fail-fast GPU (#30). With no CUDA device in the container, faster-whisper falls
# back to the CPU and only logs a float16->float32 warning, so a mis-configured GPU host serves
# requests, passes /health and the contract suite, and is simply slow. Ask CTranslate2 (what
# faster-whisper decodes with) how many CUDA devices it sees, log the effective device and
# compute type in one line, and refuse to start with none, unless WHISPERNIB_ALLOW_CPU=1 says a
# CPU run is intended (the CPU CI overlay sets it). A probe that cannot run counts as none. Only
# the device count is printed: no driver, host or device detail. Troubleshooting: the Compose
# README, section "The GPU is not used".
cuda_devices="$(python -c 'import ctranslate2; print(ctranslate2.get_cuda_device_count())' \
                2>/dev/null)" || cuda_devices=0
case "$cuda_devices" in
    ''|*[!0-9]*) cuda_devices=0 ;;
esac
compute_type="${WHISPER__COMPUTE_TYPE:-default}"
if [ "$cuda_devices" -gt 0 ]; then
    if [ "${WHISPER__INFERENCE_DEVICE:-auto}" = cpu ]; then device=cpu; else device=cuda; fi
elif [ "${WHISPERNIB_ALLOW_CPU:-}" = 1 ]; then
    device=cpu
else
    echo "whispernib-backend: no CUDA device is visible in the container; refusing to decode on" \
         "the CPU (set WHISPERNIB_ALLOW_CPU=1 to allow it); see deploy/compose/README.md," \
         "section \"The GPU is not used\"" >&2
    exit 1
fi
echo "whispernib-backend: device=$device cuda_devices=$cuda_devices compute_type=$compute_type" >&2

# The upstream entrypoint; overridable so the wrapper can be tested without the CUDA image.
exec "${WHISPERNIB_UPSTREAM_ENTRYPOINT:-/opt/nvidia/nvidia_entrypoint.sh}" "$@"
