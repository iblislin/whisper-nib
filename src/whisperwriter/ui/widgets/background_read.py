# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The data of a list, read beside the window (#373).

    self._reader = BackgroundRead(read_history, parent=self)
    self._reader.done.connect(self._take)           # (what read_history returned)
    self._reader.failed.connect(self._not_read)     # (the exception)
    self._reader.ask(limit)                         # read_history(limit) on a worker

Only the newest question is answered. The GUI thread goes on meanwhile and can change what is being read:

- `outdated()`: something was written; an answer on its way may lack it, so it is dropped and asked again.
- `drop()`: the caller has read for itself; an answer on its way is not wanted any more.
- `settle()`: the same, and the files are closed when it returns (Windows deletes no open file).

The function runs `beside_a_window` (lock_rests.py), so its loops may rest. It gets no widget and no QObject
(pyside-pitfalls.md rule 3).
"""
from concurrent.futures import ThreadPoolExecutor, wait

from PySide6.QtCore import QObject, Signal

from whisperwriter.lock_rests import beside_a_window
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

SETTLE_S = 2.0      # what `settle` waits at most: a disk that hangs must not hang the window
_POOL = []


def _pool():
    """One worker for every list: they would only wait for the same disk and the same lock."""
    if not _POOL:
        _POOL.append(ThreadPoolExecutor(1, thread_name_prefix='list-read'))
    return _POOL[0]


class BackgroundRead(QObject):
    done = Signal(object)
    failed = Signal(object)

    def __init__(self, read, parent=None):
        super().__init__(parent)
        self._read = read
        self._newest = [0]          # shared with the worker, which leaves out what nobody waits for
        self._arguments = None      # of the question on its way; None when there is none
        self._running = None
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._answered)

    def busy(self):
        return self._arguments is not None

    def ask(self, *arguments):
        self._newest[0] += 1
        self._arguments = arguments
        self._running = _pool().submit(BackgroundRead._work, self._read, arguments, self._newest,
                                       self._newest[0], self._relay)

    def outdated(self):
        if self.busy():
            self.ask(*self._arguments)

    def drop(self):
        self._newest[0] += 1
        self._arguments = None

    def settle(self):
        self.drop()
        if self._running is not None:
            wait([self._running], SETTLE_S)

    @staticmethod
    def _work(read, arguments, newest, number, relay):
        if newest[0] != number:
            return
        try:
            with beside_a_window():
                answer = read(*arguments), None
        except Exception as error:      # said by the owner; the worker lives on
            answer = None, error
        relay.deliver((number, *answer))

    def _answered(self, answer):
        number, value, error = answer
        if number != self._newest[0]:
            return
        self._arguments = None
        if error is None:
            self.done.emit(value)
        else:
            self.failed.emit(error)
