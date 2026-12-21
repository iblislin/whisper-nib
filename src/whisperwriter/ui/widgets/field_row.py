# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui equal width fields` that fall back to a stack: a few form fields (two or three short numeric
ones) side by side in one row, each in an equal column, label above its control as in a stacked
`ui form`. Where the columns would be narrower than the widest field wants, the fields stack
one above the other, exactly as they would without the row (Fomantic's `stackable`, which does
this with a media query; here it is the row's own width).

`FieldRow` holds the fields; `RowLayout` is its layout and can be used on its own.

`fill_height=True` (the 逐字稿 page, #122): side by side, the columns are as tall as the row is
given, not only as tall as the tallest needs, so a column can stretch its own content; stacked,
each field keeps the height it needs.
"""
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QWidget


class RowLayout(QLayout):
    """Side by side in equal columns while every column can be as wide as the widest item's
    size hint; otherwise stacked, each as wide as the layout. Height depends on the width, so
    the layout reports `heightForWidth`."""

    def __init__(self, parent=None, spacing=0, fill_height=False):
        super().__init__(parent)
        self._items = []
        self._gap = spacing
        self.fill_height = fill_height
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
    def _items_shown(self):
        return [item for item in self._items if not item.isEmpty()]

    def column_width(self):
        """The width each column needs: the widest item's size hint."""
        return max((item.sizeHint().width() for item in self._items_shown()), default=0)

    def side_by_side(self, width):
        """Whether the items fit one row in a layout `width` wide (inner width)."""
        shown = self._items_shown()
        if len(shown) < 2:
            return True
        return width >= len(shown) * self.column_width() + self._gap * (len(shown) - 1)

    def _heights(self, width, side_by_side):
        shown = self._items_shown()
        if side_by_side and shown:
            column = (width - self._gap * (len(shown) - 1)) // len(shown)
            return [max((item.heightForWidth(column) if item.hasHeightForWidth()
                         else item.sizeHint().height()) for item in shown)]
        return [item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()
                for item in shown]

    def heightForWidth(self, width):
        margins = self.contentsMargins()
        inner = width - margins.left() - margins.right()
        heights = self._heights(inner, self.side_by_side(inner))
        return sum(heights) + self._gap * (len(heights) - 1) + margins.top() + margins.bottom()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        shown = self._items_shown()
        if not shown:
            return
        if self.side_by_side(area.width()):
            column = (area.width() - self._gap * (len(shown) - 1)) // len(shown)
            height = self._heights(area.width(), True)[0]
            if self.fill_height:                # the columns take the height the row is given
                height = max(height, area.height())
            for index, item in enumerate(shown):
                item.setGeometry(QRect(QPoint(area.left() + index * (column + self._gap), area.top()),
                                       QSize(column, height)))
        else:
            y = area.top()
            for item, height in zip(shown, self._heights(area.width(), False)):
                item.setGeometry(QRect(area.left(), y, area.width(), height))
                y += height + self._gap

    def sizeHint(self):
        shown = self._items_shown()
        if not shown:
            return QSize(0, 0)
        margins = self.contentsMargins()
        width = len(shown) * self.column_width() + self._gap * (len(shown) - 1)
        height = max(item.sizeHint().height() for item in shown)
        return QSize(width + margins.left() + margins.right(), height + margins.top() + margins.bottom())

    def minimumSize(self):
        """One column: the widest of the items' minimum widths (the row stacks below
        `side_by_side`), so a narrow window is never forced wider by the row."""
        shown = self._items_shown()
        margins = self.contentsMargins()
        width = max((item.minimumSize().width() for item in shown), default=0)
        if self.fill_height:
            # side by side the row is only as tall as its tallest column; when it stacks, its
            # height-for-width says so and the page that hosts it scrolls (#122)
            height = max((item.minimumSize().height() for item in shown), default=0)
        else:
            height = (sum(item.minimumSize().height() for item in shown)
                      + self._gap * max(0, len(shown) - 1))
        return QSize(width + margins.left() + margins.right(), height + margins.top() + margins.bottom())


class FieldRow(QWidget):
    """A widget holding fields in a `RowLayout`: `add_field(widget)` for each."""

    def __init__(self, spacing=0, parent=None, fill_height=False):
        super().__init__(parent)
        self.row_layout = RowLayout(self, spacing, fill_height)
        self.fields = []

    def add_field(self, widget):
        self.row_layout.addWidget(widget)
        self.fields.append(widget)
        return widget

    def side_by_side(self):
        """Whether the fields are in one row at the row's present width."""
        return self.row_layout.side_by_side(self.width())
