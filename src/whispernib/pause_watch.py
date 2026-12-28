# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One line in the log when the window stood still for more than 200 ms (#332), to hear of slow
computers that we do not have:

    ui: the window stood still for at least 640 ms at 21:52:01 (page '模型', computing 610 ms)

A timer of `BEAT_MS` runs on the GUI thread only while one of our windows has the keyboard and
something happens in it. In the tray, behind another program and in a window that nobody touches,
nothing runs: after about two idle seconds the timer rests until the window's next event. A beat that
comes too late shows the pause; its length is known to within one beat, so the line says the part that
is certain. While somebody drags the window's edge, Windows lets the beats wait although the window
follows the mouse (measured: 1 s, a precise timer too), so a new size of the window is a beat as well.

"computing" is the processor time of the GUI thread meanwhile. Near the length: our own work was slow.
Near zero: it waited, for a file or a lock, or the whole computer stood still.
"computing 610 ms, 500 ms of it freeing memory": so much of it were passes of Python's garbage collector on
that thread (#516). They come by themselves in anything the window does, so the page need not be the cause. Not
said when there was none.

It does not say where the program stood; `--debug-trace` does (`debug_trace.StallDetector`). Not
`faulthandler.dump_traceback_later`: that C watchdog crashed the program on Windows (#54), and a stack
holds file paths.

- After `LINES` lines in a minute the rest of that minute becomes one line with their number, their sum
  and the longest one with its computing time, and the sum for each page (#409).
- A suspend of the computer is no pause: two clocks are read, and one of them stops meanwhile.
- main.py starts the watch when the program has finished starting.
- Only the page's name, the lengths and the time are written, never a text or a title.
"""
import gc
import logging
import sys
import threading
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer

log = logging.getLogger('pause_watch')

BEAT_MS = 100
PAUSE_MS = 200
LINES = 3
MINUTE_S = 60.0
IDLE_BEATS = 20
IDLE_CPU_S = 0.04       # 2 % of the time of IDLE_BEATS; Windows counts it in steps of 16 ms
ASLEEP_S = 0.5        # the clocks went apart by more than this: the computer was suspended


def _clocks():
    """A function that returns (seconds without a suspend, seconds with it)."""
    if sys.platform == 'win32':
        import ctypes
        kernel32 = ctypes.WinDLL('kernel32')
        unbiased = kernel32.QueryUnbiasedInterruptTime
        unbiased.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
        unbiased.restype = ctypes.c_int
        ticks = ctypes.c_ulonglong()

        def read():
            unbiased(ctypes.byref(ticks))
            return ticks.value / 1e7, time.perf_counter()
        return read
    if hasattr(time, 'CLOCK_BOOTTIME'):
        return lambda: (time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME))
    return lambda: (time.monotonic(), time.monotonic())


class CollectorTime:
    """`seconds`: the processor time that the garbage collector has taken on the thread that made this."""

    def __init__(self, cpu):
        self.seconds = 0.0
        self._cpu, self._thread, self._began = cpu, threading.get_ident(), None
        gc.callbacks.append(self._pass)

    def _pass(self, phase, _info):
        if threading.get_ident() != self._thread:
            return
        if phase == 'start':
            self._began = self._cpu()
        elif self._began is not None:
            self.seconds += self._cpu() - self._began
            self._began = None

    def close(self):
        if self._pass in gc.callbacks:
            gc.callbacks.remove(self._pass)


def _computing(busy, freeing):
    """What a line says of the computing time of a pause, both in ms."""
    of_it = f', {round(freeing)} ms of it freeing memory' if round(freeing) else ''
    return f'computing {round(busy)} ms{of_it}'


class PauseWatch(QObject):
    """app: the QApplication; page: a callable that returns the name of the page in view, or ''.
    The clocks and the logger are given by the tests."""

    def __init__(self, app, page, clocks=None, wall=time.time, cpu=time.thread_time, logger=log,
                 parent=None):
        super().__init__(parent)
        self._app = app
        self._page = page
        self._read = clocks if clocks is not None else _clocks()
        self._wall = wall
        self._log = logger
        self._last = None
        self._minute = None             # when the minute of the first line began
        self._written = 0
        # what became no line of its own: number, sum, the longest one with its two times, sum by page
        self._more, self._more_ms, self._more_longest, self._more_pages = 0, 0.0, (0.0, 0.0, 0.0), {}
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._timer.setInterval(BEAT_MS)
        self._timer.timeout.connect(self._beat)
        self._cpu = cpu
        self._last_cpu = 0.0
        self._collector, self._last_freeing = CollectorTime(cpu), 0.0
        self._beats, self._used = 0, 0.0        # since the timer last looked whether it may rest
        self._watched = None            # the QWindow that has the keyboard: its events end the rest
        app.focusWindowChanged.connect(self._focus_changed)
        app.applicationStateChanged.connect(self._state_changed)
        app.aboutToQuit.connect(self.stop)
        self._state_changed(app.applicationState())

    def running(self):
        return self._timer.isActive()

    def _state_changed(self, state):
        if state == Qt.ApplicationState.ApplicationActive:
            self._wake()
        else:
            if self._timer.isActive():
                self._beat()            # the change itself may have come late
            self._rest()

    def stop(self):
        self._state_changed(None)
        self._collector.close()
        self._app.applicationStateChanged.disconnect(self._state_changed)
        self._app.focusWindowChanged.disconnect(self._focus_changed)
        self._app.aboutToQuit.disconnect(self.stop)

    # -- nothing happens: no timer ---------------------------------------------------------------
    def _rest(self):
        self._timer.stop()
        self._watch(None)
        self._write_sum()

    def _wake(self):
        self._watch(self._app.focusWindow())
        if not self._timer.isActive():
            self._last = self._read()
            self._last_cpu, self._last_freeing = self._cpu(), self._collector.seconds
            self._beats, self._used = 0, 0.0
            self._timer.start()

    def _rest_when_idle(self, busy):
        """Every `IDLE_BEATS` beats: the GUI thread had next to nothing to do, so the timer rests until
        the window that has the keyboard gets an event."""
        self._beats += 1
        self._used += busy
        if self._beats < IDLE_BEATS:
            return
        idle = self._used < IDLE_CPU_S
        self._beats, self._used = 0, 0.0
        window = self._app.focusWindow()
        if window is not None and idle:
            self._timer.stop()          # the sum of the minute waits: a rest is not its end
            self._watch(window)

    def _watch(self, window):
        old, self._watched = self._watched, window
        if old is window:
            return
        if old is not None:
            try:
                old.removeEventFilter(self)
            except RuntimeError:        # deleted, and the filter with it
                pass
        if window is not None:
            window.installEventFilter(self)

    def _focus_changed(self, _window):
        if self._timer.isActive() or self._watched is not None:
            self._wake()

    def eventFilter(self, _obj, event):
        """Never consumes an event. The first one ends the rest, before the program handles it: what it
        takes to handle it is measured."""
        if not self._timer.isActive():
            self._wake()
        elif event.type() == QEvent.Type.Resize:
            self._used += self._look()
        return False

    # -- the pauses --------------------------------------------------------------------------------
    def _beat(self):
        self._rest_when_idle(self._look())

    def _look(self):
        """Note the time since the last look if it was a pause; returns the processor time in it."""
        now, cpu = self._read(), self._cpu()
        awake, total, busy = now[0] - self._last[0], now[1] - self._last[1], cpu - self._last_cpu
        self._last, self._last_cpu = now, cpu
        freeing = self._collector.seconds - self._last_freeing
        self._last_freeing += freeing
        if self._minute is not None and now[0] - self._minute >= MINUTE_S:
            self._write_sum()
            self._minute = None
        pause = awake * 1000.0 - BEAT_MS
        if pause > PAUSE_MS and total - awake < ASLEEP_S:
            self._note(pause, busy * 1000.0, freeing * 1000.0, now[0])
        return busy

    def _note(self, pause, busy, freeing, now):
        if self._minute is None:
            self._minute, self._written = now, 0
        if self._written >= LINES:
            self._more += 1
            self._more_ms += pause
            self._more_longest = max(self._more_longest, (pause, busy, freeing))
            page = self._page_name()
            self._more_pages[page] = self._more_pages.get(page, 0.0) + pause
            return
        self._written += 1
        at = time.strftime('%H:%M:%S', time.localtime(self._wall() - pause / 1000.0))
        self._log.info("ui: the window stood still for at least %d ms at %s (page '%s', %s)",
                       round(pause), at, self._page_name(), _computing(busy, freeing))

    def _page_name(self):
        """'-' when the window cannot be asked, such as one that has been deleted: this can run inside an
        event filter, which must not raise."""
        try:
            return self._page()
        except Exception:  # noqa: BLE001
            return '-'

    def _write_sum(self):
        if self._more:
            pages = ', '.join(f"'{page}' {round(ms)} ms" for page, ms in self._more_pages.items())
            longest, busy, freeing = self._more_longest
            self._log.info('ui: the window stood still %d more times in that minute, %d ms together, '
                           'the longest %d ms (%s); pages: %s', self._more, round(self._more_ms),
                           round(longest), _computing(busy, freeing), pages)
        self._more, self._more_ms, self._more_longest, self._more_pages = 0, 0.0, (0.0, 0.0, 0.0), {}
