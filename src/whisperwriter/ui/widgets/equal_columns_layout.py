# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`EqualColumnsLayout`: the items in equal columns that use the WHOLE width (CSS `display: grid;
grid-template-columns: repeat(n, 1fr)`), as many columns as the width allows. With N items the
column counts tried are N's divisors from N down to 1 (four items: 4, then 2 x 2, then one
column), so the rows are always full and nothing is left alone on the last line; a column count
is allowed while every column can be as wide as the widest item's MINIMUM width. The height
depends on the width (`heightForWidth`), and the minimum size is one column, so a page holding it
is never forced wider than its widest item (the statistics of the correction page, #105).
"""
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout


class EqualColumnsLayout(QLayout):
    def __init__(self, parent=None, spacing=0, line_spacing=None):
        super().__init__(parent)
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
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    # arrangement ---------------------------------------------------------------------------
    def _shown(self):
        return [item for item in self._items if not item.isEmpty()]

    def column_width(self):
        """What each column needs: the widest item's minimum width."""
        return max((item.minimumSize().width() for item in self._shown()), default=0)

    def columns_for(self, width):
        """How many columns fit `width` (the inner width): the largest divisor of the item count
        whose columns are each at least `column_width()` wide."""
        count = len(self._shown())
        need = self.column_width()
        for columns in sorted((n for n in range(1, count + 1) if count % n == 0), reverse=True):
            if width >= columns * need + self._gap * (columns - 1):
                return columns
        return 1

    def _row_height(self):
        return max((item.sizeHint().height() for item in self._shown()), default=0)

    def _height(self, width):
        count = len(self._shown())
        if not count:
            return 0
        rows = -(-count // self.columns_for(width))
        return rows * self._row_height() + (rows - 1) * self._line_gap

    def heightForWidth(self, width):
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        return self._height(inner) + margins.top() + margins.bottom()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        shown = self._shown()
        if not shown:
            return
        columns = self.columns_for(area.width())
        column = (area.width() - self._gap * (columns - 1)) // columns
        extra = area.width() - self._gap * (columns - 1) - column * columns    # the rounding rest
        height = self._row_height()
        for index, item in enumerate(shown):
            row, col = divmod(index, columns)
            # the rounding rest is spread one pixel a column over the first columns, so the
            # columns differ by at most 1 px and the row ends at the area's right edge
            left = area.left() + col * (column + self._gap) + min(col, extra)
            width = column + (1 if col < extra else 0)
            item.setGeometry(QRect(QPoint(left, area.top() + row * (height + self._line_gap)),
                                   QSize(width, height)))

    def sizeHint(self):
        shown = self._shown()
        margins = self.contentsMargins()
        extra = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        if not shown:
            return extra
        return QSize(len(shown) * self.column_width() + self._gap * (len(shown) - 1),
                     self._row_height()) + extra

    def minimumSize(self):
        shown = self._shown()
        margins = self.contentsMargins()
        extra = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        if not shown:
            return extra
        return QSize(self.column_width(), self._row_height()) + extra


class RowOrStackLayout(EqualColumnsLayout):
    """One row while every item fits it at its own minimum width, else one column (#374: the
    three totals of the heatmap, whose numbers grow with use). In the row the columns are equal
    while the widest item allows that; otherwise each gets its minimum and the same share of
    what is left, as a row of stretched widgets does. The spacing is also that of the column."""

    def setSpacing(self, spacing):
        self._line_gap = spacing
        super().setSpacing(spacing)

    def _minimums(self):
        return [item.minimumSize().width() for item in self._shown()]

    def columns_for(self, width):
        minimums = self._minimums()
        fits = sum(minimums) + self._gap * (len(minimums) - 1) <= width
        return max(1, len(minimums)) if fits else 1

    def setGeometry(self, rect):
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        count = len(self._shown())
        equal = count * self.column_width() + self._gap * (count - 1) <= area.width()
        if equal or self.columns_for(area.width()) == 1:
            super().setGeometry(rect)
            return
        QLayout.setGeometry(self, rect)
        minimums = self._minimums()
        share, rest = divmod(area.width() - sum(minimums) - self._gap * (count - 1), count)
        left, height = area.left(), self._row_height()
        for index, (item, minimum) in enumerate(zip(self._shown(), minimums)):
            width = minimum + share + (1 if index < rest else 0)
            item.setGeometry(QRect(left, area.top(), width, height))
            left += width + self._gap
