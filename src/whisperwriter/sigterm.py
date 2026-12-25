# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
SIGTERM ends the program through its event loop (#282): a restart or a stop of the systemd service, and
the end of the graphical session. Its default action ended the process at once, and with it the text
that the transcript store holds back and the sound of a dictation that was still being written.

    install()   before the key listener exists: the evdev backend's own handler (key_listener.py) stops
                its reader, puts back the handler that it found, and sends the signal again
    limit       given to signal_wakeup.install(): the end takes at most LIMIT_S

    received    whether it is SIGTERM that ends the loop: main.run() then ends as "Exit" does, and at
                once, without the clean-up of the interpreter and of the C libraries (#318)

Before the event loop runs SIGTERM acts as ever: nothing can be lost there, and Qt could not end a loop
that does not run (#248). A second SIGTERM ends the process at once.

The limit is not set in the handler. Python runs a handler only on the main thread, so a GUI thread
that stands in C code would never get there, and systemd would wait 90 s. `limit` runs on
signal_wakeup's own thread; alarm() needs nobody's help after that. Only a main thread that stands
and keeps the GIL as well escapes it.
"""
import signal
import sys

from PySide6.QtCore import QCoreApplication, QThread, QTimer

from whisperwriter import end_watch

# A recording still being written gets as long at an ordinary exit (main.RECORDINGS_EXIT_WAIT_S).
LIMIT_S = 5
# After this part of the limit the program says where it stands (#318).
SAY_AT = 0.8


def _on_sigterm(signum, _frame):
    global _received
    signal.signal(signum, signal.SIG_DFL)
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread().loopLevel() == 0:
        signal.raise_signal(signum)
        return
    _received = True
    print('SIGTERM: ending')
    # From the loop and not from here: a handler runs in the middle of whatever Python code the main
    # thread was in, writing a file for one. exit() and not quit(), which closes the windows first: the
    # settings window asks about changes that were not applied.
    QTimer.singleShot(0, lambda: QCoreApplication.exit(0))


def received():
    return _received


_received = False


def install():
    """On the main thread. Nothing on Windows, where nobody sends it."""
    if sys.platform != 'win32':
        signal.signal(signal.SIGTERM, _on_sigterm)


def limit(signum):
    """signal_wakeup's thread: this signal has arrived. From the first SIGTERM on: the evdev backend
    sends it a second time."""
    global _limited
    if signum == signal.SIGTERM and not _limited:
        _limited = True
        signal.alarm(LIMIT_S)           # SIGALRM's default action ends the process
        end_watch.start(LIMIT_S * SAY_AT, LIMIT_S)


_limited = False
