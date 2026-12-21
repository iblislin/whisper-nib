# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ActionRowLayout`: a field's control and the action buttons beside it (「Preview」), in one row
while they fit, and with the buttons on a line of their own under the control, left-aligned,
when they do not (#56; the same fall-back to a stack that `RowLayout` gives side-by-side
fields). The decision is made from the width the layout is given, never from a language or a
setting: the row never asks for more than the control or the buttons alone, so a page is never
forced wider than its viewport, and the height depends on the width (`heightForWidth`).
"""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout


class ActionRowLayout(QLayout):
    """Two items: the control's holder, then the buttons' holder. `gap` is the space between
    the control and the buttons in one row, `line_gap` the space between the two lines when
    wrapped. `stretch`: the control takes all the width the buttons leave (a dropdown); else it
    keeps its size hint and the buttons follow it directly."""

    def __init__(self, parent=None, gap=0, line_gap=0, stretch=True):
        super().__init__(parent)
        self._items = []
        self._gap = gap
        self._line_gap = line_gap
        self._stretch = stretch
        self.setContentsMargins(0, 0, 0, 0)

    # QLayout interface ---------------------------------------------------------------------
    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    # arrangement ---------------------------------------------------------------------------
    @staticmethod
    def _height(item, width):
        return item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()

    def one_row(self, width):
        """Do the control (at its minimum) and the buttons fit one row `width` wide?"""
        if len(self._items) < 2:
            return True
        control, buttons = self._items
        return control.minimumSize().width() + self._gap + buttons.sizeHint().width() <= width

    def _plan(self, width):
        """(control size, buttons size, buttons' offset, total height) for `width`."""
        if len(self._items) < 2:
            # the control alone (a field with no button yet): its height at this width
            height = self._height(self._items[0], width) if self._items else 0
            return QSize(width, height), QSize(0, 0), (0, 0), height
        control, buttons = self._items
        wanted = buttons.sizeHint()
        if self.one_row(width):
            room = width - self._gap - wanted.width()
            control_width = room if self._stretch else min(control.sizeHint().width(), room)
            row = max(self._height(control, control_width), wanted.height())
            return (QSize(control_width, row), wanted,
                    (control_width + self._gap, (row - wanted.height()) // 2), row)
        top = self._height(control, width)
        return (QSize(width, top), wanted, (0, top + self._line_gap),
                top + self._line_gap + wanted.height())

    def heightForWidth(self, width):
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        return self._plan(inner)[3] + margins.top() + margins.bottom()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        if not self._items:
            return
        control_size, buttons_size, (x, y), _total = self._plan(area.width())
        self._items[0].setGeometry(QRect(area.left(), area.top(), control_size.width(),
                                         control_size.height()))
        if len(self._items) > 1:
            self._items[1].setGeometry(QRect(area.left() + x, area.top() + y,
                                             buttons_size.width(), buttons_size.height()))

    def sizeHint(self):
        margins = self.contentsMargins()
        extra = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        if not self._items:
            return extra
        control = self._items[0].sizeHint()
        if len(self._items) < 2:
            return control + extra
        buttons = self._items[1].sizeHint()
        return QSize(control.width() + self._gap + buttons.width(),
                     max(control.height(), buttons.height())) + extra

    def minimumSize(self):
        """The wrapped form: the wider of the control's minimum and the buttons, so a narrow
        window is never forced wider by the row."""
        margins = self.contentsMargins()
        extra = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        if not self._items:
            return extra
        control = self._items[0].minimumSize()
        if len(self._items) < 2:
            return control + extra
        buttons = self._items[1].sizeHint()
        return QSize(max(control.width(), buttons.width()),
                     max(control.height(), buttons.height())) + extra
