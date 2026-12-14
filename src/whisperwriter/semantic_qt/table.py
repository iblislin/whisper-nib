# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui compact celled striped selectable table` (table.css): a header row, 1 px cell borders,
every second row tinted, and a hover highlight on the WHOLE row so the eye can follow it
across the columns (rc.5 items 6 and 21; ui-design.md: tabular data is a table).

Each cell is a word-wrapping QLabel (or a widget you hand in), laid out on one grid so the
columns line up. A value never pushes the page sideways: it wraps inside its cell, and a long
path with no spaces gets invisible break opportunities (a zero-width space after `\\`, `/`,
`_`, `.`, `-`, `:`, `=` and `,`) for display only; the raw value is the cell's tooltip.
Colours, borders and padding are the stylesheet's (`QLabel[semanticRole="table-cell"]` ...);
the stripe and hover states are the dynamic properties `semanticStripe` / `semanticHover`, an
indented first cell `semanticIndent` (its level).
"""
import re

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .stylesheet import ROLE

ZERO_WIDTH_SPACE = '\u200b'
_LONG_WORD = 24
_BREAK_AFTER = re.compile(r'([\\/_.\-:=,])')


def breakable(text):
    """`text` with a zero-width space after the separators of any word longer than a line
    would hold, so a path wraps (display only)."""
    def one(word):
        return _BREAK_AFTER.sub(r'\1' + ZERO_WIDTH_SPACE, word) if len(word) > _LONG_WORD else word
    return ''.join(one(part) for part in re.split(r'(\s+)', str(text)))


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class _HoverFilter(QObject):
    def __init__(self, table):
        super().__init__(table)
        self.table = table

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Enter:
            self.table._hover(obj, True)
        elif kind == QEvent.Leave:
            self.table._hover(obj, False)
        return False


class Span:
    """A row that is ONE cell across every column (a group's title), left-aligned and bold when
    `bold`. It takes no part in the widths of the columns: it is laid out in the grid's rows
    like any cell, so a long title wraps across the table and never widens it."""

    def __init__(self, text, bold=False):
        self.text = text
        self.bold = bold


class Table(QFrame):
    def __init__(self, headers, stretch=None, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'table')
        self._columns = len(headers)
        self._rows = []             # [[cell widget, ...]]
        self._values = []           # [[the widget the caller gave, or None]]
        self._row_of = {}
        self._detail_frames = {}    # row index -> the frame holding its expanded detail
        self._detail_values = {}    # row index -> the widget the caller gave
        self._filter = _HoverFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(0)
        outer.addWidget(self._grid_host)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        for column, weight in enumerate(stretch or [1] * self._columns):
            self._grid.setColumnStretch(column, weight)
        self._headers = []
        for column, text in enumerate(headers):
            cell = self._label(text, 'table-header', column)
            cell.setToolTip('')
            self._grid.addWidget(cell, 0, column)
            self._headers.append(cell)

    # -- building ----------------------------------------------------------------------------
    def _label(self, text, role, column):
        label = QLabel(breakable(text) if role == 'table-cell' else str(text))
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        label.setProperty(ROLE, role)
        label.setProperty('semanticFirst', column == 0)
        # a cell can be narrower than its longest word: the word breaks at a space
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        return label

    def _add_cells(self, row, r, grid_row, indents):
        cells, given = [], []
        for column in range(self._columns):
            value = row[column] if column < len(row) else ''
            if isinstance(value, QWidget):
                cell = QFrame()
                cell.setProperty(ROLE, 'table-cell')
                cell.setProperty('semanticFirst', column == 0)
                layout = QVBoxLayout(cell)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(value, 0, Qt.AlignLeft | Qt.AlignVCenter)
                given.append(value)
            else:
                cell = self._label(value, 'table-cell', column)
                cell.setToolTip(str(value))
                given.append(None)
            if column == 0 and indents is not None and r < len(indents) and indents[r]:
                cell.setProperty('semanticIndent', int(indents[r]))
            cell.setProperty('semanticStripe', r % 2 == 1)
            cell.setProperty('semanticHover', False)
            cell.installEventFilter(self._filter)
            self._row_of[cell] = r
            self._grid.addWidget(cell, grid_row, column)
            cells.append(cell)
        return cells, given

    def _add_span(self, span, r, grid_row):
        label = self._label(span.text, 'table-cell', 0)
        label.setToolTip(str(span.text))
        label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if span.bold:
            font = label.font()
            font.setBold(True)
            label.setFont(font)
        label.setProperty('semanticStripe', r % 2 == 1)
        label.setProperty('semanticHover', False)
        label.installEventFilter(self._filter)
        self._row_of[label] = r
        self._grid.addWidget(label, grid_row, 0, 1, self._columns)
        return [label] * self._columns, [None] * self._columns

    def set_rows(self, rows, indents=None, details=None):
        """Replace the body. A row is a sequence of one value per column: a string, or a QWidget
        shown as it is in a cell of the same look; or a `Span`, one cell across all the columns
        (a group's title). `indents` (optional): one level per row,
        0 = none; the first cell of a row at level n starts n * TABLE_INDENT_EM further in
        (a process listed under its total). `details` (optional, 0.3.0): {row index: QWidget},
        the row expanded in place: the widget fills one cell across all the columns right under
        its row, in that row's stripe, and the row's hover covers it (`detail_widget`)."""
        for cells in self._rows:        # a row's detail frame is one of its cells
            for cell in set(cells):     # a span row's cell is listed once per column
                self._grid.removeWidget(cell)
                # hide BEFORE the parent goes: a cell that is still shown when it becomes a
                # top-level widget is shown again as a window of its own (a native title bar on
                # Windows) for a frame, once per cell, on every rebuild (#14)
                cell.hide()
                cell.setParent(None)
                cell.deleteLater()
        self._rows, self._values, self._row_of = [], [], {}
        self._detail_frames, self._detail_values = {}, {}
        grid_row = 1                    # the header is grid row 0
        for r, row in enumerate(rows):
            if isinstance(row, Span):
                cells, given = self._add_span(row, r, grid_row)
            else:
                cells, given = self._add_cells(row, r, grid_row, indents)
            self._rows.append(cells)
            self._values.append(given)
            grid_row += 1
            detail = (details or {}).get(r)
            if detail is not None:
                frame = QFrame()
                frame.setProperty(ROLE, 'table-cell')
                frame.setProperty('semanticFirst', True)
                frame.setProperty('semanticStripe', r % 2 == 1)
                frame.setProperty('semanticHover', False)
                layout = QVBoxLayout(frame)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(detail)
                frame.installEventFilter(self._filter)
                self._row_of[frame] = r
                self._grid.addWidget(frame, grid_row, 0, 1, self._columns)
                self._detail_frames[r], self._detail_values[r] = frame, detail
                cells.append(frame)         # hovered with its row
                grid_row += 1

    def set_text(self, row, column, text):
        """Change a text cell in place (a refresh keeps the hover state of the row)."""
        cell = self._rows[row][column]
        text = str(text)
        if cell.toolTip() != text:
            cell.setText(breakable(text))
            cell.setToolTip(text)

    # -- reading -----------------------------------------------------------------------------
    def row_count(self):
        return len(self._rows)

    def column_count(self):
        return self._columns

    def header_cell(self, column):
        return self._headers[column]

    def cell(self, row, column):
        """The cell widget (a QLabel, or the QFrame wrapping a widget you gave)."""
        return self._rows[row][column]

    def cell_widget(self, row, column):
        """The widget handed to set_rows for this cell (None for a text cell)."""
        return self._values[row][column]

    def detail_widget(self, row):
        """The widget handed to set_rows as this row's detail; None when it has none."""
        return self._detail_values.get(row)

    # -- hover -------------------------------------------------------------------------------
    def _hover(self, cell, on):
        row = self._row_of.get(cell)
        if row is None:
            return          # the header is not selectable
        for member in self._rows[row]:
            if bool(member.property('semanticHover')) != on:
                member.setProperty('semanticHover', on)
                _repolish(member)
