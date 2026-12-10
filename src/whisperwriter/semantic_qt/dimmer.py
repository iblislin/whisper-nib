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

`Dimmer(area, inverted=True)` is `ui inverted dimmer` (rgba(255,255,255,.85)) and works on any
widget, not only a window: rc.5 item 23 covers the main window's content area with one while the
engine reloads. `set_content(widget)` centres a widget (a `Loader`) in it, as the dimmer's flex
column does.
"""
from PySide6.QtCore import QEasingCurve, QEvent, QObject, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QVBoxLayout, QWidget

from . import tokens
from .form import qcolor


class Dimmer(QWidget):
    def __init__(self, window, inverted=False, region=None):
        """`region`: a child widget of `window` to cover instead of all of it. Put the dimmer
        beside what it covers, never inside it: a QStackedWidget raises the page it shows above
        every other child of its own, so a dimmer that is a child of the stack ends up under the
        next page (and the loader in it with it)."""
        super().__init__(window)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setObjectName('semantic_dimmer')
        self.region = region
        self.inverted = bool(inverted)
        self._alpha = 0.0
        self._target = qcolor(self.background()).alphaF()
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(self._target)
        self.animation.setDuration(tokens.DIMMER_FADE_MS)
        self.animation.setEasingCurve(QEasingCurve.Linear)      # transition: all .5s linear
        self.animation.valueChanged.connect(self._set_alpha)
        self._follow = _Follow(self)
        window.installEventFilter(self._follow)
        if region is not None:
            region.installEventFilter(self._follow)
        self.cover()

    def background(self):
        return tokens.DIMMER_INVERTED_BACKGROUND if self.inverted else tokens.DIMMER_BACKGROUND

    def set_content(self, widget):
        """Centre `widget` in the dimmer (`.ui.dimmer { display: flex; align-items: center;
        justify-content: center }`)."""
        layout = self.layout()
        if layout is None:
            layout = QVBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(widget, 0, Qt.AlignCenter)

    def cover(self):
        self.setGeometry(self.parentWidget().rect() if self.region is None
                         else self.region.geometry())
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
        if self.region is not None:
            self.region.removeEventFilter(self._follow)
        self.hide()
        self.setParent(None)
        self.deleteLater()

    def mousePressEvent(self, event):
        event.accept()

    def paintEvent(self, _event):
        color = QColor(qcolor(self.background()))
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
        if kind == QEvent.Resize or (kind == QEvent.Move and obj is self.dimmer.region):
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
