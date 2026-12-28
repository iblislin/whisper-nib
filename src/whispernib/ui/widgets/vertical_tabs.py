# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui vertical tabular menu`: a column of icon + text items at the left, the selected item's page
in a segment at its right (menu.css `.ui.vertical.tabular.menu`, rc.5 item 16).

It answers like a QTabWidget where the application needs that (`addTab`, `insertTab`,
`tabText`, `widget`, `count`, `currentIndex`, `setCurrentIndex`, `currentChanged`,
`setTabVisible`, `isTabVisible`), plus what a tab bar cannot do:

- `add_header(text)` / `insert_header(tab_index, text)`: a `ui dividing header` between groups
  of items (a header is not a tab; it hides with the last visible item of its group);
- the column keeps its natural width and scrolls with the Qt default scroll bar when the items
  do not fit the height (items are compact, about 40 px, so most windows need no scrolling).

The selected item is bold; its width is measured bold so the column never changes width when
the selection moves. Items take the keyboard focus with Tab only (a click selects without
leaving a focus ring); Up / Down move the selection among the visible items.

The selected item's box glides from the old item to the new one (`_Highlight`, #147) while the
page itself changes at once; with less motion asked for, it is simply at the new item.
"""
import contextlib
import math

import shiboken6
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStyle,
    QStyleOptionButton, QStylePainter, QVBoxLayout, QWidget,
)

from whispernib import pace_watch
from whispernib.ui import motion, tokens
from whispernib.ui.stylesheet import ROLE

from .header import DividingHeader
from .live_animation import live_animation, while_alive


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


@contextlib.contextmanager
def bar_from_the_start(area, room):
    """Show the page `area` in `room` (a QSize) with its scroll bar from the first moment, if it needs one
    (#409). A page that was never shown may not know its height yet: Qt then lays it out over the whole
    width, finds that it is too high, shows the bar, and lays all of it out again for the width that is
    left. The rule is Qt's own (QScrollAreaPrivate::updateScrollBars): too high at the whole width."""
    policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded
    body = area.widget() if isinstance(area, QScrollArea) else None
    if (body is None or area.isVisible() or not area.widgetResizable()
            or area.verticalScrollBarPolicy() != policy or area.verticalScrollBar().maximum() > 0):
        yield
        return
    frame = 2 * area.frameWidth()
    height = body.minimumSizeHint().height()
    if body.sizePolicy().hasHeightForWidth() or body.hasHeightForWidth():
        height = max(height, body.heightForWidth(room.width() - frame))
    if height <= room.height() - frame:
        yield
        return
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    try:
        yield
    finally:
        if shiboken6.isValid(area):
            area.setVerticalScrollBarPolicy(policy)     # (by now the bar has something to scroll)


def _with_gap(icon, side, gap, dpr):
    """`icon` (square, `side` logical px) on a strip `gap` px wider, glyph at the left."""
    source = icon.pixmap(QSize(side, side), dpr)
    if source.isNull():
        return icon
    strip = QPixmap(round((side + gap) * dpr), round(side * dpr))
    strip.setDevicePixelRatio(dpr)      # before painting: the glyph is placed in logical px
    strip.fill(Qt.transparent)
    painter = QPainter(strip)
    painter.drawPixmap(0, 0, source)
    painter.end()
    return QIcon(strip)


class _TabButton(QPushButton):
    """One item. Checkable, but never un-checked by a click on itself."""

    def __init__(self, text, icon, owner):
        super().__init__(text)
        self._owner = owner
        self._mark = None       # the colour of the dot at the right end (set_tab_mark)
        self._fading = None     # the colour of a removed dot that is still fading out
        self._fade_curve = motion.cubic_bezier_curve(*tokens.EASE_IN_OUT)
        self._fade = live_animation(self)           # one per item, runs 0 to 1; curve applied below
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setDuration(tokens.DURATION_FAST_MS)
        self._fade.valueChanged.connect(while_alive(self, self._fade_tick))
        self.setProperty(ROLE, 'vtab')
        self.setCheckable(True)
        self.setFocusPolicy(Qt.TabFocus)
        base = _base(self)
        side = tokens.px(tokens.VTAB_ICON_EM, base)
        gap = tokens.px(tokens.VTAB_ICON_GAP_EM, base)
        # Qt puts a fixed 4 px between a button's icon and its text; the item's gap is wider,
        # so the icon is drawn on a transparent strip that adds the difference
        self.setIcon(_with_gap(icon, side, gap, self.devicePixelRatioF()))
        self.setIconSize(QSize(side + gap, side))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def nextCheckState(self):
        # clicking the selected item keeps it selected (a tab is not a toggle)
        self.setChecked(True)

    def _option(self, selected):
        """The style option of this item, in the selected look or the plain one."""
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.state &= ~(QStyle.State_On | QStyle.State_Off)
        option.state |= QStyle.State_On if selected else QStyle.State_Off
        return option

    def _draw_label(self, painter, selected):
        """Icon and text alone, as the style sheet draws them inside the item's box."""
        option = self._option(selected)
        option.rect = self.style().subElementRect(QStyle.SE_PushButtonContents, option, self)
        self.style().drawControl(QStyle.CE_PushButtonLabel, option, painter, self)

    def _mixed_label(self, share):
        """The label `share` of the way from the plain look to the selected one. Both are drawn
        from the same left edge and mixed pixel by pixel, so the text turns bold without moving
        (its own width does not matter to the column, see `bold_width`)."""
        ratio = self.devicePixelRatioF()
        layer = QPixmap(QSize(round(self.width() * ratio), round(self.height() * ratio)))
        layer.setDevicePixelRatio(ratio)
        layer.fill(Qt.transparent)
        painter = QPainter(layer)
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setOpacity(1.0 - share)
        self._draw_label(painter, False)
        painter.setCompositionMode(QPainter.CompositionMode_Plus)
        painter.setOpacity(share)
        self._draw_label(painter, True)
        painter.end()
        return layer

    def paintEvent(self, event):
        """The white box of the selected item is not painted here: it is the column's one
        highlight, under the items (`_Highlight`). The label follows how much of the item the
        highlight covers."""
        top, bottom = self._owner._highlight.span()
        share = max(0.0, min(bottom, self.y() + self.height()) - max(top, self.y())) / self.height()
        painter = QStylePainter(self)       # what QPushButton paints with: it smooths the icon
        if not self.isChecked():
            if share > 0:       # its divider and focus line pass behind the highlight too
                whole = QRegion(self.rect())
                painter.setClipRegion(whole.subtracted(QRegion(
                    0, round(top - self.y()), self.width(), round(bottom - top))))
            self.style().drawControl(QStyle.CE_PushButtonBevel, self._option(False), painter, self)
            painter.setClipping(False)
        if 0 < share < 1:
            painter.setRenderHint(QPainter.SmoothPixmapTransform, False)    # drawn to scale
            painter.drawPixmap(0, 0, self._mixed_label(share))
        else:
            self._draw_label(painter, share > 0)
        if self._mark is not None:
            self._draw_mark(painter, self._mark, 1.0)
        elif self._fading is not None:
            self._draw_mark(painter, self._fading, self.fade_opacity())
        painter.end()

    def set_mark(self, colour):
        """Show the dot in `colour` at once, or remove it: a removed dot keeps its colour and
        fades out over DURATION_FAST_MS (at once with less motion, or while the item is not
        shown). A new colour during the fade stops it."""
        if colour:
            self._fade.stop()
            self._fading = None
            self._mark = colour
        elif self._mark is not None:
            self._fading, self._mark = self._mark, None
            if self.isVisible() and not motion.motion_reduced():
                self._fade.start()
            else:
                self._fading = None
        self.update()

    def fade_opacity(self):
        """How much of a removed dot is left: 1 at the start of the fade, 0 at its end."""
        progress = self._fade.currentTime() / max(1, self._fade.duration())
        return 1.0 - self._fade_curve.valueForProgress(min(1.0, progress))

    def fading_mark(self):
        """The colour of the removed dot that is still fading out, or None."""
        return self._fading

    def _fade_tick(self, _value):
        if self._fade.currentTime() >= self._fade.duration():
            self._fading = None
        self.update()

    def _draw_mark(self, painter, colour, opacity):
        # centred in the item's right padding, which the text never reaches
        base = _base(self)
        size = tokens.px(tokens.EMPTY_CIRCLE_EM, base)
        padding = tokens.px(tokens.VTAB_PADDING_EM[1], base)
        centre = QPointF(self.width() - 1 - padding / 2, self.height() / 2)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colour))
        painter.setOpacity(opacity)
        painter.drawEllipse(QRectF(centre.x() - size / 2, centre.y() - size / 2, size, size))

    def bold_width(self):
        """The item's width with its text in bold (the selected look), so that the column does
        not change width when the selection moves."""
        font = self.font()
        font.setBold(True)
        wanted = QFontMetrics(font).horizontalAdvance(self.text())
        plain = QFontMetrics(self.font()).horizontalAdvance(self.text())
        return self.sizeHint().width() + max(0, wanted - plain)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            # a key held down steps faster than the highlight glides: then it jumps along
            self._owner._move_selection(-1 if event.key() == Qt.Key_Up else 1,
                                        glide=not event.isAutoRepeat())
            event.accept()
            return
        super().keyPressEvent(event)


class _Column(QWidget):
    """The column's inside: draws the divider line down its right edge (the border an item has
    when it is not selected), under the items and the empty space below them."""
    resized = Signal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QPen(QColor(tokens.BORDER_SEGMENT), 1))
        x = self.width() - 1
        painter.drawLine(x, 0, x, self.height())
        painter.end()


class _Highlight(QWidget):
    """The box of the selected item (white, joined to the pane at its right): one for the column,
    gliding from the old item to the new one (#147).

    It lies over the whole column, below the items and the headers, whose text stays readable
    while it passes (#153), and draws the box the style sheet gives the selected item (`:checked`, and its focus border) at the item's place
    plus what is left of the glide. At rest that is the item's own place, read when it paints:
    a resize, an inserted or hidden entry or a longer text needs no word to it."""

    def __init__(self, owner, column):
        super().__init__(column)
        self._owner = owner
        self._shown = None          # the span of the last frame, to repaint what it leaves
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        column.resized.connect(self._cover)
        self.glide = motion.Glide(tokens.VTAB_GLIDE_MS, tokens.EASE_IN_OUT, self)
        self.glide.moved.connect(self._moved)
        pace_watch.follow('page marker', self, self.glide.animation)

    def _cover(self):
        self.setGeometry(self.parentWidget().rect())

    def span(self):
        """(top, bottom) in the column, on whole device pixels while it glides."""
        button = self._owner._current_button()
        if button is None or button.isHidden():
            return 0.0, 0.0
        top = float(button.y())
        if self.glide.is_running():
            ratio = self.devicePixelRatioF()
            top = max(0, round((top + self.glide.remaining()) * ratio)) / ratio
        return top, top + button.height()

    def go(self, old_top, glide):
        """The selection changed: glide from `old_top` to the new item, or be there at once."""
        if glide:
            self.glide.start(old_top - self._owner._current_button().y())
        else:
            self.glide.stop()
        self._moved()

    def _moved(self):
        """Repaint the items between the last frame and this one, whole: an item's label changes
        as far as the highlight covers it."""
        now = self.span()
        before, self._shown = self._shown or now, now
        top, bottom = min(before[0], now[0]), max(before[1], now[1])
        for entry in self._owner._tabs():
            button = entry[2]
            if button.y() < bottom and button.y() + button.height() > top:
                top, bottom = min(top, button.y()), max(bottom, button.y() + button.height())
        self.update(0, math.floor(top), self.width(), math.ceil(bottom) - math.floor(top) + 1)

    def paintEvent(self, event):
        top, bottom = self.span()
        if bottom <= top:
            return
        button = self._owner._current_button()
        painter = QStylePainter(self)
        painter.translate(button.x(), top)
        painter.setClipRect(button.rect())      # as the item's own painting is
        button.style().drawControl(QStyle.CE_PushButtonBevel, button._option(True), painter, button)
        painter.end()


class _Header(DividingHeader):
    """A `ui dividing header` of the column: fomantic-qt's `Header`, in the column's own margins
    (`VTAB_HEADER_MARGIN_EM`) and with the items' side padding."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent, margin_em=tokens.VTAB_HEADER_MARGIN_EM,
                         side_em=tokens.VTAB_PADDING_EM[1])


class VerticalTabs(QWidget):
    currentChanged = Signal(int)
    # emitted just BEFORE the page of a real change is switched in (with its index), so a
    # listener can time the whole switch, show events and layout included
    switching = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = []      # ('tab', page, button) or ('header', widget), display order
        self._current = -1
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setProperty(ROLE, 'vtabs-scroll')
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._column = _Column()
        self._column.setProperty(ROLE, 'vtabs-column')
        self._column_layout = QVBoxLayout(self._column)
        self._column_layout.setContentsMargins(0, 0, 0, 0)
        self._column_layout.setSpacing(0)
        self._column_layout.addStretch(1)
        self._highlight = _Highlight(self, self._column)
        self._scroll.setWidget(self._column)
        row.addWidget(self._scroll)

        self._pane = QFrame()
        self._pane.setProperty(ROLE, 'vtabs-pane')
        pane_layout = QVBoxLayout(self._pane)
        pane_layout.setContentsMargins(0, 0, 0, 0)
        self._stack = QStackedWidget()
        pane_layout.addWidget(self._stack)
        row.addWidget(self._pane, 1)

    # -- QTabWidget-like API -----------------------------------------------------------------
    def addTab(self, widget, text, icon=None):
        return self.insertTab(self.count(), widget, text, icon)

    def insertTab(self, index, widget, text, icon=None):
        button = _TabButton(text, icon if icon is not None else QIcon(), self)
        button.clicked.connect(lambda _checked=False, b=button: self._clicked(b))
        position = self._entry_position(index)
        self._entries.insert(position, ('tab', widget, button))
        self._stack.insertWidget(index, widget)
        if self._current >= index:
            self._current += 1
        self._relayout()
        if self._current < 0:
            self._select(index)
        else:
            self._sync_checks()
        return index

    def count(self):
        return len(self._tabs())

    def widget(self, index):
        return self._tabs()[index][1]

    def indexOf(self, widget):
        """The index of the tab showing `widget`, or -1."""
        for index, entry in enumerate(self._tabs()):
            if entry[1] is widget:
                return index
        return -1

    def tabText(self, index):
        return self._tabs()[index][2].text()

    def setTabText(self, index, text):
        self._tabs()[index][2].setText(text)
        self._fit_column()

    def currentIndex(self):
        return self._current

    def currentWidget(self):
        return self.widget(self._current) if self._current >= 0 else None

    def setCurrentIndex(self, index):
        if 0 <= index < self.count():
            self._select(index)

    def page_room(self):
        """The size a page gets (a QSize), also while the window was never shown: its layouts hand their
        sizes down only when they are asked to."""
        if not self.isVisible():
            for widget in (self.window(), self, self._pane):
                layout = QWidget.layout(widget)
                if layout is not None:
                    layout.activate()
        return self._stack.size()

    def setTabVisible(self, index, visible):
        button = self._tabs()[index][2]
        button.setVisible(bool(visible))
        if not visible and index == self._current:
            for step in (1, -1):
                other = self._visible_neighbour(index, step)
                if other is not None:
                    self._select(other)
                    break
        self._update_headers()
        self._fit_column()

    def isTabVisible(self, index):
        return not self._tabs()[index][2].isHidden()

    # -- what a tab bar does not have --------------------------------------------------------
    def add_header(self, text):
        """A dividing header after the items added so far."""
        return self.insert_header(self.count(), text)

    def insert_header(self, tab_index, text):
        """A dividing header in front of the item `tab_index`."""
        header = _Header(text)
        self._entries.insert(self._entry_position(tab_index), ('header', header))
        self._relayout()
        return header

    def headers(self):
        return [e[1] for e in self._entries if e[0] == 'header']

    def tab_button(self, index):
        return self._tabs()[index][2]

    def set_tab_mark(self, index, colour, tooltip=''):
        """A dot of `colour` at the right end of item `index` (Fomantic `ui empty circular
        label`), with `tooltip` on the item while it is shown, also as its accessible
        description so the dot is not said by colour alone; `colour` None removes both, the dot
        itself fading out (the tooltip and the description go at once: the state changed now)."""
        button = self._tabs()[index][2]
        button.setToolTip(tooltip if colour else '')
        button.setAccessibleDescription(tooltip if colour else '')
        button.set_mark(colour or None)

    def tab_mark(self, index):
        """The colour of item `index`'s dot, or None."""
        return self._tabs()[index][2]._mark

    def column_scroll(self):
        return self._scroll

    def column_width(self):
        """The column's natural width (widest item or header, bold), without a scroll bar."""
        width = 0
        for entry in self._entries:
            widget = entry[2] if entry[0] == 'tab' else entry[1]
            if widget.isHidden():
                continue
            width = max(width, entry[2].bold_width() if entry[0] == 'tab'
                        else widget.sizeHint().width())
        return width

    def column_reserve(self):
        """The width to give the column when sizing a window: its natural width plus the room
        of the scroll bar it shows once the items do not fit the height."""
        return self.column_width() + self._scroll.verticalScrollBar().sizeHint().width()

    def pane_frame_width(self):
        """What the pane's frame (the stylesheet's border) takes from a page's width, both
        sides together; measured on the polished pane."""
        self._pane.ensurePolished()
        margins = self._pane.contentsMargins()
        return margins.left() + margins.right()

    def pane_frame_height(self):
        """The same for a page's height: above and below together."""
        self._pane.ensurePolished()
        margins = self._pane.contentsMargins()
        return margins.top() + margins.bottom()

    # -- internals ---------------------------------------------------------------------------
    def _tabs(self):
        return [e for e in self._entries if e[0] == 'tab']

    def _entry_position(self, tab_index):
        """Where in the display order a new entry goes so that it sits in front of tab
        `tab_index` (after the entries of the tab before it when `tab_index` is the end)."""
        seen = 0
        for position, entry in enumerate(self._entries):
            if entry[0] == 'tab':
                if seen == tab_index:
                    return position
                seen += 1
        return len(self._entries)

    def _relayout(self):
        layout = self._column_layout
        while layout.count():
            layout.takeAt(0)
        for entry in self._entries:
            layout.addWidget(entry[2] if entry[0] == 'tab' else entry[1])
        layout.addStretch(1)
        self._highlight.lower()         # below the items and the headers, children of the column too
        self._update_headers()
        self._fit_column()

    def _update_headers(self):
        """A header is shown while some item of its group (up to the next header) is."""
        group_visible = False
        for entry in reversed(self._entries):
            if entry[0] == 'tab':
                group_visible = group_visible or not entry[2].isHidden()
            else:
                entry[1].setVisible(group_visible)
                group_visible = False

    def _fit_column(self):
        """The column is as wide as its widest entry, plus a scroll bar's width when the items
        are taller than the column."""
        width = self.column_width()
        for entry in self._entries:
            if entry[0] == 'tab':
                entry[2].setMinimumWidth(width)
        needed = self._column.sizeHint().height()
        bar = self._scroll.verticalScrollBar().sizeHint().width() \
            if needed > self._scroll.viewport().height() and self.isVisible() else 0
        self._scroll.setFixedWidth(width + bar)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_column()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_column()
        self._scroll_to_current()
        motion.ask_for_reduced_motion()     # so that the first click has an answer

    def _clicked(self, button):
        for index, entry in enumerate(self._tabs()):
            if entry[2] is button:
                self._select(index, clicked=True)
                return

    def _current_button(self):
        return self._tabs()[self._current][2] if self._current >= 0 else None

    def _select(self, index, glide=True, clicked=False):
        """Show page `index`. The page, the checked item and the signal change here, at once;
        only the highlight takes its time (`glide`), and the column itself when it must scroll
        to show an item half out of view that was `clicked`."""
        changed = index != self._current
        glide = glide and self._current >= 0 and self.isVisible() and not motion.motion_reduced()
        old_top = self._highlight.span()[0]
        if changed:
            self.switching.emit(index)
        self._current = index
        with bar_from_the_start(self._stack.widget(index), self._stack.size()):
            self._stack.setCurrentIndex(index)
        self._sync_checks()
        if changed:
            self._highlight.go(old_top, glide)
        self._scroll_to_current(glide and clicked)
        if changed:
            self.currentChanged.emit(index)

    def _sync_checks(self):
        for position, entry in enumerate(self._tabs()):
            entry[2].setChecked(position == self._current)
        self._fit_column()

    def _scroll_to_current(self, glide=False):
        if self._current >= 0 and self.isVisible():
            button = self._current_button()
            if glide:
                motion.glide_to(self._scroll, button, tokens.VTAB_GLIDE_MS, tokens.EASE_IN_OUT)
            else:
                self._scroll.ensureWidgetVisible(button, 0, 0)

    def _visible_neighbour(self, index, step):
        tabs = self._tabs()
        i = index + step
        while 0 <= i < len(tabs):
            if not tabs[i][2].isHidden():
                return i
            i += step
        return None

    def _move_selection(self, step, glide=True):
        other = self._visible_neighbour(self._current, step)
        if other is not None:
            self._select(other, glide=glide)
            self._tabs()[other][2].setFocus()
