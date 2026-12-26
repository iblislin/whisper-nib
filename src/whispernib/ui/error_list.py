# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 診斷 page's 「最近的錯誤」 as a Qt item view (#110): a `QListView` over a model, one item per
failure, painted by `ErrorDelegate` as one row of a Fomantic `ui compact celled striped
selectable table` (time, category, one plain line, the 「詳細」 and 「複製」 buttons), under a
header strip, inside the `table` frame of every other table (`ErrorTable`).

Why a view and not a table of widgets (`ui/widgets/table.py`): a full list is 50 rows, and a row of widgets is
a frame, three labels and two buttons -- 350 widgets, built on the first visit (~170 ms) and again
for every row opened or closed. A view paints only the rows that are on screen and holds no widget
per row; opening a row changes that row's height, measures that row alone (the delegate keeps the
height of every row it has measured), and creates nothing.

The look is table.css, from the theme's tokens: the stripe (every second row) or, under the pointer,
the hover over the WHOLE row (its detail included), a 1 px divider above each row and between the
columns, the `.ui.compact.table td` padding. The two buttons are painted as `ui button`s (the grey
button's tokens, hover and pressed looks) and answer the mouse; the list answers the keyboard: Tab
reaches it, the arrows move between the rows, Enter or Space opens or closes the row, Ctrl+C
copies it. The roles below are what the delegate reads from the model
(recent_errors.ErrorsModel); the view itself knows nothing of `error_log`.
"""
import re
from collections import namedtuple

from PySide6.QtCore import QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QFont, QFontDatabase, QFontInfo, QFontMetrics, QKeySequence, QPainter, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import (
    QFrame, QListView, QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from whisperwriter.ui import theme
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.colour import qcolor

ZERO_WIDTH_SPACE = '\u200b'
_LONG_WORD = 24
_BREAK_AFTER = re.compile(r'([\\/_.\-:=,])')


def breakable(text):
    """`text` with a zero-width space after the separators of any word longer than a line
    would hold, so a path wraps (display only). It was the former in-repo table's (#205 moved the
    tables to fomantic-qt, which breaks a path itself); this view lays its text out with Qt."""
    def one(word):
        return _BREAK_AFTER.sub(r'\1' + ZERO_WIDTH_SPACE, word) if len(word) > _LONG_WORD else word
    return ''.join(one(part) for part in re.split(r'(\s+)', str(text)))

TIME_ROLE = Qt.UserRole + 1         # '2026-12-11 10:00:00'
CATEGORY_ROLE = Qt.UserRole + 2     # 'GPU'
SUMMARY_ROLE = Qt.UserRole + 3      # the one plain line (also the DisplayRole)
EXPANDED_ROLE = Qt.UserRole + 4     # True while the row shows its detail
DETAIL_ROLE = Qt.UserRole + 5       # (advice, fallback note or '', 'Type: message', traceback)
KEY_ROLE = Qt.UserRole + 6          # what identifies the failure across refreshes
SIGNATURE_ROLE = Qt.UserRole + 7    # (key, expanded): what a row's height depends on besides its width

LIST_ROLE = 'error-list'            # the list's `semanticRole`, what the stylesheet's rule names
STRETCH = (3, 2, 6)                 # time, category, what happened: they share what the buttons leave
DETAILS, COLLAPSE, COPY = 'details', 'collapse', 'copy'     # the buttons' names (and the labels')
TRACEBACK = 3                       # the index of the traceback in DETAIL_ROLE's tuple
# The heights kept: the log's rows at a few widths. A window that is dragged asks at every width.
HEIGHT_CACHE_SIZE = 1024

Lengths = namedtuple('Lengths', 'pad_v pad_h gap button_h part_gap')


def lengths(font):
    """The table's lengths in pixels, from `font`'s size: the cell padding, the gap between the
    buttons, a button's height, and the gap between the parts of an open row."""
    base = max(1, QFontInfo(font).pixelSize())
    return Lengths(theme.px(theme.CELL_PADDING_EM[0], base), theme.px(theme.CELL_PADDING_EM[1], base),
                   theme.px(theme.LABELS_GAP_EM, base),
                   QFontMetrics(font).lineSpacing() + 2 * theme.px(theme.BUTTON_PADDING_EM[0], base),
                   theme.px(theme.LABELS_GAP_EM / 2, base))


def wrapped(text, font, width):
    """(QTextLayout, height in px) of `text` laid out in `width`: wrapped at the spaces and, for a
    word longer than the line (a path in a traceback), anywhere."""
    layout = QTextLayout(str(text).replace('\n', ' '), font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    height = 0.0
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1, width))
        line.setPosition(QPointF(0, height))
        height += line.height()
    layout.endLayout()
    return layout, height


def mono_font():
    """The traceback's font: the system's fixed font at the base size."""
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    font.setPointSize(theme.BASE_FONT_PT)
    return font


class ErrorDelegate(QStyledItemDelegate):
    """Paints a row, measures it, and says where its parts are (`columns`, `button_rects`).

    The height of a row is kept per (failure, line, width, font, open or closed): showing the list
    again, scrolling and opening ANOTHER row measure nothing, and `measured` counts what was."""

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        self._width = 0
        self._heights = {}
        self.measured = 0           # rows measured so far
        self.painted = 0            # rows painted so far
        self.labels = {DETAILS: 'Details', COLLAPSE: 'Collapse', COPY: 'Copy'}

    # -- geometry ----------------------------------------------------------------------------------
    def set_width(self, width):
        self._width = int(width)

    def width(self):
        return self._width

    def forget(self):
        """Drop every kept height (the list was replaced)."""
        self._heights.clear()

    def _base(self):
        return max(1, QFontInfo(self._view.font()).pixelSize())

    def _button_font(self):
        font = QFont(self._view.font())
        font.setBold(True)
        return font

    def button_widths(self):
        """{DETAILS: px, COPY: px}: a button is as wide as its word and 1.5 em of padding each
        side; 「詳細」 keeps the width of 「收合」, so the button never changes size when it is pressed."""
        metrics = QFontMetrics(self._button_font())
        pad = 2 * theme.px(theme.BUTTON_PADDING_EM[1], self._base())
        return {DETAILS: pad + max(metrics.horizontalAdvance(self.labels[DETAILS]),
                                   metrics.horizontalAdvance(self.labels[COLLAPSE])),
                COPY: pad + metrics.horizontalAdvance(self.labels[COPY])}

    def columns(self, width=None):
        """The x edges of the four columns of a row `width` px wide: five numbers, 0 and `width` at
        the ends. The buttons' column is as wide as they and their padding need; the other three
        share the rest by STRETCH."""
        width = self._width if width is None else int(width)
        size = lengths(self._view.font())
        widths = self.button_widths()
        buttons = widths[DETAILS] + size.gap + widths[COPY] + 2 * size.pad_h + 1
        rest = max(0, width - buttons)
        edges, x = [0], 0.0
        for weight in STRETCH:
            x += rest * weight / sum(STRETCH)
            edges.append(round(x))
        edges.append(width)
        return edges

    def button_rects(self, row_rect, main_height):
        """{name: QRect} of the two buttons of the row at `row_rect` (a viewport rectangle) whose
        table line is `main_height` px high, vertically centred in that line."""
        size = lengths(self._view.font())
        widths = self.button_widths()
        top = row_rect.top() + 1 + (main_height - 1 - size.button_h) // 2
        left = row_rect.left() + self.columns(row_rect.width())[3] + 1 + size.pad_h
        details = QRect(left, top, widths[DETAILS], size.button_h)
        copy = QRect(details.right() + 1 + size.gap, top, widths[COPY], size.button_h)
        return {DETAILS: details, COPY: copy}

    def button_text(self, index, name):
        """The word on the button `name` of `index`'s row: 「詳細」 reads 「收合」 while it is open."""
        return self.labels[COLLAPSE if name == DETAILS and index.data(EXPANDED_ROLE) else name]

    def column_widths(self, width):
        """The text width of each of the first three columns: the cell less its padding and, but
        for the first, its left divider."""
        size = lengths(self._view.font())
        edges = self.columns(width)
        return [max(1, edges[n + 1] - edges[n] - 2 * size.pad_h - (1 if n else 0)) for n in range(3)]

    # -- measuring ---------------------------------------------------------------------------------
    def _parts(self, detail):
        """[(text, font)] of an open row's detail: the advice, the note, the exception line (all in
        the interface font) and the traceback (in the fixed font); an empty part is left out."""
        font = self._view.font()
        return [(text, mono_font() if n == TRACEBACK else font)
                for n, text in enumerate(detail) if text]

    def _measure(self, index, width):
        """(height of the table line, height of the whole row) of `index` at `width`."""
        self.measured += 1
        font = self._view.font()
        size = lengths(font)
        texts = (index.data(TIME_ROLE), index.data(CATEGORY_ROLE), index.data(SUMMARY_ROLE))
        text_h = max(wrapped(breakable(text or ''), font, w)[1]
                     for text, w in zip(texts, self.column_widths(width)))
        main = 1 + max(-int(-text_h // 1), size.button_h) + 2 * size.pad_v
        detail = index.data(DETAIL_ROLE)
        if not detail:
            return main, main
        total = main + 1 + 2 * size.pad_v
        for n, (text, part_font) in enumerate(self._parts(detail)):
            total += -int(-wrapped(text, part_font, max(1, width - 2 * size.pad_h))[1] // 1)
            total += size.part_gap if n else 0
        return main, total

    def row_heights(self, index, width=None):
        """(height of the row's table line, height of the whole row) at `width` (default: the
        view's); measured once per row, line and width."""
        width = self._width if width is None else int(width)
        if width <= 0:
            return 0, 0         # the list has no width yet: there is nothing to measure against
        key = (index.data(SIGNATURE_ROLE), width, self._base())
        found = self._heights.get(key)
        if found is None:
            if len(self._heights) >= HEIGHT_CACHE_SIZE:
                self._heights.clear()
            found = self._heights[key] = self._measure(index, width)
        return found

    def sizeHint(self, option, index):
        return QSize(self._width, self.row_heights(index)[1])

    # -- painting ----------------------------------------------------------------------------------
    def paint(self, painter, option, index):
        self.painted += 1
        view = self._view
        row = index.row()
        font = view.font()
        size = lengths(font)
        main, total = self.row_heights(index)
        rect = QRect(option.rect.left(), option.rect.top(), self._width, total)
        hovered = row == view.hover_row
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(rect, qcolor(theme.PAGE_BACKGROUND))
        if hovered:
            painter.fillRect(rect, qcolor(theme.ROW_HOVER))
        elif row % 2 == 1:
            painter.fillRect(rect, qcolor(theme.TABLE_STRIPE))
        divider = qcolor(theme.TABLE_ROW_BORDER)
        painter.fillRect(rect.left(), rect.top(), rect.width(), 1, divider)
        edges = self.columns(rect.width())
        for edge in edges[1:4]:
            painter.fillRect(rect.left() + edge, rect.top(), 1, main, divider)
        painter.setFont(font)
        painter.setPen(qcolor(theme.ROW_HOVER_TEXT if hovered else theme.TEXT))
        texts = (index.data(TIME_ROLE), index.data(CATEGORY_ROLE), index.data(SUMMARY_ROLE))
        for n, (text, width) in enumerate(zip(texts, self.column_widths(rect.width()))):
            layout, height = wrapped(breakable(text or ''), font, width)
            layout.draw(painter, QPointF(rect.left() + edges[n] + (1 if n else 0) + size.pad_h,
                                         rect.top() + 1 + (main - 1 - height) / 2))
        self._paint_buttons(painter, rect, main, index)
        detail = index.data(DETAIL_ROLE)
        if detail:
            painter.fillRect(rect.left(), rect.top() + main, rect.width(), 1, divider)
            painter.setPen(qcolor(theme.ROW_HOVER_TEXT if hovered else theme.TEXT))
            y = rect.top() + main + 1 + size.pad_v
            for n, (text, part_font) in enumerate(self._parts(detail)):
                layout, height = wrapped(text, part_font, max(1, rect.width() - 2 * size.pad_h))
                layout.draw(painter, QPointF(rect.left() + size.pad_h, y))
                y += -int(-height // 1) + size.part_gap
        if option.state & QStyle.State_HasFocus:
            ring = qcolor(theme.FOCUS_INPUT)    # a 1 px outline, on whole pixels
            for edge in (QRect(rect.left(), rect.top(), rect.width(), 1),
                         QRect(rect.left(), rect.bottom(), rect.width(), 1),
                         QRect(rect.left(), rect.top(), 1, rect.height()),
                         QRect(rect.right(), rect.top(), 1, rect.height())):
                painter.fillRect(edge, ring)
        painter.restore()

    def _paint_buttons(self, painter, rect, main, index):
        view = self._view
        row = index.row()
        painter.setFont(self._button_font())
        for name, box in self.button_rects(rect, main).items():
            state = (row, name)
            if view.pressed_button == state:
                background, text = theme.BUTTON_ACTIVE, theme.BUTTON_TEXT_ACTIVE
            elif view.hover_button == state:
                background, text = theme.BUTTON_HOVER, theme.BUTTON_TEXT_HOVER
            else:
                background, text = theme.BUTTON_BACKGROUND, theme.BUTTON_TEXT
            painter.setPen(Qt.NoPen)
            painter.setBrush(qcolor(background))
            painter.drawRoundedRect(box, theme.RADIUS_PX, theme.RADIUS_PX)
            painter.setPen(qcolor(text))
            painter.drawText(box, Qt.AlignCenter, self.button_text(index, name))
        painter.setBrush(Qt.NoBrush)


class ErrorListView(QListView):
    """The list: one item per failure, each as tall as its delegate says, the whole as tall as its
    rows (the page scrolls, the list does not), so only the rows that the page shows are painted.

    Signals: `detailsRequested(row)` and `copyRequested(row)` are the two buttons, by mouse or
    key; `columnsChanged(edges)` tells the header where the columns are."""

    detailsRequested = Signal(int)
    copyRequested = Signal(int)
    columnsChanged = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, LIST_ROLE)
        self.hover_row = -1
        self.hover_button = None        # (row, name) of the button under the pointer
        self.pressed_button = None      # the same of the one the mouse is down on (`pressed` is Qt's signal)
        self._delegate = ErrorDelegate(self)
        self.setItemDelegate(self._delegate)
        self.setSelectionMode(QListView.NoSelection)
        self.setEditTriggers(QListView.NoEditTriggers)
        self.setUniformItemSizes(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def delegate(self):
        return self._delegate

    def set_labels(self, details, collapse, copy):
        """The buttons' words (translated by the caller)."""
        self._delegate.labels = {DETAILS: details, COLLAPSE: collapse, COPY: copy}
        self._delegate.forget()
        self._relayout()

    def setModel(self, model):
        super().setModel(model)
        for signal in (model.rowsInserted, model.rowsRemoved, model.dataChanged):
            signal.connect(self._relayout)
        model.modelReset.connect(self._reset)

    # -- size --------------------------------------------------------------------------------------
    def content_height(self):
        """The height of all the rows at the list's width (0 until it has one)."""
        model = self.model()
        if model is None or self._delegate.width() <= 0:
            return 0
        return sum(self._delegate.row_heights(model.index(row))[1] for row in range(model.rowCount()))

    def sizeHint(self):
        return QSize(max(1, self._delegate.width()), self.content_height())

    def minimumSizeHint(self):
        return QSize(0, self.content_height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width()
        if width != self._delegate.width():
            self._delegate.set_width(width)
            self.columnsChanged.emit(self._delegate.columns(width))
            self._relayout()

    def _reset(self):
        self._delegate.forget()
        self.hover_row, self.hover_button, self.pressed_button = -1, None, None
        self._relayout()

    def _relayout(self, *_args):
        """The rows changed (came, went, opened, closed): lay the items out again -- the delegate
        measures only the rows it has not measured at this width -- and tell the page."""
        self.doItemsLayout()
        height = self.content_height()      # the page scrolls, so the list is as tall as its rows
        if height != self.height() or height != self.minimumHeight():
            self.setFixedHeight(height)
        self.updateGeometry()
        self.viewport().update()

    # -- where things are --------------------------------------------------------------------------
    def row_rect(self, row):
        """The viewport rectangle of `row`."""
        return self.visualRect(self.model().index(row))

    def button_rect(self, row, name):
        """The viewport rectangle of the 「詳細」 (DETAILS) or 「複製」 (COPY) button of `row`."""
        index = self.model().index(row)
        return self._delegate.button_rects(self.visualRect(index),
                                           self._delegate.row_heights(index)[0])[name]

    def button_at(self, pos):
        """(row, name) of the button at `pos` (viewport coordinates), or None."""
        index = self.indexAt(pos)
        if not index.isValid():
            return None
        rects = self._delegate.button_rects(self.visualRect(index),
                                            self._delegate.row_heights(index)[0])
        for name, box in rects.items():
            if box.contains(pos):
                return index.row(), name
        return None

    # -- the pointer -------------------------------------------------------------------------------
    def _track(self, pos):
        row = self.indexAt(pos).row() if pos is not None else -1
        button = self.button_at(pos) if row >= 0 else None
        if (row, button) != (self.hover_row, self.hover_button):
            for old in {self.hover_row, row}:
                self._repaint_row(old)
            self.hover_row, self.hover_button = row, button

    def _repaint_row(self, row):
        if 0 <= row < self.model().rowCount():
            self.viewport().update(self.row_rect(row))

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._track(event.position().toPoint())

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._track(None)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        button = self.button_at(pos) if event.button() == Qt.LeftButton else None
        index = self.indexAt(pos)
        if index.isValid():
            self.setCurrentIndex(index)
        if button is None:
            super().mousePressEvent(event)
            return
        self.pressed_button = button
        self._repaint_row(button[0])
        event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self.pressed_button = self.pressed_button, None
        if pressed is None:
            super().mouseReleaseEvent(event)
            return
        self._repaint_row(pressed[0])
        if self.button_at(event.position().toPoint()) == pressed:
            (self.detailsRequested if pressed[1] == DETAILS else self.copyRequested).emit(pressed[0])
        event.accept()

    def wheelEvent(self, event):
        event.ignore()          # the page scrolls, not the list

    # -- the keyboard ------------------------------------------------------------------------------
    def keyPressEvent(self, event):
        row = self.currentIndex().row()
        if row >= 0 and not event.modifiers() & ~Qt.KeypadModifier:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                if not event.isAutoRepeat():    # held down, it opened and closed them (#400)
                    self.detailsRequested.emit(row)
                event.accept()
                return
        if row >= 0 and event.matches(QKeySequence.Copy):
            if not event.isAutoRepeat():
                self.copyRequested.emit(row)
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if not self.currentIndex().isValid() and self.model() is not None and self.model().rowCount():
            self.setCurrentIndex(self.model().index(0))

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        self._reveal(current)

    def _reveal(self, index):
        """Scroll the page (the nearest scroll area above the list) so that the row shows."""
        if not index.isValid():
            return
        area = self.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is None or area.widget() is None:
            return
        rect = self.visualRect(index)
        top = self.viewport().mapTo(area.widget(), rect.topLeft())
        area.ensureVisible(top.x(), top.y() + rect.height(), 0, 0)
        area.ensureVisible(top.x(), top.y(), 0, 0)


class ErrorHeader(QWidget):
    """The table's header row (`.ui.table thead th`): bold titles on the header grey, a divider
    between the columns, at the columns of the list under it."""

    def __init__(self, titles, parent=None):
        super().__init__(parent)
        self._titles = list(titles)
        self._edges = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def titles(self):
        return list(self._titles)

    def set_edges(self, edges):
        self._edges = list(edges)
        self.update()

    def _font(self):
        font = QFont(self.font())
        font.setBold(True)
        return font

    def _pad(self):
        base = max(1, QFontInfo(self.font()).pixelSize())
        return (theme.px(theme.TABLE_HEADER_PADDING_EM[0], base),
                theme.px(theme.TABLE_HEADER_PADDING_EM[1], base))

    def sizeHint(self):
        return QSize(0, QFontMetrics(self._font()).lineSpacing() + 2 * self._pad()[0])

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), qcolor(theme.TABLE_HEADER_BACKGROUND))
        painter.setFont(self._font())
        painter.setPen(qcolor(theme.TEXT))
        metrics = QFontMetrics(self._font())
        pad_v, pad_h = self._pad()
        divider = qcolor(theme.TABLE_ROW_BORDER)
        for n, title in enumerate(self._titles):
            if n + 1 >= len(self._edges):
                break
            left, right = self._edges[n], self._edges[n + 1]
            if n:
                painter.fillRect(left, 0, 1, self.height(), divider)
            text = metrics.elidedText(title, Qt.ElideRight, max(1, right - left - 2 * pad_h))
            painter.setPen(qcolor(theme.TEXT))
            painter.drawText(QRect(left + (1 if n else 0) + pad_h, pad_v, right - left, metrics.lineSpacing()),
                             Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.end()


class ErrorTable(QFrame):
    """The header over the list, in the frame every table has (`QFrame[semanticRole="table"]`)."""

    def __init__(self, titles, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'table')
        self.header = ErrorHeader(titles)
        self.view = ErrorListView()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.view)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.view.columnsChanged.connect(self.header.set_edges)
