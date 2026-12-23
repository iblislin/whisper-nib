# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The status page's logo is lit by a lamp that stays where it is while the window moves (#273).

The lamp hangs over the middle of the upper edge of the screen that shows the middle of the logo. A
window on the left is lit from the right, one on the right from the left, one in the middle from
straight above. `light_angle` is the geometry; `LogoLight` watches one logo, turns its light smoothly
to the new angle, and has the logo painted again only while that changes something.

With the system's animations off the light stays straight above.

On since 2026-12-23 (FOLLOWS_THE_WINDOW, the maintainer's word); tools/try_logo_light.py shows it beside
the logo without it.
"""
import math
import time

from PySide6.QtCore import QEvent, QObject, QPointF, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from whisperwriter.icons import LOGO_LIGHT_STEP as STEP     # at most 41 pictures for each pixel ratio
from whisperwriter.ui import motion, tokens

FOLLOWS_THE_WINDOW = True

MOST = 60           # degrees from straight above
LAMP_HEIGHT = 0.25  # over the screen's upper edge, in screen widths
LEAST = STEP / 4    # degrees: a glide paints nothing for less. A repaint takes the page under the logo
                    # with it, and at the pace of a hand every second one would change nothing visible

# What can change the angle, or start or end a time in which nobody sees the logo.
# ScreenChangeInternal is the event a window gets with QWindow.screenChanged.
_EVENTS = frozenset((QEvent.Move, QEvent.Show, QEvent.Hide, QEvent.WindowStateChange,
                     QEvent.ScreenChangeInternal))


def light_angle(middle, screen):
    """Where the light of a logo with its `middle` (QPointF) on `screen` (QRect) comes from: degrees
    from straight above, positive from the left, in steps of STEP, at most MOST."""
    sideways = middle.x() - (screen.x() + screen.width() / 2)
    down = middle.y() - screen.y() + LAMP_HEIGHT * screen.width()
    angle = STEP * round(math.degrees(math.atan2(sideways, down)) / STEP)
    return max(-MOST, min(MOST, angle))


class LogoLight(QObject):
    """The light of `logo` (its parent). `angle` is where it belongs, kept up to date while the logo
    can be seen; `shown()` is where it is, on its way there with `glide`."""

    def __init__(self, logo):
        super().__init__(logo)
        self.angle = 0
        self._seen = False          # whether the logo was painted since it was last shown
        self._painted = 0.0         # the angle in the picture on the screen
        self._moved_at = 0.0      # time.monotonic() of the last event
        self.reduced_motion = lambda: motion.motion_reduced()       # looked up each time: patchable
        self.glide = motion.Glide(tokens.LOGO_LIGHT_MS, tokens.EASE_IN_OUT, self)
        self.glide.moved.connect(self._repaint)
        self._look_again = QTimer(self)
        self._look_again.setSingleShot(True)
        self._look_again.timeout.connect(self._take)
        motion.ask_for_reduced_motion()     # so that the first show has an answer
        logo.installEventFilter(self)

    def shown(self):
        """The angle to paint, in degrees; between two steps while the light turns. It never swings
        over the limit when it bends back there."""
        return max(-MOST, min(MOST, self.angle + self.glide.remaining()))

    def was_painted(self):
        """The user saw this angle: from now on the light turns to a new one instead of jumping."""
        self._seen = True
        self._painted = self.shown()

    def _repaint(self):
        """A tick of the glide. The last one always paints what is left."""
        if not self.glide.is_running() or abs(self.shown() - self._painted) >= LEAST:
            self.parent().update()

    def _watch(self):
        """Watch everything whose move moves the logo: the window, and the page that is scrolled in
        it. Done at each show, because a page gets its window after it was built; installing the
        filter again on the same widget only moves it to the front."""
        widget = self.parent()
        while widget is not None:
            widget.installEventFilter(self)
            widget = None if widget.isWindow() else widget.parentWidget()

    def eventFilter(self, watched, event):     # noqa: N802
        """Never raises (.claude/rules/pyside-pitfalls.md, rule 8): events still come while the
        window is torn down, when this object's attributes or the logo may be gone."""
        if '_look_again' not in self.__dict__ or event.type() not in _EVENTS:
            return False
        try:
            if event.type() == QEvent.Show:
                self._watch()
                if watched is self.parent():
                    self._seen = False
            self.follow()
        except RuntimeError:        # "already deleted": it can happen after any check
            pass
        return False

    def follow(self):
        """Take the angle of where the logo is now. Nothing while it is hidden or its window
        minimised, and a glide ends then: Show and WindowStateChange catch up."""
        logo = self.parent()
        if not isinstance(logo, QWidget):       # being destroyed
            return
        if not logo.isVisible() or logo.window().isMinimized():
            self._seen = False
            self._look_again.stop()
            if self.glide.is_running():
                self.glide.stop()
                logo.update()       # a restored window may show its old picture again
            return
        if QGuiApplication.platformName().startswith('wayland'):
            self._turn_to(logo, 0, at_once=True)    # a Wayland window is not told where it is
            return
        self._moved_at = time.monotonic()
        self._take()

    def _take(self):
        """Turn the light to where it belongs now. The answer about reduced motion can be late or
        older than the last move: this looks again, without a move, until a newer one is in, and
        then rests."""
        logo = self.parent()
        motion.ask_for_reduced_motion()
        again = motion.newer_answer_in_ms(self._moved_at)
        if self.reduced_motion():
            self._turn_to(logo, 0, at_once=True)
        else:
            self._turn_to(logo, self._angle_now(logo), at_once=not self._seen)
        if again is None:
            self._look_again.stop()
        else:
            self._look_again.start(again)

    def _turn_to(self, logo, angle, at_once):
        if angle == self.angle and not (at_once and self.glide.is_running()):
            return
        shown = self.shown()
        self.angle = angle
        if at_once or logo.visibleRegion().isEmpty():       # e.g. scrolled out of the view
            self.glide.stop()
            logo.update()
        else:
            self.glide.start(shown - angle)     # each of its ticks asks for a repaint

    @staticmethod
    def _angle_now(logo):
        # Not mapToGlobal: it asks the platform's window, which during Show is still at the place it was
        # hidden at.
        window = logo.window()
        middle = (logo.mapTo(window, QPointF(logo.width() / 2, logo.height() / 2))
                  + QPointF(window.geometry().topLeft()))
        screen = QGuiApplication.screenAt(middle.toPoint()) or logo.screen()
        return light_angle(middle, screen.geometry())
