# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The paste key through the RemoteDesktop portal (docs/wayland-design.md sections 4, 6 and 8): GNOME
asks once, and with the restore token it keeps, never again.

Only keys: the text goes on the clipboard as before (XWayland on GNOME), the Clipboard portal is not
used. The keys are evdev key codes (`NotifyKeyboardKeycode`), Shift+Insert as everywhere on Wayland.

The states of section 6, and one more: `allowed_once`, when the user unticked "Remember This
Selection" and `Start` gave no token. Then the session is kept open until the program ends or the
desktop closes it (the screen locked), because every new one would ask again.

Never asked for during a dictation: only `set_up()` (the button of the settings page) opens the
dialog. A dictation opens a session only with a token, which the desktop restores without a word;
if it no longer restores, the desktop opens its dialog by itself, the state turns `asking`, and the
paste leaves its text on the clipboard.

The state, and the token, are kept in one file of the data folder, written 0600 before the first key
is sent. The token is never logged.
"""
import json
import os
import threading

from whisperwriter.wayland import portal as portal_module
from whisperwriter.wayland.portal import CANCELLED, PortalError, Refused

UNSUPPORTED, NOT_ASKED, ASKING = 'unsupported', 'not_asked', 'asking'
ALLOWED, ALLOWED_ONCE, REFUSED = 'allowed', 'allowed_once', 'refused'
# States in which a paste goes through the portal (section 6 point 8 of the research)
PASTES = (ALLOWED, ALLOWED_ONCE)

FILE_NAME = 'wayland-remote-desktop.json'
KEYBOARD = 1
PERSIST_UNTIL_REVOKED = 2
_CODES = {'shift': 42, 'Insert': 110}

# A Start with a token that has not answered after this long (s) shows the desktop's dialog: the
# token no longer restores (measured restores: 35-210 ms).
ASKING_AFTER_S = 1.5
# The longest a paste waits for a session that is being opened (s).
OPEN_WAIT_S = 3.0

# Why the state changed, for the status line (the settings page translates them)
TOKEN_LOST = 'token_lost'           # allowed -> asking: the desktop asks again by itself
SESSION_ENDED = 'session_ended'     # allowed_once -> not_asked: the desktop closed the session
NOT_OFFERED = 'not_offered'
NEW_NAME = 'new_name'               # allowed -> asking: see ask_by_name()


_shared = None
_shared_guard = threading.Lock()


def shared(environ=None):
    """The program's one RemoteKeys, which the paste route and the settings page share. The first
    call starts detect() on a thread of its own; the state is None until it has answered."""
    global _shared
    with _shared_guard:
        if _shared is None:
            from whisperwriter import app_paths
            environ = os.environ if environ is None else environ
            desktops = (environ.get('XDG_CURRENT_DESKTOP') or '').upper().split(':')
            _shared = RemoteKeys(os.path.join(app_paths.user_data_dir(environ), FILE_NAME),
                                 keep_open='GNOME' not in desktops)
            threading.Thread(target=_shared.detect, daemon=True, name='remote-desktop').start()
        return _shared


def offered(properties):
    """Whether RemoteDesktop can give us a keyboard that is remembered: version 2 has the restore
    token, version 1 would ask before every session."""
    return (properties.get('version', 0) >= 2
            and bool(properties.get('AvailableDeviceTypes', 0) & KEYBOARD))


class RemoteKeys:
    """Can be asked from any thread. Each session has a portal connection of its own, opened on a
    thread of its own (the dialog may keep it waiting for minutes)."""

    def __init__(self, path, portal_factory=None, keep_open=False):
        self.path = path
        self._portal = portal_factory or portal_module.Portal
        # GNOME shows an indicator while a session is open, so there it is open only for a
        # dictation; KDE asks at every start, so there it stays (section 4).
        self.keep_open = keep_open
        self._guard = threading.Lock()
        self._state = None              # None until detect()
        self.reason = None
        self._session = None            # (portal, handle) of the open session
        self._opening = None            # an Event while a session is being opened
        self.listeners = []             # called with (state, reason) on any thread

    @property
    def state(self):
        return self._state

    def _set(self, state, reason=None):
        with self._guard:
            if state == self._state and reason == self.reason:
                return
            self._state, self.reason = state, reason
        for listener in list(self.listeners):
            try:
                listener(state, reason)
            except Exception:
                pass

    # -- the file --------------------------------------------------------------------------------

    def _read(self):
        try:
            with open(self.path, encoding='utf-8') as file:
                data = json.load(file)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data):
        if not data:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            return
        from whisperwriter.credentials import write_private_json
        write_private_json(self.path, data)

    # -- what the desktop offers -----------------------------------------------------------------

    def detect(self):
        """At start-up, on a worker thread: unsupported, or what the file says."""
        try:
            portal = self._portal()
        except Exception:
            self._set(UNSUPPORTED, NOT_OFFERED)
            return self._state
        try:
            properties = portal.properties('RemoteDesktop')
        except PortalError:
            properties = {}
        finally:
            portal.close()
        if not offered(properties):
            self._set(UNSUPPORTED, NOT_OFFERED)
        else:
            kept = self._read()
            self._set(REFUSED if kept.get('refused') else ALLOWED if kept.get('token') else NOT_ASKED)
        return self._state

    # -- sessions --------------------------------------------------------------------------------

    def set_up(self):
        """The user pressed "Set up" or "Ask again": open the desktop's dialog. Returns at once."""
        if self._state in (None, UNSUPPORTED, ASKING) or self._opening is not None:
            return False
        if self._state == REFUSED:
            self._write({})             # the no is no longer kept: the user asks again
        return self._start_opening(asking=True)

    def ask_by_name(self):
        """The desktop has just learned the program's name (shortcut.py wrote the .desktop file),
        and it keeps permissions by name, so the token given before no longer restores (measured on
        GNOME 51). Ask now, while the user is on the settings page, not in the next dictation."""
        if self._state == ALLOWED:
            self.close()
            self._start_opening(asking=True, reason=NEW_NAME)

    def recording_started(self):
        """A dictation began: open the session now, while the user speaks (with a token only)."""
        if self._state == ALLOWED and self._session is None and self._opening is None:
            self._start_opening(asking=False)

    def _start_opening(self, asking, reason=None):
        with self._guard:
            if self._opening is not None:
                return False
            done = self._opening = threading.Event()
        threading.Thread(target=self._open, args=(asking, done, reason), daemon=True,
                         name='remote-desktop').start()
        return True

    def _open(self, asking, done, reason=None):
        portal = None
        try:
            token = self._read().get('token')
            if not asking and not token:
                # the file is gone: without a token the desktop would ask, during a dictation
                self._set(NOT_ASKED)
                return
            portal = self._portal()
            session = portal.create_session('RemoteDesktop')
            options = {'types': ('u', KEYBOARD), 'persist_mode': ('u', PERSIST_UNTIL_REVOKED)}
            if token:
                options['restore_token'] = ('s', token)
            portal.request('RemoteDesktop', 'SelectDevices', 'oa{sv}', session, options=options)
            slow = None
            if asking or not token:
                self._set(ASKING, reason)
            else:
                slow = (ASKING_AFTER_S, lambda: self._set(ASKING, TOKEN_LOST))
            results = portal.request('RemoteDesktop', 'Start', 'osa{sv}', session, '', slow=slow)
            if not results.get('devices', 0) & KEYBOARD:
                raise Refused('Start', CANCELLED)
            new_token = results.get('restore_token')
            # before the first key (section 6): the old token is used up already
            self._write({'token': new_token} if new_token else {})
            with self._guard:
                # "Ask again" while allowed_once: the session kept open until now is replaced
                old, self._session, portal = self._session, (portal, session), None
            if old is not None:
                old[0].close_session(old[1])
                old[0].close()
            self._set(ALLOWED if new_token else ALLOWED_ONCE)
        except Refused as refusal:
            if refusal.code == CANCELLED:
                self._write({'refused': True})
                self._set(REFUSED)
            else:                       # the portal ended it; the token, if any, is used up
                self._write({})
                self._set(NOT_ASKED)
        except Exception:
            # no portal, the bus went away: what was before stays, except a dialog we said was open
            if self._state == ASKING:
                self._set(ALLOWED if self._read().get('token') else NOT_ASKED)
        finally:
            if portal is not None:
                portal.close()
            with self._guard:
                self._opening = None
            done.set()

    def _wait_for_session(self):
        opening = self._opening
        if opening is None and self._session is None and self._state == ALLOWED:
            self._start_opening(asking=False)
            opening = self._opening
        if opening is not None:
            opening.wait(OPEN_WAIT_S)
        return self._session

    def press(self, chord='shift+Insert', before=lambda: None):
        """Press and release `chord` in whatever is in front. True when it went out; False when no
        key was sent (no session in time, or none could be had). An error after the first key
        means part of it arrived: it is not sent again, and False is returned.

        `before()` is called when the session is there, right before the first key: the wait for it may take
        OPEN_WAIT_S, and what was looked at before that may have changed (#353). When it raises, no key goes out."""
        if self._state not in PASTES:
            return False
        for attempt in (1, 2):
            session = self._wait_for_session()
            if session is None:
                return False
            before()
            sent = 0
            try:
                for code, down in self._keys(chord):
                    session[0].call('RemoteDesktop', 'NotifyKeyboardKeycode', 'oa{sv}iu',
                                    session[1], {}, code, down)
                    sent += 1
            except PortalError:
                self._drop(session)
                if sent == 0 and attempt == 1 and self._state == ALLOWED:
                    continue            # closed meanwhile (the screen locked): once more with the token
                if self._state == ALLOWED_ONCE:
                    self._set(NOT_ASKED, SESSION_ENDED)
                return False
            if not self.keep_open and self._state == ALLOWED:
                self.close()
            return True
        return False

    def paste_over(self):
        """A paste has ended, whether a key went out or not (nothing was recognised, the screen
        locked, our own window in front, an error). On GNOME the session a dictation opened at its
        start ends with it: only press() closed it before, so a dictation that pressed no key left
        the desktop's sharing indicator on until the next one (seen on GNOME 51, tools/gnome-test).
        A session being opened is waited for, as press() does; one kept on purpose (keep_open,
        allowed_once) stays."""
        if self.keep_open or self._state != ALLOWED:
            return
        opening = self._opening
        if opening is not None:
            opening.wait(OPEN_WAIT_S)
        if self._state == ALLOWED:
            self.close()

    @staticmethod
    def _keys(chord):
        names = chord.split('+')
        return ([(_CODES[name], 1) for name in names]
                + [(_CODES[name], 0) for name in reversed(names)])

    def _drop(self, session):
        with self._guard:
            if self._session is session:
                self._session = None
        session[0].close()

    def close(self):
        """End the open session, if any (after a paste on GNOME; when the program ends)."""
        with self._guard:
            session, self._session = self._session, None
        if session is not None:
            session[0].close_session(session[1])
            session[0].close()
