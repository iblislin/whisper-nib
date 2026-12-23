# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
whisperwriter/wayland/portal.py (#49 step 6) against a fake session-bus connection that answers with
real jeepney messages: Register that may be missing, properties, requests and their Response, a
Response that arrives before the call that made it has returned, and errors.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import socket
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from jeepney import DBusAddress, HeaderFields, new_error, new_method_return, new_signal  # noqa: E402
from whisperwriter.wayland import portal  # noqa: E402
from whisperwriter.wayland.portal import Portal, PortalError, Refused  # noqa: E402

REQUEST = 'org.freedesktop.portal.Request'


def response(handle, code, results=None):
    emitter = DBusAddress(handle, interface=REQUEST)
    return new_signal(emitter, 'Response', 'ua{sv}', (code, results or {}))


class FakeBus:
    """`answers`: member -> function(message) giving (signature, body), or an error name. Signals in
    `early` arrive before the reply of the call they follow (the portal is quick)."""

    def __init__(self, answers=None):
        self.answers = dict(answers or {})
        self.answers.setdefault('AddMatch', lambda m: (None, ()))
        self.filters, self.pending, self.calls = [], [], []
        self.early = {}                 # member -> signals sent before its reply

    def filter(self, rule, queue=None):
        self.filters.append((rule, queue))
        return object()

    def _deliver(self, message):
        for rule, queue in self.filters:
            if rule.matches(message):
                queue.append(message)

    def send_and_get_reply(self, message, timeout=None):
        member = message.header.fields[HeaderFields.member]
        self.calls.append((member, message.body))
        for early in self.early.pop(member, ()):
            self._deliver(early)        # what jeepney does with a message before the reply
        answer = self.answers.get(member, 'org.freedesktop.DBus.Error.UnknownMethod')
        if isinstance(answer, str):
            return new_error(message, answer)
        signature, body = answer(message)
        return new_method_return(message, signature, body)

    def recv_messages(self, timeout=None):
        if not self.pending:
            time.sleep(min(timeout or 0.01, 0.01))
            raise TimeoutError
        self._deliver(self.pending.pop(0))

    def close(self):
        pass


def handle_reply(path):
    return lambda message: ('o', (path,))


class Calls(unittest.TestCase):
    def test_a_missing_registry_is_normal(self):
        self.assertFalse(Portal(FakeBus()).registered)

    def test_register_tells_the_application_id(self):
        bus = FakeBus({'Register': lambda m: (None, ())})
        self.assertTrue(Portal(bus).registered)
        # written out: every permission and a line in a Hyprland configuration hang on it
        self.assertIn(('Register', ('io.github.iblislin.whispernib', {})), bus.calls)

    def test_properties_are_unwrapped(self):
        values = {'version': ('u', 2), 'AvailableDeviceTypes': ('u', 7)}
        bus = FakeBus({'GetAll': lambda m: ('a{sv}', (values,))})
        self.assertEqual(Portal(bus).properties('RemoteDesktop'),
                         {'version': 2, 'AvailableDeviceTypes': 7})

    def test_an_error_reply_names_the_error(self):
        bus = FakeBus({'NotifyKeyboardKeycode': 'org.freedesktop.DBus.Error.AccessDenied'})
        with self.assertRaises(PortalError) as raised:
            Portal(bus).call('RemoteDesktop', 'NotifyKeyboardKeycode', 'oa{sv}iu', '/s', {}, 42, 1)
        self.assertEqual(raised.exception.name, 'org.freedesktop.DBus.Error.AccessDenied')


class Requests(unittest.TestCase):
    HANDLE = '/org/freedesktop/portal/desktop/request/1_1/t'

    def test_the_answer_of_its_own_request(self):
        bus = FakeBus({'Start': handle_reply(self.HANDLE)})
        bus.pending = [response('/other', 0, {'devices': ('u', 9)}),
                       response(self.HANDLE, 0, {'devices': ('u', 1), 'restore_token': ('s', 'x')})]
        results = Portal(bus).request('RemoteDesktop', 'Start', 'osa{sv}', '/s', '')
        self.assertEqual(results, {'devices': 1, 'restore_token': 'x'})

    def test_an_answer_before_the_reply_is_not_lost(self):
        bus = FakeBus({'Start': handle_reply(self.HANDLE)})
        bus.early['Start'] = [response(self.HANDLE, 0, {'devices': ('u', 1)})]
        results = []
        # a lost answer is waited for without a limit: the request runs on a thread of its own
        worker = threading.Thread(target=lambda: results.append(Portal(bus).request(
            'RemoteDesktop', 'Start', 'osa{sv}', '/s', '')), daemon=True)
        worker.start()
        worker.join(5)
        self.assertEqual(results, [{'devices': 1}], 'the answer that came first was lost')

    def test_cancel_is_refused_with_its_code(self):
        bus = FakeBus({'Start': handle_reply(self.HANDLE)})
        bus.pending = [response(self.HANDLE, 1)]
        with self.assertRaises(Refused) as raised:
            Portal(bus).request('RemoteDesktop', 'Start', 'osa{sv}', '/s', '')
        self.assertEqual(raised.exception.code, 1)

    def test_a_slow_answer_is_said_once(self):
        bus = FakeBus({'Start': handle_reply(self.HANDLE)})
        said = threading.Event()

        def answer_later():
            said.set()
            bus.pending.append(response(self.HANDLE, 0))
        Portal(bus).request('RemoteDesktop', 'Start', 'osa{sv}', '/s', '', slow=(0.05, answer_later))
        self.assertTrue(said.is_set())

    def test_a_quick_answer_is_not_called_slow(self):
        bus = FakeBus({'Start': handle_reply(self.HANDLE)})
        bus.pending = [response(self.HANDLE, 0)]
        said = threading.Event()
        Portal(bus).request('RemoteDesktop', 'Start', 'osa{sv}', '/s', '', slow=(0.2, said.set))
        # positive control: test_a_slow_answer_is_said_once; the timer is cancelled on return
        time.sleep(0.3)
        self.assertFalse(said.is_set())

    def test_each_request_has_a_token_of_its_own(self):
        bus = FakeBus({'Start': handle_reply(self.HANDLE)})
        bus.pending = [response(self.HANDLE, 0), response(self.HANDLE, 0)]
        ours = Portal(bus)
        ours.request('RemoteDesktop', 'Start', 'osa{sv}', '/s', '')
        ours.request('RemoteDesktop', 'Start', 'osa{sv}', '/s', '')
        tokens = [body[-1]['handle_token'] for member, body in bus.calls if member == 'Start']
        self.assertEqual(len(set(tokens)), 2)


class NextSignal(unittest.TestCase):
    """What the hotkey's thread waits on (#49 step 8)."""
    SHORTCUTS = 'org.freedesktop.portal.GlobalShortcuts'

    def bus(self):
        bus = FakeBus()
        bus.sock, self.far = socket.socketpair()
        wake, waker = socket.socketpair()
        for end in (bus.sock, self.far, wake, waker):
            self.addCleanup(end.close)
        return bus, wake, waker

    def signal(self, interface, member, signature, body):
        return new_signal(DBusAddress('/p', interface=interface), member, signature, body)

    def test_what_was_asked_for_comes_in_order_and_nothing_else(self):
        bus, wake, waker = self.bus()
        ours = Portal(bus, listen=('GlobalShortcuts',))
        bus.pending = [self.signal(self.SHORTCUTS, 'Activated', 's', ('one',)),
                       self.signal('org.example.Other', 'Activated', 's', ('no',)),
                       self.signal(self.SHORTCUTS, 'Deactivated', 's', ('two',))]
        self.assertEqual(ours.next_signal(wake), ('Activated', '/p', ('one',)))
        self.assertEqual(ours.next_signal(wake), ('Deactivated', '/p', ('two',)))
        waker.send(b'.')
        self.assertIsNone(ours.next_signal(wake))

    def test_it_waits_until_the_bus_has_something(self):
        bus, wake, _waker = self.bus()
        ours, got = Portal(bus, listen=('GlobalShortcuts',)), []
        worker = threading.Thread(target=lambda: got.append(ours.next_signal(wake)), daemon=True)
        worker.start()
        bus.pending.append(self.signal(self.SHORTCUTS, 'Activated', 's', ('late',)))
        self.far.send(b'.')
        worker.join(5)
        self.assertEqual(got, [('Activated', '/p', ('late',))])

    def test_a_wait_with_a_limit_ends_and_still_gives_what_comes_in_time(self):
        bus, _wake, _waker = self.bus()
        ours = Portal(bus, listen=('GlobalShortcuts',))
        self.assertIsNone(ours.next_signal(timeout=0.05))
        bus.pending = [self.signal(self.SHORTCUTS, 'ShortcutsChanged', 's', ('new',))]
        self.assertEqual(ours.next_signal(timeout=5), ('ShortcutsChanged', '/p', ('new',)))

    def test_the_end_of_the_portals_service_is_told_to_who_listens_only(self):
        def ends(bus):
            return [queue for rule, queue in bus.filters if rule.matches(new_signal(
                DBusAddress('/org/freedesktop/DBus', interface='org.freedesktop.DBus'),
                'NameOwnerChanged', 'sss', (portal.BUS, ':1.5', ''))
            ) or rule.header_fields.get('member') == 'NameOwnerChanged']
        listening, plain = FakeBus(), FakeBus()
        Portal(listening, listen=('GlobalShortcuts',))
        Portal(plain)
        self.assertEqual((len(ends(listening)), len(ends(plain))), (1, 0))


class Signature(unittest.TestCase):
    def test_the_package_needs_no_jeepney_to_be_imported(self):
        # jeepney is a Linux dependency: every use is imported where it is used
        with open(portal.__file__, encoding='utf-8') as file:
            top = [line for line in file if line.startswith(('import ', 'from '))]
        self.assertFalse([line for line in top if 'jeepney' in line], top)


if __name__ == '__main__':
    unittest.main()
