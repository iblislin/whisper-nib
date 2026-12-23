# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The part of an XDG desktop portal client that every probe here needs (issue #49).

Uses jeepney (MIT, pure Python, no dependencies) and nothing else, so what works here can move
into the AppImage as it is.
"""
import os
import time

from jeepney import DBusAddress, HeaderFields, MatchRule, MessageType, message_bus, \
    new_method_call
from jeepney.io.blocking import open_dbus_connection

# Must be the name of a .desktop file the desktop can find, or the portal knows no application:
# GlobalShortcuts then refuses, and RemoteDesktop asks without a name.
APP_ID = os.environ.get('PROBE_APP_ID', 'io.github.iblislin.whispernib')
BUS, PATH = 'org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop'
PREFIX = 'org.freedesktop.portal.'


class Refused(Exception):
    """The user (1) or the portal (2) ended a request."""


class Portal:
    def __init__(self, register=True):
        self.conn = open_dbus_connection(bus='SESSION', enable_fds=True)
        self.signals = []           # (member, body) seen while waiting for something else
        self.tokens = 0
        self.conn.send_and_get_reply(message_bus.AddMatch(
            MatchRule(type='signal', sender=BUS)))
        if register:
            try:
                self.call('org.freedesktop.host.portal.Registry', 'Register', 'sa{sv}',
                          APP_ID, {}, prefix='')
            except RuntimeError as error:
                print(f'Registry.Register({APP_ID}): {error}', flush=True)

    def call(self, interface, member, signature=None, *body, prefix=PREFIX, path=PATH, bus=BUS):
        address = DBusAddress(path, bus_name=bus, interface=prefix + interface)
        reply = self.conn.send_and_get_reply(
            new_method_call(address, member, signature, body), timeout=30)
        if reply.header.message_type is MessageType.error:
            raise RuntimeError(f'{reply.header.fields.get(HeaderFields.error_name)}: '
                               f'{reply.body}')
        return reply.body[0] if reply.body else None

    def version(self, interface):
        return self.call('org.freedesktop.DBus.Properties', 'Get', 'ss', PREFIX + interface,
                         'version', prefix='')[1]

    def token(self):
        self.tokens += 1
        return f'wn{os.getpid()}_{self.tokens}'

    def next_signal(self, timeout=None):
        """The next portal signal as (member, body, path); None when the time is up."""
        if self.signals:
            return self.signals.pop(0)
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            left = None if deadline is None else max(0, deadline - time.monotonic())
            try:
                message = self.conn.receive(timeout=left)
            except TimeoutError:
                return None
            if message.header.message_type is MessageType.signal:
                fields = message.header.fields
                return (fields[HeaderFields.member], message.body, fields[HeaderFields.path])

    def request(self, interface, member, signature, *body, options=None, timeout=120):
        """A method that answers through a Request object. `options` is always its last argument."""
        options = dict(options or {}, handle_token=('s', self.token()))
        handle = self.call(interface, member, signature, *body, options)
        held = []
        try:
            deadline = time.monotonic() + timeout
            while True:
                signal = self.next_signal(max(0, deadline - time.monotonic()))
                if signal is None:
                    raise TimeoutError(f'{member}: no answer in {timeout} s')
                if signal[0] == 'Response' and signal[2] == handle:
                    code, results = signal[1]
                    if code:
                        raise Refused(f'{member}: response {code}')
                    return {key: value[1] for key, value in results.items()}
                held.append(signal)
        finally:
            self.signals = held + self.signals

    def create_session(self, interface, **options):
        options['session_handle_token'] = ('s', self.token())
        return self.request(interface, 'CreateSession', 'a{sv}', options=options)['session_handle']
