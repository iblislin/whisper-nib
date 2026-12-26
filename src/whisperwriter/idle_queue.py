# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Work that can wait for a quiet moment after the start, in short pieces on the GUI thread (#409): the main
window and the correction window are built, and the pages are laid out before the first click on them.

A job is a name and a function; the function may return a generator, and each step of it is one piece.
Before each piece the queue looks: nobody touched a key or the mouse in one of our windows for `QUIET_S`,
and `busy()` names nothing (a dictation, a loading model, an open question ...). Otherwise it waits and
looks again. Between two pieces the event loop runs, so whatever comes in meanwhile waits for the rest of
one piece, never for a job. The first job can do without the quiet time (`first_at_once`): the main window is
made while nothing of ours is there to touch.

Nothing depends on the queue: who needs something that is not ready yet makes it on the spot, as before.
When all is done, no timer and no event filter is left.
"""
import logging
import time

from PySide6.QtCore import QEvent, QObject, QTimer

log = logging.getLogger('app_window')

QUIET_S = 2.0
LOOK_MS = 500       # while the program is busy
GAP_MS = 1          # between two pieces: one turn of the event loop, the window alone has over a hundred
INPUT = frozenset({
    QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
    QEvent.Type.MouseMove, QEvent.Type.Wheel, QEvent.Type.TouchBegin, QEvent.Type.InputMethod,
    QEvent.Type.WindowActivate})


class IdleQueue(QObject):
    """app: the QApplication; busy: a callable, true while the queue has to wait; jobs: [(name, function)].
    first_at_once: the first of them needs no quiet time, only `busy()`. The clock is given by the tests."""

    def __init__(self, app, busy, jobs, clock=time.monotonic, logger=log, parent=None, first_at_once=False):
        super().__init__(parent)
        self._app, self._busy, self._clock, self._log = app, busy, clock, logger
        self._jobs = list(jobs)
        self._at_once = first_at_once       # until the first job has ended
        self._work = None           # the generator of the job under way
        self._name, self._times = '', []
        self._touched = clock()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._look)
        app.installEventFilter(self)
        app.aboutToQuit.connect(self.stop)
        self._timer.start(GAP_MS if first_at_once else round(QUIET_S * 1000))

    def running(self):
        return self._timer.isActive()

    def add(self, jobs):
        """More jobs, behind the others; nothing for a queue that has ended."""
        if self._app is not None:
            self._jobs.extend(jobs)

    def stop(self):
        """End for ever; what is not done stays to be done by whoever needs it."""
        if self._app is None:
            return
        app, self._app = self._app, None
        self._timer.stop()
        app.removeEventFilter(self)
        app.aboutToQuit.disconnect(self.stop)
        self._jobs = []
        self._drop()

    def _drop(self):
        work, self._work = self._work, None
        if work is not None and not getattr(work, 'gi_running', False):
            work.close()        # (one that runs is what ended the program: `_piece` closes it)

    def eventFilter(self, _obj, event):     # noqa: N802
        if event.type() in INPUT:
            self._touched = self._clock()
        return False

    def _look(self):
        if self._work is None and not self._jobs:
            self.stop()
            return
        rest = QUIET_S - (self._clock() - self._touched)
        if rest > 0 and not self._at_once:
            self._timer.start(max(1, round(rest * 1000)))
            return
        if self._busy():
            self._touched = self._clock()       # the quiet time begins when it is over
            if self._app is not None:           # (it may have found that the program ends)
                self._timer.start(LOOK_MS)
            return
        # Not during a piece: making widgets sends thousands of events, each one a call of the filter, and
        # nobody's key gets in between.
        self._app.removeEventFilter(self)
        try:
            self._piece()
        finally:
            self._at_once = self._at_once and self._work is not None
            if self._app is not None:
                self._app.installEventFilter(self)
                self._timer.start(GAP_MS)

    def _piece(self):
        started = time.perf_counter()
        done = True
        try:
            work = self._work
            if work is None:
                self._name, function = self._jobs.pop(0)
                self._times = []
                work = self._work = function()
                done = work is None
            else:
                next(work)
                done = False
            if self._app is None:           # the piece ended the program, or the queue at least
                self._work = work
                self._drop()
                return
        except StopIteration:
            pass
        except Exception as error:  # noqa: BLE001 - a page that is not ready is made when it is opened
            self._log.info("ui: '%s' could not be prepared (%s)", self._name, type(error).__name__)
            self._work = None
            return
        self._times.append((time.perf_counter() - started) * 1000)
        if done:
            self._work = None
            self._log.info("ui: '%s' prepared in %d ms (%d pieces, the longest %d ms)", self._name,
                           round(sum(self._times)), len(self._times), round(max(self._times)))
