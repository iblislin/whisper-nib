#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The correction window (#258) under real X11 window managers, in a container: is it floated, does
# it have the keyboard, does it open at the pointer at its default size each time, does its content
# follow a size the window manager gives it. With --view (#254) the view that places the status label
# instead: is it where it belongs, above other windows, does it follow a drag and the keys, does it
# leave nothing behind.
#
#   tools/wm-test/run.sh [--shots DIR] [--view] [awesome|awesome-free|i3|openbox ...]    # default: all
#
# awesome-free is awesome told not to obey size hints (`size_hints_honor = false`).
#
#   tools/wm-test/run.sh --label [--shots DIR] [awesome|i3|i3-click|openbox|openbox-follow ...]
#
# The small label of a window's recording (#376) instead: does another program keep the keyboard while it
# appears, glides and lies under the pointer, with the focus that follows the mouse and with a click.
#
#   tools/wm-test/run.sh --summon [--shots DIR] [awesome|i3|openbox ...]
#
# Win+Q while the correction window is open on another virtual desktop or another monitor (#564): two
# monitors (Xorg with its dummy driver), awesome with 50 tags on each. Each step prints what Qt and the X
# server say about the window. At the end 60 random presses and changes of place; WM_TEST_SEED: another row.
#
# Needs docker. The source is mounted read-only; the container has no network and is removed after
# the run. It uses synthetic sentences only. Exit 0 when every check of every manager passed.
# WM_TEST_PREFIX: put before the command in the container, e.g. 'nice -n 19 taskset -c 20-31'.
set -euo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd -P)
repo=$(cd "$here/../.." && pwd -P)
shots= script=check.py size=1600x1200
if [ "${1:-}" = --label ]; then
    script=check_label.py size=3200x1200        # the labels are told that it is two
    shift
elif [ "${1:-}" = --summon ]; then
    script=check_summon.py
    shift
fi
if [ "${1:-}" = --shots ]; then
    shots=$(readlink -f "$2")
    mkdir -p "$shots"
    shift 2
fi
view=
if [ "${1:-}" = --view ]; then
    view=--view
    shift
fi
if [ $# -eq 0 ]; then
    case $script in
        check.py) set -- awesome awesome-free i3 openbox ;;
        check_summon.py) set -- awesome i3 openbox ;;
        *) set -- awesome i3 i3-click openbox openbox-follow ;;
    esac
fi

context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
cp "$here/Dockerfile" "$context/"
# the versions of the lock file, so the window is built from what the program ships with
python3 - "$repo/poetry.lock" > "$context/requirements.txt" <<'EOF'
import sys
import tomllib
wanted = {'pyside6-essentials', 'shiboken6', 'fomantic-qt', 'numpy', 'pydantic', 'pydantic-core',
          'annotated-types', 'typing-extensions', 'typing-inspection', 'pyyaml', 'pynput', 'six',
          'python-xlib', 'pyperclip', 'soundfile', 'cffi', 'pycparser',
          'httpx', 'httpcore', 'h11', 'anyio', 'certifi', 'idna'}
with open(sys.argv[1], 'rb') as f:
    packages = tomllib.load(f)['package']
seen = set()
for package in packages:        # the first of a name is the one for this project's Python
    name = package['name'].lower()
    if name in wanted and name not in seen:
        seen.add(name)
        print(f"{package['name']}=={package['version']}")
EOF
# WM_TEST_BASE, PIP_INDEX_URL: a registry and a package index near the machine
docker build -q -t whisper-nib-wm-test ${WM_TEST_BASE:+--build-arg BASE="$WM_TEST_BASE"} \
    ${PIP_INDEX_URL:+--build-arg PIP_INDEX_URL="$PIP_INDEX_URL"} "$context" >/dev/null

# the message bus wants a name for the user it runs as, whom /etc/passwd does not know on every machine
echo "user:x:$(id -u):$(id -g)::/tmp:/bin/sh" > "$context/passwd"
chmod 644 "$context/passwd"
failed=0
server=(xvfb-run -a -s "-screen 0 ${size}x24")
if [ $script = check_summon.py ]; then server=(); fi       # it starts its own X server
for manager in "$@"; do
    # shellcheck disable=SC2086  # WM_TEST_PREFIX is several words
    docker run --init --rm --network none --user "$(id -u):$(id -g)" -e HOME=/tmp -e WM_TEST_SEED \
        -v "$context/passwd:/etc/passwd:ro" -v "$repo:/src:ro" ${shots:+-v "$shots:/shots"} whisper-nib-wm-test \
        ${WM_TEST_PREFIX:-} dbus-run-session -- "${server[@]}" \
        python -B "/src/tools/wm-test/$script" "$manager" ${view:+--view} ${shots:+--shots /shots} || failed=1
done
exit $failed
