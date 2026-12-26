# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An UpdateController ends with the test that made it.

A test that failed left its controller and its worker behind: a later test's event loop delivered
their question, the release ran, and the "Update failed" window opened in that other test, where
nobody answers it (a shard stood still for 5 minutes, 2026-12-23).

    self.addCleanup(end_controller, ctl)            # where the controller is made

    with mock.patch(...), worker_ends(ctl):         # last, so that the stand-ins outlive the worker
        ctl.on_download_finished('/x/a.msi', None)
        assert_within(...)
"""
import contextlib
import errno
import io
import threading

from PySide6.QtCore import QCoreApplication, QEvent

from whisperwriter.updater import Worker

JOIN_S = 20


class FullDisk(io.StringIO):
    """The program's log on a disk that is full from the line on that contains `since`: the Windows
    program has no console, print() and tracebacks go to one file (app_paths)."""

    def __init__(self, since):
        super().__init__()
        self.since, self.full = since, False

    def write(self, text):
        self.full = self.full or self.since in text
        if self.full:
            raise OSError(errno.ENOSPC, 'No space left on device')
        return super().write(text)


def end_worker(ctl):
    """The updater's workers are over, and nothing that they reported reaches `ctl` any more."""
    blocked = ctl.blockSignals(True)    # the test's window may be gone already
    with contextlib.redirect_stdout(io.StringIO()):
        ctl.cancel()                    # a worker that waits for the release gets its answer
    ctl.blockSignals(blocked)
    alive = []
    for thread in threading.enumerate():
        if isinstance(thread, Worker):
            thread.join(JOIN_S)
            if thread.is_alive():
                alive.append(thread.name)
    QCoreApplication.removePostedEvents(ctl)
    if alive:
        raise AssertionError(f'the updater worker still runs after {JOIN_S} s: {alive}')


@contextlib.contextmanager
def worker_ends(ctl):
    try:
        yield
    finally:
        end_worker(ctl)


def end_controller(ctl):
    """The cleanup of a test that made `ctl`: it is really deleted, its timers with it."""
    try:
        end_worker(ctl)
    finally:
        ctl.deleteLater()
        QCoreApplication.sendPostedEvents(ctl, QEvent.Type.DeferredDelete)
