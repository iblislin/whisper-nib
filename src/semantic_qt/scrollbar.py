# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Fomantic's custom scrollbar, the part a Qt stylesheet cannot express.

The stylesheet (`build_stylesheet`) draws the 10 px track and the rounded thumb. Two things are
left to `ScrollbarFade`:

- the 0.2 s fade of the thumb colour between rest, hover and window-inactive
  (`@thumbTransition`; QSS has no transitions);
- the window-inactive thumb (`@thumbInactiveBackground`, CSS `:window-inactive`): in QSS a
  pseudo-state after `::handle` describes the handle sub-control, not the window, so
  `QScrollBar::handle:!active` is always on (measured 2026-12-05, PySide6 6.12.1).

Like `FocusFade`, it animates by setting a one-rule stylesheet on the scroll bar itself and
clears it at rest, so the application stylesheet applies unchanged.
"""
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QVariantAnimation
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyle, QStyleOptionSlider

from . import tokens
from .form import css_color, qcolor


class ScrollbarFade(QObject):
    """Install with `ScrollbarFade.install(scroll_bar)`; `install_theme_helpers(app)` does it
    for every scroll bar of the application."""

    @classmethod
    def install(cls, bar, duration_ms=tokens.SCROLLBAR_FADE_MS):
        existing = cls.of(bar)
        if existing is not None:
            return existing
        fade = cls(bar, duration_ms)
        bar._semantic_scrollbar_fade = fade      # keep a Python reference with the widget
        return fade

    @classmethod
    def of(cls, bar):
        return getattr(bar, '_semantic_scrollbar_fade', None)

    def __init__(self, bar, duration_ms):
        super().__init__(bar)
        self.bar = bar
        self._hovered = False
        self._active = True
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(duration_ms)
        self.animation.setEasingCurve(QEasingCurve.InOutQuad)      # CSS `ease`
        self.animation.valueChanged.connect(self._apply)
        self.animation.finished.connect(self._finished)
        self._current = qcolor(tokens.SCROLLBAR_THUMB)
        bar.installEventFilter(self)

    # state ---------------------------------------------------------------------------------
    def target(self):
        if self._hovered:
            return qcolor(tokens.SCROLLBAR_THUMB_HOVER)
        return qcolor(tokens.SCROLLBAR_THUMB if self._active else tokens.SCROLLBAR_THUMB_INACTIVE)

    def current(self):
        return QColor(self._current)

    def is_animating(self):
        return self.animation.state() == QVariantAnimation.Running

    def set_window_active(self, active):
        if bool(active) != self._active:
            self._active = bool(active)
            self._fade()

    def set_hovered(self, hovered):
        if bool(hovered) != self._hovered:
            self._hovered = bool(hovered)
            self._fade()

    def _handle_rect(self):
        opt = QStyleOptionSlider()
        self.bar.initStyleOption(opt)
        return self.bar.style().subControlRect(QStyle.CC_ScrollBar, opt, QStyle.SC_ScrollBarSlider, self.bar)

    # events --------------------------------------------------------------------------------
    def eventFilter(self, obj, event):
        kind = event.type()
        try:
            if kind == QEvent.HoverMove:
                if not self.bar.isSliderDown():
                    self.set_hovered(self._handle_rect().contains(event.position().toPoint()))
            elif kind in (QEvent.HoverLeave, QEvent.Leave):
                if not self.bar.isSliderDown():
                    self.set_hovered(False)
            elif kind == QEvent.ActivationChange:
                self.set_window_active(self.bar.isActiveWindow())
        except RuntimeError:
            pass        # the scroll bar is being destroyed
        return False

    # animation -----------------------------------------------------------------------------
    def _fade(self):
        self.animation.stop()
        self.animation.setStartValue(self._current)
        self.animation.setEndValue(self.target())
        self.animation.start()

    def _apply(self, color):
        self._current = QColor(color)
        self.bar.setStyleSheet(f'QScrollBar::handle {{ background: {css_color(self._current)}; }}')

    def _finished(self):
        self._current = self.target()
        if self._current.rgba() == qcolor(tokens.SCROLLBAR_THUMB).rgba():
            self.bar.setStyleSheet('')       # at rest: the application stylesheet again
        else:
            self._apply(self._current)
