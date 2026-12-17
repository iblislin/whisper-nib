# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Probe (#151, core 2838045): a worker thread lets go of its relay, the last reference, while the GUI
thread lets go of the owner the relay is connected to. Exit 0 when the process survives.

Without `WorkerRelay`'s registry the relay dies on the worker thread; the owner's destructor, on the
GUI thread, then tells a sender that is being freed that it was disconnected (SIGSEGV below
Shiboken::BindingManager::getOverride). Run by tests/test_worker_relay.py.

    python relay_last_reference_probe.py [rounds]
"""
import os
import sys
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))

from PySide6.QtCore import QCoreApplication, QObject  # noqa: E402

from whisperwriter.ui.widgets.worker_relay import WorkerRelay  # noqa: E402


class Owner(QObject):
    def __init__(self):
        super().__init__()
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._apply)

    def _apply(self, _result):
        pass


def work(relays, start):
    start.wait()
    while relays:
        relays.pop()


def main(rounds):
    app = QCoreApplication.instance() or QCoreApplication([])
    sys.setswitchinterval(1e-6)         # the two threads take turns as often as possible
    for _ in range(rounds):
        owners = [Owner() for _ in range(40)]
        start = threading.Barrier(2)
        worker = threading.Thread(target=work, args=([owner._relay for owner in owners], start))
        worker.start()
        start.wait()
        while owners:
            owners.pop()
        worker.join()
        app.processEvents()
    print('survived', rounds)


if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200)
