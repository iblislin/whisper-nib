# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How much work an interaction makes, as counts (#330): the same on a slow machine as on a fast one.

    with WorkCounter(app, {'refreshes': [(ModelList, 'refresh')]}) as work:
        table.toggle_group(row)
        clock.run()                 # a FrameClock, see below
    work.total('paints'), work.total('refreshes'), work.message('paints')

An event filter on the application counts, for each widget (`cursor_trace.describe`: the class and the
name the program gave it):

- paints: Paint; painted_px: the pixels those paints were asked for (a paint of an icon and one of the
  whole label are one event each)
- layouts: LayoutRequest as delivered (Qt has merged those that were pending)
- resizes: Resize; polishes: Polish and StyleChange; updates: UpdateRequest

and calls of the methods given: {label: [(owner, name), ...]}, or [(owner, name, amount)] where
`amount(*args, **kwargs)` says how much one call counts for. Calls of a worker thread do not count: they
hold nobody up, but for the labels in `on_any_thread`: a call that keeps Python's lock holds up all (#381).

`FrameClock` steps every animation started from Python by hand, 16 ms a frame. Qt's own timer would
give a slow machine fewer steps, and so another count. Never measure time with a WorkCounter on.
"""
import sys
import threading
from collections import Counter
from unittest import mock

from fomantic_qt import frames
from PySide6.QtCore import QAbstractAnimation, QEvent, QObject, QVariantAnimation

from whisperwriter.cursor_trace import describe

KINDS = {
    QEvent.Type.Paint: 'paints',
    QEvent.Type.LayoutRequest: 'layouts',
    QEvent.Type.Resize: 'resizes',
    QEvent.Type.Polish: 'polishes',
    QEvent.Type.StyleChange: 'polishes',
    QEvent.Type.UpdateRequest: 'updates',
}


def _asked_by_coverage():
    """Whether the recording of the lines that run (#378) makes this call: it reads each source file once,
    in the middle of the program's work, and that is not the program's."""
    if 'coverage' not in sys.modules:
        return False
    frame = sys._getframe(2)
    while frame is not None:
        if frame.f_globals.get('__name__', '').partition('.')[0] == 'coverage':
            return True
        frame = frame.f_back
    return False


class WorkCounter(QObject):
    """A context manager; `counts` is {(kind, widget or method): how often}."""

    def __init__(self, app, methods=None, on_any_thread=()):
        super().__init__()
        self.on_any_thread = on_any_thread
        self.app, self.methods, self.counts = app, methods or {}, Counter()
        self._patches = []

    def __enter__(self):
        for label, targets in self.methods.items():
            for owner, name, *amount in targets:
                patch = mock.patch.object(
                    owner, name, self._counting(label, owner, name, amount[0] if amount else None))
                patch.start()
                self._patches.append(patch)
        self.app.installEventFilter(self)
        return self

    def __exit__(self, *_):
        self.app.removeEventFilter(self)
        while self._patches:
            self._patches.pop().stop()

    def _counting(self, label, owner, name, amount):
        original, key = getattr(owner, name), (label, f'{getattr(owner, "__name__", owner)}.{name}')

        def wrapper(*args, **kwargs):
            counts = label in self.on_any_thread or threading.current_thread() is threading.main_thread()
            if counts and not _asked_by_coverage():
                self.counts[key] += 1 if amount is None else amount(*args, **kwargs)
            return original(*args, **kwargs)
        return wrapper

    def eventFilter(self, watched, event):  # noqa: N802
        """Never raises: Qt calls it."""
        kind = KINDS.get(event.type())
        if kind is not None and watched.isWidgetType():
            name = describe(watched)
            self.counts[kind, name] += 1
            if kind == 'paints':
                self.counts['painted_px', name] += sum(
                    rect.width() * rect.height() for rect in event.region())
        return False

    def total(self, kind):
        return sum(n for (of, _name), n in self.counts.items() if of == kind)

    def totals(self):
        return {kind: self.total(kind) for kind in sorted({kind for kind, _name in self.counts})}

    def biggest(self, kind, number=3):
        """The widgets or methods with the most of `kind`: [(name, how often), ...]."""
        found = [(name, n) for (of, name), n in self.counts.items() if of == kind and n]
        return sorted(found, key=lambda item: (-item[1], item[0]))[:number]

    def message(self, kind):
        return f'{self.total(kind)} {kind}, most from ' + ', '.join(
            f'{name} ({n})' for name, n in self.biggest(kind))


class FrameClock:
    """While it is installed, an animation that Python starts stands still until `frame()` moves it;
    it says all the while that it runs."""

    FRAME_MS = 16

    def __init__(self, app):
        self.app, self.now_ms = app, 0
        self._held, self._patches = [], []
        self._owed = {}         # animation -> the ms of the frames it left out

    def __enter__(self):
        start, state = QAbstractAnimation.start, QAbstractAnimation.state

        def held_start(animation, *args):
            start(animation, *args)
            if state(animation) == QAbstractAnimation.State.Running:
                animation.pause()
                if not any(held is animation for held in self._held):
                    self._held.append(animation)

        def held_state(animation):
            now = state(animation)
            paused = now == QAbstractAnimation.State.Paused
            if paused and any(held is animation for held in self._held):
                return QAbstractAnimation.State.Running
            return now
        for name, function in (('start', held_start), ('state', held_state)):
            for owner in (QAbstractAnimation, QVariantAnimation):
                patch = mock.patch.object(owner, name, function, create=True)
                patch.start()
                self._patches.append(patch)
        self._state = state
        frames._hold(True)      # (the clock that moves them otherwise, #407)
        return self

    def __exit__(self, *_):
        while self._patches:
            self._patches.pop().stop()
        frames._hold(False)

    def _moving(self):
        """The held animations that still wait for a frame."""
        alive = []
        for animation in self._held:
            try:
                if self._state(animation) == QAbstractAnimation.State.Paused:
                    alive.append(animation)
            except RuntimeError:        # deleted with its widget
                pass
        self._held = alive
        return list(alive)

    def frame(self, ms=FRAME_MS):
        """One frame: every animation moves on, then the events of it."""
        self.now_ms += ms
        for animation in self._moving():
            step = ms
            if getattr(animation, '_soft', None) is not None:       # fewer frames on purpose (the sheen)
                step += self._owed.pop(animation, 0)
                if step + 2 < 1000 / animation.rate():      # (2 frames of 16 ms are one of 30 a second)
                    self._owed[animation] = step
                    continue
            total, now = animation.totalDuration(), animation.currentTime() + step
            animation.setCurrentTime(now if total < 0 else min(now, total))     # (at its end it stops)
        self.settle()

    def settle(self, rounds=3):
        for _ in range(rounds):
            self.app.processEvents()

    def run(self, limit=120):
        """Frames until nothing but endless animations is left; how many."""
        self.settle()
        for n in range(limit):
            if not any(animation.totalDuration() >= 0 for animation in self._moving()):
                return n
            self.frame()
        raise AssertionError(f'an animation did not end within {limit} frames')
