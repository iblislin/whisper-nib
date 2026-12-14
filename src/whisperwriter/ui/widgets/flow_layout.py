# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`FlowLayout`: items left to right at their size hints, wrapping onto the next line when the
next one does not fit (CSS `display: flex; flex-wrap: wrap`). Its minimum size is the widest
single item, so a widget in it is never squeezed below its size hint -- the line breaks
instead -- and the height depends on the width (`heightForWidth`). Used for the keys of a
chord, which must never be clipped (0.2.1 #36).

`align_bottom=True` (the export toolbox, #122) puts the items of a line level at their BOTTOM
edges, like `align-items: flex-end`; by default they hang from the top of the line. Items of one
line differ in height whenever a font falls back for a script (a Chinese label is taller than a
Latin one), and then a control that must sit on the line of its neighbours' bottoms is lower
or higher by the difference.
"""
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout


class FlowLayout(QLayout):
    def __init__(self, parent=None, spacing=0, line_spacing=None, align_bottom=False):
        super().__init__(parent)
        self._align_bottom = align_bottom
        self._items = []
        self._gap = spacing
        self._line_gap = spacing if line_spacing is None else line_spacing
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

    def spacing(self):
        return self._gap

    def setSpacing(self, spacing):
        self._gap = spacing
        self.invalidate()

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    # arrangement ---------------------------------------------------------------------------
    def _shown(self):
        return [item for item in self._items if not item.isEmpty()]

    def _arrange(self, width, rect=None):
        """Place every item in lines no wider than `width`; returns the height used. With
        `rect`, also sets each item's geometry (the lines start at rect's top-left)."""
        lines = [[]]
        x = 0
        for item in self._shown():
            size = item.sizeHint()
            if lines[-1] and x + size.width() > width:
                lines.append([])
                x = 0
            lines[-1].append((item, size))
            x += size.width() + self._gap
        y = 0
        for number, line in enumerate(lines):
            line_height = max((size.height() for _item, size in line), default=0)
            if number:
                y += self._line_gap
            if rect is not None:
                x = 0
                for item, size in line:
                    top = y + (line_height - size.height() if self._align_bottom else 0)
                    item.setGeometry(QRect(QPoint(rect.left() + x, rect.top() + top), size))
                    x += size.width() + self._gap
            y += line_height
        return y

    def heightForWidth(self, width):
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        return self._arrange(inner) + margins.top() + margins.bottom()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        self._arrange(area.width(), area)

    def sizeHint(self):
        shown = self._shown()
        margins = self.contentsMargins()
        extra = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        if not shown:
            return extra
        sizes = [item.sizeHint() for item in shown]
        return QSize(sum(s.width() for s in sizes) + self._gap * (len(sizes) - 1),
                     max(s.height() for s in sizes)) + extra

    def minimumSize(self):
        shown = self._shown()
        margins = self.contentsMargins()
        extra = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        if not shown:
            return extra
        sizes = [item.sizeHint() for item in shown]
        return QSize(max(s.width() for s in sizes), max(s.height() for s in sizes)) + extra
