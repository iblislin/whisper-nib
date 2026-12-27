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

`RowCheck` is the box of a long list, one in each row: a plain button that shows pictures of the library's
box. 2,000 of the library's own took 0.32 s to build, 2,000 QCheckBoxes 0.05 s (2026-12-27). It has no text:
give it an accessible name. When the library has a function that paints its box (fomantic-qt #102), `_picture`
and `_Model` go.
"""
import functools

from fomantic_qt.checkbox import Checkbox as FomanticCheckbox
from fomantic_qt.config import root_px
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QPainter, QRegion
from PySide6.QtWidgets import QAbstractButton, QWidget

__all__ = ['Checkbox', 'RowCheck']


class Checkbox(FomanticCheckbox):
    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            event.ignore()
            return
        super().keyPressEvent(event)


class _Model(FomanticCheckbox):
    """The library's box in a state that nobody brought about with a mouse or a key."""

    shown = 'default'

    def interaction(self):
        return self.shown


@functools.lru_cache(maxsize=64)
def _picture(ticked, interaction, _root, ratio):
    model = _Model()
    model.shown = interaction
    model.setChecked(ticked)
    for track in model.tracks():
        track.jump(track.end)           # at rest: no fade from the state it was built in
    model.resize(model.sizeHint())
    picture = QImage(model.size() * ratio, QImage.Format.Format_ARGB32_Premultiplied)
    picture.setDevicePixelRatio(ratio)
    picture.fill(Qt.GlobalColor.transparent)
    model.render(picture, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    model.deleteLater()
    return picture


class RowCheck(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)      # a repaint when the pointer comes and goes
        # fixed, and no sizeHint() of ours: a table asks for it four times for each row
        self.setFixedSize(_picture(False, 'default', root_px(), 1.0).size())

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
        painter.drawImage(0, 0, _picture(self.isChecked(), self.interaction(), root_px(),
                                         self.devicePixelRatioF()))
        painter.end()
