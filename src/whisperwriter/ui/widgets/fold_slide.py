# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`FoldSlide`: a table's group opens or closes with ONE layout of the page (#328).

fomantic-qt's own slide gives the table a new height on each frame, and the page around it is laid out
again each time: about 50 ms a frame on an old computer, so five visible jumps instead of a slide. Here
the page gets its final layout at once, and a light widget over the scroll area's viewport shows the way
there with two pictures of the page:

    folded:    what is in view with the group closed (the rows above, the title, all that is below)
    unfolded:  the title and the rows of the group, as they are with the group open

A frame only copies pixels: the rows are uncovered under their title and fade as fomantic-qt fades them,
what is below them moves, the chevron turns. The length and the curve are those of fomantic-qt's slide.

- The pictures are made and moved in whole device pixels, on the pixel grid of the window, so that text
  stays sharp and nothing jumps at the end with a scale of 125 or 150 % either.
- The scroll bar follows the height that is shown. A page that was scrolled to its end stays at its end.
- The mouse goes through to the page. Above the group the page is where the pictures show it, so a second
  click on the title turns the slide round. A press below it ends the slide and does nothing else, nor
  does the second half of a double click: the page has something else there than what the pictures showed.
- The wheel, a key, the scroll bar, another tab, a new size and a refresh of the list end it at once, in
  the final state (`finish`). A page that gets longer or shorter below the table does not: a worker's
  answer adds a line there (the count of the tokens). What is below moves when the slide is over.
"""
import math

import shiboken6
from fomantic_qt import table as fomantic_table
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QPainter, QPainterPath, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter import pace_watch
from whisperwriter.ui import motion, tokens
from .live_animation import live_animation, while_alive
from .page_picture import WindowPicture, to_window_pixels

_MODIFIERS = (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr,
              Qt.Key.Key_Meta)
_TOGGLES = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
_PRESSES = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)


def _row(value):
    """The device pixel an edge at `value` lies on."""
    return math.floor(value + 0.5)


class _Picture(WindowPicture):
    """The rows `top` to `bottom` (in the page's own coordinates) of a scrolled page."""

    def __init__(self, area, top, bottom):
        page, view = area.widget(), area.viewport()
        self.scroll = -page.y()
        self.origin = view.mapTo(view.window(), QPoint(0, 0))
        at = self.origin + QPoint(0, top - self.scroll)
        super().__init__(view.window(), QRect(at.x(), at.y(), view.width(), bottom - top),
                         lambda painter: page.render(
                             painter, at, QRegion(0, top, view.width(), bottom - top),
                             QWidget.RenderFlag.DrawWindowBackground | QWidget.RenderFlag.DrawChildren))

    def row(self, y):
        """The screen's row (of the window, in device pixels) that showed the page's `y`."""
        return _row((self.origin.y() + y - self.scroll) * self.ratio)

    def draw(self, painter, top, bottom, shift):
        """The screen's rows `top` to `bottom`, moved down by `shift`."""
        top, bottom = max(top, self.top), min(bottom, self.top + self.image.height())
        if bottom > top:
            painter.drawImage(QPoint(self.left, top + shift), self.image,
                              QRect(0, top - self.top, self.image.width(), bottom - top))


def prepare(area):
    """Before the first picture of a widget Qt sends every widget of the window the size it has got
    while it was hidden, on the other pages too: 1160 widgets, 0.2 s, once for each size of the window.
    A picture of one pixel does that, and costs nothing the next time."""
    _Picture(area, 0, 1)


def settle(table, grow):
    """The page's layout for what the table is now, all of it before anything is painted."""
    grow(table)
    # what the layouts asked for on the way (a wrapped text, a cell that is shown for the first time)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)


class FoldSlide(QWidget):
    """Over the viewport of `area` while the group under `row` of `table` slides. Made by `start`."""

    @classmethod
    def start(cls, table, row, area, opening, place, grow):
        """Put the group into its final state (`place(opening)`) and slide there. Returns the slide, or
        None when there is nothing to show: the group is out of sight."""
        view, bar = area.viewport(), area.verticalScrollBar()
        title = table.cell_rect(row, 0).toRect()
        top = table.mapTo(area.widget(), QPoint(0, 0)).y()
        title.translate(0, top)         # in the page's coordinates
        scroll = bar.value()

        def go(to):
            place(to)
            settle(table, grow)

        if not scroll < title.bottom() + 1 < scroll + view.height():
            go(opening)
            return None

        def folded():
            return _Picture(area, bar.value(), bar.value() + view.height())

        def unfolded():
            # (a little more: with a scale of 125 % the edge of a picture may cut a pixel in two)
            return _Picture(area, max(0, title.top() - 2), scroll + view.height())

        height, width, policy = table.height(), view.width(), area.verticalScrollBarPolicy()
        before = folded() if opening else unfolded()
        pages = [area.widget().height()]
        go(opening)
        if view.width() != width:
            # the scroll bar comes or goes with the group, and every width with it: it stays until
            # the end, so that both pictures have one width
            area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            if opening:
                go(False)
                height, before = table.height(), folded()
            go(opening)
        pages.append(area.widget().height())
        after = unfolded() if opening else folded()
        grown = abs(table.height() - height)
        moved = table.mapTo(area.widget(), QPoint(0, 0)).y() != top
        if moved or not grown or before.image.width() != after.image.width():
            area.setVerticalScrollBarPolicy(policy)     # not one page with a group more or less
            return None
        pictures = (before, after) if opening else (after, before)
        return cls(table, row, area, opening, pictures, title, grown, max(pages), scroll, policy)

    def __init__(self, table, row, area, opening, pictures, title, grown, page, scroll, policy):
        super().__init__(area.viewport())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table, self.row, self.area, self.opening = table, row, area, opening
        self._folded, self._unfolded = pictures
        self._title, self._seam = title, title.bottom() + 1     # in the page's coordinates
        self._grown = grown             # the height of the group's rows
        self._page = page               # the page's height with the group open
        self._scroll = scroll           # where the page is scrolled to while it is long enough
        self._policy = policy           # the scroll bar's, for the end
        lay = table.layout()
        at = table.mapTo(area.widget(), QPoint(0, 0))
        self._top = at.y()
        self._border = lay.border
        self._inner = (at.x() + lay.border, at.x() + table.width() - lay.border)
        # the table's round lower corners lie on the last row that shows, so they move with the rows
        self._last = not any(lay.shown[table.group_rows(row)[-1] + 1:])
        self._radius = fomantic_table.px(fomantic_table.TOKENS['borderRadius'])
        icon, _height, gap = fomantic_table.fold_icon_box()
        text = lay.contents[row][0]
        self._chevron = (at.x() + text.left() - gap - icon / 2, at.y() + text.center().y(),
                         icon / 2 + gap)        # its middle, and half the square round it
        self._part = 0.0 if opening else 1.0    # how much of the group shows
        self._turned = self._turn_from = self._part     # the chevron: 0 closed, 1 a quarter turn
        self._drawn = None              # where the page was scrolled to in the last frame
        self._own = False               # the bar and the layout change through this slide
        self._swallowing = False        # a press on the pictures ended it: see _swallow
        self._second_click = QTimer(self)
        self._second_click.setSingleShot(True)
        self._second_click.timeout.connect(self._swallow_no_more)
        self._over = False
        slide = table.group_animation(row)
        self._length = slide.duration()
        self._chevron_curve = motion.cubic_bezier_curve(*tokens.EASE_IN_OUT)
        self.animation = live_animation(self)
        self.animation.setEasingCurve(slide.easingCurve())
        self.animation.valueChanged.connect(while_alive(self, self._step))
        self.animation.finished.connect(while_alive(self, self.finish))
        pace_watch.follow('fold', self, self.animation)
        area.verticalScrollBar().valueChanged.connect(self._scrolled)
        area.verticalScrollBar().rangeChanged.connect(self._ranged)
        self._show_part()
        self.setGeometry(area.viewport().rect())
        self.show()
        self.raise_()
        QApplication.instance().installEventFilter(self)
        self._run()

    # -- the way -----------------------------------------------------------------------------
    def _run(self):
        self.animation.stop()
        end = 1.0 if self.opening else 0.0
        self._turn_from = self._turned
        self.animation.setStartValue(self._part)
        self.animation.setEndValue(end)
        self.animation.setDuration(max(1, round(self._length * abs(end - self._part))))
        self.animation.start()

    def turn(self, opening, place, grow):
        """The other way, from where it is."""
        self._own = True
        try:
            self._scroll = self.area.verticalScrollBar().value()
            place(opening)
            settle(self.table, grow)
        finally:
            self._own = False
        self.opening = opening
        self._show_part()
        self._run()

    def _step(self, value):
        if self._over:
            return
        if (not shiboken6.isValid(self.table)
                or self.devicePixelRatioF() != self._folded.ratio       # on another screen
                or self.table.mapTo(self.area.widget(), QPoint(0, 0)).y() != self._top):
            self.finish()
            return
        self._part = value
        done = min(1.0, self.animation.currentTime() / tokens.FOLD_CHEVRON_MS)
        self._turned = (self._turn_from + (float(self.opening) - self._turn_from)
                        * self._chevron_curve.valueForProgress(done))
        self._show_part()
        # above the title nothing changes, unless the page scrolls
        before, self._drawn = self._drawn, self._at()
        top = max(0, math.floor(self._title.top() - self._drawn)) if before == self._drawn else 0
        self.update(0, top, self.width(), self.height() - top)

    def _end_of_page(self):
        """The largest scroll position of the page as it is shown now."""
        return max(0.0, self._page - (1.0 - self._part) * self._grown - self.area.viewport().height())

    def _at(self):
        return min(float(self._scroll), self._end_of_page())

    def _show_part(self):
        """The scroll bar, and with it the page under the pictures, as far as the group is open."""
        bar = self.area.verticalScrollBar()
        own, self._own = self._own, True
        try:
            bar.setRange(0, round(self._end_of_page()))
            bar.setValue(round(self._at()))
        finally:
            self._own = own

    def _scrolled(self, value):
        if not self._own and not self._over:
            self._scroll = value        # somebody scrolled: it stays there
            self.finish()

    def _ranged(self, _least, _most):
        """The area gives the bar the range of the final page again, after each layout."""
        if not self._own and not self._over:
            self._show_part()

    # -- the end -----------------------------------------------------------------------------
    def runs(self):
        return not self._over

    def finish(self):
        """Away with the pictures; the page under them is in its final state already."""
        if self._over:
            return
        self._over = True
        self.animation.stop()
        self._part = 1.0 if self.opening else 0.0
        self._show_part()
        self._own = True                    # (the scroll bar may go now)
        if self.area.verticalScrollBarPolicy() != self._policy:
            self.area.setVerticalScrollBarPolicy(self._policy)
        self.hide()
        if shiboken6.isValid(self.table):
            self.table.slide_ended(self)
        if not self._swallowing:
            self._go()

    def _go(self):
        QApplication.instance().removeEventFilter(self)
        self.deleteLater()

    def _swallow(self, watched, event):
        """What belongs to the press that ended it, as in LeavingRows: the drag, the release, the
        context menu and the second half of a double click. Hidden, the slide stays until then."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            self._swallow_no_more()         # a new click
            return False
        view = self.area.viewport()
        if watched is not view and not view.isAncestorOf(watched):
            return False
        if kind == QEvent.Type.MouseButtonDblClick:
            self._second_click.stop()
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            self._second_click.start(QApplication.doubleClickInterval())
            return True
        if kind == QEvent.Type.MouseMove:
            return event.buttons() != Qt.MouseButton.NoButton
        return (kind == QEvent.Type.ContextMenu
                and event.reason() == QContextMenuEvent.Reason.Mouse)

    def _swallow_no_more(self):
        self._second_click.stop()
        if self._swallowing:
            self._swallowing = False
            self._go()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)            # another tab, or the window is gone
        if '_over' in self.__dict__:
            self.finish()

    def eventFilter(self, watched, event):  # noqa: N802
        """On the application, while it slides, and after a press that ended it. Never raises: Qt calls
        it."""
        kind = event.type()
        if ('_over' not in self.__dict__ or not isinstance(watched, QWidget)
                or not shiboken6.isValid(self) or not shiboken6.isValid(self.area)):
            return False
        if self._over:
            return self._swallowing and self._swallow(watched, event)
        if self._own or not shiboken6.isValid(self.table):
            return False
        if kind == QEvent.Type.Resize:
            size, before = event.size(), event.oldSize()
            if watched is self.area.widget() and size.width() == before.width():
                self._page += size.height() - before.height()       # (_step looks where the table is)
            elif watched in (self.table, self.area.widget(), self.area.viewport()):
                self.finish()
        elif kind == QEvent.Type.Wheel:
            if self.area.isAncestorOf(watched):
                self.finish()
        elif kind == QEvent.Type.KeyPress:
            again = (watched is self.table and event.key() in _TOGGLES
                     and self.table.focused_group() == self.row)        # as a second click
            if watched.window() is self.area.window() and event.key() not in _MODIFIERS and not again:
                self.finish()
        elif kind in _PRESSES and watched is not self.area and self.area.isAncestorOf(watched):
            # (one that nothing takes goes on to the parents: to the page, the viewport, the area)
            view = self.area.viewport()
            if watched is not view and not view.isAncestorOf(watched):
                self.finish()                       # the scroll bar
            elif view.mapFromGlobal(event.globalPosition()).y() >= self._seam - self._at():
                self._swallowing = True
                self.finish()
                return True
        return False

    # -- painting ----------------------------------------------------------------------------
    def paintEvent(self, _event):  # noqa: N802
        folded, unfolded = self._folded, self._unfolded
        ratio, origin = folded.ratio, folded.origin
        p = QPainter(self)
        # from here on: the window's device pixels
        to_window_pixels(p, self, ratio)
        at, height = self._at(), self._part * self._grown
        above = _row((folded.scroll - at) * ratio)              # how far the rows above have moved
        below = _row((folded.scroll - at + height) * ratio)     # and those below
        seam = folded.row(self._seam)
        first, cut = seam + above, seam + below                 # the group's rows, as far as they show
        rows = first - unfolded.row(self._seam)                 # how far they have moved
        radius = math.ceil(self._radius * ratio)
        folded.draw(p, folded.top, seam, above)
        if self._turned < 1.0:
            self._paint_chevron(p, above)
        if cut > first:
            # the title, or its lower edge (the table's round corners are not there any more), and the
            # rows, faded over the table's own ground
            title = unfolded.row(self._title.top()) if self._turned >= 1.0 else first - radius - rows
            unfolded.draw(p, title, cut - rows, rows)
            if self._part < 1.0:
                left, right = (_row((origin.x() + x) * ratio) for x in self._inner)
                p.setOpacity(1.0 - self._part)
                p.fillRect(QRect(left, first, right - left, cut - first),
                           fomantic_table.colour(fomantic_table.TOKENS['background']))
                p.setOpacity(1.0)
            if self._last:
                self._paint_corners(p, seam, below, radius)
        folded.draw(p, seam, folded.top + folded.image.height(), below)
        p.end()

    def _paint_corners(self, p, seam, below, radius):
        """The table's round lower corners over the last row that shows: the frame and what is outside
        of it, not the row inside."""
        ratio, x = self._folded.ratio, self._folded.origin.x()
        left, right = ((x + edge) * ratio for edge in self._inner)
        inside, r = QPainterPath(), max(0.0, (self._radius - self._border) * ratio)
        inside.addRoundedRect(QRectF(left, seam + below - 4 * radius, right - left, 4 * radius), r, r)
        frame, corners = self._border * ratio, QPainterPath()
        for edge in (_row(left - frame), _row(right + frame) - radius):
            corners.addRect(edge, seam + below - radius, radius, radius)
        p.save()
        p.setClipPath(corners.subtracted(inside))
        self._folded.draw(p, seam - radius, seam, below)
        p.restore()

    def _paint_chevron(self, p, above):
        """The chevron on its quarter turn: its square of the picture, turned."""
        if self._turned <= 0.0:
            return
        folded = self._folded
        x, y, half = self._chevron
        size = 2 * _row(half * folded.ratio)
        left = _row((folded.origin.x() + x) * folded.ratio) - size // 2
        top = folded.row(y) - size // 2
        square = folded.image.copy(left - folded.left, top - folded.top, size, size)
        p.save()
        p.setClipRect(QRect(left, top + above, size, size))
        p.fillRect(QRect(left, top + above, size, size), square.pixelColor(0, 0))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(left + size / 2, top + above + size / 2)
        p.rotate(90.0 * self._turned)
        p.drawImage(QPointF(-size / 2, -size / 2), square)
        p.restore()
