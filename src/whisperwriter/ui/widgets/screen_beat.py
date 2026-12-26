# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ScreenBeat(owner)`: a timer for a movement that a widget draws from its own clock, at the pace of the
owner's screen (`.claude/rules/ui-design.md`, "Animation frames: the screen decides").

`timeout` comes once a frame, on the even grid of `fomantic_qt.frames`: a QTimer has whole milliseconds,
so 17 of them on a screen of 60 Hz leave out a refresh every second. The owner may have no widget above
it; the pace is then that of a screen that says nothing, 60.

`slow_ms`: the interval while nothing moves (`set_moving(False)`), for an owner that also has something
to look at now and then. Without it the beat always has the screen's pace.
"""
from PySide6.QtCore import QAbstractAnimation, QObject, Qt, QTimer, Signal

from whisperwriter.ui.widgets.live_animation import live_animation, while_alive


class ScreenBeat(QObject):
    timeout = Signal()

    def __init__(self, owner, slow_ms=None):
        super().__init__(owner)
        self._slow = None
        if slow_ms is not None:
            self._slow = QTimer(self)
            self._slow.setTimerType(Qt.PreciseTimer)    # evenly: a coarse one is not, on Windows (#297)
            self._slow.setInterval(slow_ms)
            self._slow.timeout.connect(self.timeout)
        self._moving = slow_ms is None
        self._running = False
        self.animation = live_animation(self)       # runs while something moves (pace_watch.follow)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(1000)
        self.animation.setLoopCount(-1)
        self.animation.valueChanged.connect(while_alive(self, self._frame))

    def _frame(self, _value):
        if self.animation.state() == QAbstractAnimation.Running:      # (the start sets a value, too)
            self.timeout.emit()

    def isActive(self):         # noqa: N802 - the names are those of QTimer
        return self._running

    def start(self):
        self._running = True
        self._sync()

    def stop(self):
        self._running = False
        self._sync()

    def moving(self):
        return self._moving

    def set_moving(self, moving):
        """Whether something moves: the screen's pace then, `slow_ms` otherwise."""
        moving = moving or self._slow is None
        if moving != self._moving:
            self._moving = moving
            self._sync()

    def rate(self):
        """The beats a second now."""
        return self.animation.rate() if self._moving else 1000 / self._slow.interval()

    def _sync(self):
        if self._running and self._moving:
            self.animation.start()
        else:
            self.animation.stop()
        if self._slow is not None:
            if self._running and not self._moving:
                if not self._slow.isActive():
                    self._slow.start()
            else:
                self._slow.stop()
