# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The status page's logo is lit by a lamp that stays where it is while the window moves (#273).

The lamp hangs over the middle of the upper edge of the screen that shows the middle of the logo. A
window on the left is lit from the right, one on the right from the left, one in the middle from
straight above. `light_angle` is the geometry; `LogoLight` watches one logo and has it painted again
when the angle changes, and only then.

Off until the maintainer has tried it (FOLLOWS_THE_WINDOW); tools/try_logo_light.py shows it.
"""
import math

from PySide6.QtCore import QEvent, QObject, QPointF
from PySide6.QtGui import QGuiApplication

FOLLOWS_THE_WINDOW = False

STEP = 3            # degrees: at most 41 pictures for each device pixel ratio
MOST = 60           # degrees from straight above
LAMP_HEIGHT = 0.25  # over the screen's upper edge, in screen widths

# What can change the angle or end a time in which nothing was done. ScreenChangeInternal is the
# event a window gets with QWindow.screenChanged.
_EVENTS = frozenset((QEvent.Move, QEvent.Show, QEvent.WindowStateChange, QEvent.ScreenChangeInternal))


def light_angle(middle, screen):
    """Where the light of a logo with its `middle` (QPointF) on `screen` (QRect) comes from: degrees
    from straight above, positive from the left, in steps of STEP, at most MOST."""
    sideways = middle.x() - (screen.x() + screen.width() / 2)
    down = middle.y() - screen.y() + LAMP_HEIGHT * screen.width()
    angle = STEP * round(math.degrees(math.atan2(sideways, down)) / STEP)
    return max(-MOST, min(MOST, angle))


class LogoLight(QObject):
    """The light of `logo` (its parent): `angle`, kept up to date while the logo can be seen."""

    def __init__(self, logo):
        super().__init__(logo)
        self.angle = 0
        logo.installEventFilter(self)

    def _watch(self):
        """Watch everything whose move moves the logo: the window, and the page that is scrolled in
        it. Done at each show, because a page gets its window after it was built; installing the
        filter again on the same widget only moves it to the front."""
        widget = self.parent()
        while widget is not None:
            widget.installEventFilter(self)
            widget = None if widget.isWindow() else widget.parentWidget()

    def eventFilter(self, watched, event):     # noqa: N802
        if event.type() in _EVENTS:
            if event.type() == QEvent.Show:
                self._watch()
            self.follow()
        return False

    def follow(self):
        """Take the angle of where the logo is now. Nothing while it is hidden or its window
        minimised: Show and WindowStateChange catch up."""
        logo = self.parent()
        if logo is None or not logo.isVisible() or logo.window().isMinimized():
            return
        angle = self._angle_now(logo)
        if angle != self.angle:
            self.angle = angle
            logo.update()

    @staticmethod
    def _angle_now(logo):
        if QGuiApplication.platformName().startswith('wayland'):
            return 0        # a Wayland window is not told where it is
        middle = logo.mapToGlobal(QPointF(logo.width() / 2, logo.height() / 2))
        screen = QGuiApplication.screenAt(middle.toPoint()) or logo.screen()
        return light_angle(middle, screen.geometry())
