# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which thread is the GUI thread, and a debug check that Qt entry points run on it (#52).

Qt's widgets, the tray icon, timers and the objects that own them may only be used on the
thread that runs the event loop. The key listener's callbacks (pynput / evdev), the updater and
engine workers and the typing worker are other threads, so whatever they want to show goes
through `WhisperWriterApp.guiJob` (main.py, `_run_on_gui`): one mechanism, a queued signal.

The assumption is stated here once: the GUI thread is the thread of the QApplication, which is
Python's main thread because main.py creates the application there. `assert_gui_thread()` is the
debug form of it. It is off by default (a release build must not raise inside a Qt slot) and
switched on by the tests, or by WHISPERWRITER_CHECK_GUI_THREAD=1 when hunting a crash.
"""
import os
import threading

from PySide6.QtCore import QCoreApplication, QThread

# True: assert_gui_thread() raises. Tests set it; the environment variable sets it for a run.
strict = os.environ.get('WHISPERWRITER_CHECK_GUI_THREAD', '') not in ('', '0')

# (what, thread name) of every off-thread call assert_gui_thread() saw while `strict` was on,
# so a test can read them even when the call happened on a thread whose exception is swallowed.
violations = []


def is_gui_thread():
    """True on the thread of the Qt application (the Python main thread before one exists)."""
    app = QCoreApplication.instance()
    if app is None:
        return threading.current_thread() is threading.main_thread()
    return QThread.currentThread() == app.thread()


def assert_gui_thread(what):
    """Debug check at the top of a Qt entry point: fail when `what` runs off the GUI thread.

    Does nothing unless `strict`; then it records the call in `violations` and raises."""
    if not strict or is_gui_thread():
        return
    violations.append((what, threading.current_thread().name))
    raise AssertionError(f'{what} was called on {threading.current_thread().name!r}, '
                         'not on the GUI thread')
