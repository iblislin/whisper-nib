#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A window to paste into, whose text can be read back (issue #49).

    GDK_BACKEND=wayland target.py OUT.txt       a native Wayland window (GTK 4)
    GDK_BACKEND=x11     target.py OUT.txt       the same through XWayland
    target.py OUT.txt 0,2                       busy for so many seconds when Insert comes, each time one
                                                of them, the last for all later ones; `never`: no paste

OUT.txt always holds the window's text. OUT.txt.keys gets one line per key event and focus change,
so a modifier that stays down or an input method that swallows keys can be seen.
"""
import sys
import time
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gdk, Gtk  # noqa: E402


def main():
    out = Path(sys.argv[1])
    out.write_text('')
    keys = open(f'{out}.keys', 'w', buffering=1)
    hold = sys.argv[2] if len(sys.argv) > 2 else None
    if hold not in (None, 'never'):
        hold = [float(seconds) for seconds in hold.split(',')]

    def log(*words):
        print(f'{time.time():.3f}', *words, file=keys)

    def busy(value):
        """The program is busy when the paste key comes, or never pastes."""
        if value != Gdk.KEY_Insert:
            return False
        if hold == 'never':
            return True
        seconds = hold.pop(0) if len(hold) > 1 else hold[0]
        time.sleep(seconds)
        log('busy', seconds)
        return False

    def activate(app):
        backend = type(Gdk.Display.get_default()).__name__
        window = Gtk.ApplicationWindow(application=app, title=f'target {backend}',
                                       default_width=700, default_height=300)
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=12, left_margin=12)
        log('backend', backend)

        def changed(buffer):
            text = buffer.get_text(*buffer.get_bounds(), True)
            out.write_text(text)
            log('text', repr(text[-40:]))

        view.get_buffer().connect('changed', changed)
        for signal in ('key-pressed', 'key-released'):
            controller = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            controller.connect(signal, lambda _c, value, code, state, s=signal:
                               log(s, Gdk.keyval_name(value), code, int(state)) or False)
            if signal == 'key-pressed' and hold is not None:
                controller.connect(signal, lambda _c, value, _code, _state: busy(value))
            view.add_controller(controller)
        window.connect('notify::is-active', lambda w, _p: log('active', w.is_active()))
        window.set_child(Gtk.ScrolledWindow(child=view))
        window.present()
        view.grab_focus()

    app = Gtk.Application(application_id=None)
    app.connect('activate', activate)
    app.run([])


if __name__ == '__main__':
    main()
