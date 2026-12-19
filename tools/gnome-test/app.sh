#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Inside the container, in the session of session.sh: the program from the mounted checkout.
#
#   app.sh setup         copy the checkout to ~/app, write its config (API mode against fake_api.py,
#                        press_to_toggle), a recording as the microphone (ALSA's file plugin), and
#                        start fake_api.py
#   app.sh start         start the program (log: $GNOME_TEST_LOGS/app.log, appended)
#   app.sh stop          end it, the way the window manager closes it (SIGTERM), and wait
#   app.sh record CMD    `whispernib --record toggle|start|stop`
#   app.sh say TEXT [S]  what the next dictation is recognised as, answered after S seconds
#                        (the recording itself ends at once: see fake_api.py)
#
# The program's data folder (the token file) is ~/.config/WhisperNib or ~/.config/WhisperWriter,
# whichever the program picks (app_paths.user_data_dir).
set -euo pipefail

logs=${GNOME_TEST_LOGS:-/tmp/logs}
app=$HOME/app
port=8765
eval "$(/src/tools/gnome-test/session.sh env)"
export WHISPERNIB_VENV=/opt/venv
# Qt answers AT-SPI (a11y.py presses the program's buttons as it does the desktop's)
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
# The windows through XWayland, as packaging/linux/AppRun does in a Wayland session (what users
# run); GNOME_TEST_QT=wayland for Qt's own Wayland plugin, as bin/whispernib alone would.
export QT_QPA_PLATFORM=${GNOME_TEST_QT:-xcb}

case "${1:-}" in
    setup)
        mkdir -p "$logs" "$app"
        # the checkout without its history; read-only mount, so the config goes into a copy
        tar -C /src --exclude=.git --exclude=__pycache__ -cf - . | tar -C "$app" -xf -
        python3 - "$app" <<'EOF'
import re, sys
app = sys.argv[1]
text = open(f'{app}/config.zh-TW.yaml', encoding='utf-8').read()
for old, new in (('use_api: false', 'use_api: true'),
                 ('base_url: null', 'base_url: http://127.0.0.1:8765/v1'),
                 ('recording_mode: hold_to_record', 'recording_mode: press_to_toggle')):
    assert old in text, old
    text = text.replace(old, new, 1)
open(f'{app}/src/config.yaml', 'w', encoding='utf-8').write(text)
EOF
        # 3 s of a quiet tone, then silence; the recording is what the fake server is sent
        python3 - "$HOME/mic.raw" <<'EOF'
import math, struct, sys
samples = [int(800 * math.sin(2 * math.pi * 220 * i / 16000)) for i in range(16000 * 3)]
open(sys.argv[1], 'wb').write(struct.pack(f'<{len(samples)}h', *samples) + bytes(16000 * 2 * 600))
EOF
        cat > "$HOME/.asoundrc" <<EOF
pcm.!default { type plug slave.pcm "recording" }
pcm.recording { type file slave.pcm "null" file "/dev/null" infile "$HOME/mic.raw" format "raw" }
EOF
        printf '%s' '第一行，中文。' > "$HOME/say.txt"
        nohup /opt/venv/bin/python /src/tools/gnome-test/fake_api.py "$port" "$HOME/say.txt" \
            >> "$logs/fake_api.log" 2>&1 &
        echo "set up in $app"
        ;;
    start)
        cd "$app"
        nohup "$app/bin/whispernib" >> "$logs/app.log" 2>&1 &
        echo $! > "$HOME/app.pid"
        ;;
    stop)
        pid=$(cat "$HOME/app.pid")
        # the launcher execs Python, so the pid is the program's
        kill -TERM "$pid" 2>/dev/null || true
        for _ in $(seq 100); do kill -0 "$pid" 2>/dev/null || exit 0; sleep 0.1; done
        echo "still running after 10 s" >&2
        exit 1
        ;;
    record)
        "$app/bin/whispernib" --record "$2"
        ;;
    say)
        printf '%s' "$2" > "$HOME/say.txt"
        printf '%s' "${3:-0}" > "$HOME/say.txt.delay"
        ;;
    *) sed -n '5,15p' "$0" >&2; exit 2 ;;
esac
