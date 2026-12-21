# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Make a POSIX signal wake Qt's event loop, so that its Python handler runs at once (#180).

Python runs a signal handler only when the main thread next runs Python code. Qt's event loop waits
in C++, so a handler (the evdev backend's SIGTERM) waited for whatever Python the loop ran next: 24 s
after the window manager's SIGTERM in tools/gnome-test, during which the program went on running.
`signal.set_wakeup_fd` writes a byte to a socket for every signal; a QSocketNotifier on its other end
makes the loop call into Python, and Python runs the pending handlers first.

Not on Windows (no SIGTERM there to wait for), and only on the main thread (Python's rule).
"""
import signal
import socket
import sys

from PySide6.QtCore import QSocketNotifier


def install(parent):
    """Wake the event loop of `parent`'s thread (the main thread) for every signal; returns the
    notifier (a child of `parent`), or None when it cannot be done here. Replaces any wakeup fd set
    before."""
    if sys.platform == 'win32':
        return None
    reader, writer = socket.socketpair()
    reader.setblocking(False)
    writer.setblocking(False)
    try:
        signal.set_wakeup_fd(writer.fileno(), warn_on_full_buffer=False)
    except ValueError:              # not the main thread
        reader.close()
        writer.close()
        return None
    notifier = QSocketNotifier(reader.fileno(), QSocketNotifier.Type.Read, parent)

    def drain():
        # Reaching Python at all is what runs the handlers; the bytes only say which signals came.
        try:
            while reader.recv(512):
                pass
        except OSError:             # nothing more to read (BlockingIOError), or closed
            pass
    notifier.activated.connect(drain)
    _SOCKETS[id(notifier)] = (reader, writer)
    return notifier


def uninstall(notifier):
    """Undo install(): no wakeup fd, the notifier off and its sockets closed."""
    if notifier is None:
        return
    signal.set_wakeup_fd(-1)
    notifier.setEnabled(False)
    for sock in _SOCKETS.pop(id(notifier), ()):
        sock.close()


# id(notifier) -> (reader, writer): kept open for as long as the program, or until uninstall()
_SOCKETS = {}
