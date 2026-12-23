# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's table (#16 Task F8): fomantic-qt's `ui compact celled striped selectable table`
(`fomantic_qt.table.Table`, every cell painted by it, the column widths Chromium's automatic table
layout), with what the app's pages add on top:

- `Table(headers, collapsing=(...))`: the columns that are as wide as their text on one line (a
  name, a size, a button); the others share the rest (fomantic-qt's `collapsing`, replacing the
  old grid stretch factors).
- `set_rows(rows, indents=None)`: a row is a sequence of cells (a string or a widget the table
  takes over) or a `group(...)` title row, one cell across every column; `group(title,
  collapsible=True, summary=...)` opens and closes the rows under it (#188's 「舊版」).
- A text cell's tooltip is its text (a long path is cut in the cell, whole in the popup), or what
  `set_tooltip` gave; it shows as the app's Fomantic popup over that cell.
- `set_header_tooltip(column, text)`: the tooltip of a column's title, in the same popup (#224).
- `set_text` changes a cell only when the text differs (a refresh sets every cell every time;
  fomantic-qt lays the table out again on each change).
- `enable_row_activation(inert_columns)`: a click on a row, or Up / Down / Enter / Space with the
  focus on the table, emits `rowActivated(row)`; `set_active_row(row)` shows it as
  `tr.active` (the 逐字稿 list, #122).
- `grow_with_page()`: while a group slides, the page around the table takes each new height in
  the same pass (`grow_at_once`), so nothing above the table moves either.
"""
from dataclasses import replace

from fomantic_qt import table as fomantic_table
from fomantic_qt.table import Block, RowSpec, Span
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt, Signal
from PySide6.QtWidgets import QLayout, QScrollArea, QToolTip, QWidget

from whisperwriter.ui.widgets import tooltip_popup

# Block(widget): a widget cell that fills its cell and wraps with the column (a state text that
# may break at a space); a plain widget cell keeps its size hint (a button)
__all__ = ['Table', 'Block', 'group', 'grow_at_once']


class _Group:
    """A title row across every column (see `group`)."""

    def __init__(self, title, bold, collapsible, summary, expanded):
        self.title, self.bold = title, bold
        self.collapsible, self.summary, self.expanded = collapsible, summary, expanded


def group(title, bold=True, collapsible=False, summary='', expanded=False):
    """A group's title row for `Table.set_rows`: one cell across every column, bold; with
    `collapsible` it opens and closes the rows under it (closed unless `expanded`), with `summary`
    after the title."""
    return _Group(str(title), bold, collapsible, str(summary), expanded)


class Table(fomantic_table.Table):
    rowActivated = Signal(int)      # a row was clicked or chosen with the keys (row index)

    def __init__(self, headers, collapsing=(), parent=None, overflow_wrap='normal'):
        # overflow_wrap='anywhere': a long path breaks in its cell instead of widening the page
        super().__init__(tuple(headers), (), celled=True, striped=True, selectable=True,
                         compact=True, width=None, parent=parent, collapsing=collapsing,
                         overflow_wrap=overflow_wrap)
        self._tips = {}             # (row, column) -> tooltip text set by the caller
        self._header_tips = {}      # column -> tooltip of its title
        self._activatable = False
        self._inert = ()
        self._active = None
        self._grow = False

    # -- rows --------------------------------------------------------------------------------
    def set_columns(self, headers, collapsing=()):
        """Other columns (a narrow window shows fewer): the body is empty until `set_rows`, and the
        titles' tooltips are kept by column number."""
        self.set_rows(())
        self.headers, self.collapsing = tuple(headers), tuple(collapsing)
        self.set_rows(())

    def set_rows(self, rows, indents=None):
        """Replace the body (see the module docstring); every tooltip set before is dropped."""
        n = len(self.headers)
        specs = []
        for i, row in enumerate(rows):
            level = int(indents[i]) if indents is not None and i < len(indents) else 0
            if isinstance(row, _Group):
                specs.append(RowSpec((Span(row.title, n, bold=row.bold),),
                                     collapsible=row.collapsible, expanded=row.expanded,
                                     summary=row.summary))
            elif isinstance(row, RowSpec):
                specs.append(row)
            else:
                cells = tuple(row)
                cells += ('',) * (n - len(cells))
                specs.append(RowSpec(cells, None, level))
        self._tips, self._active = {}, None
        super().set_rows(specs)
        self._keep_focus_policy()

    def _keep_focus_policy(self):
        # fomantic-qt gives a table with no collapsible row no focus on each set_rows; a table
        # whose rows open something keeps its one tab stop
        if self._activatable:
            self.setFocusPolicy(Qt.StrongFocus)

    def set_text(self, row, column, text):
        text = str(text)
        if self.cell(row, column) != text:
            super().set_text(row, column, text)

    def row_count(self):
        return len(self.rows)

    def column_count(self):
        return len(self.headers)

    def cell_widget(self, row, column):
        """The widget of a widget cell, None for a text cell."""
        value = self.cell(row, column)
        return value if isinstance(value, QWidget) else None

    def column_max_content(self, column):
        """How wide `column` is with every cell on one line, paddings included (to give two
        tables' columns one width with `set_column_width`)."""
        return fomantic_table.column_widths(self.headers, self.rows, self.celled, self.compact,
                                            self.very_basic, wraps=False)[1][column]

    def is_group(self, row):
        """Whether `row` is a group's title row."""
        return fomantic_table.is_title_row(self.rows[row], len(self.headers))

    # -- tooltips ----------------------------------------------------------------------------
    def set_tooltip(self, row, column, text):
        """The tooltip of one cell (`''`: its text again, for a text cell)."""
        if text:
            self._tips[(row, column)] = str(text)
        else:
            self._tips.pop((row, column), None)

    def tooltip(self, row, column):
        if (row, column) in self._tips:
            return self._tips[(row, column)]
        value = self.cell(row, column)
        return value if isinstance(value, str) else ''

    def set_header_tooltip(self, column, text):
        """The tooltip of a column's title ('' for none): what the column means (#224). A title takes
        no focus, so a widget in the column's cells carries the same text for the keyboard and a
        screen reader."""
        if text:
            self._header_tips[column] = str(text)
        else:
            self._header_tips.pop(column, None)

    def header_tooltip(self, column):
        return self._header_tips.get(column, '')

    def header_rect(self, column):
        """The rectangle of a column's title."""
        return self.layout().head_cells[column]

    def _tip_at(self, pos):
        """(text, rectangle it belongs to) of the tooltip at `pos`; ('', None) for none."""
        row, column = self.cell_at(pos)
        if row >= 0:
            return self.tooltip(row, column), self.cell_rect(row, column)
        for column in range(len(self.headers)):
            if self.header_rect(column).contains(pos):
                return self.header_tooltip(column), self.header_rect(column)
        return '', None

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            text, rect = self._tip_at(QPointF(event.pos()))
            if not text:
                tooltip_popup.hide_tip()
                QToolTip.hideText()
            elif not tooltip_popup.show_tip(self, text, rect.toRect()):
                QToolTip.showText(event.globalPos(), text, self)
            return True
        return super().event(event)

    # -- rows that open something --------------------------------------------------------------
    def enable_row_activation(self, inert_columns=()):
        """Rows can be chosen: a click on a cell outside `inert_columns`, or Up / Down / Enter /
        Space with the focus on the table, emits `rowActivated(row)`. The table takes the focus
        with Tab (one stop; the widgets in its cells have their own)."""
        self._activatable = True
        self._inert = tuple(inert_columns)
        self.setFocusPolicy(Qt.StrongFocus)

    def active_row(self):
        return self._active

    def set_active_row(self, row):
        """Highlight `row` as the open one (`tr.active`); None clears it."""
        if row is not None and not 0 <= row < len(self.rows):
            row = None
        if row == self._active:
            return
        self._active = row
        rows = tuple(replace(r, state='active' if i == row else None)
                     for i, r in enumerate(self.rows))
        tips = dict(self._tips)
        super().set_rows(rows)          # the same widgets: they are kept
        self._tips = tips
        self._keep_focus_policy()

    def mouseReleaseEvent(self, event):
        if self._activatable and event.button() == Qt.LeftButton:
            row, column = self.cell_at(event.position())
            if row >= 0 and column not in self._inert and not self.is_group(row):
                self.rowActivated.emit(row)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if not self._activatable or not self.rows:
            return super().keyPressEvent(event)
        key = event.key()
        if key in (Qt.Key_Down, Qt.Key_Up):
            last = len(self.rows) - 1
            if self._active is None:
                row = 0 if key == Qt.Key_Down else last
            else:
                row = min(last, max(0, self._active + (1 if key == Qt.Key_Down else -1)))
            self.set_active_row(row)
            self.rowActivated.emit(row)
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.rowActivated.emit(self._active if self._active is not None else 0)
        else:
            return super().keyPressEvent(event)
        event.accept()

    # -- one height, not two (#251) -------------------------------------------------------------
    def setFixedHeight(self, height):  # noqa: N802
        """fomantic-qt fixes the height for the width it has. Qt sets the minimum first, which
        may resize the table at once, and the resize fixes the height again from inside this
        call; the outer call then put its older maximum under the newer minimum. The layout
        placed the table by the smaller one, over the line under the model list. The last height
        asked for wins.

        A workaround for fomantic-qt #64: remove it with the pin of a release that repairs it."""
        self._asked_height = height
        super().setFixedHeight(height)
        if self._asked_height != height:
            super().setFixedHeight(self._asked_height)

    # -- growing with the page -----------------------------------------------------------------
    def grow_with_page(self):
        """While a group slides, bring the page to each new height at once (`grow_at_once`)."""
        self._grow = True

    def updateGeometry(self):
        # fomantic-qt calls this on every frame of a group's slide, from the animation's tick
        # (fomantic-qt has already given the table its new fixed height, so the table's own size
        # cannot tell; a slide that runs can)
        super().updateGeometry()
        if self._grow and self.isVisible() and any(
                self.group_animation(t).state() != self.group_animation(t).State.Stopped
                for t in self.groups()):
            grow_at_once(self)


def grow_at_once(widget):
    """Size every widget from `widget` up to the scroll area's content to what `widget` asks for
    now, from the top down, before any layout on the way runs (#188).

    Qt climbs one level per pass of the event loop: each layout fits its content into the size it
    still has, then asks its parent. The settings page is six widgets deep, so for several frames
    of a 350 ms slide the layouts on the way fitted the taller table into their old height by
    squeezing their other children. Without a scroll area above (a window of its own) nothing is
    done and Qt's own passes stand."""
    chain, w = [], widget
    while True:
        parent = w.parentWidget()
        if parent is None or w.isWindow():
            return
        chain.append(w)
        area = parent.parentWidget()
        if isinstance(area, QScrollArea) and area.widget() is w:
            break
        w = parent
    for w in chain:             # every layout on the way forgets the size it had cached
        w.updateGeometry() if not isinstance(w, Table) else QWidget.updateGeometry(w)
    # the scroll area sizes its content from its height for width ...
    QCoreApplication.sendEvent(area, QEvent(QEvent.LayoutRequest))
    # ... and each layout, from the top down, lays its children out at their new size (an
    # invalidated layout ignores its widget's resize and waits for its own LayoutRequest)
    for w in reversed(chain[1:]):
        layout = w.layout()
        if isinstance(layout, QLayout):
            layout.activate()
