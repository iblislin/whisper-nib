#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#85 spike: a window with one focused field. target.py gtk3|gtk4|qt text|password"""
import sys

toolkit, kind = sys.argv[1:]
if toolkit == 'qt':
    from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit
    app = QApplication(sys.argv[:1])
    widget = QPlainTextEdit() if kind == 'text' else QLineEdit()
    if kind == 'password':
        widget.setEchoMode(QLineEdit.EchoMode.Password)
    widget.setWindowTitle('a11y-probe target')
    widget.resize(600, 300)
    widget.show()
    sys.exit(app.exec())

import gi  # noqa: E402
gi.require_version('Gtk', '3.0' if toolkit == 'gtk3' else '4.0')
from gi.repository import GLib, Gtk  # noqa: E402

if toolkit == 'gtk3':
    Gtk.init([])
window = Gtk.Window(title='a11y-probe target', default_width=600, default_height=300)
if kind == 'text':
    widget = Gtk.TextView()
elif toolkit == 'gtk3':
    widget = Gtk.Entry(visibility=False)
else:
    widget = Gtk.PasswordEntry()
if toolkit == 'gtk3':
    window.add(widget)
    window.show_all()
else:
    window.set_child(widget)
    window.present()
widget.grab_focus()
GLib.MainLoop().run()
