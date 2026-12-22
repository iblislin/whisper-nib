#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# A headless desktop session with XWayland inside the container of nested/Dockerfile (#236):
#
#   docker build -t whispernib-wayland-windows tools/wayland-probe/nested
#   docker run -d --rm --network none --name NAME -v "$PWD:/src:ro" whispernib-wayland-windows \
#       sleep infinity
#   docker exec NAME /src/tools/wayland-probe/nested/session.sh DESKTOP start
#   docker exec NAME /src/tools/wayland-probe/nested/session.sh DESKTOP COMMAND...
#
# DESKTOP is sway, weston, kde (kwin_wayland --virtual) or gnome (tools/gnome-test/session.sh).
# COMMAND:
#   run PROGRAM ARGS...   a program of that session
#   key                   press and release K, as a keyboard of the compositor
#   click X Y             a left click there (not weston)
#   windows               the windows the compositor manages: title, place, focus, wayland or x11
#   shot FILE             a screenshot (sway, gnome)
#
# One session for each container. Nothing here reaches outside it.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
desktop=${1:?which desktop}
command=${2:?which command}
shift 2
logs=/tmp/logs
mkdir -p "$logs"

if [ "$desktop" = gnome ]; then
    gnome="$here/../../gnome-test"
    if [ "$command" = start ]; then exec "$gnome/session.sh" start; fi
    eval "$("$gnome/session.sh" env)"
else
    export XDG_RUNTIME_DIR=/tmp/xdg XDG_SESSION_TYPE=wayland WAYLAND_DISPLAY=wayland-1 DISPLAY=:0
    export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus SWAYSOCK=$XDG_RUNTIME_DIR/sway
    case "$desktop" in
        kde) export XDG_CURRENT_DESKTOP=KDE ;;
        *) export XDG_CURRENT_DESKTOP="$desktop" ;;
    esac
fi

start() {
    mkdir -p -m 700 "$XDG_RUNTIME_DIR"
    dbus-daemon --session --fork --address="$DBUS_SESSION_BUS_ADDRESS" --nopidfile
    case "$desktop" in
        sway)
            printf '%s\n' 'output HEADLESS-1 resolution 1280x800' 'xwayland force' \
                'focus_follows_mouse no' 'for_window [title="probe"] floating enable' \
                > /tmp/sway.conf
            # sway picks its own display number, the first free one: wayland-1 and :0 here
            WAYLAND_DISPLAY='' DISPLAY='' WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 \
                WLR_RENDERER=pixman nohup sway -c /tmp/sway.conf > "$logs/sway.log" 2>&1 &
            ;;
        weston)
            nohup weston --backend=headless --renderer=pixman --width=1280 --height=800 \
                --xwayland --socket="$WAYLAND_DISPLAY" > "$logs/weston.log" 2>&1 &
            ;;
        kde)
            # without the permission checks a client may be the keyboard (fake-input)
            KWIN_WAYLAND_NO_PERMISSION_CHECKS=1 QT_LOGGING_RULES='js.debug=true;kwin_scripting.debug=true' \
                QT_FORCE_STDERR_LOGGING=1 \
                nohup kwin_wayland --virtual --width 1280 --height 800 --xwayland \
                --socket "$WAYLAND_DISPLAY" > "$logs/kde.log" 2>&1 &
            ;;
        *) echo "unknown desktop $desktop" >&2; exit 2 ;;
    esac
    for _ in $(seq 300); do
        if [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ] && [ -S /tmp/.X11-unix/X0 ]; then
            echo "$desktop ready"
            return
        fi
        sleep 0.1
    done
    echo "$desktop did not start; see $logs/$desktop.log" >&2
    exit 1
}

case "$command" in
    start) start ;;
    run) exec "$@" ;;
    key)
        case "$desktop" in
            gnome) "$gnome/shell.sh" key k ;;
            *) exec /opt/venv/bin/python "$here/fake_input.py" key ;;
        esac
        ;;
    click)
        case "$desktop" in
            gnome) "$gnome/shell.sh" click "$1" "$2" ;;
            *) exec /opt/venv/bin/python "$here/fake_input.py" click "$1" "$2" ;;
        esac
        ;;
    windows)
        case "$desktop" in
            gnome) "$gnome/shell.sh" eval "global.get_window_actors().map(a => a.meta_window)
                .map(w => { const r = w.get_frame_rect(); return w.get_title() + ' ' + r.x + ','
                + r.y + ' ' + (w.get_client_type() == 0 ? 'wayland' : 'x11')
                + (w.is_above() ? ' above' : '') + (w.has_focus() ? ' FOCUS' : ''); })
                .join('; ')" ;;
            sway)
                swaymsg -t get_tree | python3 -c '
import json, sys
def walk(node):
    if node.get("pid"):
        r = node["rect"]
        kind = "wayland" if node.get("shell") == "xdg_shell" else "x11"
        print(node["name"], str(r["x"]) + "," + str(r["y"]), kind, "FOCUS" * node["focused"])
    for child in node["nodes"] + node["floating_nodes"]:
        walk(child)
walk(json.load(sys.stdin))'
                ;;
            kde)
                script=$(mktemp --suffix=.js)
                cat > "$script" <<'EOF'
for (const w of workspace.windowList())
    print("PROBE", w.caption, w.frameGeometry.x + "," + w.frameGeometry.y,
          w.managed ? "" : "unmanaged", w.keepAbove ? "above" : "", w.active ? "FOCUS" : "");
EOF
                before=$(wc -l < "$logs/kde.log")
                number=$(gdbus call --session -d org.kde.KWin -o /Scripting \
                    -m org.kde.kwin.Scripting.loadScript "$script" "$script" | tr -dc 0-9)
                gdbus call --session -d org.kde.KWin -o "/Scripting/Script$number" \
                    -m org.kde.kwin.Script.run > /dev/null
                sleep 0.3
                tail -n "+$((before + 1))" "$logs/kde.log" | sed -n 's/.*PROBE //p'
                ;;
            *) echo "no window list on $desktop" >&2; exit 2 ;;
        esac
        ;;
    shot)
        case "$desktop" in
            gnome) "$gnome/shell.sh" shot "$1" ;;
            sway) grim "$1" ;;
            *) echo "no screenshot on $desktop" >&2; exit 2 ;;
        esac
        ;;
    *) sed -n '5,20p' "$0" >&2; exit 2 ;;
esac
