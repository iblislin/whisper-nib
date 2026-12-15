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
    executor.submit(self._work, self._read, self._relay)    # all the worker needs, as arguments

    @staticmethod                                # worker thread: it holds no widget
    def _work(read, relay):
        relay.ready.emit(read())

`_work` of a widget is static (#131, cores 1523562 and 417635): a bound method, or a closure over
`self`, makes the worker hold the widget. When the GUI thread drops its own reference first, the
worker's is the last one; shiboken then queues the widget's destruction for the main thread
(Py_AddPendingCall), which runs it at whatever Python code comes next, be it an event filter
called from inside a Qt function that is walking a list of widgets.
"""
from PySide6.QtCore import QObject, Signal


class WorkerRelay(QObject):
    """Carries one worker-thread result to the GUI thread as a queued signal. Create it on the
    GUI thread, without a parent."""
    ready = Signal(object)
