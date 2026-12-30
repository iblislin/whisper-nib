# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A long list in the look of the app's table (`ui/widgets/table.py`), whose rows are made only when they are
seen (#497, #438: 1,000 rows of `Table` took 2.4 s, two thirds of it to lay the cells out, and 1 s again
for each row that was opened).

The list is cut into parts of `PART_ROWS` rows. Each part is a real `Table`, so the look, the hover, the
tooltips and the clicks are the table's own. A part is made when the page scrolls to it and then kept. The
`LongTable` is as tall as all rows from the beginning, so the scroll bar is right.

- The columns are as wide as in one table: the widest text of each column is looked for in all rows, and
  each part gets those widths.
- A part that is not the first begins with two empty rows under a header, which are cut off: so its first
  row has the line above it, and the stripes go on.
- Rows have fractions of a pixel, and a part begins at a whole one: a row can stand 1 px higher or lower
  than in one table, and the whole list be some pixels longer or shorter.
- How many lines a name takes in a part that nobody has seen is first guessed from its width, and counted
  in pieces after that. The exact height of a part that is there comes from its table.

`set_rows(rows)`: a row is `(key, cells)`. A cell is a string or, for a widget, any other value that can be
compared; `make(key, column, value, old)` gives the widget for it. `old` is None, or (value, widget) of the
same row and column in the same part, which may be used again.

The keyboard: the list is one tab stop, the widgets in the cells have their own, in the order of the rows.
"""
import bisect
import math
import time

from fomantic_qt import table as fomantic_table
from fomantic_qt.table import RowSpec
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from whispernib.ui.widgets.detach import detach
from whispernib.ui.widgets.table import Table, scroll_area_of

PART_ROWS = 20          # an even number: every second row has a stripe
AHEAD_PX = 200          # a part is made this long before the page scrolls to it
PIECE_S = 0.005         # of counting lines, before the window gets its turn
_LEAD = 2               # the empty rows above a part that is not the first
_LONG_WORD = 'W' * 40   # wider than any title of a column


class _PartTable(Table):
    """The `LongTable` has the focus and the keys, its parts have the mouse."""

    def _keep_focus_policy(self):
        self.setFocusPolicy(Qt.NoFocus)


class _Part:
    """The rows from `first` to before `end`, at `rect` in the list: an empty place until `table` is made.
    `frame` holds the table and cuts off what it has and the list does not: the header, the outer line and
    the round corners between two parts."""

    def __init__(self, first):
        self.first, self.end = first, first
        self.table = self.frame = None
        self.lead = _LEAD if first else 0
        self.rect = QRect()
        self.made = {}          # (key, column) -> (value, widget)

    def span(self, last):
        """(top, bottom) of the rows of the list in the table's coordinates; `last`: no part comes after."""
        top = round(self.table.cell_rect(self.lead, 0).top()) if self.lead else 0
        rows = self.lead + self.end - self.first
        return top, self.table.height() if last else round(self.table.cell_rect(rows - 1, 0).bottom())


class LongTable(QWidget):
    rowActivated = Signal(int)
    inertCellClicked = Signal(int, int)

    def __init__(self, headers, make, wrapping, inert_columns=(), parent=None):
        """`wrapping`: the one column that gives way and wraps, anywhere if it must; the others are as wide
        as their content."""
        super().__init__(parent)
        self.headers = tuple(headers)
        self._make, self._wrapping, self._inert = make, wrapping, tuple(inert_columns)
        self._rows, self._parts, self._active = [], [], None
        self._samples = {}          # column -> a widget as its cells hold them, for its size
        self._measures = fomantic_table.TextMeasures('anywhere')
        self._lines, self._room = {}, None      # name -> its lines in a cell of the width `_room`
        self._widths, self._natural, self._least = {}, 0, 0
        self._laid_out = None       # the width that the heights are for
        self._area = None
        self._counting = QTimer(self, singleShot=True, interval=0)
        self._counting.timeout.connect(self._count_lines)
        self._to_count = []
        self._late = QTimer(self, singleShot=True, interval=0)
        self._late.timeout.connect(self._make_seen)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setFocusPolicy(Qt.StrongFocus)

    # -- the rows ----------------------------------------------------------------------------
    def set_rows(self, rows):
        focus = self._focused_cell()
        self._rows, self._active = [(key, tuple(cells)) for key, cells in rows], None
        self._measure_columns()
        wanted = math.ceil(len(self._rows) / PART_ROWS)
        # (hiding a widget with the focus can run _make_part() from here on, with an old range: the loop refills it)
        for part in self._parts[wanted:]:
            if part.frame is not None:
                detach(part.frame, delete=True)
        del self._parts[wanted:]
        self._parts += [_Part(number * PART_ROWS) for number in range(len(self._parts), wanted)]
        for part in self._parts:
            part.end = min(part.first + PART_ROWS, len(self._rows))
            if part.table is not None:
                self._fill(part)
        self._laid_out = None
        self._lay_out()
        self._make_seen()
        if focus is not None:
            self._focus_again(*focus)
        for part in self._parts:        # a row that moved into another part has a new widget, at the end of the order
            if part.table is not None:
                self._into_the_tab_order(part)
        self.updateGeometry()

    def row_count(self):
        return len(self._rows)

    def column_count(self):
        return len(self.headers)

    def cell(self, row, column):
        """The text of a cell, or its widget."""
        value = self._rows[row][1][column]
        return value if isinstance(value, str) else self.cell_widget(row, column)

    def cell_widget(self, row, column):
        """The widget of a cell, made now if nobody has seen the row; None for a text."""
        table, at = self.place_of(row)
        return table.cell_widget(at, column)

    def widgets_of(self, column):
        """{key: widget} of the rows that are there."""
        return {key: widget for part in self._parts for (key, col), (_value, widget) in part.made.items()
                if col == column}

    def tooltip(self, row, column):
        table, at = self.place_of(row)
        return table.tooltip(at, column)

    def place_of(self, row):
        """(the Table that shows `row`, the number of the row in it)."""
        part = self._parts[row // PART_ROWS]
        self._make_part(part)
        return part.table, row - part.first + part.lead

    def cell_rect(self, row, column):
        """The rectangle of a cell in the coordinates of the list."""
        table, at = self.place_of(row)
        return table.cell_rect(at, column).translated(QPointF(table.mapTo(self, QPoint(0, 0))))

    def active_row(self):
        return self._active

    def set_active_row(self, row):
        """Highlight `row` as the open one; None clears it."""
        if row is not None and not 0 <= row < len(self._rows):
            row = None
        if row == self._active:
            return
        before, self._active = self._active, row
        for number in {r // PART_ROWS for r in (before, row) if r is not None}:
            self._show_active(self._parts[number])

    def _show_active(self, part):
        if part.table is not None:
            here = self._active is not None and part.first <= self._active < part.end
            part.table.set_active_row(self._active - part.first + part.lead if here else None)

    # -- the parts ---------------------------------------------------------------------------
    def _make_part(self, part):
        if part.table is not None:
            return
        part.frame = QWidget(self)
        table = part.table = _PartTable(self.headers, collapsing=self._collapsing(), parent=part.frame,
                                        overflow_wrap='anywhere')
        table.enable_row_activation(self._inert)
        table.setFocusPolicy(Qt.NoFocus)
        table.rowActivated.connect(lambda row: self._clicked(part, row))
        table.inertCellClicked.connect(lambda row, column: self._inert_clicked(part, row, column))
        table.resize(max(1, self.width()), table.height())
        self._fill(part)
        for _value, cell in part.made.values():
            for widget in (cell, *cell.findChildren(QWidget)):
                for track in getattr(widget, 'tracks', tuple)():
                    track.jump(track.end)       # a row that comes into view does not fade in
        table.show()
        self._into_the_tab_order(part)
        self._place()
        part.frame.show()

    def _clicked(self, part, row):
        if row >= part.lead:
            self.rowActivated.emit(row - part.lead + part.first)

    def _inert_clicked(self, part, row, column):
        if row >= part.lead:
            self.inertCellClicked.emit(row - part.lead + part.first, column)

    def _fill(self, part):
        made, specs = {}, [RowSpec(('',) * len(self.headers))] * part.lead
        for key, cells in self._rows[part.first:part.end]:
            shown = []
            for column, value in enumerate(cells):
                if not isinstance(value, str):
                    widget = self._make(key, column, value, part.made.get((key, column)))
                    made[key, column] = value, widget
                    value = widget
                shown.append(value)
            specs.append(RowSpec(tuple(shown)))
        part.made = made
        for column, width in self._widths.items():
            if part.table.column_width(column) != width:
                part.table.set_column_width(column, width)
        if tuple(specs) != tuple(RowSpec(row.cells) for row in part.table.rows):
            part.table.set_rows(specs)
        self._show_active(part)

    def _seen(self):
        """The part of the list that the window shows, with some more above and below it."""
        rect, widget = self.rect(), self
        while not widget.isWindow() and (parent := widget.parentWidget()) is not None:
            at = widget.mapTo(parent, QPoint(0, 0))
            rect = rect.translated(at) & parent.rect()
            widget = parent
        rect.translate(-self.mapTo(widget, QPoint(0, 0)))
        return rect.adjusted(0, -AHEAD_PX, 0, AHEAD_PX) if not rect.isEmpty() else QRect()

    @Slot()
    def _make_seen(self):
        """The first part, for Tab comes to its tick box first, and those that are seen."""
        if not self._parts or not self.isVisible():
            return
        for _ in range(3):      # (a part can be less tall than was guessed, and the next one is seen too)
            seen = self._seen()
            missing = [part for part in self._parts
                       if part.table is None and (not part.first or part.rect.intersects(seen))]
            if not missing:
                return
            for part in missing:
                self._make_part(part)

    def paintEvent(self, event):  # noqa: N802
        """Where a part without a table is painted, something moved the list and nobody said so."""
        if any(part.table is None and part.rect.intersects(event.rect()) for part in self._parts):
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
        if event.size().width() != self._laid_out:
            self._lay_out()
        self._make_seen()

    # -- the sizes ---------------------------------------------------------------------------
    def _collapsing(self):
        return tuple(c for c in range(len(self.headers)) if c != self._wrapping)

    def _sample(self, column, value):
        """A widget as the cells of `column` hold them; it is never shown."""
        widget = self._samples.get(column)
        if widget is None:
            widget = self._samples[column] = self._make(None, column, value, None)
            widget.setParent(self)
            widget.hide()
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(True)        # or it has no size while it is hidden
            widget.setSizePolicy(policy)
            widget.setFocusPolicy(Qt.NoFocus)
            for child in widget.findChildren(QWidget):
                child.setFocusPolicy(Qt.NoFocus)
        return widget

    def _column_widths(self, rows, wraps):
        return fomantic_table.column_widths(self.headers, rows, celled=True, compact=True, measures=self._measures,
                                            wraps=wraps, collapsing=self._collapsing())

    def _measure_columns(self):
        """The widths of the columns for all rows, from one row that has the widest cell of each."""
        if not self._rows:
            return
        self._measures = fomantic_table.TextMeasures('anywhere')
        widest = []
        for column in range(len(self.headers)):
            values = {cells[column] for _key, cells in self._rows}
            texts = [value for value in values if isinstance(value, str)]
            widget = next((value for value in values if not isinstance(value, str)), None)
            widest.append(self._sample(column, widget) if widget is not None else
                          max(texts, key=lambda text: self._measures.max_content(text, 400)))
        row = RowSpec(tuple(widest))
        one_line = self._column_widths((row,), wraps=False)[1]
        self._widths = {column: one_line[column] for column in self._collapsing()}
        # the widest letter of all names is what the column needs at the least
        letters = ''.join(sorted({letter for _key, cells in self._rows for letter in cells[self._wrapping]}))
        least = list(widest)
        least[self._wrapping] = letters
        borders = 2         # the outer line, 1 px on each side
        self._natural = sum(one_line) + borders
        self._least = sum(self._column_widths((RowSpec(tuple(least)),), wraps=True)[0]) + borders
        self._measure_heights(widest)

    def _measure_heights(self, widest):
        """What a row's height is made of, from a table of the same cells on one line."""
        plain = tuple(cell if isinstance(cell, str) else '' for cell in widest)
        name = list(plain)
        name[self._wrapping] = _LONG_WORD
        rows = (RowSpec(plain), RowSpec(plain), RowSpec(tuple(name)))
        lay = fomantic_table.layout(self.headers, rows, celled=True, compact=True, width=None,
                                    collapsing=self._collapsing())
        self._line = lay.contents[1][self._wrapping].height()
        self._around = lay.rows[1].height() - self._line        # the paddings and the line above the row
        self._around_first = lay.rows[0].height() - self._line
        self._head, self._lead_height = lay.rows[0].top(), lay.rows[2].top()
        self._border = lay.border
        self._beside = lay.col_w[self._wrapping] - self._measures.max_content(_LONG_WORD, 400)
        self._tall = {column: fomantic_table.widget_size(widget)[1] for column, widget in self._samples.items()}

    def _name_lines(self, name):
        """How many lines `name` takes: counted if it was, else what its width says, which can be too few."""
        found = self._lines.get(name)
        return found if found is not None else max(1, math.ceil(self._measures.max_content(name, 400) / self._room))

    def _guessed_height(self, part):
        above = round(self._lead_height) if part.first else 0
        height = self._lead_height if part.first else self._head
        for row, (_key, cells) in enumerate(self._rows[part.first:part.end], part.first):
            content = max([self._name_lines(cells[self._wrapping]) * self._line]
                          + [self._tall[c] for c, value in enumerate(cells) if not isinstance(value, str)])
            height += content + (self._around if row else self._around_first)
        return round(height + (self._border if part.end == len(self._rows) else 0)) - above

    def _lay_out(self):
        """The parts for the width that the list has now."""
        width = self._laid_out = self.width()
        if not self._rows:
            self._place()
            return
        column = max(width, self._least) - 2 * self._border - sum(self._widths.values())
        room = max(1.0, column - self._beside)
        if room != self._room:
            self._room, self._lines = room, {}
        for part in self._parts:
            if part.table is not None:
                part.table.resize(max(1, width), part.table.height())
        self._to_count = [cells[self._wrapping] for _key, cells in self._rows]
        self._counting.start()
        self._place()

    def _place(self):
        top = 0
        for part in self._parts:
            if part.table is not None:
                above, below = part.span(last=part is self._parts[-1])
                height = below - above
            else:
                height = self._guessed_height(part)
            part.rect = QRect(0, top, max(1, self.width()), max(1, height))
            if part.table is not None:
                part.table.move(0, -above)
                part.frame.setGeometry(part.rect)
            top += height
        if top != self.height() or top != self.minimumHeight():
            self.setFixedHeight(top)

    @Slot()
    def _count_lines(self):
        """The lines of the names that do not fit on one, a piece at a time; the heights change at the end."""
        end = time.perf_counter() + PIECE_S
        while self._to_count:
            name = self._to_count.pop()
            if name not in self._lines and self._measures.max_content(name, 400) > self._room:
                self._lines[name] = len(self._measures.lines(name, 400, self._room))
            if time.perf_counter() > end:
                self._counting.start()
                return
        self._place()
        self._make_seen()

    def sizeHint(self):  # noqa: N802
        return QSize(math.floor(self._natural + 0.5), self.minimumHeight())

    def minimumSizeHint(self):  # noqa: N802
        return QSize(math.ceil(self._least), self.minimumHeight())

    # -- the keyboard ------------------------------------------------------------------------
    def keyPressEvent(self, event):  # noqa: N802
        """As `Table` does it, over all parts."""
        if not self._rows:
            return super().keyPressEvent(event)
        key, last = event.key(), len(self._rows) - 1
        if key in (Qt.Key_Down, Qt.Key_Up):
            if self._active is None:
                row = 0 if key == Qt.Key_Down else last
            else:
                row = min(last, max(0, self._active + (1 if key == Qt.Key_Down else -1)))
            self.set_active_row(row)
            self.rowActivated.emit(row)
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():    # a held key acts once (#400)
                self.rowActivated.emit(self._active if self._active is not None else 0)
        else:
            return super().keyPressEvent(event)
        event.accept()

    def _part_of(self, widget):
        return next((part for part in self._parts if part.frame is not None and part.frame.isAncestorOf(widget)),
                    None) if widget is not None else None

    def _focused_cell(self):
        """(key, column, which widget of the cell) that has the focus, or None."""
        widget = QApplication.focusWidget()
        part = self._part_of(widget)
        for (key, column), (_value, cell) in part.made.items() if part is not None else ():
            inside = [cell, *cell.findChildren(QWidget)]
            if widget in inside:
                return key, column, inside.index(widget)
        return None

    def _focus_again(self, key, column, number):
        """After new rows: the row of the cell with the focus can be in another part, with new widgets."""
        now = self._focused_cell()
        row = next((row for row, (other, _cells) in enumerate(self._rows) if other == key), None)
        if (now is None or now[0] != key) and row is not None:
            cell = self.cell_widget(row, column)
            inside = [cell, *cell.findChildren(QWidget)] if cell is not None else []
            if number < len(inside):
                inside[number].setFocus(Qt.OtherFocusReason)

    def _tab_stops(self, part):
        """The widgets of the part that Tab comes to, in the order of the rows."""
        return [widget for (_key, _column), (_value, cell) in part.made.items()
                for widget in (cell, *cell.findChildren(QWidget)) if widget.focusPolicy() & Qt.TabFocus]

    def _into_the_tab_order(self, part):
        """The parts are made in any order, and Tab goes through them in the order of the rows."""
        stops = self._tab_stops(part)
        number = bisect.bisect_left([p.first for p in self._parts], part.first)
        before = [stop for p in self._parts[:number] if p.table is not None for stop in self._tab_stops(p)[-1:]]
        after = [stop for p in self._parts[number + 1:] if p.table is not None for stop in self._tab_stops(p)[:1]]
        if not stops:
            return
        if before:
            QWidget.setTabOrder(before[-1], stops[0])
        elif not number:
            QWidget.setTabOrder(self, stops[0])
        elif after:
            QWidget.setTabOrder(after[0].previousInFocusChain(), stops[0])
        for one, other in zip(stops, stops[1:]):
            QWidget.setTabOrder(one, other)

    def focusNextPrevChild(self, forward):  # noqa: N802
        """Before the focus leaves a part: the part beside it is there."""
        part = self._part_of(QApplication.focusWidget())
        if part is not None:
            number = self._parts.index(part) + (1 if forward else -1)
            if 0 <= number < len(self._parts):
                self._make_part(self._parts[number])
        return super().focusNextPrevChild(forward)
