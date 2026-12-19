#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Inside the container (tools/gnome-test/run.sh starts it): a GNOME session of its own.
#
#   session.sh start     a system bus with a mock logind (python-dbusmock), a session bus,
#                        gnome-shell --headless --wayland with one virtual monitor; returns when
#                        the shell answers on the bus
#   session.sh env       the environment lines to source for a client of that session
#
# Nothing here reaches outside the container: both buses and the Wayland socket live under
# $XDG_RUNTIME_DIR, and the container runs without a network. gnome-shell runs with
# --unsafe-mode so that org.gnome.Shell.Eval answers (screenshots, the lock screen, the focus).
set -euo pipefail

run=/tmp/xdg
logs=${GNOME_TEST_LOGS:-/tmp/logs}

environment() {
    cat <<EOF
export XDG_RUNTIME_DIR=$run
export XDG_CURRENT_DESKTOP=GNOME
export XDG_SESSION_TYPE=wayland
export XDG_SESSION_DESKTOP=gnome
export XDG_SESSION_ID=auto
export WAYLAND_DISPLAY=wayland-0
export DISPLAY=:0
export DBUS_SESSION_BUS_ADDRESS=unix:path=$run/bus
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=$run/system_bus_socket
export LANG=${LANG:-C.UTF-8}
EOF
    # what mutter tells the session for XWayland (a real session gets it from gnome-session)
    local auth
    for auth in "$run"/.mutter-Xwaylandauth.*; do
        [ -e "$auth" ] && echo "export XAUTHORITY=$auth"
    done
    return 0
}

case "${1:-}" in
    env) environment; exit 0 ;;
    start) ;;
    *) sed -n '5,12p' "$0" >&2; exit 2 ;;
esac

# a new login: what a reboot clears (after `docker restart` the old sockets would still be there)
rm -rf "$run" /tmp/.X11-unix/X* /tmp/.X*-lock
mkdir -p -m 700 "$run"
mkdir -p "$logs"
eval "$(environment)"

# The shell asks logind for its session (lock screen, idle); without one it does not start.
dbus-daemon --session --fork --address="$DBUS_SYSTEM_BUS_ADDRESS" --nopidfile
python3 -m dbusmock --system --template logind > "$logs/logind.log" 2>&1 &
until gdbus introspect --system -d org.freedesktop.login1 -o /org/freedesktop/login1 >/dev/null 2>&1; do
    sleep 0.1
done
mock() { gdbus call --system -d org.freedesktop.login1 -o /org/freedesktop/login1 -m "org.freedesktop.DBus.Mock.$1" "${@:2}" > /dev/null; }
mock AddSeat seat0
# Real logind answers /org/freedesktop/login1/session/auto with the caller's own session, which is
# how the program asks for LockedHint (session_lock.py); the mock has no such lookup, so the one
# session is named `auto` and the shell is told that id: both then read and write one object.
mock AddSession "$XDG_SESSION_ID" seat0 "$(id -u)" "$(id -un)" true
gdbus call --system -d org.freedesktop.login1 -o "/org/freedesktop/login1/session/$XDG_SESSION_ID" \
    -m org.freedesktop.DBus.Mock.UpdateProperties org.freedesktop.login1.Session \
    "{'Type': <'wayland'>, 'Display': <''>}" > /dev/null
# GDM's version: misc/loginManager.js canLock() asks for it before the shell makes a lock screen
python3 -m dbusmock --system org.gnome.DisplayManager /org/gnome/DisplayManager/Manager \
    org.gnome.DisplayManager.Manager > "$logs/gdm.log" 2>&1 &
until gdbus introspect --system -d org.gnome.DisplayManager -o /org/gnome/DisplayManager/Manager \
        >/dev/null 2>&1; do
    sleep 0.1
done
gdbus call --system -d org.gnome.DisplayManager -o /org/gnome/DisplayManager/Manager \
    -m org.freedesktop.DBus.Mock.AddProperty org.gnome.DisplayManager.Manager Version "<'51.0'>" \
    > /dev/null

dbus-daemon --session --fork --address="$DBUS_SESSION_BUS_ADDRESS" --nopidfile
# a pointer that starts at 0,0 would open the overview; no screen blanking or idle lock
gsettings set org.gnome.desktop.interface enable-hot-corners false
gsettings set org.gnome.desktop.session idle-delay 0
gsettings set org.gnome.desktop.screensaver lock-enabled false
gnome-shell --headless --wayland --unsafe-mode --virtual-monitor 1280x800 \
    > "$logs/gnome-shell.log" 2>&1 &
for _ in $(seq 300); do
    if gdbus call --session -d org.gnome.Shell -o /org/gnome/Shell \
            -m org.gnome.Shell.Eval 'Main.layoutManager._startingUp' 2>/dev/null \
            | grep -q "(true, 'false')"; then
        # it starts in the overview, as a fresh login does
        gdbus call --session -d org.gnome.Shell -o /org/gnome/Shell -m org.gnome.Shell.Eval \
            'Main.overview.hide()' > /dev/null
        echo "gnome-shell ready"
        exit 0
    fi
    sleep 0.2
done
echo "gnome-shell did not start; see $logs/gnome-shell.log" >&2
exit 1
