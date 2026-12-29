# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui checkbox`: fomantic-qt's `Checkbox` (a 17 px box with Fomantic's own check and dash), for a list or
a dialog that ticks entries (#460). A setting is a switch instead (`toggle.py`).

The look, the states and the keys are the library's, with one difference that `Toggle` has in part too:
Enter and Esc belong to the window (the default button of a dialog, the way out of it), as they did with
a QCheckBox. Space toggles.

`setCheckState(Qt.PartiallyChecked)` is the dash. A click then ticks the box, as in Fomantic. While
the signals of the box are blocked, use `setCheckState` and not `setChecked`: only that one restyles the
box without them.

`RowCheck` is the box of a long list, one in each row: a plain button that paints its box with the
library's `paint_checkbox()`, at rest (no fade). 2,000 of the library's own widgets took 0.32 s to build,
2,000 QCheckBoxes 0.05 s (2026-12-27). It is as large as the library's widget without a text, with the
box at its left. It has no text: give it an accessible name.
"""
import functools

from fomantic_qt.checkbox import Checkbox as FomanticCheckbox
from fomantic_qt.checkbox import checkbox_size, paint_checkbox
from fomantic_qt.config import root_px
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QAbstractButton

__all__ = ['Checkbox', 'RowCheck']


class Checkbox(FomanticCheckbox):
    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            event.ignore()
            return
        super().keyPressEvent(event)


@functools.lru_cache(maxsize=8)
def _size(_root):
    """The size of the library's widget without a text: the box, and the padding where a label would be."""
    box = FomanticCheckbox()
    size = box.sizeHint()
    box.deleteLater()
    return size


class RowCheck(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)      # a repaint when the pointer comes and goes
        # fixed, and no sizeHint() of ours: a table asks for it four times for each row
        self.setFixedSize(_size(root_px()))

    def interaction(self):
        """The state in the library's words, the first that holds (`Checkbox.interaction`)."""
        if not self.isEnabled():
            return 'disabled'
        if self.hasFocus():
            return 'focus'
        if self.isDown():
            return 'active'
        return 'hover' if self.underMouse() else 'default'

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        paint_checkbox(painter, QRectF(QPointF(), checkbox_size()), self.isChecked(), self.interaction())
        painter.end()
