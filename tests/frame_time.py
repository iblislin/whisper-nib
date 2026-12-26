# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A time for the animations that only the test moves, and a screen with a rate that the test says (#407).

    time = FrameTime(self)
    on_screen(widget, 144)
    glide.start()
    time.run(0.3)           # the frames of 0.3 s, one after the other
    time.now                # seconds; give it to a widget that reads a clock of its own

The clock of the animations is fomantic-qt's (`fomantic_qt.frames`). Its timers are fired here at the time
that each asked for. No event loop may run meanwhile. (`FrameClock` of work_counter.py gives every
animation steps of 16 ms, for counts of work; this one shows the real pace.)
"""
from unittest import mock

from fomantic_qt import frames


class Screen:
    """What QWidget.screen() gives, as far as the pace asks."""

    def __init__(self, rate):
        self.rate = rate

    def refreshRate(self):      # noqa: N802
        return self.rate


def on_screen(widget, rate):
    screen = Screen(rate)
    widget.screen = lambda: screen
    return screen


class FrameTime:
    def __init__(self, case):
        self.now = 100.0
        self._due = {}
        for patch in (mock.patch.object(frames, '_clocks', {}),
                      mock.patch.object(frames, '_now', lambda: self.now)):
            patch.start()
            case.addCleanup(patch.stop)
        case.addCleanup(self._end)

    @staticmethod
    def _end():
        for clock in frames._clocks.values():
            clock._timer.stop()
            clock.deleteLater()

    def _next(self):
        """(due, clock) of the timer that is next, or None. One that was started again has a new id."""
        armed = []
        for clock in frames._clocks.values():
            if clock.running():
                key = clock._timer.timerId()
                if self._due.get(clock, (None,))[0] != key:
                    self._due[clock] = key, self.now + clock._timer.interval() / 1000
                armed.append((self._due[clock][1], clock))
        return min(armed, key=lambda pair: pair[0], default=None)

    def run(self, seconds):
        end = self.now + seconds
        while (first := self._next()) is not None and first[0] <= end:
            self.now = max(self.now, first[0])
            first[1]._timer.stop()
            first[1].tick()
        self.now = max(self.now, end)
