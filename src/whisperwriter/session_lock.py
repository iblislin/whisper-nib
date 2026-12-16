# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Whether the user's screen is locked (#142): on KDE a key sent then lands in the lock screen's
password field (docs/research/wayland-input.md, "A locked screen").

The question goes to logind (`LockedHint` of the session), over the system bus with jeepney, a
dependency that keyring needs as well. Measured on the development machine (50 questions each, a
new connection every time): jeepney 0.9 ms median, 1.1 ms worst; `loginctl show-session` 3.2 and
30 ms, `busctl` 4.4 and 30 ms. It also starts no program of the host, so the AppImage's loader
variables do not matter.

GNOME and KDE set the hint; the separate lockers of a plain window manager do not (measured with
swaylock and i3lock). So in an X11 session the windows are looked at as well: the screen counts as
locked when a window that a locker made (override-redirect, WM_CLASS in _LOCKERS) covers every
monitor. A full-screen window alone proves nothing (games, players), and trying to grab the keyboard
would disturb the program in front. Not asked in a Wayland session: XWayland shows no Wayland locker.
With 101 windows this takes 4.9 ms median, 7.0 ms worst of 50; is_locked() as a whole 5.3 and 7.3 ms,
and about 20 ms more the first time, when jeepney is loaded.

What this cannot see, each from the locker's source: slock and xtrlock, which set no WM_CLASS (and
xtrlock covers nothing by default); light-locker, mate-screensaver and cinnamon-screensaver, whose
sources leave the class to GTK, so it was not found; swaylock on Wayland. There the answer is False
although the screen is locked.

Windows needs no question, and is_locked() is None there. Only one desktop receives input at a
time; while the workstation is locked that is the Winlogon desktop, which applications "cannot
access" ("Desktops", Microsoft Learn, windows/win32/winstation/desktops). So our keys cannot reach
the password field. That is read from the documentation, not tried.
"""
import sys
import threading

from whisperwriter.wayland import session as wayland_session

# The longest is_locked() keeps its caller waiting.
TIMEOUT_S = 0.3

# The class part of WM_CLASS of the lockers' windows, in lower case, from their sources:
_LOCKERS = frozenset({
    'i3lock',           # i3lock and i3lock-color (betterlockscreen starts it): xcb.c
    'xscreensaver',     # driver/atomswm.c, one window per monitor; also while it only blanks
                        # the screen
    'xsecurelock',      # wm_properties.c, called in main.c
    'xlock',            # xlockmore: xlock.c, only when built with USE_MB
})

_LOGIN1 = 'org.freedesktop.login1'
# The caller's own session; for a process outside every session (a systemd user service, which is
# how the desktops start programs) the user's display session.
_OWN_SESSION = '/org/freedesktop/login1/session/auto'
_USER = '/org/freedesktop/login1/user/self'

_guard = threading.Lock()
_question = None            # the _Question on its way, or the last one


class _Question:
    """One question on a thread of its own, so that a hung bus or X server cannot hold the caller."""

    def __init__(self):
        self.answer = None
        self.done = threading.Event()
        threading.Thread(target=self._run, daemon=True, name='session-lock').start()

    def _run(self):
        try:
            # the windows first: a logind that hangs must not hide a locker that can be seen
            questions = [_ask_logind]
            if not wayland_session.is_wayland():
                questions.insert(0, _ask_x11_windows)
            self.answer = _any_says_yes(questions)
        finally:
            self.done.set()


def _any_says_yes(questions):
    """True as soon as one says so, False when all say no, else None."""
    answer = False
    for ask in questions:
        try:
            if ask():
                return True
        except Exception:   # no bus, no logind, no X server, a library missing, too slow: unknown
            answer = None
    return answer


def is_locked():
    """True, False, or None when nobody could say. Never raises, and returns within TIMEOUT_S."""
    global _question
    if sys.platform != 'linux':
        return None
    try:
        with _guard:
            # A question still on its way is waited for rather than asked again: its answer is
            # hardly older than a new one, and a hung bus collects no threads.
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


def _ask_x11_windows():
    """Whether windows of a known locker cover every monitor; raises when there is no answer."""
    from Xlib import X
    from Xlib.display import Display
    from Xlib.error import BadDrawable, BadWindow
    from Xlib.protocol import request

    def ask_all(windows, question, argument):
        """(window, reply) of those that still exist. All requests go out before the first reply
        is read, so a hundred windows cost one round trip."""
        asked = [(window, question(display=window.display, defer=True, **{argument: window}))
                 for window in windows]
        for window, reply in asked:
            try:
                reply.reply()
            except (BadDrawable, BadWindow):
                continue
            yield window, reply

    display = Display()
    try:
        root = display.screen().root
        uncovered = [(m.x, m.y, m.x + m.width_in_pixels, m.y + m.height_in_pixels)
                     for m in root.xrandr_get_monitors().monitors]
        if not uncovered:
            raise RuntimeError('the X server names no monitor')
        topmost_first = root.query_tree().children[::-1]
        shown = [window for window, reply in ask_all(topmost_first, request.GetWindowAttributes, 'window')
                 if reply.map_state == X.IsViewable and reply.override_redirect]
        for window, at in ask_all(shown, request.GetGeometry, 'drawable'):
            rest = [(left, top, right, bottom) for left, top, right, bottom in uncovered
                    if not (at.x <= left and at.y <= top
                            and at.x + at.width >= right and at.y + at.height >= bottom)]
            if rest != uncovered and _is_locker(window):
                uncovered = rest
                if not uncovered:
                    return True
        return False
    finally:
        display.close()


def _is_locker(window):
    from Xlib.error import BadWindow
    try:
        found = window.get_wm_class()
    except BadWindow:
        return False
    return bool(found) and found[1].lower() in _LOCKERS
