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
        relay.deliver(read())

`_work` of a widget is static (#131, cores 1523562 and 417635): a bound method, or a closure over
`self`, makes the worker hold the widget. When the GUI thread drops its own reference first, the
worker's is the last one; shiboken then queues the widget's destruction for the main thread
(Py_AddPendingCall), which runs it at whatever Python code comes next, be it an event filter
called from inside a Qt function that is walking a list of widgets.

An owner that reports several things (progress, then the end) has signals of its own for them; the
worker names the signal and the GUI thread emits it (#134), in the order they were sent:

    self._relay.ready.connect(self._from_worker)        # GUI thread
    updater.Worker(work, functools.partial(relay.send, 'downloadFinished')).start()

    def _from_worker(self, message):
        reemit(self, message)

Hand a worker the relay or `relay.send`, never `relay.ready.emit`: PySide's bound `emit` does not
hold the object the signal belongs to (measured with 6.12.1), so the relay could die under it.

Holding the relay does not keep it alive at exit (#183, core 1949791: SIGSEGV in
QMetaObject::metacall on `Thread-1 (work)`, the token count, while the main thread was in
PySide::destroyQCoreApplication). PySide's own atexit clean-up destroys every QObject that Python
owns, whatever refers to it, while daemon workers still run (in the core the worker was inside its
emit while the main thread was in Shiboken::Object::destroy), so a worker goes on emitting on a
relay that is gone. So the relays close first: `_close`, registered
with atexit when this module is imported (after PySide6.QtCore, whose handler is registered at its
import, so ours runs before it), stops every delivery and waits for one in progress. A worker
therefore reports only through `deliver` or `send`, never `relay.ready.emit`, which the close
cannot see (tests/test_worker_relay.py `test_no_worker_emits_ready_itself`).

The relay itself dies on the GUI thread too (#151, core 2838045): the worker's reference was often the
last one, and a relay freed on the worker thread while the GUI thread destroyed the owner it was
connected to crashed (the owner's destructor notifies the sender, whose wrapper was half gone). So
every relay is also held here, and one that nobody else holds any more is let go when the next one
is made, on the GUI thread.

tests/test_worker_scan.py reads src/ for workers that hold a widget or emit its signals.
"""
import atexit
import sys
import threading

from PySide6.QtCore import QObject, Signal

# How long the close waits for the emits in progress. A queued emit only posts an event, so this is
# a limit for a stuck process, never a wait an exit should see.
CLOSE_WAIT_S = 5.0

_gate = threading.Condition()
_closed = False                             # the program is exiting: deliver nothing any more
_emitting = 0                               # emits in progress on every relay

_held = []                                  # every relay; only the GUI thread touches the list
_nobody_else = [object()]
_HELD_ONLY_HERE = sys.getrefcount(_nobody_else[0])


def _let_go():
    """Drop the relays only this module still holds. Nobody can take a new reference to such a one,
    so the count cannot rise again behind our back."""
    _held[:] = [_held[i] for i in range(len(_held)) if sys.getrefcount(_held[i]) > _HELD_ONLY_HERE]


class WorkerRelay(QObject):
    """Carries one worker-thread result to the GUI thread as a queued signal. Create it on the
    GUI thread, without a parent."""
    ready = Signal(object)

    def __init__(self):
        super().__init__()
        if threading.current_thread() is threading.main_thread():
            _let_go()
        _held.append(self)

    def deliver(self, value):
        """On the worker thread: emit `ready` with `value`, unless the program is exiting (#183)."""
        global _emitting
        with _gate:
            if _closed:
                return
            _emitting += 1
        try:
            self.ready.emit(value)
        finally:
            with _gate:
                _emitting -= 1
                _gate.notify_all()

    def send(self, name, *args):
        """On the worker thread: ask the owner to emit its signal `name` with `args` (`reemit`)."""
        self.deliver((name, args))


def _close():
    """At exit, before PySide destroys the relays: no delivery from now on, and none in progress."""
    global _closed
    with _gate:
        _closed = True
        _gate.wait_for(lambda: _emitting == 0, timeout=CLOSE_WAIT_S)


def _reopen_for_tests():
    global _closed
    with _gate:
        _closed = False


atexit.register(_close)


def reemit(owner, message):
    """On the GUI thread: emit the signal of `owner` that `WorkerRelay.send` named."""
    name, args = message
    getattr(owner, name).emit(*args)
