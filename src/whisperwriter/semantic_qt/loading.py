# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.loading.button` (button.css, Fomantic 2.9.4): while something runs, the button's text goes
transparent and a ring with a rotating arc takes its place.

    set_loading(button, True)      # the 「檢查更新」 button while a check runs
    set_loading(button, False)

The stylesheet makes the text transparent (`QPushButton[semanticLoading="true"]`); a
`LoadingSpinner` child paints the ring (`::before`, rgba(0,0,0,.15), .1 on a basic button) and
the arc (`::after`: white, #767676 on a basic button) rotating once every 0.6 s, linear. Like
Fomantic's, a loading button is neither disabled nor resized: whether a click still does
something is the caller's decision.
"""
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QIcon, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import tokens
from .detach import detach
from .form import qcolor
from .stylesheet import BASIC_VARIANT, VARIANT

LOADING = 'semanticLoading'
_SAVED_ICON = '_semantic_loading_icon'


class LoadingSpinner(QWidget):
    """The ring and its arc, centred on its parent button."""

    def __init__(self, button):
        super().__init__(button)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._phase = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(tokens.LOADER_MS)
        self.animation.setEasingCurve(QEasingCurve.Linear)
        self.animation.setLoopCount(-1)
        self.animation.valueChanged.connect(self.set_phase)
        self.place()

    def basic(self):
        return self.parentWidget().property(VARIANT) == BASIC_VARIANT

    def arc_color(self):
        return tokens.LOADER_ARC_BASIC if self.basic() else tokens.LOADER_ARC

    def track_color(self):
        return tokens.LOADER_TRACK_BASIC if self.basic() else tokens.LOADER_TRACK

    def side(self):
        return tokens.px(tokens.LOADER_SIZE_EM, max(1, self.fontInfo().pixelSize()))

    def place(self):
        """Centre on the button (margin -.64285714em: half the size)."""
        button = self.parentWidget()
        side = self.side()
        self.setGeometry((button.width() - side) // 2, (button.height() - side) // 2, side, side)
        self.raise_()

    def set_phase(self, phase):
        self._phase = float(phase)
        self.update()

    def stop(self):
        self.animation.stop()

    def start(self):
        self.animation.start()

    def paintEvent(self, _event):
        base = max(1, self.fontInfo().pixelSize())
        stroke = max(1.0, tokens.LOADER_BORDER_EM * base)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(stroke / 2, stroke / 2, -stroke / 2, -stroke / 2)
        ring = QPen(qcolor(self.track_color()), stroke)
        painter.setPen(ring)
        painter.drawEllipse(box)
        # `border-color: currentColor transparent transparent`: only the top border shows, a
        # quarter of the ring centred on 12 o'clock, turning clockwise
        arc = QPen(qcolor(self.arc_color()), stroke)
        arc.setCapStyle(Qt.FlatCap)
        painter.setPen(arc)
        start = (90 - 45 - 360 * self._phase) * 16      # Qt angles: 0 = 3 o'clock, counter-clockwise
        painter.drawArc(box, round(start), 90 * 16)
        painter.end()


class _Follow(QObject):
    """Keeps the spinner centred when the button is resized or restyled, and turning only while
    the button is on screen."""

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Resize, QEvent.Show, QEvent.StyleChange, QEvent.FontChange):
            for spinner in obj.findChildren(LoadingSpinner):
                spinner.place()
                if kind == QEvent.Show:
                    spinner.start()
        elif kind == QEvent.Hide:
            for spinner in obj.findChildren(LoadingSpinner):
                spinner.stop()
        return False


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def is_loading(button):
    return bool(button.property(LOADING))


def set_loading(button, loading):
    """Put `button` into (or out of) Fomantic's loading state."""
    loading = bool(loading)
    if loading == is_loading(button):
        return
    if loading:
        button.setProperty(LOADING, True)
        # an icon on a loading button is hidden with the text (`.labeled.icon.loading .icon`)
        icon = button.icon()
        if not icon.isNull():
            setattr(button, _SAVED_ICON, icon)
            button.setIcon(QIcon())
        spinner = LoadingSpinner(button)
        follow = _Follow(button)
        follow.setObjectName('semantic_loading_follow')
        button.installEventFilter(follow)
        spinner.show()
        spinner.start()
    else:
        button.setProperty(LOADING, False)
        for spinner in button.findChildren(LoadingSpinner):
            spinner.stop()
            detach(spinner, delete=True)
        for follow in button.findChildren(_Follow):
            button.removeEventFilter(follow)
            detach(follow, delete=True)         # a QObject: nothing to hide
        icon = getattr(button, _SAVED_ICON, None)
        if icon is not None:
            button.setIcon(icon)
            setattr(button, _SAVED_ICON, None)
    _repolish(button)
