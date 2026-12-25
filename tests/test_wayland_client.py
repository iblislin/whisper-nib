# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Our own Wayland client (#49, whisperwriter/wayland: wire, data_control, virtual_keys, compositor)
against conversations recorded on real compositors and against tests/fake_compositor.py.

tests/fixtures/wayland_talks.json holds what went over the wire while the program opened its
connection, read what `wl-copy` had set, set its own text and handed it to `wl-paste`.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from fake_compositor import DATA_CONTROL, KEYMAP, FakeCompositor, Replay  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.wayland import compositor, data_control, wire  # noqa: E402
from whisperwriter.wayland.compositor import Compositor, Unsupported  # noqa: E402
from whisperwriter.wayland.data_control import text_content  # noqa: E402
from whisperwriter.wayland.virtual_keys import KeyboardFailed  # noqa: E402


class WaylandCase(unittest.TestCase):
    def connect(self, server):
        ours = Compositor(server.path)
        self.addCleanup(server.close)
        self.addCleanup(ours.close)         # first: the server waits for its connections to end
        return ours

    def fake(self, **options):
        self.server = FakeCompositor(**options)
        self.ours = self.connect(self.server)
        return self.ours


class TheWireFormat(WaylandCase):
    def test_a_string_is_padded_to_words_and_read_back(self):
        for text, size in (('', 4 + 4), ('abc', 4 + 4), ('abcd', 4 + 8), ('中文', 4 + 8)):
            packed = wire.string(text)
            self.assertEqual(len(packed), size)
            self.assertEqual(wire.read_string(b'xxxx' + packed + b'yy', 4), (text, 4 + size))

    def test_the_socket_is_found_from_the_environment(self):
        for environ, path in (({'XDG_RUNTIME_DIR': '/run/u', 'WAYLAND_DISPLAY': 'wayland-1'}, '/run/u/wayland-1'),
                              ({'XDG_RUNTIME_DIR': '/run/u'}, '/run/u/wayland-0'),
                              ({'XDG_RUNTIME_DIR': '/run/u', 'WAYLAND_DISPLAY': '/x/y'}, '/x/y')):
            self.assertEqual(wire.socket_path(environ), path)

    def test_the_recorded_conversations_byte_for_byte(self):
        with open(os.path.join(REPO, 'tests', 'fixtures', 'wayland_talks.json'), encoding='utf-8') as file:
            talks = json.load(file)
        for name, talk in talks.items():
            with self.subTest(name):
                server = Replay(talk['lines'], ['使用者 old'.encode(), b'prim'])
                ours = self.connect(server)
                ours.open()
                assert_within(self, lambda: server.at == talk['read_at'] or server.faults, 'the start')
                old = ours.read_selections()
                self.assertEqual({which: content['UTF8_STRING'].decode() for which, content in old.items()},
                                 {'clipboard': '使用者 old', 'primary': 'prim'})
                ours.lend('貼上 one', {})
                assert_within(self, lambda: server.done or server.faults, 'the end of the recording')
                self.assertEqual(server.faults, [])
                self.assertGreaterEqual(len(server.received), 2)
                self.assertEqual(set(server.received), {'貼上 one'.encode()})


class TheClipboard(WaylandCase):
    def test_both_selections_are_read_set_and_put_back(self):
        for kwin in (False, True):
            with self.subTest(kwin=kwin):
                ours = self.fake(kwin=kwin)
                self.server.user_copies('clipboard', text_content('舊的'))
                self.server.user_copies('primary', text_content('marked'))
                old = ours.read_selections()
                loan = ours.lend('新的', old)
                self.assertEqual([self.server.paste(which).decode() for which in ('clipboard', 'primary')],
                                 ['新的', '新的'])
                ours.restore(old, loan)
                self.assertEqual([self.server.paste(which).decode() for which in ('clipboard', 'primary')],
                                 ['舊的', 'marked'])
                self.assertEqual((self.server.connections, self.server.faults), (1, []))

    def test_our_own_text_is_not_asked_for_and_still_put_back_after_the_next_paste(self):
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('舊的'))
        for _ in range(3):              # three dictations: the second one finds our restored copy
            old = ours.read_selections()
            loan = ours.lend('新的', old)
            ours.restore(old, loan)
        self.assertEqual(self.server.paste().decode(), '舊的')
        self.assertEqual(len(self.server.asked), 1)

    def test_what_the_user_copies_meanwhile_is_left_alone(self):
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('old'))
        self.server.user_copies('primary', text_content('marked'))
        old = ours.read_selections()
        loan = ours.lend('dictated', old)
        self.server.user_copies('clipboard', text_content('newer'))
        ours.restore(old, loan)
        self.assertEqual((self.server.paste(), self.server.paste('primary')), (b'newer', b'marked'))

    def test_copied_after_the_reading_and_before_our_text(self):
        # #353: what is kept is what is replaced, not what was there when it was read
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('old'))
        self.server.user_copies('primary', text_content('marked'))
        old = ours.read_selections()
        self.server.user_copies('clipboard', text_content('newer'))
        ours.once(lambda desk: desk.client.sync())      # (the news of it has arrived)
        loan = ours.lend('dictated', old)
        ours.restore(old, loan)
        self.assertEqual((self.server.paste(), self.server.paste('primary')), (b'newer', b'marked'))

    def test_a_text_under_another_spelling_of_its_type(self):
        for name in ('text/plain;charset=UTF-8', 'text/plain;charset=Utf-8'):
            with self.subTest(name):
                ours = self.fake()
                self.server.user_copies('clipboard', {name: 'the only one'.encode()})
                old = ours.read_selections()
                self.assertIsNotNone(old['clipboard'], 'it was read as empty')
                loan = ours.lend('dictated', old)
                ours.restore(old, loan)
                self.assertEqual(self.server.paste(name=name), b'the only one')

    def test_copied_files_formatting_and_a_password_mark_come_back_too(self):
        ours = self.fake()
        copied = {'text/plain': b'secret', 'text/html': b'<b>x</b>', 'image/png': b'PNG',
                  'x-kde-passwordManagerHint': b'secret'}
        self.server.user_copies('clipboard', copied)
        self.server.user_copies('primary', {'text/uri-list': b'file:///x'})
        old = ours.read_selections()
        loan = ours.lend('dictated', old)
        self.assertEqual(self.server.paste(name='x-kde-passwordManagerHint'), b'')
        ours.restore(old, loan)
        for name in copied:             # the picture too (#257)
            self.assertEqual(self.server.paste(name=name), copied[name])
        self.assertEqual(self.server.paste('primary', 'text/uri-list'), b'file:///x')

    def test_all_or_nothing(self):
        ours = self.fake()
        self.server.user_copies('clipboard', {'text/plain': b'text', 'image/png': b'PNG', 'image/bmp': b'BMP'})
        with mock.patch.object(data_control, 'MAX_BYTES', 7):
            old = ours.read_selections()
        self.assertEqual(old['clipboard'], dict.fromkeys(data_control.TEXT_TYPES, b'text') | {'image/png': b'PNG'})
        with mock.patch.object(data_control, 'MAX_BYTES', 6):
            old = ours.read_selections()
        self.assertEqual(old, {'clipboard': data_control.LOST, 'primary': None})
        loan = ours.lend('dictated', old)
        ours.restore(old, loan)
        self.assertEqual(self.server.paste(), b'dictated')

    def test_an_empty_clipboard_is_empty_again(self):
        ours = self.fake()
        old = ours.read_selections()
        self.assertEqual(old, {'clipboard': None, 'primary': None})
        loan = ours.lend('dictated', old)
        self.assertEqual(self.server.paste(), b'dictated')
        self.assertEqual(ours.restore(old, loan), ['clipboard', 'primary'])
        self.assertIsNone(self.server.paste())
        self.assertEqual(ours.read_selections(), old)
        self.assertEqual(self.server.faults, [])

    def test_a_text_larger_than_a_pipe_arrives_whole(self):
        self.fake().lend('字' * 100_000, {})
        self.assertEqual(self.server.paste().decode(), '字' * 100_000)

    def test_a_text_that_reads_lost_is_put_back_as_a_text(self):
        # a guard, green before the repair too: data-control only ever holds a dict, None or LOST, so the
        # word 'lost' cannot be mistaken for the mark here (the X11 routes are where it could be)
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('lost'))
        old = ours.read_selections()
        self.assertEqual(old['clipboard'], text_content('lost'))
        loan = ours.lend('dictated', old)
        self.assertEqual(self.server.paste(), b'dictated')
        ours.restore(old, loan)
        self.assertEqual(self.server.paste(), b'lost')

    def test_an_owner_that_does_not_answer_costs_a_second_at_most(self):
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('old'))
        started = time.monotonic()
        with mock.patch.object(data_control, 'READ_TIMEOUT_S', 0.05), \
                mock.patch.object(wire.Client, 'send', self.without_receive(wire.Client.send)):
            self.assertEqual(ours.read_selections()['clipboard'], data_control.LOST)
        self.assertGreaterEqual(time.monotonic() - started, 0.05)
        self.assertEqual(ours.read_selections()['clipboard'], text_content('old'))      # the control

    def without_receive(self, send):
        kept = []           # the writing end stays open, as with a program that hangs

        def sending(client, target, opcode, body=b'', fd=None):
            if fd is None:
                return send(client, target, opcode, body)
            kept.append(os.dup(fd))
        self.addCleanup(lambda: [os.close(fd) for fd in kept])
        return sending

    def test_a_long_day_uses_no_more_ids_than_a_short_one(self):
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('old'))

        for _ in range(60):             # each round makes more than five objects
            old = ours.read_selections()
            loan = ours.lend('dictated', old)
            ours.restore(old, loan)
        ids, contents, offers = ours.once(lambda desk: (
            desk.client.last_id, len(desk.clipboard.contents), len(desk.clipboard.offers)))
        self.assertLess(ids, 30)
        self.assertEqual((contents, offers), (1, 1))        # (the primary selection is empty again)


class TheLoan(WaylandCase):
    """#267: who has read the text, as far as the compositor tells."""

    def lent(self, text='dictated'):
        old = self.ours.read_selections()
        return old, self.ours.lend(text, old)

    def asked(self, loan, count):
        assert_within(self, lambda: sum(loan._count.values()) == count, f'{count} requests')

    def test_a_request_after_the_key_is_the_paste(self):
        for which in ('clipboard', 'primary'):
            with self.subTest(which):
                self.fake()
                _old, loan = self.lent()
                self.server.paste(which)
                self.asked(loan, 1)
                self.assertFalse(loan.was_read(), 'before the key')
                loan.key_is_next()
                self.assertFalse(loan.was_read())
                self.server.paste(which)
                self.asked(loan, 2)
                self.assertTrue(loan.was_read())
                self.assertGreaterEqual(loan.first_read(), loan.key_at)

    def test_our_own_mark_is_no_text(self):
        self.fake()
        _old, loan = self.lent()
        loan.key_is_next()
        self.server.paste(name=data_control.OURS)
        self.server.paste()
        self.asked(loan, 1)

    def test_a_clipboard_manager_is_known_by_what_it_asks_when_no_key_was_pressed(self):
        self.fake()
        self.server.user_copies('clipboard', text_content('old'))
        with mock.patch.object(data_control, 'BACKGROUND_S', 0.2):
            for known, asks in ((0, 5), (0, 2), (2, 2)):    # 5: the user pastes in that moment too
                old, loan = self.lent()
                self.assertEqual(self.ours.once(lambda desk: desk.clipboard.background['clipboard']), known)
                self.ours.restore(old, loan)
                for _ in range(asks):       # the manager, two types
                    self.server.paste()
                wait_out(0.25)
                self.server.paste()         # the user, later
            _old, loan = self.lent()
            loan.key_is_next()
            for _ in range(2):              # the manager again, behind the key
                self.server.paste()
            self.asked(loan, 2)
            self.assertFalse(loan.was_read())
            self.server.paste()
            self.asked(loan, 3)
            self.assertTrue(loan.was_read())

    def test_a_restore_that_was_too_short_ago_says_nothing_about_managers(self):
        self.fake()
        self.server.user_copies('clipboard', text_content('old'))
        with mock.patch.object(data_control, 'BACKGROUND_S', 60):
            old, loan = self.lent()
            self.ours.restore(old, loan)
            self.server.paste()
            self.lent()
            self.assertEqual(self.ours.once(lambda desk: desk.clipboard.background['clipboard']), 0)

    def test_the_next_paste_ends_the_last_loan_and_keeps_what_it_kept(self):
        self.fake()
        self.server.user_copies('clipboard', {'image/png': b'PNG'})
        old, first = self.lent('one')
        again, second = self.lent('two')
        self.assertEqual(again, old, 'not the text "one"')
        self.assertEqual((first.ours(), first.followed), (False, True))
        self.assertEqual((second.ours(), second.followed), (True, False))
        self.assertEqual(self.ours.restore(old, first), [], 'it would paste the old content')
        self.assertEqual(self.server.paste(), b'two')
        self.ours.restore(again, second)
        self.assertEqual(self.server.paste(name='image/png'), b'PNG')

    def test_a_newer_copy_ends_it(self):
        self.fake()
        old, loan = self.lent()
        self.server.user_copies('clipboard', text_content('newer'))
        assert_within(self, lambda: not loan.ours(), 'the loan to end')
        self.assertEqual(self.ours.restore(old, loan), ['primary'])
        self.assertEqual(self.server.paste(), b'newer')

    def test_a_manager_that_takes_our_text_over_does_not(self):
        self.fake()
        _old, loan = self.lent()
        self.server.user_copies('clipboard', {**text_content('dictated'), data_control.OURS: b''})
        self.ours.read_selections(())       # the event has been handled
        self.assertTrue(loan.ours())
        self.assertIsNone(self.ours.read_selections()['clipboard'], 'nor is it the user\'s')

    def test_what_is_lost_stays_and_is_nothing_next_time(self):
        self.fake()
        self.server.user_copies('clipboard', {'image/png': b'PNG'})
        with mock.patch.object(data_control, 'MAX_BYTES', 1):
            old, loan = self.lent()
        self.assertEqual(old['clipboard'], data_control.LOST)
        self.assertEqual(self.ours.restore(old, loan), ['primary'])
        self.assertEqual(self.server.paste(), b'dictated')
        self.assertIsNone(self.ours.read_selections()['clipboard'])


def wait_out(seconds):
    """What ends by the clock, and nothing else."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        time.sleep(left)


SHIFT, INSERT = 42, 110
CHORD = [('key', SHIFT, 1), ('modifiers', 1, 0, 0, 0), ('key', INSERT, 1),
         ('key', INSERT, 0), ('key', SHIFT, 0), ('modifiers', 0, 0, 0, 0)]


class TheVirtualKeyboard(WaylandCase):
    def test_the_chord_on_the_keymap_of_the_seat(self):
        ours = self.fake()
        for times in (1, 2):
            ours.prepare_keys()
            ours.press('shift+Insert')
            self.assertEqual((self.server.keys, self.server.keymaps), (CHORD * times, [KEYMAP]))

    def test_it_exists_from_the_start_and_stays(self):
        ours = self.fake()
        ours.open()
        assert_within(self, lambda: self.server.keymaps, 'the keyboard, before any paste')
        ours.prepare_keys()
        self.assertEqual((self.server.connections, self.server.faults), (1, []))

    def test_a_new_layout_reaches_it_before_the_next_chord(self):
        ours = self.fake()
        ours.prepare_keys()
        with self.server.lock:
            (keyboard,) = [n for n, kind in self.server.client.kinds.items() if kind == 'keyboard']
            self.server.client.give_keymap(keyboard, b'another')
        ours.prepare_keys()
        self.assertEqual(self.server.keymaps, [KEYMAP, b'another'])

    def test_a_seat_without_a_keyboard_costs_no_connection(self):
        ours = self.fake(has_keyboard=False)
        ours.lend('dictated', {})
        for ask in (ours.prepare_keys, lambda: ours.press('shift+Insert')):
            with self.assertRaises(KeyboardFailed):
                ask()
        self.assertEqual((self.server.paste(), self.server.connections), (b'dictated', 1))
        self.assertEqual(self.server.keys, [])

    def test_without_the_protocol_it_is_unsupported(self):
        ours = self.fake(interfaces=(DATA_CONTROL,))
        with self.assertRaises(Unsupported):
            ours.prepare_keys()

    def test_a_chord_is_never_sent_twice(self):
        ours = self.fake()
        ours.prepare_keys()
        self.server.hang_up()
        with self.assertRaises(Exception):
            ours.press('shift+Insert')
        self.assertEqual(self.server.keys, [])
        ours.prepare_keys()             # over a new connection, it works again
        ours.press('shift+Insert')
        self.assertEqual((self.server.keys, self.server.connections), (CHORD, 2))


class TheConnection(WaylandCase):
    def test_without_the_protocol_it_is_unsupported_and_asked_once(self):
        ours = self.fake(interfaces=())
        for ask in (ours.read_selections, lambda: ours.lend('x', {})):
            with self.assertRaises(Unsupported):
                ask()
        self.assertEqual(self.server.connections, 1)

    def test_without_a_compositor_it_raises_quickly(self):
        ours = Compositor('/nonexistent/wayland-0')
        self.addCleanup(ours.close)
        with self.assertRaises(OSError):
            ours.lend('x', {})

    def test_a_lost_connection_is_opened_again(self):
        ours = self.fake()
        ours.lend('one', {})
        self.server.hang_up()
        ours.lend('two', {})
        self.assertEqual((self.server.paste(), self.server.connections), (b'two', 2))

    def test_a_request_the_compositor_refuses_is_made_twice_and_then_raised(self):
        ours = self.fake()
        with self.assertRaises((wire.ProtocolError, OSError)):
            ours.twice(lambda desk: (desk.client.send(1, 99), desk.client.sync()))
        self.assertEqual(self.server.connections, 2)

    def test_a_compositor_that_hangs_costs_its_limit_twice(self):
        with mock.patch.object(wire, 'ANSWER_TIMEOUT_S', 0.05):
            ours = self.fake(answers=False)
            with self.assertRaises(TimeoutError):
                ours.lend('x', {})

    def test_a_request_nobody_waits_for_any_more_is_not_carried_out(self):
        ours = self.fake()
        ours.lend('first', {})
        connection = ours.open()
        held, gate, done = compositor.threading.Event(), compositor.threading.Event(), []

        def hold():
            # call(), not once(): this thread may read the short limit below when it is held up,
            # and once() would then close the connection
            try:
                connection.call(lambda desk: (held.set(), gate.wait(30)))
            except TimeoutError:
                pass
        holder = compositor.threading.Thread(target=hold, daemon=True)
        self.addCleanup(gate.set)
        with mock.patch.object(compositor, 'CALL_TIMEOUT_S', 20):
            holder.start()
            assert_within(self, held.is_set, "the connection's thread is held")
            with mock.patch.object(compositor, 'CALL_TIMEOUT_S', 0.05), \
                    self.assertRaises(TimeoutError):
                connection.call(lambda desk: done.append('too late'))
            gate.set()
            holder.join(20)
            connection.call(lambda desk: done.append('next'))
        self.assertEqual(done, ['next'])

    def test_no_module_of_the_package_needs_qt_or_a_display(self):
        code = ('import sys; import whisperwriter.wayland.compositor; '
                "print([m for m in sys.modules if m.split('.')[0] in ('PySide6', 'pynput', 'Xlib')])")
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60,
                              env={'PATH': '/usr/bin:/bin', 'PYTHONPATH': os.path.join(REPO, 'src')})
        self.assertEqual((done.stdout.strip(), done.stderr), ('[]', ''))


if __name__ == '__main__':
    unittest.main()
