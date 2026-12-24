# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How often each widget was painted, laid out, resized and polished while somebody used the program
(#331), and the longest pause of the GUI thread meanwhile. The 診斷 page shows it in developer mode
(`ui/event_counter_block.py`).

`start()` puts an event filter on the application and starts a heartbeat timer; `stop()` takes both
away. Before and after that nothing of this module runs. It also stops by itself when the window that
holds the counter's own controls is hidden (closed to the tray) and when the program ends.

What a kind means:

- paints: `Paint` events; layouts: `LayoutRequest` events as they arrive (Qt has already put
  several requests of one widget together); resizes: `Resize`; polishes: `Polish` and
  `StyleChange` (a new style sheet); moves: `Move`. tests/work_counter.py uses the same names.
- Only widgets count, not the windows and layouts behind them.

A widget is known only by its class and the name the program gave it (`cursor_trace.describe`); one
without a name of ours also by what it is in (`place`): `QWidget in ModelList#model_list`. No text,
title, path or content is ever read. The counter does not count its own controls, nor what
drawing them makes the page behind them draw.
"""
import time
import weakref

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication

from whisperwriter.cursor_trace import describe

HEARTBEAT_MS = 16               # as the stall detector of --debug-trace

PAINTS, LAYOUTS, RESIZES, POLISHES, MOVES = range(5)
KINDS = {
    QEvent.Type.Paint: PAINTS,
    QEvent.Type.LayoutRequest: LAYOUTS,
    QEvent.Type.Resize: RESIZES,
    QEvent.Type.Polish: POLISHES,
    QEvent.Type.StyleChange: POLISHES,
    QEvent.Type.Move: MOVES,
}


def _has_our_name(widget):
    name = widget.objectName()
    return bool(name) and not name.startswith('qt_')        # Qt's own: qt_scrollarea_viewport


def place(widget):
    """`Class#name`, or for a widget without a name of ours `Class in <ancestor>`: the nearest one with a
    name of ours, else the nearest one of a class that is not Qt's."""
    if _has_our_name(widget):
        return describe(widget)
    ours = None
    around = widget.parentWidget()
    while around is not None:
        if _has_our_name(around):
            ours = around
            break
        if ours is None and not type(around).__module__.startswith('PySide6'):
            ours = around
        around = around.parentWidget()
    return describe(widget) if ours is None else f'{describe(widget)} in {describe(ours)}'


class Result:
    """What one measurement found. `rows`: (widget, paints, layouts, resizes, polishes, moves), the
    one with the most events first."""

    def __init__(self, seconds, longest_pause_ms, counts):
        self.seconds = seconds
        self.longest_pause_ms = longest_pause_ms
        self.rows = sorted(((name, *numbers) for name, numbers in counts.items()),
                           key=lambda row: (-sum(row[1:]), row[0]))


class EventCounter(QObject):
    """`start()` / `stop()`; `stopped` follows every stop, whoever asked for it, and `result` then
    holds the measurement. `own`: the widget whose drawing is not counted; clock: seconds."""

    stopped = Signal()

    def __init__(self, own, clock=time.perf_counter, parent=None):
        super().__init__(parent)
        self.own = own
        self.active = False
        self.result = None
        self._clock = clock
        self._counts = {}
        self._places = weakref.WeakKeyDictionary()      # widget -> place(widget), while it counts
        self._window = None
        self._started = self._last = 0.0
        self._longest = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(HEARTBEAT_MS)
        self._timer.timeout.connect(self._beat)

    def start(self):
        if self.active:
            return
        self.active = True
        self._counts = {}
        self._window = self.own.window()
        self._longest = 0.0
        self._started = self._last = self._clock()
        app = QApplication.instance()
        app.installEventFilter(self)
        app.aboutToQuit.connect(self.stop)
        self._timer.start()

    def stop(self):
        if not self.active:
            return
        self.active = False
        app = QApplication.instance()
        app.removeEventFilter(self)
        app.aboutToQuit.disconnect(self.stop)
        self._timer.stop()
        self._beat()                # a pause that has not ended yet counts
        self._window = None
        self._places.clear()
        self.result = Result(self._last - self._started, self._longest * 1000.0, self._counts)
        self.stopped.emit()

    def _beat(self):
        now = self._clock()
        self._longest = max(self._longest, now - self._last)
        self._last = now

    # -- the event filter --------------------------------------------------------------------------
    def eventFilter(self, obj, event):
        """Never consumes an event and never raises (Qt calls it)."""
        try:
            kind = KINDS.get(event.type())
            if kind is not None:
                if self.active and obj.isWidgetType():
                    self._count(obj, event, kind)
            elif event.type() == QEvent.Type.Hide and obj is self._window and not event.spontaneous():
                self.stop()             # closed; to minimise it is a spontaneous hide
        except RuntimeError:            # a widget that is being deleted
            pass
        return False

    def _count(self, widget, event, kind):
        if self._is_own(widget, event, kind):
            return
        name = self._places.get(widget)
        if name is None:
            name = place(widget)
            if widget.isVisible():      # else it may still be on its way to its parent
                self._places[widget] = name
        numbers = self._counts.get(name)
        if numbers is None:
            numbers = self._counts[name] = [0, 0, 0, 0, 0]
        numbers[kind] += 1

    def _is_own(self, widget, event, kind):
        own = self.own
        if widget is own or own.isAncestorOf(widget):
            return True
        # own is transparent: when it draws itself, every widget behind it draws that area too
        if kind == PAINTS and widget.isAncestorOf(own):
            area = own.rect().translated(own.mapTo(widget, own.rect().topLeft()))
            return area.contains(event.region().boundingRect())
        return False
