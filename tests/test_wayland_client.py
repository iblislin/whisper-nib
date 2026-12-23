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
                ours.set_text('貼上 one')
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
                ours.set_text('新的')
                self.assertEqual([self.server.paste(which).decode() for which in ('clipboard', 'primary')],
                                 ['新的', '新的'])
                ours.restore(old)
                self.assertEqual([self.server.paste(which).decode() for which in ('clipboard', 'primary')],
                                 ['舊的', 'marked'])
                self.assertEqual((self.server.connections, self.server.faults), (1, []))

    def test_our_own_text_is_not_asked_for_and_still_put_back_after_the_next_paste(self):
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('舊的'))
        for _ in range(3):              # three dictations: the second one finds our restored copy
            old = ours.read_selections()
            ours.set_text('新的')
            ours.restore(old)
        self.assertEqual(self.server.paste().decode(), '舊的')
        self.assertEqual(len(self.server.asked), 1)

    def test_what_the_user_copies_meanwhile_is_left_alone(self):
        ours = self.fake()
        self.server.user_copies('clipboard', text_content('old'))
        self.server.user_copies('primary', text_content('marked'))
        old = ours.read_selections()
        ours.set_text('dictated')
        self.server.user_copies('clipboard', text_content('newer'))
        ours.restore(old)
        self.assertEqual((self.server.paste(), self.server.paste('primary')), (b'newer', b'marked'))

    def test_copied_files_formatting_and_a_password_mark_come_back_too(self):
        ours = self.fake()
        copied = {'text/plain': b'secret', 'text/html': b'<b>x</b>', 'image/png': b'PNG',
                  'x-kde-passwordManagerHint': b'secret'}
        self.server.user_copies('clipboard', copied)
        self.server.user_copies('primary', {'text/uri-list': b'file:///x'})
        old = ours.read_selections()
        ours.set_text('dictated')
        self.assertEqual(self.server.paste(name='x-kde-passwordManagerHint'), b'')
        ours.restore(old)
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
        ours.set_text('dictated')
        ours.restore(old)
        self.assertEqual(self.server.paste(), b'dictated')

    def test_an_empty_clipboard_is_nothing_to_put_back(self):
        ours = self.fake()
        old = ours.read_selections()
        self.assertEqual(old, {'clipboard': None, 'primary': None})
        ours.set_text('dictated')
        ours.restore(old)
        self.assertEqual(self.server.paste(), b'dictated')

    def test_a_text_larger_than_a_pipe_arrives_whole(self):
        self.fake().set_text('字' * 100_000)
        self.assertEqual(self.server.paste().decode(), '字' * 100_000)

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
            ours.set_text('dictated')
            ours.restore(old)
        ids, contents, offers = ours.once(lambda desk: (
            desk.client.last_id, len(desk.clipboard.contents), len(desk.clipboard.offers)))
        self.assertLess(ids, 30)
        self.assertEqual((contents, offers), (2, 2))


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
        ours.set_text('dictated')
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
        for ask in (ours.read_selections, lambda: ours.set_text('x')):
            with self.assertRaises(Unsupported):
                ask()
        self.assertEqual(self.server.connections, 1)

    def test_without_a_compositor_it_raises_quickly(self):
        ours = Compositor('/nonexistent/wayland-0')
        self.addCleanup(ours.close)
        with self.assertRaises(OSError):
            ours.set_text('x')

    def test_a_lost_connection_is_opened_again(self):
        ours = self.fake()
        ours.set_text('one')
        self.server.hang_up()
        ours.set_text('two')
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
                ours.set_text('x')

    def test_a_request_nobody_waits_for_any_more_is_not_carried_out(self):
        ours = self.fake()
        ours.set_text('first')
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
