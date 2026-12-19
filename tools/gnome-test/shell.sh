#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Inside the container: ask the container's gnome-shell (started with --unsafe-mode) through
# org.gnome.Shell.Eval and its screenshot interface.
#
#   shell.sh eval JS          the value of JS
#   shell.sh shot FILE        a screenshot of the whole screen
#   shell.sh click X Y        a left click at X,Y through a virtual pointer of the shell, as a
#                             person's mouse would arrive
#   shell.sh key NAME         press and release one key (a Clutter key name: x, BackSpace) through
#                             a virtual keyboard of the shell: the control that the window in
#                             front takes keys at all
#   shell.sh windows          title=wayland|x11 and focus of every window
#   shell.sh focus TITLE      activate the first window whose title starts with TITLE
#   shell.sh indicator        whether the top bar's sharing indicator shows, and how many remote
#                             desktop sessions it counts
#   shell.sh end-sessions     end every remote desktop session, as the indicator's Stop does;
#                             prints how many there were
#   shell.sh lock|unlock     the lock screen, as logind's Lock / an unlock would; unlock drops
#                             the shield without a password (there is none in the container)
#   shell.sh locked           true|false: the lock screen is up
set -euo pipefail
eval "$(/src/tools/gnome-test/session.sh env)"

evaluate() {
    local reply
    reply=$(gdbus call --session -d org.gnome.Shell -o /org/gnome/Shell -m org.gnome.Shell.Eval "$1")
    case "$reply" in
        "(true, "*) reply=${reply#(true, \'}; reply=${reply%\')}; reply=${reply#\"}
                    printf '%s\n' "${reply%\"}" ;;
        *) echo "$reply" >&2; return 1 ;;
    esac
}

case "${1:-}" in
    eval) evaluate "$2" ;;
    shot)
        gdbus call --session -d org.gnome.Shell.Screenshot -o /org/gnome/Shell/Screenshot \
            -m org.gnome.Shell.Screenshot.Screenshot false false "$2" > /dev/null
        ;;
    click)
        evaluate "
const Clutter = imports.gi.Clutter;
const seat = global.stage.context.get_backend().get_default_seat();
global._gnomeTestPointer ??= seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
const d = global._gnomeTestPointer, t = () => Math.floor(GLib.get_monotonic_time());
d.notify_absolute_motion(t(), $2, $3);
d.notify_button(t(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
d.notify_button(t(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
'clicked'"
        ;;
    key)
        evaluate "
const Clutter = imports.gi.Clutter;
const seat = global.stage.context.get_backend().get_default_seat();
global._gnomeTestKeyboard ??= seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
const d = global._gnomeTestKeyboard, t = () => Math.floor(GLib.get_monotonic_time());
d.notify_keyval(t(), Clutter.KEY_$2, Clutter.KeyState.PRESSED);
d.notify_keyval(t(), Clutter.KEY_$2, Clutter.KeyState.RELEASED);
'typed'"
        ;;
    windows)
        evaluate "global.get_window_actors().map(a => a.meta_window).map(w =>
            w.get_title() + '=' + (w.get_client_type() == 0 ? 'wayland' : 'x11')
            + (w.has_focus() ? '*' : '')).join(';')"
        ;;
    focus)
        evaluate "const w = global.get_window_actors().map(a => a.meta_window)
            .find(w => (w.get_title() || '').startsWith('$2'));
            w ? (w.activate(global.get_current_time()), 'focused') : 'none'"
        ;;
    indicator)
        # ui/status/remoteAccess.js: the screen-sharing indicator collects the handles that are
        # not recording, i.e. remote desktop sessions; "visible open-sessions"
        evaluate "const i = Main.panel.statusArea.screenSharing;
            String(i.visible) + ' ' + String(i._handles.size)"
        ;;
    end-sessions)
        # what the shell's own "Stop" of the indicator does: MetaRemoteAccessHandle.stop()
        evaluate "const handles = [...Main.panel.statusArea.screenSharing._handles];
            handles.forEach(h => h.stop()); String(handles.length)"
        ;;
    lock) evaluate "Main.screenShield.lock(false); 'locking'" ;;
    unlock) evaluate "Main.screenShield.deactivate(false); 'unlocked'" ;;
    locked) evaluate "String(Main.screenShield.locked)" ;;
    *) sed -n '5,24p' "$0" >&2; exit 2 ;;
esac
