# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one priority lock in front of the local engine (#14, plan Task 5, spec 5.3).

Four kinds of caller share the engine:

* ``dictation()``  - a dictation recording or transcription. Highest priority.
* ``exclusive()``  - an engine rebuild (Apply in the settings). Same priority as dictation:
  it waits only for the holder in flight, and dictation and rebuild requests are served
  first-come first-served.
* ``recording()``  - one request of a running program recording (#218). It enters only when
  nobody holds the gate, no dictation or rebuild is waiting, and the gate is not paused.
* ``transcript()`` - one sentence of an offline transcript. Lowest priority: like
  ``recording()``, and no recording may be waiting either.

A holder is never interrupted: priority decides who goes NEXT, not who is thrown out.
``set_paused()`` lets recordings and transcripts wait while a dictation is recording, before any
request has reached the gate.

The gate is not re-entrant: a thread that holds it must not enter it again.
"""
import collections
import contextlib
import threading

DICTATION = 'dictation'
EXCLUSIVE = 'exclusive'
RECORDING = 'recording'
TRANSCRIPT = 'transcript'


class EngineGate:
    def __init__(self):
        self._cond = threading.Condition()
        self._holder = None
        # Tickets of the dictation / rebuild callers still waiting, oldest first.
        self._queue = collections.deque()
        self._recordings = 0            # recording() callers still waiting
        self._paused = set()
        # Called when any work begins or asks for its turn, on that thread: it ends what may only run
        # while the engine has nothing to do (#307), at once and without waiting. None: nothing runs.
        self.on_work = None

    def _work_begins(self):
        on_work = self.on_work
        if on_work is not None:
            on_work()

    def _enter_priority(self, kind):
        self._work_begins()
        ticket = object()
        with self._cond:
            # Register before waiting: from this moment no transcript request may enter.
            self._queue.append(ticket)
            try:
                while not (self._holder is None and self._queue[0] is ticket):
                    self._cond.wait()
            except BaseException:
                self._queue.remove(ticket)
                self._cond.notify_all()
                raise
            self._queue.popleft()
            self._holder = kind

    def _release(self):
        with self._cond:
            self._holder = None
            self._cond.notify_all()

    @contextlib.contextmanager
    def dictation(self):
        self._enter_priority(DICTATION)
        try:
            yield
        finally:
            self._release()

    @contextlib.contextmanager
    def exclusive(self):
        self._enter_priority(EXCLUSIVE)
        try:
            yield
        finally:
            self._release()

    def _enter_polling(self, kind, cancelled, poll_s):
        """Wait for a turn below dictation; False when ``cancelled()`` turned true first."""
        self._work_begins()
        while not cancelled():
            with self._cond:
                if (self._holder is None and not self._queue and not self._paused
                        and (kind == RECORDING or not self._recordings)):
                    self._holder = kind
                    return True
                self._cond.wait(poll_s)
        return False

    @contextlib.contextmanager
    def recording(self, cancelled, poll_s=0.2):
        """Like ``transcript()``, but it goes before every waiting ``transcript()``."""
        with self._cond:
            # Register before the first look: from this moment no file's sentence may enter.
            self._recordings += 1
        try:
            entered = self._enter_polling(RECORDING, cancelled, poll_s)
        finally:
            # Also when `cancelled` raised: a ticket left behind would stop every file for good.
            with self._cond:
                self._recordings -= 1
                self._cond.notify_all()
        if not entered:
            yield False
            return
        try:
            yield True
        finally:
            self._release()

    @contextlib.contextmanager
    def transcript(self, cancelled, poll_s=0.2):
        """Yield True once entered, False if ``cancelled()`` turned true while waiting.

        ``cancelled`` is called without the gate's lock held, so it may take other locks.
        """
        if not self._enter_polling(TRANSCRIPT, cancelled, poll_s):
            yield False
            return
        try:
            yield True
        finally:
            self._release()

    def set_paused(self, reason, paused):
        if paused:
            self._work_begins()
        with self._cond:
            if paused:
                self._paused.add(reason)
            else:
                self._paused.discard(reason)
            self._cond.notify_all()

    def state(self):
        with self._cond:
            return {
                'holder': self._holder,
                'waiting_dictation': len(self._queue),
                'paused_reasons': sorted(self._paused),
            }


GATE = EngineGate()
