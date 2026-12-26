# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A block of a page that goes to another place on it after the user's own click (#376: the block of
「錄製視窗的聲音」 goes to the top when the recording begins, and back when it is stopped).

    BlockGlide.start(area, block, move)     `move()` puts the block in its new place
    ClickGuard(page)                        what the hand still does of that click does nothing

`BlockGlide`: the page has its new layout at once; a widget over the scroll area's viewport shows the
way there with pictures, so a frame lays nothing out (as `widgets/fold_slide.py`). The block moves,
the old page fades into the new one under it. It lets the mouse through, gives way to the wheel, a new
size or another tab, and is not there at all with less motion asked for.

`ClickGuard`: something else lies under the pointer now (tools/appaudio_sketches.py prints what). Where
「開始錄製」 was there is the list, and a double click would open a transcript; under the upper edge of
「停止錄製」 there is 「選擇檔案」, which would open the file dialog. For the time of a double click, and at
least that of the glide, the page takes no press and no Enter or Space.
"""
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter.ui import motion, tokens
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.live_animation import live_animation, while_alive
from whisperwriter.ui.widgets.page_picture import WindowPicture, to_window_pixels

GLIDE_MS = tokens.DURATION_FAST_MS

_PRESSES = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
            QEvent.Type.MouseButtonRelease)
_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)


class ClickGuard(QObject):
    """From now on, for a moment, `page` and what is on it take no click and no Enter or Space."""

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._end)
        # the time begins when the slot of the click has returned: a second press that came while it ran
        # is still in the queue
        QTimer.singleShot(0, self, self._begin)
        QApplication.instance().installEventFilter(self)

    def _begin(self):
        self._timer.start(max(GLIDE_MS, QApplication.doubleClickInterval()))

    def _end(self):
        QApplication.instance().removeEventFilter(self)
        self.deleteLater()

    def eventFilter(self, watched, event):  # noqa: N802
        kind = event.type()
        if kind not in _PRESSES and kind != QEvent.Type.KeyPress:
            return False
        if ('_timer' not in self.__dict__ or not isinstance(watched, QWidget)
                or not shiboken6.isValid(self._page)
                or not (watched is self._page or self._page.isAncestorOf(watched))):
            return False
        return kind in _PRESSES or event.key() in _KEYS


class BlockGlide(QWidget):
    """Over the viewport while the block is on its way. Made by `start`."""

    @classmethod
    def start(cls, area, block, move):
        """Put `block` in its new place with `move()`, and the page to its top. Returns the glide, None
        when there is none: less motion asked for, or the page is not in view."""
        view = area.viewport()
        glides = view.isVisible() and not motion.motion_reduced()
        before = _Page(area, block) if glides else None
        move()
        # all of the new layout before anything is painted, and before the second picture
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        area.verticalScrollBar().setValue(0)
        return cls(area, before, _Page(area, block)) if glides else None

    def __init__(self, area, before, after):
        super().__init__(area.viewport())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.area, self._before, self._after = area, before, after
        self._part = 0.0
        self._over = False
        self.setGeometry(area.viewport().rect())
        area.viewport().installEventFilter(self)
        area.verticalScrollBar().valueChanged.connect(self.finish)
        self.animation = live_animation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(GLIDE_MS)
        self.animation.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE_IN_OUT))
        self.animation.valueChanged.connect(while_alive(self, self._step))
        self.animation.finished.connect(while_alive(self, self.finish))
        self.show()
        self.raise_()
        self.animation.start()

    def _step(self, part):
        if self.devicePixelRatioF() != self._after.page.ratio:      # on another screen
            self.finish()
            return
        self._part = part
        self.update()

    def runs(self):
        return not self._over

    def finish(self, *_):
        """Away with the pictures; the page under them is in its final state already."""
        if self._over:
            return
        self._over = True
        self.animation.stop()
        self.hide()
        self.deleteLater()

    def hideEvent(self, event):  # noqa: N802
        super().hideEvent(event)            # another tab, or the window is gone
        if '_over' in self.__dict__:
            self.finish()

    def eventFilter(self, _view, event):  # noqa: N802
        if '_over' in self.__dict__ and event.type() in (QEvent.Type.Resize, QEvent.Type.Wheel):
            self.finish()
        return False

    def paintEvent(self, _event):  # noqa: N802
        before, after = self._before, self._after
        ratio = after.page.ratio
        painter = QPainter(self)
        to_window_pixels(painter, self, ratio)
        for picture, opacity in ((before.page, 1.0), (after.page, self._part)):
            painter.setOpacity(opacity)
            painter.drawImage(QPoint(picture.left, picture.top), picture.image)
        top = round(before.block.top + (after.block.top - before.block.top) * self._part)
        for picture, opacity in ((before.block, 1.0), (after.block, self._part)):
            painter.setOpacity(opacity)
            painter.drawImage(QPoint(picture.left, top), picture.image)
        painter.end()


class _Page:
    """What the viewport shows now, without the block (its place is empty), and the block by itself."""

    def __init__(self, area, block):
        page, view = area.widget(), area.viewport()
        window, origin = view.window(), view.mapTo(view.window(), QPoint(0, 0))
        part = QRect(0, -page.y(), view.width(), view.height())
        at = QRect(block.mapTo(window, QPoint(0, 0)), block.size())
        flags = QWidget.RenderFlag.DrawWindowBackground | QWidget.RenderFlag.DrawChildren

        def draw(painter):
            page.render(painter, origin, QRegion(part), flags)
            painter.fillRect(QRectF(at), qcolor(tokens.PAGE_BACKGROUND))
        self.page = WindowPicture(window, QRect(origin, view.size()), draw)
        self.block = WindowPicture(window, at, lambda painter: block.render(
            painter, at.topLeft(), QRegion(), QWidget.RenderFlag.DrawChildren), see_through=True)
