#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# A headless GNOME on Wayland in a container, with the program of this checkout in it (#49 steps
# 6-7: the RemoteDesktop portal's paste and its restore token, docs/wayland-design.md).
#
#   tools/gnome-test/run.sh up [--pip-index URL] [--name NAME]   build the image, start the
#                                container, its GNOME session, the fake API server and the program
#   tools/gnome-test/run.sh in [--name NAME] -- COMMAND...       run COMMAND in that session
#   tools/gnome-test/run.sh down [--name NAME]                   remove the container
#
# Inside, as the user `tester` (no root, no --privileged, no network): session.sh (buses, mock
# logind, gnome-shell --headless --wayland), app.sh (the program in API mode, a recording as the
# microphone), a11y.py (presses buttons of the desktop's dialog and of the program through
# AT-SPI), shell.sh (screenshots, clicks, focus, the lock screen through org.gnome.Shell.Eval),
# tools/wayland-probe/target.py (a GTK 4 window whose text is written to a file). The checkout is
# mounted read-only at /src; logs and screenshots are in /tmp/logs in the container.
#
# What a container does not have, and what therefore stays for a virtual machine: a real logind
# (the lock screen is gnome-shell's own, driven by Eval), GDM and a password, a reboot, a GPU,
# real keyboards and pointers (keys arrive through the portal, clicks through a virtual pointer of
# the shell).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
IMAGE=whispernib-gnome-test:fedora45
name=whispernib-gnome-test pip_index=''
command=${1:-}
shift || true
while [ $# -gt 0 ]; do
    case "$1" in
        --name) name="$2"; shift 2 ;;
        --pip-index) pip_index="$2"; shift 2 ;;
        --) shift; break ;;
        *) sed -n '8,13p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
    esac
done

case "$command" in
    up)
        docker build --quiet --tag "$IMAGE" --build-context appimage="$REPO/packaging/linux" \
            --build-arg PIP_INDEX_URL="$pip_index" "$HERE" > /dev/null
        docker rm -f "$name" > /dev/null 2>&1 || true
        # --init: a program that was stopped must be gone, not a zombie `app.sh stop` waits for
        docker run -d --init --name "$name" --network none --user tester \
            -v "$REPO:/src:ro" "$IMAGE" sleep infinity > /dev/null
        docker exec "$name" /src/tools/gnome-test/session.sh start
        docker exec "$name" /src/tools/gnome-test/app.sh setup
        docker exec "$name" /src/tools/gnome-test/app.sh start
        echo "up: docker exec $name ... ; logs in $name:/tmp/logs"
        ;;
    in)
        exec docker exec -i "$name" bash -c 'eval "$(/src/tools/gnome-test/session.sh env)"; "$@"' \
            bash "$@"
        ;;
    down)
        docker rm -f "$name" > /dev/null
        ;;
    *) sed -n '8,13p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
