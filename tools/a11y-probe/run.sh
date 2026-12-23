#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# #85 spike: run matrix.py in a container with its own X server, session bus and accessibility bus.
# Nothing of this machine's desktop is mounted or shared, and the container has no network.
#
#   A11Y_PROBE_OUT=DIR tools/a11y-probe/run.sh [matrix.py's options]
#
# Build first (CODIUM_URL is optional: the .rpm of a VSCodium release):
#   docker build -t whispernib-a11y-probe --build-arg CODIUM_URL=... tools/a11y-probe
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${A11Y_PROBE_OUT:-$(mktemp -d)}
mkdir -p "$out"
chmod 1777 "$out"
echo "results: $out" >&2
# --init: matrix.py kills whole process groups and somebody has to reap them
exec docker run --rm --init --network none --shm-size 1g --memory "${A11Y_PROBE_MEMORY:-6g}" \
    ${A11Y_PROBE_CPUS:+--cpuset-cpus "$A11Y_PROBE_CPUS"} \
    -e A11Y_PROBE_CONTAINER=1 -e LANG=en_US.UTF-8 \
    -v "$here:/probe:ro" -v "$out:/out" "${A11Y_PROBE_IMAGE:-whispernib-a11y-probe}" \
    dbus-run-session -- bash -c '
        export DISPLAY=:7 XDG_RUNTIME_DIR=/tmp/run GDK_BACKEND=x11 QT_QPA_PLATFORM=xcb
        export GSK_RENDERER=cairo GDK_DISABLE=gl,vulkan     # GTK 4 finds no GPU here
        mkdir -pm 700 "$XDG_RUNTIME_DIR"
        Xvfb :7 -screen 0 1280x900x24 >/dev/null 2>&1 &
        for _ in $(seq 100); do xdotool getdisplaygeometry >/dev/null 2>&1 && break; sleep 0.1; done
        openbox >/dev/null 2>&1 &
        exec python3 -B /probe/matrix.py --out /out/results.jsonl --shots /out "$@"
    ' matrix "$@"
