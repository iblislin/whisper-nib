# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85 spike: a program's focused text field over AT-SPI2, the accessibility bus of Linux desktops.

jeepney only, which the program has already for the desktop portals: no pyatspi, no GObject. Every
call is counted by name in `Bus.calls`, so a run can show that no text was asked for.

Looking for the focused field reads roles and states, never a name or a text.
"""
import time
from collections import Counter

from span import Refused, settled, utf16_len

A11Y = 'org.a11y.atspi.'
ROOT = '/org/a11y/atspi/accessible/root'
NULL = '/org/a11y/atspi/null'
TIMEOUT_S = 2.0
MAX_NODES = 4000

# at-spi2-core, atspi/atspi-constants.h
ACTIVE, EDITABLE, FOCUSED, SHOWING = 1, 7, 12, 25
ROLE_PASSWORD, ROLE_TERMINAL = 40, 60


class CallFailed(Exception):
    """A D-Bus call failed. The message has the call and the error's name, never its text."""


class Bus:
    def __init__(self, address=None):
        from jeepney.io.blocking import open_dbus_connection
        self.calls = Counter()
        if address is None:
            self.conn = open_dbus_connection('SESSION')
            try:
                address = self.call('org.a11y.Bus', '/org/a11y/bus', 'org.a11y.Bus', 'GetAddress')
            finally:
                self.conn.close()
        self.conn = open_dbus_connection(address)

    def close(self):
        self.conn.close()

    def call(self, name, path, interface, member, signature=None, *body):
        from jeepney import DBusAddress, HeaderFields, MessageType, new_method_call
        self.calls[member] += 1
        message = new_method_call(DBusAddress(path, name, interface), member, signature, body)
        try:
            reply = self.conn.send_and_get_reply(message, timeout=TIMEOUT_S)
        except TimeoutError:
            raise CallFailed(f'{member}: timeout') from None
        if reply.header.message_type is MessageType.error:
            raise CallFailed(f'{member}: {reply.header.fields.get(HeaderFields.error_name)}')
        return reply.body[0] if len(reply.body) == 1 else reply.body


class Node:
    def __init__(self, bus, name, path):
        self.bus, self.name, self.path = bus, name, path
        self.key = (name, path)

    def call(self, interface, member, signature=None, *body):
        return self.bus.call(self.name, self.path, A11Y + interface, member, signature, *body)

    def prop(self, interface, name):
        return self.bus.call(self.name, self.path, 'org.freedesktop.DBus.Properties', 'Get', 'ss',
                             A11Y + interface, name)[1]

    def role(self):
        return self.call('Accessible', 'GetRole')

    def states(self):
        low, high = self.call('Accessible', 'GetState')
        bits = low | high << 32
        return {n for n in range(64) if bits >> n & 1}

    def interfaces(self):
        return {i.removeprefix(A11Y) for i in self.call('Accessible', 'GetInterfaces')}

    def children(self):
        return [Node(self.bus, *c) for c in self.call('Accessible', 'GetChildren') if c[1] != NULL]


class Field(Node):
    """The `field` of span.py."""

    def check_readable(self):
        try:
            role, states = self.role(), self.states()
        except CallFailed:
            raise Refused('unknown-role') from None
        if role == ROLE_PASSWORD:
            raise Refused('password')
        if role == ROLE_TERMINAL:
            raise Refused('terminal')
        if EDITABLE not in states:
            raise Refused('not-editable')

    def count(self):
        return self.prop('Text', 'CharacterCount')

    def caret(self):
        return self.prop('Text', 'CaretOffset')

    def read(self, start, end):
        return self.call('Text', 'GetText', 'ii', start, end)

    def insert(self, at, text):
        # The interface says bytes; Qt counts UTF-16 units and pads what is missing (measured).
        length = utf16_len(text) if self.toolkit() == 'Qt' else len(text.encode())
        self.call('EditableText', 'InsertText', 'isi', at, text, length)

    def toolkit(self):
        return Node(self.bus, self.name, ROOT).prop('Application', 'ToolkitName')

    def delete(self, start, end):
        self.call('EditableText', 'DeleteText', 'ii', start, end)

    def set_caret(self, at):
        self.call('Text', 'SetCaretOffset', 'i', at)

    def select(self, start, end):
        # The caret goes there first: a Firefox text area keeps the old caret as a second, empty
        # selection, and a paste then deletes the selected text and goes in at the old caret.
        self.set_caret(start)
        settled(lambda: self.caret() == start)
        if self.call('Text', 'GetNSelections'):
            self.call('Text', 'SetSelection', 'iii', 0, start, end)
        else:
            self.call('Text', 'AddSelection', 'ii', start, end)

    def selection(self):
        if self.call('Text', 'GetNSelections') != 1:
            return None
        return tuple(sorted(self.call('Text', 'GetSelection', 'i', 0)))


def programs(bus):
    """The programs on the accessibility bus."""
    return Node(bus, A11Y + 'Registry', ROOT).children()


def pid_of(bus, node):
    return bus.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                    'GetConnectionUnixProcessID', 's', node.name)


def focused(bus, pids=None):
    """(Field, nodes visited) of the focused object, or (None, nodes visited).

    `pids`: only the programs of these processes (the window in front), so that no other program
    is asked anything. Several objects may say they have the focus (a web page's frame and the field
    in it, Qt's text field and its viewport): the last editable one in the tree's order wins, and
    without one the last.
    """
    visited = 0
    for program in programs(bus):
        found, found_editable, stack = None, False, []
        try:
            if pids is not None and pid_of(bus, program) not in pids:
                continue
            stack = program.children()[::-1]
        except CallFailed:
            continue
        while stack and visited < MAX_NODES:
            node = stack.pop()
            visited += 1
            try:
                states = node.states()
                if FOCUSED in states and (EDITABLE in states or not found_editable):
                    found, found_editable = node, EDITABLE in states
                if states & {SHOWING, ACTIVE, FOCUSED}:
                    stack.extend(node.children()[::-1])
            except CallFailed:
                continue
        if found is not None:
            return Field(bus, *found.key), visited
    return None, visited


def wait_focused(bus, pids=None, seconds=10.0):
    end = time.monotonic() + seconds
    while True:
        node, visited = focused(bus, pids)
        if node is not None or time.monotonic() > end:
            return node, visited
        time.sleep(0.1)


def set_status(name, value):
    """Set org.a11y.Status.<name> on the session bus. For the probe's own private session only: on
    a real desktop this is the user's setting, and it switches every program."""
    from jeepney import DBusAddress, new_method_call
    from jeepney.io.blocking import open_dbus_connection
    with open_dbus_connection('SESSION') as conn:
        conn.send_and_get_reply(new_method_call(
            DBusAddress('/org/a11y/bus', 'org.a11y.Bus', 'org.freedesktop.DBus.Properties'),
            'Set', 'ssv', ('org.a11y.Status', name, ('b', value))), timeout=5)
