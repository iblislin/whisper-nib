# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Whether the user's screen is locked (#142): on KDE a key sent then lands in the lock screen's
password field (docs/research/wayland-input.md, "A locked screen").

The question goes to logind (`LockedHint` of the session), over the system bus with jeepney, a
dependency that keyring needs as well. Measured on the development machine (50 questions each, a
new connection every time): jeepney 0.9 ms median, 1.1 ms worst; `loginctl show-session` 3.2 and
30 ms, `busctl` 4.4 and 30 ms. It also starts no program of the host, so the AppImage's loader
variables do not matter. is_locked() as a whole, with its thread and the second question a startx
session needs: 2.1 and 3.1 ms, and 20 ms the first time, when jeepney is loaded.

GNOME and KDE set the hint. swaylock did not (measured); i3lock, xscreensaver and the like are not
known to. There the answer is False although the screen is locked, and nothing here can tell.

Windows needs no question, and is_locked() is None there. Only one desktop receives input at a
time; while the workstation is locked that is the Winlogon desktop, which applications "cannot
access" ("Desktops", Microsoft Learn, windows/win32/winstation/desktops). So our keys cannot reach
the password field. That is read from the documentation, not tried.
"""
import sys
import threading

# The longest is_locked() keeps its caller waiting.
TIMEOUT_S = 0.3

_LOGIN1 = 'org.freedesktop.login1'
# The caller's own session; for a process outside every session (a systemd user service, which is
# how the desktops start programs) the user's display session.
_OWN_SESSION = '/org/freedesktop/login1/session/auto'
_USER = '/org/freedesktop/login1/user/self'

_guard = threading.Lock()
_question = None            # the _Question on its way, or the last one


class _Question:
    """One question to logind on a thread of its own, so that a hung bus cannot hold the caller."""

    def __init__(self):
        self.answer = None
        self.done = threading.Event()
        threading.Thread(target=self._run, daemon=True, name='session-lock').start()

    def _run(self):
        try:
            self.answer = _ask_logind()
        except Exception:   # no bus, no logind, no jeepney, too slow: unknown
            pass
        finally:
            self.done.set()


def is_locked():
    """True, False, or None when nobody could say. Never raises, and returns within TIMEOUT_S."""
    global _question
    if sys.platform != 'linux':
        return None
    try:
        with _guard:
            # A question still on its way is waited for rather than asked again: logind has not
            # answered it yet, so its answer is as fresh as a new one, and a hung bus collects no
            # threads.
            if _question is None or _question.done.is_set():
                _question = _Question()
            question = _question
        question.done.wait(TIMEOUT_S)
        return question.answer
    except Exception:
        return None


def _ask_logind():
    """`LockedHint` as a bool; raises when there is no answer."""
    from jeepney import DBusAddress, Properties
    from jeepney.bus import get_bus
    from jeepney.io.blocking import DBusConnection, prep_socket
    from jeepney.wrappers import unwrap_msg

    class Connection(DBusConnection):
        def receive(self, *, timeout=None):     # jeepney's own Hello() waits without a limit
            return super().receive(timeout=TIMEOUT_S if timeout is None else timeout)

    sock = prep_socket(get_bus('SYSTEM'), timeout=TIMEOUT_S)
    try:
        connection = Connection(sock)
    except BaseException:
        sock.close()
        raise

    def properties(path, interface):
        address = DBusAddress(path, bus_name=_LOGIN1, interface=f'{_LOGIN1}.{interface}')
        reply = connection.send_and_get_reply(Properties(address).get_all(), timeout=TIMEOUT_S)
        return {name: value for name, (_signature, value) in unwrap_msg(reply)[0].items()}

    with connection:
        session = properties(_OWN_SESSION, 'Session')
        if session.get('Type') not in ('x11', 'wayland'):
            # Started from a console or over ssh (or by startx): the screen belongs to the display
            # session, which may be this one.
            _name, display = properties(_USER, 'User')['Display']
            if display != '/':
                session = properties(display, 'Session')
        return bool(session['LockedHint'])
