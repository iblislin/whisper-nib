# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What stands in the place of a list while its rows are read for the first time (#373): nothing for
`LOADER_AFTER_MS`, because a loader that flashes is worse than none, then a loader with one line, and what
needs the rows is grey.

    waiting = ListWaiting(view, 'Loading the list…', greyed=(edit, button))
    waiting.begin()
    ...                     # fill the view
    waiting.end()

The view itself stays enabled and can be clicked into: it has no row that could be hit, and keeps the
keyboard for when they are there. An arrow key pressed meanwhile is kept, and pressed when the rows are there.
"""
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from whisperwriter.ui.widgets.loader import Loader

LOADER_AFTER_MS = 300
KEYS = (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Home, Qt.Key_End)


class ListWaiting(QObject):
    def __init__(self, view, text, greyed=()):
        super().__init__(view)
        self._view, self._text, self._greyed = view, text, tuple(greyed)
        self._on = False
        self._keys = []
        self._were_enabled = []
        self.loader = None              # built the first time it is needed, on most computers never
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(LOADER_AFTER_MS)
        self._timer.timeout.connect(self._show)
        view.installEventFilter(self)

    def is_on(self):
        return self._on

    def grey_too(self, *widgets):
        self._greyed += widgets

    def begin(self):
        if not self._on:
            self._on = True
            self._keys = []
            self._timer.start()

    def end(self):
        """The rows are there (or will not come): what was grey is as before, and the kept keys are pressed."""
        if not self._on:
            return
        self._on = False
        self._timer.stop()
        if self.loader is not None:
            self.loader.set_active(False)
        for widget in self._were_enabled:
            widget.setEnabled(True)
        self._were_enabled = []
        keys, self._keys = self._keys, []
        if self._view.isVisible():
            for key, modifiers in keys:
                QApplication.sendEvent(self._view, QKeyEvent(QEvent.KeyPress, key, modifiers))

    def _show(self):
        if self.loader is None:
            self.loader = Loader(self._view.viewport(), self._text)
        self.loader.set_active(True)
        self._were_enabled = [widget for widget in self._greyed if widget.isEnabled()]
        for widget in self._were_enabled:
            widget.setEnabled(False)

    def eventFilter(self, obj, event):      # noqa: N802
        if self._on and event.type() == QEvent.KeyPress and event.key() in KEYS:
            self._keys.append((event.key(), event.modifiers()))
            return True
        return False
