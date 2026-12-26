# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Fomantic's custom scrollbar, the part a Qt stylesheet cannot express.

The stylesheet (`build_stylesheet`) draws the 10 px track and the rounded thumb. Two things are
left to `ScrollbarFade`:

- the 0.2 s fade of the thumb colour between rest, hover and window-inactive
  (`@thumbTransition`, with the program's own curve `EASE_IN_OUT`; QSS has no transitions);
- the window-inactive thumb (`@thumbInactiveBackground`, CSS `:window-inactive`): in QSS a
  pseudo-state after `::handle` describes the handle sub-control, not the window, so
  `QScrollBar::handle:!active` is always on (measured 2026-12-05, PySide6 6.12.1).

Like `FocusFade`, it animates by setting a one-rule stylesheet on the scroll bar itself and
clears it at rest, so the application stylesheet applies unchanged.
"""
import functools

from PySide6.QtCore import QEvent, QObject, Qt, QVariantAnimation
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyle, QStyleOptionSlider

from whisperwriter.ui import motion, tokens
from .colour import css_color, qcolor
from .live_animation import live_animation, while_alive


# Every installed fade, keyed by id(fade), until its scroll bar is destroyed. A Python attribute
# on the scroll bar is not enough (#54): a scroll bar Qt created (a QScrollArea's) has a Python
# wrapper nobody keeps, and when it was collected the attribute and the fade's own wrapper went
# with it. Qt's next event then reached a NEW ScrollbarFade wrapper whose __init__ never ran
# ("object has no attribute 'bar'" on every hover), and the next Polish installed a second
# fade. This dict keeps the fade's wrapper (and, through `fade.bar`, the scroll bar's) alive
# for the scroll bar's life.
_fades = {}


def _forget(key):
    _fades.pop(key, None)


class ScrollbarFade(QObject):
    """Install with `ScrollbarFade.install(scroll_bar)`; `install_theme_helpers(app)` does it
    for every scroll bar of the application."""

    @classmethod
    def install(cls, bar, duration_ms=tokens.SCROLLBAR_FADE_MS):
        existing = cls.of(bar)
        if existing is not None:
            return existing
        fade = cls(bar, duration_ms)
        _fades[id(fade)] = fade
        # a plain function holding only the key, not a method of the fade: the fade dies with
        # the scroll bar
        bar.destroyed.connect(functools.partial(_forget, id(fade)))
        return fade

    @classmethod
    def of(cls, bar):
        """The fade installed on bar, or None. Found among bar's children, so it does not
        depend on bar's Python wrapper being the one `install` saw."""
        for child in bar.findChildren(cls, options=Qt.FindDirectChildrenOnly):
            if id(child) in _fades:
                return child
        return None

    def __init__(self, bar, duration_ms):
        super().__init__(bar)
        self.bar = bar
        self._hovered = False
        self._active = True
        self.animation = live_animation(self)
        self.animation.setDuration(duration_ms)
        self.animation.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE_IN_OUT))
        self.animation.valueChanged.connect(while_alive(self, self._apply))
        self.animation.finished.connect(while_alive(self, self._finished))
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
        if 'bar' not in self.__dict__:
            return False        # a wrapper whose __init__ never ran, or one being torn down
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
