# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`detach(widget)`: take a widget out of its parent without it ever being shown as a window (#114).

`setParent(None)` makes a widget a top-level widget. A widget that a layout has just been given
(`addWidget`) is shown by a queued call (`_q_showIfNotHidden`) when the event loop next runs; when
it is detached before that, the call finds a top-level widget that was not hidden on purpose and
shows it: a window of its own, with a native title bar on Windows, for a frame (#14, one per
cell of a rebuilt table). Hiding the widget first marks it as hidden on purpose, so that call
leaves it alone.

Use this wherever a widget is removed, and never `setParent(None)` on a widget directly
(`tests/test_detached_widgets_show_no_window.py` scans `src/` for it). A widget that is detached to
be shown again (put into a layout again) must be `show()`n by its new owner when it is not added to
a visible one.
"""
from PySide6.QtWidgets import QWidget


def detach(obj, delete=False):
    """Hide `obj` (when it is a widget), then give it no parent; `delete=True` also schedules its
    deletion (`deleteLater`). A QObject that is not a widget has nothing to hide."""
    if isinstance(obj, QWidget):
        obj.hide()
    obj.setParent(None)
    if delete:
        obj.deleteLater()
