# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The D-Bus side of the XDG desktop portal (docs/wayland-design.md section 3): one connection to the
session bus, `Registry.Register`, calls, and requests that answer through a `Response` signal.
Knows nothing about dictation. jeepney only (it is in the lock file for Linux), imported here, so
the package stays free of it at import time on other platforms.

One `Portal` is used by one thread at a time; it reads signals only while it waits for one.
"""
import os
import select
import threading
import time
from collections import deque

BUS, PATH = 'org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop'
PREFIX = 'org.freedesktop.portal.'
# The application id the portal is told: the name of the .desktop file that desktop_entry.py writes.
# With dots, as D-Bus names have: GNOME's Settings 48 to 50.1 refuses a hotkey to any other id. Every
# permission of the user, and a line in a Hyprland configuration, belongs to it: never change it.
APP_ID = 'io.github.iblislin.whispernib'
# The longest a plain call may take (s); a request's answer may take as long as the user does.
CALL_TIMEOUT_S = 5.0

# Response codes of org.freedesktop.portal.Request
SUCCESS, CANCELLED, ENDED = 0, 1, 2


class PortalError(Exception):
    """A call failed (an error reply, or no answer in time)."""

    def __init__(self, message, name=None):
        super().__init__(message)
        self.name = name                # the D-Bus error name, when there was one


class Refused(PortalError):
    """A request ended without success: `code` 1 is the user's no, 2 the portal's end."""

    def __init__(self, member, code):
        super().__init__(f'{member}: response {code}')
        self.member, self.code = member, code


def _open_session_bus():
    from jeepney.bus import get_bus
    from jeepney.io.blocking import DBusConnection, prep_socket

    class Connection(DBusConnection):
        def receive(self, *, timeout=None):     # jeepney's own Hello() waits without a limit
            return super().receive(timeout=CALL_TIMEOUT_S if timeout is None else timeout)

    sock = prep_socket(get_bus('SESSION'), enable_fds=False, timeout=CALL_TIMEOUT_S)
    try:
        return Connection(sock)
    except BaseException:
        sock.close()
        raise


class Portal:
    _tokens = 0
    _token_guard = threading.Lock()

    def __init__(self, connection=None, app_id=APP_ID, register=True, listen=()):
        """listen: portal interfaces whose signals next_signal() is to give (GlobalShortcuts)."""
        from jeepney import MatchRule, message_bus
        self.conn = _open_session_bus() if connection is None else connection
        self.signals = deque(maxlen=64)
        # Kept also while a call waits for its own reply: jeepney drops what no filter wants.
        rules = [MatchRule(type='signal', interface=PREFIX + name)
                 for name in ('Request', 'Session') + tuple(listen)]
        if listen:
            # the portal's service ended or was started anew: its sessions are gone without a word
            owner = MatchRule(type='signal', sender='org.freedesktop.DBus',
                              interface='org.freedesktop.DBus', member='NameOwnerChanged')
            owner.add_arg_condition(0, BUS)
            rules.append(owner)
        self._filters = [self.conn.filter(rule, queue=self.signals) for rule in rules]
        for rule in rules:
            self._reply(message_bus.AddMatch(rule), 'AddMatch')
        self.registered = register and self._register(app_id)

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    def _register(self, app_id):
        """Tell the portal who we are (xdg-desktop-portal 1.19.4 and later). Missing or refused is
        normal: RemoteDesktop does not need an application id."""
        try:
            self.call('Registry', 'Register', 'sa{sv}', app_id, {},
                      prefix='org.freedesktop.host.portal.')
            return True
        except PortalError:
            return False

    def _reply(self, message, member, timeout=CALL_TIMEOUT_S):
        from jeepney import HeaderFields, MessageType
        try:
            reply = self.conn.send_and_get_reply(message, timeout=timeout)
        except TimeoutError as error:
            raise PortalError(f'{member}: no answer in {timeout} s') from error
        if reply.header.message_type is MessageType.error:
            name = reply.header.fields.get(HeaderFields.error_name)
            raise PortalError(f'{member}: {name}: {reply.body}', name)
        return reply.body

    def call(self, interface, member, signature=None, *body, prefix=PREFIX, path=PATH):
        from jeepney import DBusAddress, new_method_call
        address = DBusAddress(path, bus_name=BUS, interface=prefix + interface)
        reply = self._reply(new_method_call(address, member, signature, body), member)
        return reply[0] if reply else None

    def properties(self, interface):
        """{name: value} of a portal interface; PortalError when it is not there."""
        values = self.call('DBus.Properties', 'GetAll', 's', PREFIX + interface,
                           prefix='org.freedesktop.')
        return {name: value for name, (_signature, value) in values.items()}

    def token(self):
        with Portal._token_guard:
            Portal._tokens += 1
            return f'whispernib{os.getpid()}_{Portal._tokens}'

    def request(self, interface, member, signature, *body, options=None, slow=None):
        """Call a method that answers through a Request object, and wait for the answer without a
        limit (a dialog waits for the user). `options` is the last argument. `slow`: (seconds,
        callable), called once if no answer has come by then. Returns the results; Refused."""
        from jeepney import HeaderFields
        options = dict(options or {}, handle_token=('s', self.token()))
        handle = self.call(interface, member, signature, *body, options)
        timer = None
        if slow is not None:
            timer = threading.Timer(slow[0], slow[1])
            timer.daemon = True
            timer.start()
        try:
            while True:
                for message in list(self.signals):
                    fields = message.header.fields
                    if (fields.get(HeaderFields.member) == 'Response'
                            and fields.get(HeaderFields.path) == handle):
                        self.signals.remove(message)
                        code, results = message.body
                        if code != SUCCESS:
                            raise Refused(member, code)
                        return {key: value for key, (_signature, value) in results.items()}
                try:
                    self.conn.recv_messages(timeout=CALL_TIMEOUT_S)
                except TimeoutError:
                    continue            # the user has not answered yet
        finally:
            if timer is not None:
                timer.cancel()

    def next_signal(self, wake=None, timeout=None):
        """Wait for the next signal: (member, path, body); None once the socket `wake` can be read,
        which is how another thread ends the wait, or after `timeout` seconds (None: no limit). An
        OSError or a ConnectionError means that the session bus is gone."""
        from jeepney import HeaderFields
        sockets = [self.conn.sock] if wake is None else [self.conn.sock, wake]
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if self.signals:
                message = self.signals.popleft()
                fields = message.header.fields
                return fields[HeaderFields.member], fields[HeaderFields.path], message.body
            try:
                self.conn.recv_messages(timeout=0)      # what is here already
                continue
            except TimeoutError:
                pass
            left = None if deadline is None else max(0, deadline - time.monotonic())
            ready = select.select(sockets, [], [], left)[0]
            if not ready or wake in ready:
                return None

    def closed(self, session):
        """Whether the portal said that `session` is closed (seen while waiting or calling)."""
        from jeepney import HeaderFields
        return any(m.header.fields.get(HeaderFields.member) == 'Closed'
                   and m.header.fields.get(HeaderFields.path) == session for m in self.signals)

    def create_session(self, interface):
        options = {'session_handle_token': ('s', self.token())}
        return self.request(interface, 'CreateSession', 'a{sv}', options=options)['session_handle']

    def close_session(self, session):
        from jeepney import DBusAddress, new_method_call
        address = DBusAddress(session, bus_name=BUS, interface=PREFIX + 'Session')
        try:
            self._reply(new_method_call(address, 'Close'), 'Close')
        except PortalError:
            pass                        # already closed by the desktop
