# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`WorkerRelay`: how a worker thread hands a result to the GUI thread (#116, #117).

A worker must not emit a signal of the widget (or QObject) the GUI thread owns. PySide checks
that the sender is alive, then releases the GIL and calls QMetaObject::metacall on it; a GUI
thread deleting the sender in that gap leaves the worker reading freed memory (core 2602666,
2026-12-14: SIGSEGV in QMetaObject::metacall on the thread `heatmap_0`). Checking for deletion
first cannot close it, the check passes.

So the worker emits on a relay instead. The relay has NO parent (its owner's death does not
delete it) and the worker holds a reference to it for the whole call, so the sender cannot die
under the emit. The owner connects `ready` to its slot (or to a signal of its own) on the GUI
thread: the connection is queued, the owner's death only disconnects it, and Qt drops a delivery
already queued for a receiver that is gone.

    self._relay = WorkerRelay()                  # GUI thread, in __init__
    self._relay.ready.connect(self._apply)       # the receiver lives on the GUI thread
    executor.submit(self._work, self._relay)     # the worker gets the relay as an argument

    def _work(self, relay):                      # worker thread: read only Python state of
        relay.ready.emit(result)                 # `self`, never its Qt side
"""
from PySide6.QtCore import QObject, Signal


class WorkerRelay(QObject):
    """Carries one worker-thread result to the GUI thread as a queued signal. Create it on the
    GUI thread, without a parent."""
    ready = Signal(object)
