# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Pictures of a page, so that an animation over it does not paint the page again in each frame.

- `WindowPicture`: a part of a window, pixel for pixel as it is on the screen. It lies on the window's
  own grid of device pixels, so nothing shifts or blurs with a scale of 125 or 150 % either.
- `PageBackdrop` (#345): an opaque widget right under something half transparent that fades over a page
  (a question with its dimmer). Qt paints everything under a half transparent widget again for each
  frame: 13 million pixels a frame for the settings window. Over the backdrop it copies one picture.
"""
import math

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QImage, QPainter, QRegion
from PySide6.QtWidgets import QWidget


class WindowPicture:
    """The part `rect` of `window`. `draw(painter)` paints it, in the window's coordinates;
    `see_through`: on nothing, not on white."""

    def __init__(self, window, rect, draw, see_through=False):
        self.ratio = window.devicePixelRatioF()
        self.left, self.top = (math.floor(at * self.ratio) for at in (rect.left(), rect.top()))
        right, bottom = (math.ceil(at * self.ratio) for at in (rect.left() + rect.width(),
                                                               rect.top() + rect.height()))
        # no alpha, as the window's own surface: the text gets the same antialiasing
        self.image = QImage(max(1, right - self.left), max(1, bottom - self.top),
                            QImage.Format.Format_ARGB32_Premultiplied if see_through
                            else QImage.Format.Format_RGB32)
        self.image.fill(Qt.GlobalColor.transparent if see_through else Qt.GlobalColor.white)
        painter = QPainter(self.image)
        painter.translate(-self.left, -self.top)
        painter.scale(self.ratio, self.ratio)
        draw(painter)
        painter.end()


def to_window_pixels(painter, widget, ratio):
    """From here on `painter`, which paints `widget`, counts in the device pixels of the window."""
    origin = widget.mapTo(widget.window(), QPoint(0, 0))
    painter.scale(1.0 / ratio, 1.0 / ratio)
    painter.translate(-origin.x() * ratio, -origin.y() * ratio)


def fade_over_picture(over):
    """A PageBackdrop for `over`, whose animations (`over.animations()`) have just started. They start
    again: their first frame must not come late by what the picture took."""
    backdrop = PageBackdrop(over)
    for animation in over.animations():
        animation.stop()
        animation.setCurrentTime(0)
        animation.start()
    return backdrop


class PageBackdrop(QWidget):
    """Under `over`, a child of a window, where `over` is: a picture of the window without `over` and
    what lies above it. It hides when the window gets another size; `over` then fades over the page.
    Who made it takes it away (`remove`) when the fade ends and before `over` is deleted."""

    def __init__(self, over):
        host = over.parentWidget()
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        area = over.rect() if over.mask().isEmpty() else over.mask().boundingRect()
        self.setGeometry(area.translated(over.pos()).intersected(host.rect()))
        self._picture = WindowPicture(host.window(), QRect(host.mapTo(host.window(), self.pos()), self.size()),
                                      lambda painter: self._draw_page(painter, over))
        self.stackUnder(over)
        self.show()
        host.installEventFilter(self)

    def _draw_page(self, painter, over):
        host, area = self.parentWidget(), self.geometry()
        at = host.mapTo(host.window(), QPoint(0, 0))
        host.render(painter, at + area.topLeft(), QRegion(area),
                    QWidget.RenderFlag.DrawWindowBackground)
        for child in host.children():               # the lowest first
            if child is over:
                break
            if not isinstance(child, QWidget) or child.isWindow() or not child.isVisible() or child is self:
                continue
            part = child.geometry().intersected(area)
            if not part.isEmpty():
                child.render(painter, at + part.topLeft(), QRegion(part.translated(-child.pos())),
                             QWidget.RenderFlag.DrawChildren)

    def remove(self):
        self.hide()
        self.deleteLater()

    def eventFilter(self, _host, event):  # noqa: N802
        if event.type() == QEvent.Type.Resize:
            self.hide()
        return False

    def paintEvent(self, event):  # noqa: N802
        picture = self._picture
        painter = QPainter(self)
        painter.setClipRegion(event.region())
        to_window_pixels(painter, self, picture.ratio)
        painter.drawImage(QPoint(picture.left, picture.top), picture.image)
        painter.end()
