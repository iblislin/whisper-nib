# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.dimmer` (dimmer.css, Fomantic 2.9.4): the page dimmer a modal sits on. A `Modal` with a
parent window covers that window with rgba(0, 0, 0, .85), faded in over 0.5 s (linear), and
removes it when it closes; a modal with no parent, or over a window that is not on screen,
has nothing to dim.

The dimmer is a child widget of the parent's top-level window, kept the size of the window and
above its other children; it swallows the mouse like the CSS element does (`user-select: none`,
and the modal is the only thing to click).
"""
from PySide6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from . import tokens
from .form import qcolor


class Dimmer(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setObjectName('semantic_dimmer')
        self._alpha = 0.0
        self._target = qcolor(tokens.DIMMER_BACKGROUND).alphaF()
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(self._target)
        self.animation.setDuration(tokens.DIMMER_FADE_MS)
        self.animation.setEasingCurve(QEasingCurve.Linear)      # transition: all .5s linear
        self.animation.valueChanged.connect(self._set_alpha)
        self._follow = _Follow(self)
        window.installEventFilter(self._follow)
        self.cover()

    def cover(self):
        self.setGeometry(self.parentWidget().rect())
        self.raise_()

    def alpha(self):
        return self._alpha

    def _set_alpha(self, value):
        self._alpha = float(value)
        self.update()

    def fade_in(self):
        self.show()
        self.animation.start()

    def finish(self):
        """Jump to the end of the fade (tests, and a modal opened while animations are off)."""
        self.animation.stop()
        self._set_alpha(self._target)

    def remove(self):
        self.animation.stop()
        window = self.parentWidget()
        if window is not None:
            window.removeEventFilter(self._follow)
        self.hide()
        self.setParent(None)
        self.deleteLater()

    def mousePressEvent(self, event):
        event.accept()

    def paintEvent(self, _event):
        color = QColor(qcolor(tokens.DIMMER_BACKGROUND))
        color.setAlphaF(self._alpha)
        painter = QPainter(self)
        painter.fillRect(self.rect(), color)
        painter.end()


class _Follow(QObject):
    """Resizes the dimmer with its window and keeps it on top of new children."""

    def __init__(self, dimmer):
        super().__init__(dimmer)
        self.dimmer = dimmer

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Resize:
            self.dimmer.cover()
        elif kind == QEvent.ChildAdded:
            self.dimmer.raise_()
        return False


def dim(window):
    """Cover `window` with a fading dimmer; the Dimmer (None when `window` is not on screen)."""
    if window is None or not window.isVisible():
        return None
    dimmer = Dimmer(window)
    dimmer.fade_in()
    return dimmer
