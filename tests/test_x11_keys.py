# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#353: x11_keys.py deletes one character at a time and stops when the user does anything. On an X server of its
own (Xvfb), never the user's display. The user is a second client with XTEST, and the text field is a window of a
third one, which gets the keys as any program does.

Run:  python -m unittest tests.test_x11_keys -v      (needs Xvfb)
"""
import os
import signal
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import subprocess
import textwrap
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'src'))

from wait_support import assert_within  # noqa: E402
from whispernib import input_simulation, x11_keys  # noqa: E402

BACKSPACE, ANSWER_S = x11_keys.BACKSPACE, 0.5


@unittest.skipUnless(sys.platform.startswith('linux'), 'X11')
class OnAnXServer(unittest.TestCase):
    def setUp(self):
        # not a skip: nobody would notice that this is not tested any more
        self.assertTrue(shutil.which('Xvfb'), 'these tests need Xvfb')
        read_end, write_end = os.pipe()
        self.server = subprocess.Popen(
            ['Xvfb', '-displayfd', str(write_end), '-screen', '0', '200x200x24', '-nolisten', 'tcp', '-noreset'],
            pass_fds=[write_end], stderr=subprocess.DEVNULL)
        self.addCleanup(self.server.wait)
        self.addCleanup(self.server.kill)
        os.close(write_end)
        with open(read_end) as pipe:
            number = pipe.readline().strip()
        self.assertTrue(number, 'Xvfb did not start')
        patch = mock.patch.dict(os.environ, {'DISPLAY': f':{number}', 'XAUTHORITY': os.devnull})
        patch.start()
        self.addCleanup(patch.stop)

        from Xlib import X, Xatom, display
        from Xlib.ext import xtest
        self.X, self.Xatom, self.xtest = X, Xatom, xtest
        self.field, self.user = display.Display(), display.Display()
        for client in (self.field, self.user):
            self.addCleanup(client.display.socket.close)        # (the server may be gone by then)
        self.root = self.field.screen().root
        self.window = self.root.create_window(0, 0, 100, 100, 0, X.CopyFromParent,
                                              event_mask=X.KeyPressMask | X.StructureNotifyMask)
        self.window.map()
        while self.field.next_event().type != X.MapNotify:
            pass
        self.window.set_input_focus(X.RevertToParent, X.CurrentTime)
        self.in_front(self.window.id)
        self.sent = []

    def in_front(self, number):
        """What a window manager would say."""
        self.root.change_property(self.field.intern_atom('_NET_ACTIVE_WINDOW'), self.Xatom.WINDOW, 32, [number])
        self.field.sync()

    def key(self, keysym, press=True, release=True):
        code = self.user.keysym_to_keycode(keysym)
        for kind, wanted in ((self.X.KeyPress, press), (self.X.KeyRelease, release)):
            if wanted:
                self.xtest.fake_input(self.user, kind, code)
        self.user.sync()                # (the server has it now)

    def select_all(self):
        self.key(0xFFE3, release=False)         # Control_L
        self.key(ord('a'))
        self.key(0xFFE3, press=False)

    def button(self, number):
        for kind in (self.X.ButtonPress, self.X.ButtonRelease):
            self.xtest.fake_input(self.user, kind, number)
        self.user.sync()

    def delete(self, count=10, after=(0, None), may_go_on=lambda: True):
        """`after`: (n, what happens after the n-th BackSpace)."""
        def sent(number):
            self.sent.append(number)
            if number == after[0]:
                after[1]()
        return x11_keys.backspaces(count, str(self.window.id), may_go_on, sent, lambda _left: 0.002, ANSWER_S)

    def typed(self):
        """The keysyms that came to the text field."""
        self.field.sync()
        found = []
        while self.field.pending_events():
            event = self.field.next_event()
            if event.type == self.X.MappingNotify:
                self.field.refresh_keyboard_mapping(event)
            elif event.type == self.X.KeyPress:
                found.append(self.field.keycode_to_keysym(event.detail, 0))
        return found


class Deleting(OnAnXServer):
    def test_every_backspace_arrives(self):
        self.assertIsNone(self.delete(25))
        self.assertEqual((self.typed(), self.sent), ([BACKSPACE] * 25, list(range(1, 26))))

    def test_ctrl_a_ends_it_before_the_next_backspace(self):
        # both keys are up again when we look
        self.assertEqual(self.delete(after=(4, self.select_all)), x11_keys.USER)
        self.assertEqual((self.typed().count(BACKSPACE), self.sent), (4, [1, 2, 3, 4]))

    def test_a_click_ends_it_and_the_wheel_does_not(self):
        self.assertEqual(self.delete(after=(4, lambda: self.button(1))), x11_keys.USER)
        self.assertEqual(self.sent, [1, 2, 3, 4])
        self.sent.clear()
        self.assertIsNone(self.delete(after=(4, lambda: self.button(5))))
        self.assertEqual(len(self.sent), 10)

    def test_a_modifier_that_is_held_from_before(self):
        # xdotool lifted it, and pressed it again after the key
        for keysym in (0xFFE3, 0xFFE9, 0xFFEB, 0xFE03):         # Ctrl, Alt, Super, AltGr
            with self.subTest(hex(keysym)):
                self.assertTrue(self.user.keysym_to_keycode(keysym), 'control: the keyboard has it')
                self.key(keysym, release=False)
                self.assertEqual(self.delete(), x11_keys.USER)
                self.key(keysym, press=False)
                self.assertNotIn(BACKSPACE, self.typed())
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.delete(), 'and once all are up')

    def test_shift_that_is_still_down_from_shift_enter_changes_nothing(self):
        self.key(0xFFE1, release=False)
        self.typed()
        self.assertIsNone(self.delete())
        self.assertEqual(self.typed(), [BACKSPACE] * 10)
        self.key(0xFFE1, press=False)

    def test_another_window_or_none(self):
        self.assertEqual(self.delete(after=(3, lambda: self.in_front(1))), x11_keys.OTHER_WINDOW)
        self.assertEqual(self.sent, [1, 2, 3])
        self.root.delete_property(self.field.intern_atom('_NET_ACTIVE_WINDOW'))
        self.field.sync()
        self.assertEqual(self.delete(), x11_keys.OTHER_WINDOW)

    def test_who_calls_may_end_it(self):
        self.assertEqual(self.delete(may_go_on=lambda: len(self.sent) < 5), x11_keys.USER)
        self.assertEqual(self.typed(), [BACKSPACE] * 5)


class WhatIsWaitedForBefore(OnAnXServer):
    """Shift+Enter has just been pressed, and its keys may still be down (12-29: the deletion waited for Shift)."""

    SHIFT, RETURN, KP_ENTER = 0xFFE1, 0xFF0D, 0xFF8D

    def down(self, keysym):
        self.key(keysym, release=False)
        self.addCleanup(self.key, keysym, press=False)

    def test_not_for_shift(self):
        self.down(self.SHIFT)
        self.assertTrue(input_simulation.held_modifier_keycodes(), 'control: the paste key waits for it')
        self.assertEqual(x11_keys.keys_in_the_way(), set())

    def test_for_enter_which_the_server_would_repeat_in_the_target(self):
        for keysym in (self.RETURN, self.KP_ENTER):
            with self.subTest(hex(keysym)):
                self.key(keysym, release=False)
                self.assertEqual(x11_keys.keys_in_the_way(), {self.user.keysym_to_keycode(keysym)})
                self.key(keysym, press=False)
                self.assertEqual(x11_keys.keys_in_the_way(), set())

    def test_for_what_makes_another_command_of_backspace(self):
        for keysym in (0xFFE3, 0xFFE9, 0xFFEB, 0xFE03):         # Ctrl, Alt, Super, AltGr
            with self.subTest(hex(keysym)):
                self.key(keysym, release=False)
                self.assertTrue(x11_keys.keys_in_the_way())
                self.key(keysym, press=False)

    def test_for_shift_where_backspace_is_another_key_with_it(self):
        code = self.user.keysym_to_keycode(BACKSPACE)
        self.user.change_keyboard_mapping(code, [(BACKSPACE, 0xFFFF)])
        self.user.sync()
        self.down(self.SHIFT)
        self.assertTrue(x11_keys.keys_in_the_way())

    def test_no_server_is_no_wait(self):
        with mock.patch.dict(os.environ, {'DISPLAY': ':4711'}):
            self.assertEqual(x11_keys.keys_in_the_way(), set())


class TheKeyboard(OnAnXServer):
    def layout(self, **codes):
        """Give these keys (by the letter that they are now) another keysym, on every level."""
        width = len(self.user.get_keyboard_mapping(38, 1)[0])
        for letter, keysym in codes.items():
            code = 22 if letter == 'backspace' else self.user.keysym_to_keycode(ord(letter))
            self.user.change_keyboard_mapping(code, [[keysym] * width])
        self.user.sync()

    def test_backspace_on_another_key(self):
        self.assertEqual(self.user.keysym_to_keycode(BACKSPACE), 22, 'control: the usual one')
        self.layout(backspace=ord('q'), j=BACKSPACE)
        self.assertIsNone(self.delete(3))
        self.assertEqual(self.typed(), [BACKSPACE] * 3)

    def test_a_keyboard_without_it(self):
        self.layout(backspace=ord('q'))
        with self.assertRaises(x11_keys.Failed) as caught:
            self.delete()
        self.assertEqual((self.typed(), caught.exception.sent), ([], 0))

    def test_one_that_has_it_with_shift_only(self):
        self.user.change_keyboard_mapping(22, [[ord('q'), BACKSPACE] * 2])      # pressed alone it is a q
        self.user.sync()
        with self.assertRaises(x11_keys.Failed):
            self.delete()
        self.assertEqual(self.typed(), [])


    def test_one_that_is_another_key_with_shift(self):
        self.user.change_keyboard_mapping(22, [[BACKSPACE, ord('q')] * 2])
        self.user.sync()
        self.key(0xFFE1, release=False)
        self.assertEqual(self.delete(), x11_keys.USER)
        self.key(0xFFE1, press=False)
        self.assertIsNone(self.delete(3))


class TheServer(OnAnXServer):
    def test_it_goes_away_in_the_middle(self):
        def gone():
            self.server.kill()
            self.server.wait()
        with self.assertRaises(x11_keys.Failed) as caught:
            self.delete(after=(3, gone))
        self.assertEqual((caught.exception.sent, self.sent), (3, [1, 2, 3]))

    def test_it_stands_still(self):
        # (not under tests/stall_helper.py: that wakes every process up again, the server too)
        self.addCleanup(self.server.send_signal, signal.SIGCONT)
        begun = time.monotonic()
        with self.assertRaises(x11_keys.Failed) as caught:
            self.delete(after=(3, lambda: self.server.send_signal(signal.SIGSTOP)))
        self.assertGreaterEqual(time.monotonic() - begun, ANSWER_S)
        self.assertEqual(caught.exception.sent, 3)
        self.goes_on(3)

    def test_it_stands_still_after_the_last_key(self):
        self.addCleanup(self.server.send_signal, signal.SIGCONT)
        self.assertIsNone(self.delete(3, after=(3, lambda: self.server.send_signal(signal.SIGSTOP))))
        self.goes_on(3)

    def test_the_program_ends_meanwhile(self):
        """The server stands still, and the program ends for good (os._exit) before it goes on."""
        self.addCleanup(self.server.send_signal, signal.SIGCONT)
        program = textwrap.dedent('''
            import os, signal, sys, threading, time
            from whispernib import x11_keys
            window, server, how = sys.argv[1], int(sys.argv[2]), sys.argv[3]
            stopped = threading.Event()
            def sent(number):
                if number == 3:
                    os.kill(server, signal.SIGSTOP)
                    stopped.set()
            def delete():
                try:
                    x11_keys.backspaces(10, window, lambda: True, sent, lambda _left: 0.002, 0.5)
                except x11_keys.Failed:
                    pass
            threading.Thread(target=delete, daemon=True).start()
            stopped.wait()
            if how == 'later':          # nobody waits for an answer any more
                time.sleep(0.8)
            x11_keys.leave(0.3)
            os._exit(0)
        ''')
        env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(HERE), 'src'))
        for how in ('at once', 'later'):
            with self.subTest(how):
                self.typed()
                subprocess.run([sys.executable, '-c', program, str(self.window.id), str(self.server.pid), how],
                               env=env, check=True, timeout=60)
                self.server.send_signal(signal.SIGCONT)
                assert_within(self, lambda: not self.is_down(), 'BackSpace is up again')
                self.typed()
                time.sleep(1)
                self.assertEqual(self.typed(), [], 'nothing is repeated')

    def goes_on(self, wanted):
        """The server has read what we sent before it stood still. #404: it found our connection closed, and
        dropped the release of the last key: BackSpace was down, and repeated without an end."""
        self.server.send_signal(signal.SIGCONT)
        found = []
        assert_within(self, lambda: found.extend(self.typed()) or len(found) >= wanted, 'the keys that were sent')
        assert_within(self, lambda: not self.is_down(), 'BackSpace is up again')
        self.nobody_is_left()
        time.sleep(1)                   # (test_a_key_that_stays_down_is_repeated is the control)
        self.assertEqual(found + self.typed(), [BACKSPACE] * wanted, 'and nothing comes later')

    def is_down(self):
        code = self.user.keysym_to_keycode(BACKSPACE)
        return bool(self.user.query_keymap()[code // 8] >> code % 8 & 1)

    def test_a_key_that_stays_down_is_repeated(self):
        self.key(BACKSPACE, release=False)
        time.sleep(1)
        self.assertGreater(len(self.typed()), 3)
        self.assertTrue(self.is_down())
        self.key(BACKSPACE, press=False)

    def nobody_is_left(self):
        assert_within(self, lambda: not any(t.name == 'x11-keys' for t in threading.enumerate()),
                      'the end of the thread that has the connection')

    def test_nobody_is_left_behind(self):
        self.delete(2)
        self.nobody_is_left()

    def test_no_server(self):
        with mock.patch.dict(os.environ, {'DISPLAY': ':65000'}):
            with self.assertRaises(x11_keys.Failed) as caught:
                self.delete()
        self.assertEqual((caught.exception.sent, self.sent), (0, []))


class ThePasteKey(OnAnXServer):
    """xdotool presses Ctrl + V. Ended while the server stood still, it left Ctrl or V down (#405)."""

    def test_the_server_stands_still(self):
        self.addCleanup(self.server.send_signal, signal.SIGCONT)
        real, started = subprocess.run, []

        def run(command, **named):
            if command[:2] == ['xdotool', 'key']:
                started.append(command)
                # xdotool needs some ms to connect: from then on the server stands still, each time a bit later
                threading.Timer(0.004 + 0.001 * len(started), self.server.send_signal, (signal.SIGSTOP,)).start()
            return real(command, **named)
        inside = 0
        for _ in range(25):
            started_before = len(started)
            with mock.patch.object(input_simulation.subprocess, 'run', run), \
                    mock.patch.object(input_simulation, '_KEY_TIMEOUT_S', 0.3):
                if input_simulation._press_with_xdotool('ctrl+v'):
                    time.sleep(0.05)        # (it was through before the server stopped)
                else:
                    inside += 1
                    self.assertFalse(input_simulation._press_with_xdotool('ctrl+v'), 'while the first one waits')
                    self.assertEqual(len(started), started_before + 1, 'no second one')
            self.server.send_signal(signal.SIGCONT)
            self.assertTrue(input_simulation._xdotool_is_through(20))
            self.assertFalse(any(self.user.query_keymap()), 'no key is down')
        self.assertGreater(inside, 5, 'the control: the server stopped while xdotool was at work')

    def test_it_does_not_come_later_into_another_window(self):
        """What xdotool had not sent when it was ended never comes: 9 of 30 times it went into the window that the
        user had clicked meanwhile."""
        self.addCleanup(self.server.send_signal, signal.SIGCONT)
        real, ended = subprocess.run, threading.Event()

        def run(command, **named):
            if command[:2] != ['xdotool', 'key']:
                return real(command, **named)
            self.server.send_signal(signal.SIGSTOP)         # it cannot even connect
            try:
                return real(command, **named)
            finally:
                ended.set()
        with mock.patch.object(input_simulation.subprocess, 'run', run), \
                mock.patch.object(input_simulation, '_KEY_TIMEOUT_S', 0.3):
            self.assertFalse(input_simulation._press_with_xdotool('ctrl+v'))
            # xdotool's own limit began a moment later, when it had started: until then it is there, and types
            # when the server goes on (5 of 150 times, 85 of 150 on a busy computer)
            self.assertTrue(ended.wait(20))
            self.server.send_signal(signal.SIGCONT)
            self.assertTrue(input_simulation._xdotool_is_through(20))
        self.assertEqual(self.typed(), [])
        self.assertTrue(input_simulation._press_with_xdotool('ctrl+v'), 'the control')
        self.assertIn(ord('v'), self.typed())


class ThePasteKeyThatWasEnded(unittest.TestCase):
    """The keys are lifted before the wait for the paste key is over: that is no paste (#405)."""

    def press(self, *ends):
        """What _press_with_xdotool('ctrl+v') says when its xdotools end so, one after the other."""
        run = mock.Mock(side_effect=ends)
        with mock.patch.object(input_simulation.subprocess, 'run', run), \
                mock.patch.object(input_simulation._x11_clipboard, 'last', return_value=None):
            pasted = input_simulation._press_with_xdotool('ctrl+v')
        self.assertEqual(run.call_count, len(ends))
        return pasted

    def test_lifting_the_keys_is_no_paste(self):
        done = subprocess.CompletedProcess([], 0)
        self.assertIs(self.press(subprocess.TimeoutExpired('xdotool', 10), done), False)
        self.assertIs(self.press(done), True, 'the control')


class TypingAtTheEnd(unittest.TestCase):
    """The program ends while a text is typed key by key: the key that is down goes up first."""

    def test_no_key_stays_down(self):
        events, is_down, go_on = [], threading.Event(), threading.Event()

        class Keyboard:
            def press(self, char):
                events.append(('down', char))
                is_down.set()
                go_on.wait(10)

            def release(self, char):
                events.append(('up', char))
        simulator = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
        simulator.keyboard, simulator.dotool_process, simulator._replacer = Keyboard(), None, None
        simulator._route = mock.Mock()
        typing = threading.Thread(target=simulator._type_with_pynput, args=('abc', 0.001, None), daemon=True)
        typing.start()
        self.assertTrue(is_down.wait(10))
        threading.Timer(0.1, go_on.set).start()
        simulator.cleanup()
        events.append('the program ends')
        typing.join(10)
        self.assertEqual(events, [('down', 'a'), ('up', 'a'), 'the program ends'])


if __name__ == '__main__':
    unittest.main()
