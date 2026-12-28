# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The rows of the queue on 「逐字稿」 (#456). Only the rows in view, some more above and below them, the first
one and the last one have widgets; a row that stays in the queue keeps them. The list has the height of all
rows, so the scroll bar is right.

- The first row is the file that runs, whose progress changes; Tab comes to the first row and Shift+Tab to
  the last one, and the row beside the one with the focus is made before the focus goes there.
- A row that is far out of view goes, unless it has the focus.
- The height of a row follows the letters of its name (Chinese ones are higher than Latin ones), so each
  name is measured, once.

`make(tid)` gives the widget of a row, complete; it has a `name_label` with the name.
"""
import bisect
import itertools

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Slot
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QWidget

from whispernib.ui.widgets.detach import detach
from whispernib.ui.widgets.table import scroll_area_of

AHEAD_PX = 200          # a row is made this long before the page scrolls to it
KEEP_PX = 600           # and kept until it is this far away


class QueueList(QWidget):
    def __init__(self, make, parent=None):
        super().__init__(parent)
        self._make = make
        self._ids, self._names = [], {}
        self._made = {}             # id -> its widget
        self._tops = [0]            # where each row begins, and where the last one ends
        self._heights = {}          # name -> the height of its label
        self._around = 0            # what a row has besides that
        self._ruler = QLabel(self)  # never shown
        self._ruler.hide()
        self._area = None
        self._late = QTimer(self, singleShot=True, interval=0)
        self._late.timeout.connect(self._make_seen)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    # -- the rows ----------------------------------------------------------------------------
    def set_rows(self, names):
        """`names`: {id: the name that its row shows}, from the top."""
        self._ids, self._names = list(names), dict(names)
        for tid in [tid for tid in self._made if tid not in names]:
            detach(self._made.pop(tid), delete=True)
        self._heights = {name: height for name, height in self._heights.items() if name in names.values()}
        if self._ids:
            first = self._widget(self._ids[0])
            self._around = first.sizeHint().height() - first.name_label.sizeHint().height()
            self._widget(self._ids[-1])
        self._tops = [0, *itertools.accumulate(self._around + self._label_height(names[tid]) for tid in self._ids)]
        self.setFixedHeight(self._tops[-1])
        self._place()
        self._make_seen()
        self.updateGeometry()

    def ids(self):
        return list(self._ids)

    def made(self):
        """{id: widget} of the rows that have one."""
        return dict(self._made)

    def item(self, tid):
        """The widget of a row, made now if it has none; None for a file that is not in the queue."""
        if tid not in self._names:
            return None
        if tid not in self._made:
            self._widget(tid)
            self._place()
        return self._made[tid]

    def _widget(self, tid):
        if tid not in self._made:
            item = self._made[tid] = self._make(tid)
            item.setParent(self)
            item.ensurePolished()
        return self._made[tid]

    def _label_height(self, name):
        if name not in self._heights:
            self._ruler.setText(name)
            self._heights[name] = self._ruler.sizeHint().height()
        return self._heights[name]

    def _place(self):
        """Each widget in its place, and Tab goes through them in the order of the rows."""
        stops = []
        for row, tid in enumerate(self._ids):
            item = self._made.get(tid)
            if item is not None:
                item.setGeometry(0, self._tops[row], self.width(), self._tops[row + 1] - self._tops[row])
                item.show()
                stops += [w for w in (item, *item.findChildren(QWidget)) if w.focusPolicy() & Qt.TabFocus]
        for one, other in zip(stops, stops[1:]):
            if one.nextInFocusChain() is not other:
                QWidget.setTabOrder(one, other)

    # -- what is in view ---------------------------------------------------------------------
    def _between(self, top, bottom):
        """The ids of the rows of which something is between `top` and `bottom`."""
        if bottom <= 0 or top >= self._tops[-1]:
            return []
        return self._ids[max(0, bisect.bisect_right(self._tops, top) - 1):bisect.bisect_left(self._tops, bottom)]

    @Slot()
    def _make_seen(self):
        if not self._ids or not self.isVisible():
            return
        view = self._area.viewport() if self._area is not None else self.window()
        seen = QRect(self.mapFrom(view, QPoint(0, 0)), view.size())
        top, bottom = seen.top(), seen.top() + seen.height()
        missing = [tid for tid in self._between(top - AHEAD_PX, bottom + AHEAD_PX) if tid not in self._made]
        if not missing:
            return
        for tid in missing:
            self._widget(tid)
        keep = {self._ids[0], self._ids[-1], *self._between(top - KEEP_PX, bottom + KEEP_PX)}
        focus = QApplication.focusWidget()
        for tid in [tid for tid in self._made if tid not in keep]:
            item = self._made[tid]
            if focus is None or (item is not focus and not item.isAncestorOf(focus)):
                detach(self._made.pop(tid), delete=True)
        self._place()

    def paintEvent(self, event):  # noqa: N802
        """Where a row without a widget is painted, something moved the list and nobody said so."""
        rect = event.rect()
        if any(tid not in self._made for tid in self._between(rect.top(), rect.top() + rect.height())):
            self._late.start()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        area = scroll_area_of(self)
        if area is not None and area is not self._area:
            self._area = area
            area.verticalScrollBar().valueChanged.connect(self._make_seen)
        self._make_seen()

    def moveEvent(self, event):  # noqa: N802
        super().moveEvent(event)
        self._make_seen()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._place()
        self._make_seen()

    # -- the sizes ---------------------------------------------------------------------------
    def _ends(self):
        """The first row and the last: one that runs and one that waits, which are not equally wide. (Qt asks
        for the sizes, also in the middle of `set_rows`, and an exception there would be a crash.)"""
        return [self._made[tid] for tid in (*self._ids[:1], *self._ids[-1:]) if tid in self._made]

    def sizeHint(self):  # noqa: N802
        return QSize(max((item.sizeHint().width() for item in self._ends()), default=0), self._tops[-1])

    def minimumSizeHint(self):  # noqa: N802
        return QSize(max((item.minimumSizeHint().width() for item in self._ends()), default=0), self._tops[-1])

    # -- the keyboard ------------------------------------------------------------------------
    def focusNextPrevChild(self, forward):  # noqa: N802
        """Before the focus leaves a row: the row beside it is there."""
        focus = QApplication.focusWidget()
        for row, tid in enumerate(self._ids):
            item = self._made.get(tid)
            if item is not None and focus is not None and (item is focus or item.isAncestorOf(focus)):
                beside = row + (1 if forward else -1)
                if 0 <= beside < len(self._ids):
                    self.item(self._ids[beside])
                break
        return super().focusNextPrevChild(forward)
