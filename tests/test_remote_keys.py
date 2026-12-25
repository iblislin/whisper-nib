# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The paste key through the RemoteDesktop portal (#49 steps 6-7, whisperwriter/wayland/remote_keys.py)
against a fake portal: the permission states of docs/wayland-design.md section 6 (and
`allowed_once`), the restore token, "never asked for during a dictation", one re-open with the token,
and no key sent twice.

The fake stands in for whisperwriter.wayland.portal.Portal, the class the code is given; portal.py
itself is tested in test_portal.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import stat
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from wait_support import sleep_pump, wait_for  # noqa: E402
from whisperwriter.wayland import remote_keys  # noqa: E402
from whisperwriter.wayland.portal import PortalError, Refused  # noqa: E402
from whisperwriter.wayland.remote_keys import (  # noqa: E402
    ALLOWED, ALLOWED_ONCE, ASKING, NOT_ASKED, REFUSED, UNSUPPORTED, RemoteKeys)

SHIFT_INSERT = [(42, 1), (110, 1), (110, 0), (42, 0)]


class FakeDesktop:
    """What the portal and the user do. `answers` are the Start answers in turn: a token string
    (Share, remembered), '' (Share, not remembered), CANCEL, END, or an Event to wait for first."""
    CANCEL, END = 'cancel', 'end'

    def __init__(self, version=2, device_types=1, answers=()):
        self.version, self.device_types = version, device_types
        self.answers = list(answers)
        self.selected = []              # the SelectDevices options of each session
        self.keys = []                  # (code, down) as they arrived
        self.closed = set()             # sessions the desktop or we closed
        self.portals = []
        self.sessions = 0
        self.fail_key_at = None         # NotifyKeyboardKeycode number (0-based) that fails
        self.on_key = None              # called before a key is taken

    def factory(self):
        portal = FakePortal(self)
        self.portals.append(portal)
        return portal


class FakePortal:
    def __init__(self, desktop):
        self.desktop = desktop
        self.closed_connection = False

    def properties(self, interface):
        if self.desktop.version is None:
            raise PortalError('no such interface')
        return {'version': self.desktop.version, 'AvailableDeviceTypes': self.desktop.device_types}

    def create_session(self, interface):
        self.desktop.sessions += 1
        return f'/session/{self.desktop.sessions}'

    def request(self, interface, member, signature, *body, options=None, slow=None):
        if member == 'SelectDevices':
            self.desktop.selected.append(dict(options))
            return {}
        answer = self.desktop.answers.pop(0)
        if isinstance(answer, tuple):           # (Event to wait for, the answer after it)
            gate, answer = answer
            if slow is not None and not gate.wait(slow[0]):
                slow[1]()
            gate.wait()
        if answer == FakeDesktop.CANCEL:
            raise Refused('Start', 1)
        if answer == FakeDesktop.END:
            raise Refused('Start', 2)
        results = {'devices': self.desktop.device_types}
        if answer:
            results['restore_token'] = answer
        return results

    def call(self, interface, member, signature, session, options, code, down):
        desktop = self.desktop
        if desktop.on_key is not None:
            desktop.on_key()
        if session in desktop.closed or desktop.fail_key_at == len(desktop.keys):
            desktop.fail_key_at = None
            raise PortalError('org.freedesktop.DBus.Error.AccessDenied: Invalid session')
        desktop.keys.append((code, down))

    def close_session(self, session):
        self.desktop.closed.add(session)

    def close(self):
        self.closed_connection = True


class RemoteKeysCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, remote_keys.FILE_NAME)

    def make(self, desktop, keep_open=False, kept=None):
        if kept is not None:
            with open(self.path, 'w', encoding='utf-8') as file:
                json.dump(kept, file)
        keys = RemoteKeys(self.path, desktop.factory, keep_open=keep_open)
        self.seen = []
        keys.listeners.append(lambda state, reason: self.seen.append((state, reason)))
        self.addCleanup(self.settled, keys)
        keys.detect()
        return keys

    def settled(self, keys):
        """Wait until no session is being opened (its thread has ended its work)."""
        self.assertTrue(wait_for(lambda: keys._opening is None, pump=sleep_pump),
                        'the opening thread did not end')

    def kept(self):
        try:
            with open(self.path, encoding='utf-8') as file:
                return json.load(file)
        except FileNotFoundError:
            return None


class Detect(RemoteKeysCase):
    def test_version_2_with_a_keyboard_is_offered(self):
        self.assertTrue(remote_keys.offered({'version': 2, 'AvailableDeviceTypes': 7}))

    def test_version_1_is_not_offered_it_has_no_token(self):
        self.assertFalse(remote_keys.offered({'version': 1, 'AvailableDeviceTypes': 7}))

    def test_without_a_keyboard_it_is_not_offered(self):
        self.assertFalse(remote_keys.offered({'version': 2, 'AvailableDeviceTypes': 2}))

    def test_no_portal_is_unsupported(self):
        def factory():
            raise ConnectionError('no session bus')
        keys = RemoteKeys(self.path, factory)
        self.assertEqual(keys.detect(), UNSUPPORTED)

    def test_no_interface_is_unsupported(self):
        self.assertEqual(self.make(FakeDesktop(version=None)).state, UNSUPPORTED)

    def test_version_1_is_unsupported(self):
        self.assertEqual(self.make(FakeDesktop(version=1)).state, UNSUPPORTED)

    def test_nothing_kept_is_not_asked(self):
        self.assertEqual(self.make(FakeDesktop()).state, NOT_ASKED)

    def test_a_kept_token_is_allowed(self):
        self.assertEqual(self.make(FakeDesktop(), kept={'token': 'old'}).state, ALLOWED)

    def test_a_kept_no_is_refused(self):
        self.assertEqual(self.make(FakeDesktop(), kept={'refused': True}).state, REFUSED)


class SetUp(RemoteKeysCase):
    def test_share_keeps_the_token_privately_and_pastes(self):
        gate = threading.Event()
        desktop = FakeDesktop(answers=[(gate, 'token-1')])
        keys = self.make(desktop)
        self.assertTrue(keys.set_up())
        self.assertTrue(wait_for(lambda: keys.state == ASKING, pump=sleep_pump))
        gate.set()
        self.settled(keys)
        self.assertEqual(keys.state, ALLOWED)
        self.assertEqual(self.kept(), {'token': 'token-1'})
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(desktop.selected[0], {'types': ('u', 1), 'persist_mode': ('u', 2)})
        self.assertTrue(keys.press())
        self.assertEqual(desktop.keys, SHIFT_INSERT)

    def test_the_token_is_written_before_the_first_key(self):
        desktop = FakeDesktop(answers=['token-1'])
        keys = self.make(desktop)
        tokens = []
        desktop.on_key = lambda: tokens.append(self.kept())
        keys.set_up()
        self.settled(keys)
        keys.press()
        self.assertEqual(tokens[0], {'token': 'token-1'})

    def test_cancel_is_refused_and_kept_and_sends_nothing(self):
        desktop = FakeDesktop(answers=[FakeDesktop.CANCEL])
        keys = self.make(desktop)
        keys.set_up()
        self.settled(keys)
        self.assertEqual(keys.state, REFUSED)
        self.assertEqual(self.kept(), {'refused': True})
        self.assertFalse(keys.press())
        keys.recording_started()
        self.assertIsNone(keys._opening, 'a refusal must not be asked again by a dictation')
        self.assertEqual(desktop.keys, [])

    def test_ask_again_after_a_refusal(self):
        desktop = FakeDesktop(answers=['token-2'])
        keys = self.make(desktop, kept={'refused': True})
        self.assertTrue(keys.set_up())
        self.settled(keys)
        self.assertEqual((keys.state, self.kept()), (ALLOWED, {'token': 'token-2'}))

    def test_a_permission_given_before_the_desktop_knew_our_name_is_asked_for_at_once(self):
        # GNOME 51 (tools/gnome-test): the token of a program without a .desktop file no longer
        # restores once there is one, and the dialog would open in the next dictation
        desktop = FakeDesktop(answers=['named'])
        keys = self.make(desktop, kept={'token': 'nameless'})
        keys.ask_by_name()
        self.settled(keys)
        self.assertIn((ASKING, remote_keys.NEW_NAME), self.seen)
        self.assertEqual((keys.state, self.kept()), (ALLOWED, {'token': 'named'}))

    def test_a_new_name_asks_nothing_where_nothing_was_allowed(self):
        for kept, state in ((None, NOT_ASKED), ({'refused': True}, REFUSED)):
            with self.subTest(state=state):
                desktop = FakeDesktop()
                keys = self.make(desktop, kept=kept)
                keys.ask_by_name()
                self.settled(keys)
                self.assertEqual((keys.state, desktop.sessions), (state, 0))

    def test_the_portal_ending_it_is_not_a_refusal(self):
        desktop = FakeDesktop(answers=[FakeDesktop.END])
        keys = self.make(desktop, kept={'token': 'old'})
        keys.recording_started()
        self.settled(keys)
        self.assertEqual((keys.state, self.kept()), (NOT_ASKED, None))

    def test_no_second_dialog_while_one_is_open(self):
        gate = threading.Event()
        desktop = FakeDesktop(answers=[(gate, 'token-1')])
        keys = self.make(desktop)
        keys.set_up()
        self.assertTrue(wait_for(lambda: keys.state == ASKING, pump=sleep_pump))
        self.assertFalse(keys.set_up())
        gate.set()
        self.settled(keys)
        self.assertEqual(desktop.sessions, 1)

    def test_nothing_to_set_up_where_it_is_unsupported(self):
        keys = self.make(FakeDesktop(version=1))
        self.assertFalse(keys.set_up())


class NotRemembered(RemoteKeysCase):
    """The user unticked "Remember This Selection": no token."""

    def test_the_session_stays_open_for_the_next_paste(self):
        desktop = FakeDesktop(answers=[''])
        keys = self.make(desktop)
        keys.set_up()
        self.settled(keys)
        self.assertEqual((keys.state, self.kept()), (ALLOWED_ONCE, None))
        self.assertTrue(keys.press())
        self.assertTrue(keys.press())
        self.assertEqual(desktop.sessions, 1)
        self.assertEqual(desktop.keys, SHIFT_INSERT * 2)

    def test_ask_again_closes_the_session_it_replaces(self):
        desktop = FakeDesktop(answers=['', 'token-2'])
        keys = self.make(desktop)
        keys.set_up()
        self.settled(keys)
        self.assertTrue(keys.set_up())
        self.settled(keys)
        self.assertEqual((keys.state, desktop.closed), (ALLOWED, {'/session/1'}))
        self.assertTrue(desktop.portals[0].closed_connection)

    def test_a_closed_session_is_not_asked_for_again(self):
        desktop = FakeDesktop(answers=[''])
        keys = self.make(desktop)
        keys.set_up()
        self.settled(keys)
        desktop.closed.add('/session/1')            # the screen locked
        self.assertFalse(keys.press())
        self.assertEqual(keys.state, NOT_ASKED)
        self.assertEqual(desktop.sessions, 1)


class Dictation(RemoteKeysCase):
    def test_never_asked_for_during_a_dictation(self):
        desktop = FakeDesktop(answers=['would-ask'])
        keys = self.make(desktop)
        keys.recording_started()
        self.assertFalse(keys.press())
        self.assertEqual((desktop.sessions, desktop.keys), (0, []))

    def test_a_missing_file_does_not_make_a_dictation_ask(self):
        desktop = FakeDesktop(answers=['would-ask'])
        keys = self.make(desktop, kept={'token': 'old'})
        os.remove(self.path)
        keys.recording_started()
        self.settled(keys)
        self.assertEqual((keys.state, desktop.sessions), (NOT_ASKED, 0))

    def test_opened_with_the_token_at_the_start_and_closed_after_the_paste(self):
        desktop = FakeDesktop(answers=['new'])
        keys = self.make(desktop, kept={'token': 'old'})
        keys.recording_started()
        self.settled(keys)
        self.assertEqual(desktop.selected[0]['restore_token'], ('s', 'old'))
        self.assertEqual(self.kept(), {'token': 'new'})
        self.assertTrue(keys.press())
        self.assertEqual(desktop.closed, {'/session/1'})
        self.assertIsNone(keys._session)

    def test_a_dictation_that_pastes_nothing_closes_the_session_it_opened(self):
        # Found on GNOME 51 (tools/gnome-test): nothing recognised, the screen locked, our own
        # window in front: no key, so press() never closed it and the sharing indicator stayed.
        # Not settled first: the paste can be over before the session has opened.
        desktop = FakeDesktop(answers=['new'])
        keys = self.make(desktop, kept={'token': 'old'})
        keys.recording_started()
        keys.paste_over()
        self.assertEqual(desktop.closed, {'/session/1'})
        self.assertIsNone(keys._session)
        self.assertEqual(desktop.keys, [])
        self.assertEqual((keys.state, self.kept()), (ALLOWED, {'token': 'new'}))

    def test_after_a_paste_that_went_out_nothing_more_is_closed(self):
        desktop = FakeDesktop(answers=['new'])
        keys = self.make(desktop, kept={'token': 'old'})
        keys.recording_started()
        self.assertTrue(keys.press())
        keys.paste_over()
        self.assertEqual((desktop.sessions, desktop.closed), (1, {'/session/1'}))

    def test_a_session_kept_where_the_desktop_asks_at_every_start_stays(self):
        desktop = FakeDesktop(answers=['new'])
        keys = self.make(desktop, keep_open=True, kept={'token': 'old'})
        keys.recording_started()
        self.settled(keys)
        keys.paste_over()
        self.assertEqual(desktop.closed, set())
        self.assertIsNotNone(keys._session)

    def test_a_session_for_this_run_only_stays_when_the_paste_is_over(self):
        desktop = FakeDesktop(answers=[''])
        keys = self.make(desktop)
        keys.set_up()
        self.settled(keys)
        keys.paste_over()
        self.assertEqual((keys.state, desktop.closed), (ALLOWED_ONCE, set()))
        self.assertIsNotNone(keys._session)

    def test_kept_open_where_the_desktop_asks_at_every_start(self):
        desktop = FakeDesktop(answers=['new'])
        keys = self.make(desktop, keep_open=True, kept={'token': 'old'})
        keys.recording_started()
        self.settled(keys)
        self.assertTrue(keys.press())
        self.assertEqual(desktop.closed, set())

    def test_a_paste_without_an_open_session_opens_one(self):
        desktop = FakeDesktop(answers=['new'])
        keys = self.make(desktop, kept={'token': 'old'})
        self.assertTrue(keys.press())
        self.assertEqual(desktop.keys, SHIFT_INSERT)

    def test_a_session_closed_in_between_is_opened_again_once(self):
        desktop = FakeDesktop(answers=['second', 'third'])
        keys = self.make(desktop, kept={'token': 'first'})
        keys.recording_started()
        self.settled(keys)
        desktop.closed.add('/session/1')            # the screen locked and was unlocked
        self.assertTrue(keys.press())
        self.assertEqual(desktop.keys, SHIFT_INSERT)
        self.assertEqual(desktop.selected[1]['restore_token'], ('s', 'second'))

    def test_the_last_look_comes_after_every_wait_for_a_session(self):
        # #353: the session may take up to 3 s, and the screen may lock or another window come meanwhile
        desktop = FakeDesktop(answers=['second', 'third'])
        keys, order = self.make(desktop, kept={'token': 'first'}), []
        desktop.on_key = lambda: order.append(f'key in {desktop.sessions}')
        self.assertTrue(keys.press(before=lambda: order.append(f'look in {desktop.sessions}')))
        self.assertEqual(order[:2], ['look in 1', 'key in 1'])

    def test_and_after_the_second_one_too(self):
        desktop = FakeDesktop(answers=['second', 'third'])
        keys, order = self.make(desktop, kept={'token': 'first'}), []
        keys.recording_started()
        self.settled(keys)
        desktop.closed.add('/session/1')
        self.assertTrue(keys.press(before=lambda: order.append(desktop.sessions)))
        self.assertEqual(order, [1, 2])

    def test_a_look_that_raises_sends_nothing(self):
        desktop = FakeDesktop(answers=['second'])
        keys = self.make(desktop, kept={'token': 'first'})

        def locked():
            raise RuntimeError('locked')
        with self.assertRaises(RuntimeError):
            keys.press(before=locked)
        self.assertEqual(desktop.keys, [])

    def test_a_key_that_failed_after_the_first_is_not_sent_again(self):
        desktop = FakeDesktop(answers=['second', 'third'])
        keys = self.make(desktop, kept={'token': 'first'})
        desktop.fail_key_at = 2
        self.assertFalse(keys.press())
        self.assertEqual(desktop.keys, SHIFT_INSERT[:2])
        self.assertEqual(desktop.sessions, 1)

    def test_a_token_that_no_longer_restores_turns_asking_and_the_paste_waits_no_more(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        desktop = FakeDesktop(answers=[(gate, 'after-the-dialog')])
        keys = self.make(desktop, kept={'token': 'stale'})
        with mock.patch.object(remote_keys, 'ASKING_AFTER_S', 0.05), \
                mock.patch.object(remote_keys, 'OPEN_WAIT_S', 0.3):
            keys.recording_started()
            self.assertTrue(wait_for(lambda: keys.state == ASKING, pump=sleep_pump))
            self.assertEqual(keys.reason, remote_keys.TOKEN_LOST)
            self.assertFalse(keys.press())
        self.assertEqual(desktop.keys, [])
        gate.set()
        self.settled(keys)
        self.assertEqual(keys.state, ALLOWED)


class Shared(unittest.TestCase):
    def test_one_for_the_program_beside_the_credentials_kept_open_off_gnome(self):
        for desktop, keep_open in (('ubuntu:GNOME', False), ('GNOME', False), ('KDE', True), ('', True)):
            with self.subTest(desktop=desktop), mock.patch.object(remote_keys, '_shared', None), \
                    mock.patch.object(RemoteKeys, 'detect', lambda keys: None):
                environ = dict(os.environ, XDG_CURRENT_DESKTOP=desktop)
                keys = remote_keys.shared(environ)
                self.assertIs(remote_keys.shared(environ), keys)
                self.assertEqual(keys.keep_open, keep_open)
                from whisperwriter import app_paths
                self.assertEqual(os.path.dirname(keys.path), app_paths.user_data_dir(environ))


if __name__ == '__main__':
    unittest.main()
