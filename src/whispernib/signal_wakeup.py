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
import threading

from PySide6.QtCore import QSocketNotifier


def install(parent, on_signal=None):
    """Wake the event loop of `parent`'s thread (the main thread) for every signal; returns the
    notifier (a child of `parent`), or None when it cannot be done here. Replaces any wakeup fd set
    before. `on_signal(signum)`, if given, is called for each signal on a thread of its own, also while
    the main thread stands in C code and runs no handler (#282)."""
    if sys.platform == 'win32':
        return None
    reader, writer = socket.socketpair()
    writer.setblocking(False)
    try:
        signal.set_wakeup_fd(writer.fileno(), warn_on_full_buffer=False)
    except ValueError:              # not the main thread
        reader.close()
        writer.close()
        return None
    sockets = [reader, writer]
    if on_signal is not None:
        # the thread reads first and passes the bytes on
        first, (reader, onward) = reader, socket.socketpair()
        onward.setblocking(False)
        sockets += [reader, onward]
        threading.Thread(target=_watch, args=(first, onward, on_signal), name='signals', daemon=True).start()
    reader.setblocking(False)
    notifier = QSocketNotifier(reader.fileno(), QSocketNotifier.Type.Read, parent)

    def drain():
        # Reaching Python at all is what runs the handlers; the bytes only say which signals came.
        try:
            while reader.recv(512):
                pass
        except OSError:             # nothing more to read (BlockingIOError), or closed
            pass
    notifier.activated.connect(drain)
    _SOCKETS[id(notifier)] = sockets
    return notifier


def _watch(first, onward, on_signal):
    """Until uninstall() shuts the socket down: one byte, the signal's number, for each signal."""
    try:
        while received := first.recv(512):
            for signum in received:
                on_signal(signum)
            onward.send(received)
    except OSError:                     # closed, or full: then the loop has enough to wake for
        pass


def uninstall(notifier):
    """Undo install(): no wakeup fd, the notifier off and its sockets closed."""
    if notifier is None:
        return
    signal.set_wakeup_fd(-1)
    notifier.setEnabled(False)
    for sock in _SOCKETS.pop(id(notifier), ()):
        try:
            sock.shutdown(socket.SHUT_RDWR)     # wakes the thread that waits in recv()
        except OSError:
            pass
        sock.close()


# id(notifier) -> its sockets: kept open for as long as the program, or until uninstall()
_SOCKETS = {}
