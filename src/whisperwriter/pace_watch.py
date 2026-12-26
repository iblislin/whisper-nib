# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One line in the log when a movement of ours was not smooth (#407), to hear of it from computers that we
do not have:

    ui: 'update bar' was not smooth: 2.1 s, 58 frames, gap median 33 ms, 95 % below 47 ms (17 wanted),
    computing 12 %

`pause_watch` says when the window stands still. A bar with 27 even frames a second does not stand still,
and paints little; nothing saw it but a person.

`follow(name, widget, animation)` notes the gaps between the PAINTS of `widget` while `animation` runs. Not
the ticks: the bar of #407 had all its ticks and used every second one. Only while it runs is there an
event filter, on that one widget; when nothing moves, nothing is there. Without a `PaceWatch` (the tests,
until the program has started) nothing is noted at all.

- Bad is a median above MEDIAN_OVER times the gap of the screen's pace (`fomantic_qt.frames`), or 95 %
  above P95_OVER times. Fewer than LEAST gaps say nothing.
- A gap above PAUSE_MS is left out: the window was covered, the movement had nothing to paint, or the
  window stood still, which `pause_watch` writes. A suspend of the computer does not count: the clock is
  the one that stops meanwhile.
- The gaps are counted in steps of a millisecond, so an animation of an hour takes no more memory.
- "computing" is the processor time of the GUI thread meanwhile: high, our own work was slow; low, it waited
  or the computer was busy with something else.
- After LINES lines in a minute the rest of that minute becomes one line, as in `pause_watch`.
- Only the name given here and numbers are written.
"""
import logging
import time

from fomantic_qt.frames import screen_rate
from PySide6.QtCore import QAbstractAnimation, QEvent, QObject

from whisperwriter import pause_watch
from whisperwriter.ui.widgets.live_animation import while_alive

log = logging.getLogger('pace_watch')

MEDIAN_OVER, P95_OVER = 1.5, 3
LEAST = 5
PAUSE_MS = pause_watch.PAUSE_MS
LINES, MINUTE_S = pause_watch.LINES, pause_watch.MINUTE_S

_watch = None           # the program's PaceWatch, from its start to its end


class PaceWatch:
    """Judges a movement at its end, and writes. The clocks and the logger are given by the tests."""

    def __init__(self, clock=None, cpu=time.thread_time, logger=log):
        read = pause_watch._clocks() if clock is None else None
        self.clock = clock or (lambda: read()[0])
        self.cpu = cpu
        self._log = logger
        self._minute, self._written, self._more = None, 0, 0

    def start(self):
        global _watch
        _watch = self
        return self

    def stop(self):
        global _watch
        if _watch is self:
            _watch = None
        self._write_sum()

    def judge(self, name, gaps, lasted, computed, wanted_ms):
        """`gaps`: how many of each length, by whole ms. `wanted_ms`: the gap at the screen's pace."""
        number = sum(gaps)
        if number < LEAST:
            return
        median, p95 = _share(gaps, number, 0.5), _share(gaps, number, 0.95)
        if median <= MEDIAN_OVER * wanted_ms and p95 <= P95_OVER * wanted_ms:
            return
        now = self.clock()
        if self._minute is None or now - self._minute >= MINUTE_S:
            self._write_sum()
            self._minute, self._written = now, 0
        if self._written >= LINES:
            self._more += 1
            return
        self._written += 1
        self._log.info("ui: '%s' was not smooth: %.1f s, %d frames, gap median %d ms, 95 %% below %d ms "
                       '(%d wanted), computing %d %%', name, lasted, number + 1, median, p95,
                       round(wanted_ms), round(100 * computed / lasted) if lasted > 0 else 0)

    def _write_sum(self):
        if self._more:
            self._log.info('ui: %d more movements in that minute were not smooth', self._more)
        self._more = 0


def _share(gaps, number, share):
    """The length, in whole ms, that `share` of the gaps do not go above."""
    seen = 0
    for ms, count in enumerate(gaps):
        seen += count
        if seen >= share * number:
            return ms
    return len(gaps)


class _Follower(QObject):
    """The paints of one widget while one animation runs."""

    def __init__(self, name, widget):
        super().__init__(widget)
        self._name = name
        self._judge = None              # the watch, while something is noted

    def changed(self, now, _before=None):
        """The animation's stateChanged. (A FrameAnimation is Paused for Qt while it runs.)"""
        if now == QAbstractAnimation.Running:
            self._begin()
        elif now == QAbstractAnimation.Stopped:
            self._end()

    def _begin(self):
        if _watch is None or self._judge is not None:
            return
        self._judge = _watch
        self._clock = _watch.clock
        self._gaps = [0] * (PAUSE_MS + 1)
        self._began, self._cpu = self._clock(), _watch.cpu()
        self._last = None
        self.parent().installEventFilter(self)

    def _end(self):
        watch, self._judge = self._judge, None
        if watch is None:
            return
        widget = self.parent()
        widget.removeEventFilter(self)
        watch.judge(self._name, self._gaps, watch.clock() - self._began, watch.cpu() - self._cpu,
                    1000 / screen_rate(widget))

    def eventFilter(self, _widget, event):     # noqa: N802
        """Never consumes an event, and never raises: Qt calls it."""
        if event.type() == QEvent.Type.Paint and self.__dict__.get('_judge') is not None:
            now = self._clock()
            if self._last is not None:
                gap = round((now - self._last) * 1000)
                if gap <= PAUSE_MS:
                    self._gaps[gap] += 1
            self._last = now
        return False


def follow(name, widget, animation):
    """From now on, each run of `animation` (it moves something that `widget` paints) is judged at its
    end. `name` is what the log calls it: in English, and never a text of the user's."""
    follower = _Follower(name, widget)
    animation.stateChanged.connect(while_alive(widget, follower.changed))
    return follower
