# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ShownWindows`: records every top-level widget that is shown while it is installed (#14).

A widget without a parent is a top-level window. Showing one, even for one frame, is a flash of
a window with a native title bar on Windows; the offscreen platform draws no frame, so only an
application-wide event filter on `QEvent.Show` can see it. A popup, a tooltip and a frameless
window (the error toast, the floating label, the correction popup) carry their own look and are
not recorded; the windows the test shows on purpose are passed as `allowed`.
"""
import collections

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

OWN_LOOK = (Qt.WindowType.Popup, Qt.WindowType.ToolTip)


class ShownWindows(QObject):
    def __init__(self, allowed=(), allowed_types=()):
        """`allowed`: window objects shown on purpose; `allowed_types`: classes of windows shown
        on purpose that may not exist yet when the recorder is installed."""
        super().__init__()
        self.allowed = list(allowed)
        self.allowed_types = tuple(allowed_types)
        self.seen = []

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
            if (not any(obj is a for a in self.allowed) and not isinstance(obj, self.allowed_types)
                    and not self.own_look(obj)):
                self.seen.append(self.describe(obj))
        return False

    @staticmethod
    def own_look(widget):
        return (widget.windowType() in OWN_LOOK
                or bool(widget.windowFlags() & Qt.WindowType.FramelessWindowHint))

    @staticmethod
    def describe(widget):
        return (f'{type(widget).__name__} {widget.width()}x{widget.height()}'
                f' parent={type(widget.parentWidget()).__name__}')

    def report(self):
        """What was shown, counted by class and size (a rebuilt table shows one per cell)."""
        counts = collections.Counter(self.seen)
        return '; '.join(f'{text} x{n}' for text, n in sorted(counts.items()))

    def install(self):
        QApplication.instance().installEventFilter(self)
        return self

    def remove(self):
        QApplication.instance().removeEventFilter(self)

    def __enter__(self):
        return self.install()

    def __exit__(self, *exc):
        self.remove()
