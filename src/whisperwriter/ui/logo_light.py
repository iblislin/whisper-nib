# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The status page's logo is lit by a lamp that stays where it is while the window moves (#273).

The lamp hangs over the middle of the upper edge of the screen that shows the middle of the logo. A
window on the left is lit from the right, one on the right from the left, one in the middle from
straight above. `light_angle` is the geometry; `LogoLight` watches one logo, turns its light smoothly
to the new angle, and has the logo painted again only while that changes something.

With the system's animations off the light stays straight above.

A picture that is drawn for the first time during a move holds the window up on a slow computer. So they
are drawn ahead, one at a time and the nearest angles first, while the user sees the logo in the active
window and nothing moves (`_draw_ahead`). That repaints nothing, and it is over once all 41 are kept. A
screen with another pixel ratio gets a set of its own; the old one stays, for the way back.

On since 2026-12-23 (FOLLOWS_THE_WINDOW, the maintainer's word); tools/try_logo_light.py shows it beside
the logo without it.
"""
import math
import time

from PySide6.QtCore import QEvent, QObject, QPointF, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from whisperwriter import icons
from whisperwriter.icons import LOGO_LIGHT_STEP as STEP     # at most 41 pictures for each pixel ratio
from whisperwriter.ui import motion, tokens

FOLLOWS_THE_WINDOW = True

MOST = 60           # degrees from straight above
LAMP_HEIGHT = 0.25  # over the screen's upper edge, in screen widths
LEAST = STEP / 4    # degrees: a glide paints nothing for less. A repaint takes the page under the logo
                    # with it, and at the pace of a hand every second one would change nothing visible

# Drawing ahead, in ms. The program is still busy with its start for a while after its first paint, and a
# hand that moves a window pauses without letting go. Between two pictures the event loop is free.
AHEAD_AFTER_SHOW_MS = 2000
AHEAD_AFTER_MOVE_MS = 500
AHEAD_GAP_MS = 50

# What can change the angle, or start or end a time in which nobody sees the logo.
# ScreenChangeInternal is the event a window gets with QWindow.screenChanged.
_EVENTS = frozenset((QEvent.Move, QEvent.Show, QEvent.Hide, QEvent.WindowStateChange,
                     QEvent.ScreenChangeInternal))
_ACTIVE = frozenset((QEvent.WindowActivate, QEvent.WindowDeactivate))      # every widget of the window gets it
_WATCHED = _EVENTS | _ACTIVE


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
        self._moved_at = 0.0        # time.monotonic() of the last event
        self._above = True          # the light stays straight above: Wayland or reduced motion
        self.reduced_motion = lambda: motion.motion_reduced()       # looked up each time: patchable
        self.glide = motion.Glide(tokens.LOGO_LIGHT_MS, tokens.EASE_IN_OUT, self)
        self.glide.moved.connect(self._repaint)
        self._look_again = QTimer(self)
        self._look_again.setSingleShot(True)
        self._look_again.timeout.connect(self._take)
        self._ahead_from = 0.0      # time.monotonic() before which nothing is drawn ahead
        self._ahead = QTimer(self)
        self._ahead.setSingleShot(True)
        self._ahead.timeout.connect(self._draw_ahead)
        motion.ask_for_reduced_motion()     # so that the first show has an answer
        logo.installEventFilter(self)

    def shown(self):
        """The angle to paint, in degrees; between two steps while the light turns. It never swings
        over the limit when it bends back there."""
        return max(-MOST, min(MOST, self.angle + self.glide.remaining()))

    def was_painted(self):
        """The user saw this angle: from now on the light turns to a new one instead of jumping. The end
        of a glide and of the nib's turn come through here too, so the drawing ahead goes on."""
        if not self._seen:
            self._seen = True
            self._ahead_from = time.monotonic() + AHEAD_AFTER_SHOW_MS / 1000
        self._painted = self.shown()
        self._plan_ahead()

    def _missing(self):
        """The angles whose picture is still to be drawn, the nearest to the present one first."""
        logo = self.parent()
        near = sorted(range(-MOST, MOST + 1, STEP), key=lambda light: abs(light - self.angle))
        return icons.logo_lights_missing(logo.width(), logo.devicePixelRatioF(), near)

    def _may_draw_ahead(self):
        logo = self.parent()        # the visible region of a hidden widget is empty
        return (self._seen and not self._above and logo.window().isActiveWindow()
                and not logo.window().isMinimized() and not self.glide.is_running()
                and not logo.is_spinning() and not logo.visibleRegion().isEmpty())

    def _plan_ahead(self, moved=False):
        """Have the next missing picture drawn after a pause, or stop that. A move begins the pause
        again; a paint of the logo does not."""
        if not self._may_draw_ahead() or not self._missing():
            self._ahead.stop()
        elif moved or not self._ahead.isActive():
            wait = math.ceil((self._ahead_from - time.monotonic()) * 1000)
            self._ahead.start(max(AHEAD_AFTER_MOVE_MS, wait))

    def _draw_ahead(self):
        """One picture. The logo is not painted again: it is not the picture shown."""
        missing = self._missing() if self._may_draw_ahead() else []
        if missing:
            logo = self.parent()
            icons.keep_logo_light(logo.width(), logo.devicePixelRatioF(), missing[0])
        if len(missing) > 1:
            self._ahead.start(AHEAD_GAP_MS)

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
        if '_ahead' not in self.__dict__ or event.type() not in _WATCHED:
            return False
        try:
            if event.type() in _ACTIVE:
                if watched is self.parent():
                    self._plan_ahead()
                return False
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
            self._ahead.stop()
            if self.glide.is_running():
                self.glide.stop()
                logo.update()       # a restored window may show its old picture again
            return
        if QGuiApplication.platformName().startswith('wayland'):
            self._turn_to(logo, 0, at_once=True)    # a Wayland window is not told where it is
            return
        self._moved_at = time.monotonic()
        self._take()
        self._plan_ahead(moved=True)

    def _take(self):
        """Turn the light to where it belongs now. The answer about reduced motion can be late or
        older than the last move: this looks again, without a move, until a newer one is in, and
        then rests."""
        logo = self.parent()
        motion.ask_for_reduced_motion()
        again = motion.newer_answer_in_ms(self._moved_at)
        self._above = self.reduced_motion()
        if self._above:
            self._turn_to(logo, 0, at_once=True)
        else:
            self._turn_to(logo, self._angle_now(logo), at_once=not self._seen)
        if again is None:
            self._look_again.stop()
        else:
            self._look_again.start(again)
        self._plan_ahead()          # the answer can allow it or forbid it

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
