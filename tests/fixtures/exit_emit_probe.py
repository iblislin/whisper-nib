# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Probe (#183, core 1949791): the program exits while worker threads still report on their relays.
Exit 0 when the process survives its own exit.

At exit PySide destroys every QObject that Python owns (`PySide::destroyQCoreApplication`, called
from an atexit handler), the relays included: a relay has no parent on purpose. It does so whatever
holds the Python object, while daemon workers still run. A daemon worker
that emits on its relay meanwhile calls QMetaObject::metacall on a freed object (SIGSEGV on the
thread `Thread-1 (work)`, the token count of ui/token_budget.py, while the main thread was in
Shiboken::Object::destroy). Holding the relay cannot prevent that; `WorkerRelay` has to stop
delivering before PySide's clean-up runs. Run by tests/test_worker_relay.py.

    python exit_emit_probe.py [workers] [how: send|deliver|emit]

`send` reports through `relay.send` (token_budget, the updater), `deliver` through
`relay.deliver` (label_stats, status_page, ...), `emit` through `relay.ready.emit`, the way those
did before #183, which the close cannot see. One run is one exit: run it several times.
"""
import os
import sys
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))

from PySide6.QtCore import QCoreApplication, QObject, Signal  # noqa: E402

from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit  # noqa: E402


class Owner(QObject):
    computed = Signal(object)

    def __init__(self):
        super().__init__()
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._from_worker)

    def _from_worker(self, message):
        if isinstance(message, tuple) and len(message) == 2 and message[0] == 'computed':
            reemit(self, message)


def work(relay, how, started):
    """A worker as the program has them: it holds only its relay and reports until the end."""
    started.release()
    while True:
        if how == 'send':
            relay.send('computed', 1)
        elif how == 'deliver':
            relay.deliver(1)
        else:
            relay.ready.emit(1)


def main(workers, how):
    app = QCoreApplication.instance() or QCoreApplication([])
    sys.setswitchinterval(1e-6)         # the threads take turns as often as possible
    owners = [Owner() for _ in range(workers)]
    started = threading.Semaphore(0)
    for owner in owners:
        threading.Thread(target=work, args=(owner._relay, how, started), daemon=True).start()
    for _ in owners:
        started.acquire()
    app.processEvents()
    print('exiting', workers, how, flush=True)
    # returning ends the interpreter with every worker still emitting, as the settings window's
    # token count did when the child of test_keycap_fit printed its answer


if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8, sys.argv[2] if len(sys.argv) > 2 else 'send')
