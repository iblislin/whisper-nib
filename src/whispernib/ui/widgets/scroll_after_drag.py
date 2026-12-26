# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Text dragged out of a text box does not make the window stand still on Windows (#360).

The fault is Qt's (6.12.1), a bare QPlainTextEdit has it too. The mouse move that begins a drag can be outside
the box already. `QPlainTextEdit::mouseMoveEvent` then starts the timer that scrolls while text is selected, but
only after the drag, when the button is up. Only a release or a move inside the box stops that timer, and none
comes. 0.1 s later it makes up a move "with the left button down", the box takes that for a second drag, and Qt
waits for a mouse move over our window before it hands a drag to Windows (`startDoDragDrop` in
qwindowsdrag.cpp). The mouse is over the other program, so the window stands still until it comes back.
Measured on Windows: 5 of 5 drags that left the box with the first move, 0 of 5 that did not.

So before the box gets that timer with the button up, it is told that the button came up. This is a filter for the
timer and not a `mouseMoveEvent` in Python: that one would hold Python's lock for as long as the drag lasts
(pyside-pitfalls.md, rule 11). The made-up move itself is a direct call that no filter sees.
"""
import sys

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QCursor, QMouseEvent
from PySide6.QtWidgets import QPlainTextEdit

VK_LBUTTON, VK_RBUTTON, SM_SWAPBUTTON = 0x01, 0x02, 23


def _left_is_down():
    """What the mouse itself says now, not what the last event said."""
    import ctypes
    user32 = ctypes.windll.user32
    button = VK_RBUTTON if user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
    return bool(user32.GetAsyncKeyState(button) & 0x8000)


class _StopTheScrolling(QObject):
    def eventFilter(self, box, event):
        if event.type() == QEvent.Timer and not _left_is_down():
            # Stops the timer. No button is named: a release of the left one would also move the text cursor.
            place = QPointF(QCursor.pos())
            QPlainTextEdit.mouseReleaseEvent(box, QMouseEvent(
                QEvent.MouseButtonRelease, QPointF(box.viewport().mapFromGlobal(place)), place,
                Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        return False


def stop_scrolling_after_a_drag(box):
    """For a QPlainTextEdit; nothing to do outside Windows."""
    if sys.platform == 'win32':
        box.installEventFilter(_StopTheScrolling(box))
