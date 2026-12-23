# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Motion helpers: CSS easing curves for Qt animations, the platform's reduced-motion setting, and
things that glide to their place (`Glide`, and `glide_to` for a scrolled page).

Needs PySide6, the standard library and `widgets/live_animation.py` (which needs only PySide6).
"""
import math
import shutil
import subprocess
import sys
import threading
import time

import shiboken6
from PySide6.QtCore import (
    QCoreApplication, QEasingCurve, QEvent, QObject, QPoint, QPointF, Qt, Signal,
)
from PySide6.QtWidgets import QWidget

from whisperwriter.ui.widgets.live_animation import live_animation, while_alive


def cubic_bezier_curve(x1, y1, x2, y2):
    """A QEasingCurve that is CSS `cubic-bezier(x1, y1, x2, y2)`: the spline from (0, 0) to
    (1, 1) with those two control points (tokens.EASE_IN_OUT is one such tuple)."""
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return curve


def _windows_client_animations():
    """True / False: Windows' 「Show animations in Windows」 (SPI_GETCLIENTAREAANIMATION)."""
    import ctypes
    from ctypes import wintypes
    spi_getclientareaanimation = 0x1042
    enabled = wintypes.BOOL()
    if not ctypes.windll.user32.SystemParametersInfoW(
            spi_getclientareaanimation, 0, ctypes.byref(enabled), 0):
        return None
    return bool(enabled.value)


def _gnome_animations():
    """True / False from GNOME's `enable-animations` (the Settings accessibility switch), None
    when gsettings is missing or does not answer."""
    exe = shutil.which('gsettings')
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, 'get', 'org.gnome.desktop.interface', 'enable-animations'],
                             capture_output=True, text=True, timeout=1, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    answer = out.stdout.strip()
    return {'true': True, 'false': False}.get(answer) if out.returncode == 0 else None


def client_animations_enabled():
    """Whether the desktop asks for animations: True, False, or None when this platform
    does not say (Qt has no reduced-motion hint of its own, as of 6.12)."""
    try:
        if sys.platform == 'win32':
            return _windows_client_animations()
        if sys.platform.startswith('linux'):
            return _gnome_animations()
    except Exception:       # a platform probe must never break a click
        return None
    return None


def animations_reduced():
    """True when the user turned animations off in the system settings; an unknown answer
    animates (the setting is opt-out)."""
    return client_animations_enabled() is False


# -- the same question, never waiting for the answer -------------------------------------------
# On Linux the answer comes from a program (`gsettings`: about 5 ms, up to its 1 s limit when the
# settings service hangs). A click that also switches a page must not pay for that (#147), so the
# last answer is used and a worker thread asks again for the next time.
ASK_AGAIN_S = 2.0
_last_answer = None         # client_animations_enabled()'s, None until the first one is in
_asked_at = None            # time.monotonic() of the last question
_asking = None              # the worker's thread


def _ask():
    global _last_answer
    _last_answer = client_animations_enabled()


def ask_for_reduced_motion():
    """Refresh what `motion_reduced()` knows, unless that was done in the last ASK_AGAIN_S. A
    widget that will animate calls this when it is shown, so its first click has an answer."""
    global _asked_at, _asking
    if not sys.platform.startswith('linux'):
        return              # `motion_reduced` asks directly
    now = time.monotonic()
    if _asked_at is not None and now - _asked_at < ASK_AGAIN_S:
        return
    if _asking is not None and _asking.is_alive():
        return
    _asked_at = now
    _asking = threading.Thread(target=_ask, name='reduced-motion', daemon=True)
    _asking.start()


def motion_reduced():
    """`animations_reduced()` for a click that must not wait. On Linux it is the answer of the
    question before (a change of the setting reaches the second animation after it, not the
    first); elsewhere the question is one system call and is asked now."""
    if not sys.platform.startswith('linux'):
        return animations_reduced()
    ask_for_reduced_motion()
    return _last_answer is False


ANSWER_LOOK_MS = 20         # between two looks whether the worker has the answer


def newer_answer_in_ms(since):
    """For a thing that stays on the screen (the logo's light, #273) and must not keep an old answer:
    when to look again, in ms, until the answer to a question asked after `since` (time.monotonic())
    is in. None when it is, or where `motion_reduced` asks directly. Call it BEFORE `motion_reduced`:
    an answer that comes between the two is then looked at once more, not missed."""
    if not sys.platform.startswith('linux'):
        return None
    if _asking is not None and _asking.is_alive():
        return ANSWER_LOOK_MS
    if _asked_at is not None and _asked_at >= since:
        return None
    left = 0.0 if _asked_at is None else _asked_at + ASK_AGAIN_S - time.monotonic()
    return max(1, math.ceil(left * 1000))


# -- gliding -----------------------------------------------------------------------------------

class Glide(QObject):
    """A distance that runs out: `remaining()` goes from what `start` was given to 0 in
    `duration_ms` along `easing` (which starts and ends at rest, as EASE_IN_OUT does).

    The owner draws its thing at <where it belongs> + `remaining()` and redraws on `moved`. So at
    rest the thing is exactly where it belongs, whatever moved that place meanwhile.

    `start` during a glide keeps the speed the thing has: it bends to the new place instead of
    stopping first. The owner passes the distance from where the thing IS to the new place.
    """
    moved = Signal()

    def __init__(self, duration_ms, easing, parent=None):
        super().__init__(parent)
        self._curve = cubic_bezier_curve(*easing)
        self._distance = 0.0
        self._push = 0.0            # the speed at the start, as px per whole duration
        self.animation = live_animation(self)           # runs 0 to 1; the curve is applied here
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(duration_ms)
        self.animation.valueChanged.connect(while_alive(self, self._tick))

    def is_running(self):
        return self._distance != 0.0 or self._push != 0.0

    def remaining(self):
        return self._at(self._progress())

    def start(self, distance):
        push = self._speed()
        self.animation.stop()
        self._distance, self._push = float(distance), push
        if self.is_running():
            self.animation.start()

    def stop(self):
        """The rest of the way is dropped, in one step."""
        self.animation.stop()
        self._distance = self._push = 0.0

    def _progress(self):
        return self.animation.currentTime() / max(1, self.animation.duration())

    def _at(self, t):
        # the second term leaves 0 with the slope `push` and is 0 again, and flat, at the end
        return (self._distance * (1.0 - self._curve.valueForProgress(t))
                + self._push * t * (1.0 - t) ** 3)

    def _speed(self):
        if not self.is_running():
            return 0.0
        step = 0.01
        low, high = max(0.0, self._progress() - step), min(1.0, self._progress() + step)
        return (self._at(high) - self._at(low)) / (high - low)

    def _tick(self, _value):
        if self._progress() >= 1.0:
            self._distance = self._push = 0.0
        self.moved.emit()


def _place(area, widget, origin, above):
    """The value of `area`'s vertical bar that shows `widget`, coming from `origin`; None when the
    widget is gone. One that fits the view is shown whole, as `ensureWidgetVisible` does. A higher
    one is shown from its top with `above` px of the page over it: Qt would centre it and cut its
    first line off."""
    if not shiboken6.isValid(widget) or area.widget() is None:
        return None
    content = area.widget()
    if not content.isAncestorOf(widget):
        return None
    view = area.viewport().height()
    top = widget.mapTo(content, QPoint(0, 0)).y()
    height = widget.height()
    if height > view:
        value = top - above
    elif top < origin:
        value = top
    elif top + height > origin + view:
        value = top + height - view
    else:
        value = origin
    bar = area.verticalScrollBar()
    return max(bar.minimum(), min(bar.maximum(), value))


class ScrollGlide(QObject):
    """Scrolls a QScrollArea to one of its widgets with a glide: `glide_to(area, widget)`.

    It goes to `_place`. That is worked out again at every step, so a page that still grows or shrinks while it loads sends
    the glide to the final place. A wheel turn, a key, a press on the scroll bar, or anything
    else that scrolls the area ends the glide where it is. It is a child of the area and dies
    with it; a widget deleted on the way ends the glide."""

    def __init__(self, area, duration_ms, easing):
        super().__init__(area)
        self._area = area
        self._bar = area.verticalScrollBar()
        self._widget = None
        self._above = 0             # the space kept over a widget higher than the view
        self._origin = 0           # the bar's value when the glide was asked for
        self._to = 0
        self._at = 0.0              # where the glide is, before rounding
        self._own = False           # a change of the bar that is ours
        self.glide = Glide(duration_ms, easing, self)
        self.glide.moved.connect(self._step)
        self._bar.valueChanged.connect(self._scrolled)

    def is_running(self):
        return self._widget is not None

    def target(self):
        """The bar's value that shows the widget, or None when the widget is gone."""
        return _place(self._area, self._widget, self._origin, self._above)

    def start(self, widget, above=0):
        self._widget = widget
        self._above = above
        self._origin = self._bar.value()
        if not self.glide.is_running():
            self._at = float(self._origin)
        self._to = self.target()
        if self._to is None or self._to == self._origin and not self.glide.is_running():
            self.stop()
            return
        self.glide.start(self._at - self._to)
        QCoreApplication.instance().installEventFilter(self)

    def stop(self):
        self._widget = None
        self.glide.stop()
        QCoreApplication.instance().removeEventFilter(self)

    def _step(self):
        if self._widget is None:
            return
        to = self.target()
        if to is None:
            self.stop()
            return
        self._at = self._to + self.glide.remaining()
        if to != self._to:          # the page changed its height: bend to the new place
            self._to = to
            self.glide.start(self._at - to)
        self._own = True
        try:
            self._bar.setValue(round(self._at))
        finally:
            self._own = False
        if not self.glide.is_running():
            self.stop()

    def _scrolled(self, value):
        """Somebody else moved the bar. A page that got shorter also does (the bar stays inside
        its range): the glide goes on from there."""
        if self._widget is None or self._own:
            return
        if value == max(self._bar.minimum(), min(self._bar.maximum(), round(self._at))):
            return
        self.stop()

    def eventFilter(self, obj, event):
        """On the application, only during a glide: a wheel turn or a key may go to a widget that
        keeps it (a list inside the page), which the area itself would never see."""
        kind = event.type()
        if kind not in _TAKES_OVER or '_widget' not in self.__dict__ or self._widget is None:
            return False
        if not isinstance(obj, QWidget) or not shiboken6.isValid(self._area):
            return False
        if kind == QEvent.Type.Wheel:
            mine = obj is self._area or self._area.isAncestorOf(obj)
        elif kind == QEvent.Type.KeyPress:
            mine = event.key() not in _MODIFIERS and obj.window() is self._area.window()
        else:
            mine = obj is self._bar
        if mine:
            self.stop()
        return False


_TAKES_OVER = (QEvent.Type.Wheel, QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress)
_MODIFIERS = (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr,
              Qt.Key.Key_Meta)


def glide_to(area, widget, duration_ms, easing, above=0):
    """Scroll `area` (a QScrollArea) so that `widget` shows (`_place`), with a glide; at once when
    the user asked for less motion or nobody sees the area. A second call on the way turns the
    glide to the new widget. `above`: the space kept over a widget higher than the view."""
    glide = area.findChild(ScrollGlide, options=Qt.FindChildOption.FindDirectChildrenOnly)
    if motion_reduced() or not area.isVisible():
        if glide is not None:
            glide.stop()
        bar = area.verticalScrollBar()
        value = _place(area, widget, bar.value(), above)
        if value is not None:
            bar.setValue(value)
        return
    if glide is None:
        glide = ScrollGlide(area, duration_ms, easing)
    glide.start(widget, above)
