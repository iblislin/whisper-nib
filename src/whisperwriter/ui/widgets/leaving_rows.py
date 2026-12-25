# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`LeavingRows(view, ground)`: shows how rows leave a list that has already lost them (#346). They
slide out to the right and fade, then the rows below close the gap.

The list has its final state before anything moves. What moves is a cover over the viewport that
paints pictures, so a frame costs three pictures and no layout, however long the list is:

    rows.finish()                   # whatever still moves belongs to an older change
    rows.take(top, bottom)          # the rows that will go, as they look now
    ...                             # the list loses them, scrolls and selects
    rows.play(split, wait_for=None) # `split`: where the gap is now, between which rows

All are y in the viewport's coordinates. A key, a press, the wheel or a composition of an input method
in the window, and a scroll, a resize or the hiding of the list, end it at once, before that input does
its work. Only a press in the list itself does nothing else, and neither do its release, its context
menu and a double click that begins with it: another row lies there than the picture showed.

fomantic-qt's `Transition` moves one QWidget with a graphics effect. A row of a list is no widget, and
it has nothing that closes the gap.
"""
import math

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QModelIndex, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QWidget

from whisperwriter.ui import motion, tokens
from whisperwriter.ui.widgets.live_animation import live_animation, while_alive

SLIDE_ENDS = 0.6        # of the time; the rows are nearly gone when ...
CLOSE_STARTS = 0.4      # ... the gap begins to close

_INPUT = (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride, QEvent.Type.InputMethod,
          QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.Wheel,
          QEvent.Type.TouchBegin)
_VIEW_CHANGES = (QEvent.Type.Resize, QEvent.Type.Hide, QEvent.Type.StyleChange,
                 QEvent.Type.FontChange, QEvent.Type.PaletteChange,
                 QEvent.Type.DevicePixelRatioChange)
_ENDS_IT = frozenset(_INPUT + _VIEW_CHANGES)
_PRESSES = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)


class _PaintedRows(QWidget):
    """Never shown: the rows of a picture are painted in its paintEvent. On a system with subpixel text
    (coloured edges) Qt gives that to what a widget paints, and not to a painter opened on a picture:
    the text of the whole list turned grey for as long as the rows moved (measured with PySide 6.12.1).
    A window of its own, so that render() has no other page to lay out."""

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window)
        self._paint = None

    def draw_on(self, painter, size, paint):
        self.resize(size)
        self._paint = paint
        try:
            self.render(painter, QPoint(0, 0), QRegion(), QWidget.RenderFlag.DrawChildren)
        finally:
            self._paint = None

    def paintEvent(self, _event):  # noqa: N802
        if self._paint is not None:
            painter = QPainter(self)
            self._paint(painter)
            painter.end()


class LeavingRows(QWidget):

    def __init__(self, view, ground):
        """`view`: a QListView with one column; `ground`: the colour behind its rows."""
        super().__init__(view.viewport())
        self._view = view
        self._running = False
        self.hide()
        self.setObjectName('leaving_rows')
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._ground = ground
        self._painted_rows = _PaintedRows(self)
        self._top = self._bottom = 0        # where the rows stood
        self._gone = None                   # their picture
        self._above = self._below = None    # the list as it is now, cut at the gap
        self._cut = 0                       # the gap in it, in device pixels
        self._from_above = self._from_below = 0     # how far the two parts have to go
        self._slid = self._closed = 0.0
        self._curve = motion.cubic_bezier_curve(*tokens.EASE_IN_OUT)
        self.animation = live_animation(self)       # runs 0 to 1; the curve is applied to each part
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(tokens.ROW_LEAVE_MS)
        self.animation.valueChanged.connect(while_alive(self, self._step))
        self.animation.finished.connect(while_alive(self, self.finish))
        self._wait = QTimer(self)           # should `wait_for` never say that it has gone
        self._wait.setSingleShot(True)
        self._wait.setInterval(tokens.ROW_LEAVE_WAIT_MS)
        self._wait.timeout.connect(self._go)
        self._swallowing = False            # a press in the list ended it: see _swallow
        self._second_click = QTimer(self)
        self._second_click.setSingleShot(True)
        self._second_click.timeout.connect(self._swallow_no_more)
        view.verticalScrollBar().valueChanged.connect(self._scrolled)

    def is_running(self):
        return self._running

    # -- the pictures --------------------------------------------------------------------------

    def _phase(self):
        """How far the viewport's corner is from a whole device pixel (at 150 % it can be half of
        one). The pictures are taken with it, or their text would not be that of the list."""
        ratio = self.devicePixelRatioF()
        corner = self.parentWidget().mapTo(self.window(), QPoint(0, 0))
        return QPointF((corner.x() * ratio) % 1.0, (corner.y() * ratio) % 1.0)

    def _render(self, top, bottom):
        """The rows from y `top` to `bottom` as they are now, in a picture of the whole viewport on the
        device pixels of the window. Not with the list's own render(): that first lays out every page of
        the window that was never shown (837 resizes in the main window)."""
        viewport, ratio, phase = self.parentWidget(), self.devicePixelRatioF(), self._phase()
        picture = QPixmap(math.ceil(viewport.width() * ratio + phase.x()),
                          math.ceil(viewport.height() * ratio + phase.y()))
        picture.setDevicePixelRatio(ratio)
        picture.fill(self._ground)
        painter = QPainter(picture)
        painter.translate(phase / ratio)
        self._painted_rows.draw_on(painter, viewport.size(),
                                   lambda rows: self._paint_rows(rows, top, bottom))
        painter.end()
        return picture

    def _paint_rows(self, painter, top, bottom):
        """The rows as QListView paints them."""
        view = self._view
        option = QStyleOptionViewItem()
        view.initViewItemOption(option)
        state = option.state
        focus = view.currentIndex() if view.hasFocus() else QModelIndex()
        index = view.indexAt(QPoint(0, top))
        while index.isValid() and (rect := view.visualRect(index)).top() < bottom:
            option.rect, option.state = rect, state
            if not index.flags() & Qt.ItemIsEnabled:
                option.state &= ~QStyle.State_Enabled
            if view.selectionModel().isSelected(index):
                option.state |= QStyle.State_Selected
            if index == focus:
                option.state |= QStyle.State_HasFocus
            painter.save()
            view.itemDelegateForIndex(index).paint(painter, option, index)
            painter.restore()
            index = index.siblingAtRow(index.row() + 1)

    def _device(self, y):
        """The device row in a picture where `y` of the viewport begins."""
        # (not round(): it goes to the even one of two, and rows of 39 would be 38 and 40 apart)
        return math.floor(y * self.devicePixelRatioF() + self._phase().y() + 0.5)

    def take(self, top, bottom):
        """The rows from y `top` to `bottom` are about to go. They may reach out of the view."""
        self.finish()
        first, last = max(0, top), min(self.parentWidget().height(), bottom)
        self._top, self._bottom = top, bottom
        self._gone = None
        if last > first:
            start, stop = self._device(first), self._device(last)
            picture = self._render(first, last)
            self._gone = picture.copy(0, start, picture.width(), stop - start), start

    def play(self, split, wait_for=None):
        """The rows have gone, and the gap they left is at y `split`. `wait_for`: a Modal that still
        fades out over the list; the rows stand until it is hidden. Returns whether there is something
        to see."""
        above, below = self._top - split, self._bottom - split
        if (self._gone is None or not self.parentWidget().isVisible()
                or above > 0 and split > 0 or below < 0):     # a scroll: not only a gap that closes
            self._gone = None
            return False
        height = self.parentWidget().height()
        picture = self._render(0, height)
        self._cut = max(0, min(picture.height(), self._device(split)))
        self._above = picture.copy(0, 0, picture.width(), self._cut) if self._cut else None
        rest = picture.height() - self._cut
        self._below = picture.copy(0, self._cut, picture.width(), rest) if rest else None
        self._from_above = self._device(self._top) - self._device(split)
        self._from_below = self._device(self._bottom) - self._device(split)
        self._slid = self._closed = 0.0
        self._running = True
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        QCoreApplication.instance().installEventFilter(self)
        if wait_for is not None and shiboken6.isValid(wait_for) and wait_for.phase() != 'hidden':
            wait_for.phaseChanged.connect(self._phase_of_the_other)
            self._wait.start()
        else:
            self._go()
        return True

    # -- moving --------------------------------------------------------------------------------

    def _phase_of_the_other(self, name):
        if name == 'hidden' and self._wait.isActive():
            self._go()

    def _go(self):
        self._wait.stop()
        if self._running:
            self.animation.start()

    def _step(self, at):
        closed = self._closed
        self._slid = self._curve.valueForProgress(min(1.0, at / SLIDE_ENDS))
        self._closed = self._curve.valueForProgress(max(0.0, (at - CLOSE_STARTS) / (1 - CLOSE_STARTS)))
        if closed == self._closed == 0.0:       # only the rows that go move yet
            self.update(0, self._top, self.width(), self._bottom - self._top)
        elif self._from_above:
            self.update()
        else:
            self.update(0, self._top, self.width(), self.height() - self._top)

    def finish(self):
        """Show the list itself, at once."""
        self._gone = None
        if not self._running:
            return
        self._running = False
        self._wait.stop()
        self.animation.stop()
        QCoreApplication.instance().removeEventFilter(self)
        self.hide()
        self._above = self._below = None

    def _scrolled(self, _value):
        if self._running:       # (between `take` and `play` the list scrolls by itself)
            self.finish()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), self._ground)
        if self._gone is None:
            return
        ratio, phase = self.devicePixelRatioF(), self._phase()

        def draw(picture, x, y):    # device pixels, always whole ones: a moving text stays sharp
            painter.drawPixmap(QPointF((round(x) - phase.x()) / ratio, (round(y) - phase.y()) / ratio),
                               picture)
        picture, y = self._gone
        if self._slid < 1.0:
            painter.setOpacity(1.0 - self._slid)
            draw(picture, self._slid * picture.width(), y)
            painter.setOpacity(1.0)
        left = 1.0 - self._closed
        if self._above is not None:
            draw(self._above, 0, self._from_above * left)
        if self._below is not None:
            draw(self._below, 0, self._cut + self._from_below * left)

    def eventFilter(self, watched, event):
        """On the application, and only while it runs; on the viewport after a press that ended it."""
        running = self.__dict__.get('_running')
        if not running and not self.__dict__.get('_swallowing'):
            return False
        if not shiboken6.isValid(self) or not isinstance(watched, QWidget):
            return False
        if (self._swallowing and watched is self.parentWidget()
                and not (running and event.type() in _PRESSES) and self._swallow(event)):
            return True
        if not running or event.type() not in _ENDS_IT:
            return False
        if (watched is self.parentWidget() if event.type() in _VIEW_CHANGES
                else watched.window() is self.window()):
            self.finish()
            if event.type() in _PRESSES and watched is self.parentWidget():
                self._second_click.stop()
                if not self._swallowing:
                    self._swallowing = True
                    watched.installEventFilter(self)
                return True
        return False

    def _swallow(self, event):
        """What belongs to the press that ended it: the drag, the release, the context menu (after the
        press on Linux, after the release on Windows) and the second half of a double click."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            self._swallow_no_more()         # a new click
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
        self._swallowing = False
        self.parentWidget().removeEventFilter(self)
