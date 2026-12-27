# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's table (#16 Task F8): fomantic-qt's `ui compact celled striped selectable table`
(`fomantic_qt.table.Table`, every cell painted by it, the column widths Chromium's automatic table
layout), with what the app's pages add on top:

- `Table(headers, collapsing=(...))`: the columns that are as wide as their text on one line (a
  name, a size, a button); the others share the rest (fomantic-qt's `collapsing`, replacing the
  old grid stretch factors).
- `definition=True`: `ui definition table`, for a table whose first column names the row (#460).
- `set_rows(rows, indents=None)`: a row is a sequence of cells (a string or a widget the table
  takes over) or a `group(...)` title row, one cell across every column; `group(title,
  collapsible=True, summary=...)` opens and closes the rows under it (#188's 「舊版」).
- A text cell's tooltip is its text (a long path is cut in the cell, whole in the popup), or what
  `set_tooltip` gave; it shows as the app's Fomantic popup over that cell.
- fomantic-qt's `set_header_tooltip(column, text)`, what a column means (#224), shows in the same
  popup. A title takes no focus, so a widget in the column's cells carries the same text for the
  keyboard and a screen reader.
- fomantic-qt's `set_headers(titles, collapsing, rows=...)` changes the columns; its rows are those
  of `set_rows` here.
- `set_text` changes a cell only when the text differs (a refresh sets every cell every time;
  fomantic-qt lays the table out again on each change).
- `enable_row_activation(inert_columns)`: a click on a row, or Up / Down / Enter / Space with the
  focus on the table, emits `rowActivated(row)`; `set_active_row(row)` shows it as
  `tr.active` (the 逐字稿 list, #122). A click in a cell of `inert_columns`, beside its widget, emits
  `inertCellClicked(row, column)`: the owner lets the whole cell work as the widget does (#460).
- `grow_with_page()`: a group that opens or closes gives the page around the table its new height
  once, in the same pass (`grow_at_once`), and pictures of the page slide over it (`fold_slide.py`,
  #328). In a table that is not shown, or not in a scroll area, the slide is fomantic-qt's own.
"""
import functools
import html
from dataclasses import dataclass, replace

from fomantic_qt import accordion
from fomantic_qt import table as fomantic_table
from fomantic_qt.config import root_px
from fomantic_qt.table import Block, RowSpec, Span
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QSize, Qt, Signal
from PySide6.QtWidgets import QLabel, QLayout, QScrollArea, QToolTip, QWidget

from whispernib.ui import motion
from whispernib.ui.widgets import tooltip_popup
from whispernib.ui.widgets.fold_slide import FoldSlide, prepare, settle

# Block(widget): a widget cell that fills its cell and wraps with the column (a state text that
# may break at a space); a plain widget cell keeps its size hint (a button)
__all__ = ['Table', 'Block', 'group', 'grow_at_once']

LINE_HEIGHT_EM = 1.4285         # site.css: body { line-height: 1.4285em }, the table's text


class _Group:
    """A title row across every column (see `group`)."""

    def __init__(self, title, bold, collapsible, summary, expanded, note=''):
        self.title, self.bold = title, bold
        self.collapsible, self.summary, self.expanded = collapsible, summary, expanded
        self.note = note

    def cell(self, columns):
        if self.note:
            label = _TitleWithNote(self.title, self.note)
            return _BlockSpan(widget=label, content=label, columns=columns, bold=self.bold)
        return Span(self.title, columns, bold=self.bold)


def group(title, bold=True, collapsible=False, summary='', expanded=False, note=''):
    """A group's title row for `Table.set_rows`: one cell across every column, bold; with
    `collapsible` it opens and closes the rows under it (closed unless `expanded`), with `summary`
    after the title. `note`: a sentence after the title of a row that is not collapsible, in the look of
    `summary`; it wraps where `summary` would be cut."""
    return _Group(str(title), bold, collapsible, str(summary), expanded, str(note))


@dataclass(frozen=True)
class _BlockSpan(Span, Block):
    """A cell across several columns whose widget wraps with them: fomantic-qt has each of the two, and asks
    for them apart."""


class _TitleWithNote(QLabel):
    """`group`'s title with its note. It asks for no more width than its longest word, so that a long note
    changes no column."""

    def __init__(self, title, note):
        super().__init__()
        small = round(root_px() * float(accordion.TOKENS['summaryFontSize'].removesuffix('em')))
        self.setObjectName('table_group_title')
        self.setTextFormat(Qt.RichText)
        self.setWordWrap(True)
        markup = (f'<b>{html.escape(title)}</b> <span style="font-size: {small}px; '
                  f'color: {accordion.TOKENS["summaryColor"]}">&nbsp;{html.escape(note)}</span>')
        self.setText(markup)
        self.setAccessibleName(f'{title} {note}')
        self.setMinimumHeight(round(root_px() * LINE_HEIGHT_EM))      # on one line: as high as a text row

    def sizeHint(self):  # noqa: N802
        least = super().minimumSizeHint()
        return QSize(least.width(), self.heightForWidth(least.width()))


class Table(fomantic_table.Table):
    rowActivated = Signal(int)      # a row was clicked or chosen with the keys (row index)
    inertCellClicked = Signal(int, int)     # a click beside the widget of a cell in `inert_columns`
    _pressed_cell = None            # (row, column) where the left button went down
    _slide_shown = None             # the FoldSlide while a group slides
    _prepared = None                # the size of the window that `_prepare` has run for

    def __init__(self, headers, collapsing=(), parent=None, overflow_wrap='normal', definition=False):
        # overflow_wrap='anywhere': a long path breaks in its cell instead of widening the page
        super().__init__(tuple(headers), (), celled=True, striped=True, selectable=True,
                         compact=True, width=None, parent=parent, collapsing=collapsing,
                         overflow_wrap=overflow_wrap, definition=definition)
        self._tips = {}             # (row, column) -> tooltip text set by the caller
        self._activatable = False
        self._inert = ()
        self._active = None
        self._grow = False

    # -- rows --------------------------------------------------------------------------------
    def set_rows(self, rows, indents=None):
        """Replace the body (see the module docstring); every tooltip set before is dropped."""
        n = len(self.headers)
        specs = []
        for i, row in enumerate(rows):
            level = int(indents[i]) if indents is not None and i < len(indents) else 0
            if isinstance(row, _Group):
                specs.append(RowSpec((row.cell(n),),
                                     collapsible=row.collapsible, expanded=row.expanded,
                                     summary=row.summary))
            elif isinstance(row, RowSpec):
                specs.append(row)
            else:
                cells = tuple(row)
                cells += ('',) * (n - len(cells))
                specs.append(RowSpec(cells, None, level))
        self.end_slide()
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
                                            self.very_basic, wraps=False,
                                            definition=self.definition)[1][column]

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

    def _tip_at(self, pos):
        """(text, rectangle it belongs to) of the tooltip at `pos`; ('', None) for none."""
        row, column = self.cell_at(pos)
        if row >= 0:
            return self.tooltip(row, column), self.cell_rect(row, column)
        column = self.header_at(pos)
        if column >= 0:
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

    def mousePressEvent(self, event):
        self._pressed_cell = self.cell_at(event.position()) if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._activatable and event.button() == Qt.LeftButton:
            row, column = self.cell_at(event.position())
            if row < 0 or self.is_group(row):
                pass
            elif column not in self._inert:
                self.rowActivated.emit(row)
            elif self._pressed_cell == (row, column):
                self.inertCellClicked.emit(row, column)
            self._pressed_cell = None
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
            if not event.isAutoRepeat():    # a held key acts once (#400); a held arrow moves on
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

    # -- opening and closing with the page -----------------------------------------------------
    def grow_with_page(self):
        """A group that opens or closes lays the page out once and slides in pictures (#328)."""
        self._grow = True

    def open_group(self, row, animate=True):
        self._fold(row, True, animate)

    def close_group(self, row, animate=True):
        self._fold(row, False, animate)

    def _own_fold(self, row, opening, animate=False):
        """fomantic-qt's way to that state."""
        if opening:
            super().open_group(row, animate)
        else:
            super().close_group(row, animate)

    def _fold(self, row, opening, animate):
        slide = self._slide_shown
        if slide is not None and not (animate and slide.row == row):
            self.end_slide()
            slide = None
        area = scroll_area_of(self) if self._grow and self.isVisible() else None
        place = functools.partial(self._own_fold, row)
        if not animate or area is None:
            self._own_fold(row, opening, animate)
        elif self.group_open(row) == opening:
            return                          # there, or on the way there
        elif slide is not None:
            slide.turn(opening, place, grow_at_once)
        elif motion.motion_reduced():
            place(opening)
            settle(self, grow_at_once)
        else:
            slide = FoldSlide.start(self, row, area, opening, place, grow_at_once)
            self._slide_shown = slide if slide is not None and slide.runs() else None

    def group_phase(self, row):
        slide = self._slide_shown
        if slide is not None and slide.row == row:
            return 'opening' if slide.opening else 'closing'
        return super().group_phase(row)

    def slide(self):
        """The FoldSlide that runs now, or None."""
        return self._slide_shown

    def end_slide(self):
        """A group that slides is in its final state at once."""
        if self._slide_shown is not None:
            self._slide_shown.finish()

    def slide_ended(self, slide):
        """`slide` is over (it says so itself)."""
        if self._slide_shown is slide:
            self._slide_shown = None

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._grow:
            motion.ask_for_reduced_motion()     # so that the first click has the answer

    def mouseMoveEvent(self, event):  # noqa: N802
        super().mouseMoveEvent(event)
        if self._grow and self.row_at(event.position()) in self.groups():
            self._prepare()

    def _prepare(self):
        """The pointer is on a title: what the first picture of a window costs is paid now, and not
        between the click and the slide."""
        area, size = scroll_area_of(self), self.window().size()
        if area is not None and size != self._prepared and self._slide_shown is None:
            self._prepared = size
            prepare(area)


def scroll_area_of(widget):
    """The scroll area whose page `widget` is on, or None."""
    while (parent := widget.parentWidget()) is not None and not widget.isWindow():
        area = parent.parentWidget()
        if isinstance(area, QScrollArea) and area.widget() is widget:
            return area
        widget = parent
    return None


def grow_at_once(widget):
    """Size every widget from `widget` up to the scroll area's content to what `widget` asks for
    now, from the top down, before any layout on the way runs (#188).

    Qt climbs one level per pass of the event loop: each layout fits its content into the size it
    still has, then asks its parent. The settings page is six widgets deep, so for several passes
    the layouts on the way would fit the taller table into their old height by squeezing their
    other children. Without a scroll area above (a window of its own) nothing is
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
