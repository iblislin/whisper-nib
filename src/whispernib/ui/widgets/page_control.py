# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control that turns the pages of a list, 「‹ 1/3 ›」 (#537; candidate_popup.py).

**Its look is provisional.** It is to be made of fomantic-qt's own small buttons and label, which the library does
not have yet (fomantic-qt #116). Its owner knows only what is here: the size hint, which is the same on every page,
`set_page`, and the signal `turned`. So another class with the same three can take its place.

It never takes the keyboard, and a turn of the wheel over it goes on to its parent.
"""
from fomantic_qt import icon as fomantic_icon
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontInfo, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QWidget

from whispernib.ui import tokens
from .colour import qcolor

# In em of the control's font. The size is the one that the control will have, Fomantic's `mini` button: about 116 x 34 px
# (measured with the library's parts in the sketch of #537), so that the list does not change with it.
HEIGHT_EM = 2.62
ARROW_EM = 2.77         # the width of one arrow to click
ICON_EM = 1.1
NUMBER_PADDING_EM = 0.92


class _Arrow(QWidget):
    clicked = Signal()

    def __init__(self, icon, name, font, parent):
        super().__init__(parent)
        self._icon, self._pressed = icon, False
        self._icon_px = tokens.px(ICON_EM, QFontInfo(font).pixelSize())
        self._images, self._ratio = {}, None
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(name)

    def prepare(self):
        """Make the two pictures, for the screen that it is on: a paintEvent reads no file (repaint-cost.md)."""
        if self._ratio != self.devicePixelRatioF():
            self._ratio = self.devicePixelRatioF()
            self._images = {there: fomantic_icon.render(self._icon, self._icon_px, qcolor(colour), self._ratio)
                            for there, colour in ((True, tokens.TEXT), (False, tokens.DISABLED_TEXT))}

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange:
            self.prepare()
        return super().event(event)

    def mousePressEvent(self, event):  # noqa: N802
        self._pressed = event.button() == Qt.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        pressed, self._pressed = self._pressed, False
        if pressed and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        event.accept()

    def paintEvent(self, _event):  # noqa: N802
        if not self._images:
            return
        painter = QPainter(self)
        ratio = self._ratio         # the corner is on a whole device pixel, or the picture is blurred
        corner = QPointF(*(round((side - self._icon_px) / 2 * ratio) / ratio for side in (self.width(), self.height())))
        painter.drawImage(corner, self._images[self.isEnabled()])
        painter.end()


class _Number(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.text = ''
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setPen(qcolor(tokens.TEXT))
        painter.drawText(self.rect(), Qt.AlignCenter, self.text)
        painter.end()


class PageControl(QWidget):
    turned = Signal(int)        # -1: the page before, 1: the next one

    def __init__(self, font, parent=None):
        super().__init__(parent)
        self.setFont(font)
        self.setFocusPolicy(Qt.NoFocus)
        self._em = QFontInfo(font).pixelSize()
        self._before = _Arrow('chevron left', QCoreApplication.translate('widgets', 'Previous page'), font, self)
        self._number = _Number(self)
        self._after = _Arrow('chevron right', QCoreApplication.translate('widgets', 'Next page'), font, self)
        self._before.clicked.connect(self._go_back)
        self._after.clicked.connect(self._go_on)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for part in (self._before, self._number, self._after):
            layout.addWidget(part)
        for arrow in (self._before, self._after):
            arrow.setFixedWidth(tokens.px(ARROW_EM, self._em))
        self.set_page(0, 2)

    def _go_back(self):
        self.turned.emit(-1)

    def _go_on(self):
        self.turned.emit(1)

    def arrows(self):
        """The two parts to click, back and on."""
        return self._before, self._after

    def number(self):
        return self._number

    def set_page(self, page, pages):
        """Show page `page` (from 0) of `pages`; at the first and the last one an arrow is grey."""
        self._number.text = f'{page + 1}/{pages}'
        self._number.setAccessibleName(page_text(page, pages))
        digits = len(str(pages))        # as wide as the widest number, so that nothing moves
        metrics = QFontMetrics(self.font())
        self._number.setFixedWidth(metrics.horizontalAdvance('0' * digits + '/' + '0' * digits)
                                   + 2 * tokens.px(NUMBER_PADDING_EM, self._em))
        self._before.setEnabled(page > 0)
        self._after.setEnabled(page < pages - 1)
        for arrow in self.arrows():
            arrow.prepare()
        self._number.update()

    def sizeHint(self):  # noqa: N802
        return QSize(sum(part.minimumWidth() for part in (self._before, self._number, self._after)),
                     tokens.px(HEIGHT_EM, self._em))

    def mousePressEvent(self, event):  # noqa: N802
        event.accept()          # the number, or an arrow that is grey: no row and nothing behind it is meant

    def mouseReleaseEvent(self, event):  # noqa: N802
        event.accept()

    def paintEvent(self, _event):  # noqa: N802
        """A white box with Fomantic's border, and the lines between its three parts."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        radius = tokens.scaled(tokens.RADIUS_PX, self._em)
        painter.setPen(QPen(qcolor(tokens.BASIC_BUTTON_BORDER), 1))
        painter.setBrush(qcolor(tokens.PAGE_BACKGROUND))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        for x in (self._number.x() + 0.5, self._after.x() - 0.5):
            painter.drawLine(QPointF(x, 1), QPointF(x, self.height() - 1))
        painter.end()


def page_text(page, pages):
    """What a screen reader says of the number."""
    return QCoreApplication.translate('widgets', 'Page {page} of {pages}').format(page=page + 1, pages=pages)
