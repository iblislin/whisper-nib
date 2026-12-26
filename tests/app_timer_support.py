# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The timers of a WhisperWriterApp that a test made, stopped before the test lets go of it.

    self.addCleanup(stop_timers, host)

The program keeps its application object until it ends. A test drops it, and it lies in a cycle: the
collector frees it at any time, also on a worker thread. A QTimer that still runs cannot be taken out of
Qt's list from there ("QObject::~QObject: Timers cannot be stopped from another thread"), and the next
processEvents() calls the dead object. On 2026-12-25 a shard died so in test_status_wiring (0.4.0,
QCoreApplication::notifyInternal2 under QTimerInfoList::activateTimers), with the watch for pauses and
the key reminder of an earlier test's application.
"""
from PySide6.QtCore import QObject, QTimer


def running_timers(host):
    """The timers that the application object holds itself, or through an object that it holds."""
    app = vars(host).get('app')
    held = [value for value in vars(host).values() if isinstance(value, QObject) and value is not app]
    timers = [value for value in held if isinstance(value, QTimer)]
    timers += [timer for value in held for timer in value.findChildren(QTimer)]
    return [timer for timer in timers if timer.isActive()]


def stop_timers(host):
    for name in ('pause_watch', 'idle_queue'):
        # or the next window that gets the focus starts the watch again, and the queue's filter stays
        held = vars(host).get(name)
        if isinstance(held, QObject):
            held.stop()
    for timer in running_timers(host):
        timer.stop()
