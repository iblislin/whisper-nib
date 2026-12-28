# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#141, #142: no key is sent to a lock screen, nor, in a Wayland session, into a window of our own or
to replace a paste whose window cannot be checked. The text goes to the clipboard and the user is
told.

Everything below the rule is faked: logind (a small D-Bus server on a private socket), xdotool, the
clipboard, the focus. The real desktops are checked with tools/wayland-probe/safe_paste.py.

Run:  python tools/run_tests_parallel.py --modules test_safe_paste
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import MethodType, SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import error_log, main, session_lock, simulate, update_blockers  # noqa: E402
from whispernib import input_simulation as sim_mod  # noqa: E402
from whispernib.input_simulation import (InputSimulator, PasteNotSent, ReplaceRequest,  # noqa: E402
                                            TargetWindowGone)
from whispernib.wayland import data_control  # noqa: E402
from whispernib.wayland.compositor import Unsupported  # noqa: E402
from whispernib.key_listener import PynputBackend  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from wait_support import assert_within, sleep_pump, wait_out_timers  # noqa: E402
from fake_windows_clipboard import RecordingClipboard  # noqa: E402
import fake_x11_keys  # noqa: E402
from fake_loan import FakeLoan, no_threads  # noqa: E402
from fake_x11_clipboard import NoX11Clipboard  # noqa: E402
import test_correction_popup  # noqa: E402

LINUX = unittest.skipUnless(sys.platform == 'linux', 'logind is Linux')
OWN, DISPLAY = '/org/freedesktop/login1/session/auto', '/org/freedesktop/login1/session/_32'
PASTE = ['xdotool', 'key', '--clearmodifiers', 'ctrl+v']
WAYLAND_PASTE = ['xdotool', 'key', '--clearmodifiers', 'shift+Insert']


# -- is the screen locked? ---------------------------------------------------------------------

class FakeSystemBus:
    """A system bus with a logind on it. `sessions`: object path -> the properties it answers
    with. `silent_after`: stop answering after that many replies (a bus that hangs)."""

    def __init__(self, test, sessions, silent_after=None):
        self.sessions, self.silent_after, self.asked = sessions, silent_after, []
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, 'bus')
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen()
        thread = threading.Thread(target=self.serve, daemon=True)
        thread.start()
        test.addCleanup(thread.join, 10)
        test.addCleanup(self.server.close)
        test.addCleanup(self.server.shutdown, socket.SHUT_RDWR)
        patcher = mock.patch.dict(os.environ, {'DBUS_SYSTEM_BUS_ADDRESS': f'unix:path={path}'})
        patcher.start()
        test.addCleanup(patcher.stop)

    def serve(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            with client, contextlib.suppress(OSError):
                self.talk(client)

    def talk(self, client):
        from jeepney import HeaderFields, Parser, new_method_return
        stream = client.makefile('rb')
        self_read = stream.readline()               # NUL, AUTH EXTERNAL ...
        assert b'AUTH EXTERNAL' in self_read, self_read
        client.sendall(b'OK 0123456789abcdef0123456789abcdef\r\n')
        assert stream.readline() == b'BEGIN\r\n'
        parser, replies = Parser(), 0
        while data := stream.read1(4096):
            parser.add_data(data)
            while (message := parser.get_next_message()) is not None:
                if self.silent_after is not None and replies >= self.silent_after:
                    continue
                replies += 1
                path = message.header.fields[HeaderFields.path]
                if message.header.fields[HeaderFields.member] == 'Hello':
                    reply = new_method_return(message, 's', (':1.1',))
                else:
                    self.asked.append(path)
                    reply = new_method_return(message, 'a{sv}', (self.sessions[path],))
                client.sendall(reply.serialise(serial=replies))


def session(kind, locked):
    return {'Type': ('s', kind), 'LockedHint': ('b', locked)}


class LogindOnly(unittest.TestCase):
    """No locker's window on the (real) X server, and no question left over from another test."""

    def setUp(self):
        self.x11 = mock.Mock(return_value=False)
        for name, value in (('_ask_x11_windows', self.x11), ('_ask_wayland_lockers', lambda: False)):
            patcher = mock.patch.object(session_lock, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(setattr, session_lock, '_question', None)
        session_lock._question = None


@LINUX
class TheLockedHint(LogindOnly):
    def test_the_hint_of_the_session_we_run_in(self):
        for locked in (True, False):
            bus = FakeSystemBus(self, {OWN: session('wayland', locked)})
            self.assertIs(session_lock.is_locked(), locked)
            self.assertEqual(bus.asked, [OWN])

    def test_a_program_started_over_ssh_asks_for_the_display_session(self):
        bus = FakeSystemBus(self, {
            OWN: session('tty', False),
            '/org/freedesktop/login1/user/self': {'Display': ('(so)', ('2', DISPLAY))},
            DISPLAY: session('x11', True)})
        self.assertIs(session_lock.is_locked(), True)
        self.assertEqual(bus.asked[-1], DISPLAY)

    def test_no_display_session_leaves_the_own_one(self):
        FakeSystemBus(self, {
            OWN: session('tty', False),
            '/org/freedesktop/login1/user/self': {'Display': ('(so)', ('', '/'))}})
        self.assertIs(session_lock.is_locked(), False)

    def test_a_bus_that_never_greets_or_never_answers_is_unknown_and_its_thread_ends(self):
        for answers in (0, 1):      # not even Hello; Hello and then nothing
            with self.subTest(answers=answers):
                FakeSystemBus(self, {OWN: session('wayland', True)}, silent_after=answers)
                self.assertIsNone(session_lock.is_locked())
                self.assertTrue(session_lock._question.done.wait(10))


@LINUX
class BothQuestions(LogindOnly):
    """logind and the windows of the X server, together."""

    def ask(self, windows, logind, wayland=False):
        def answer(value):
            def ask():
                if isinstance(value, Exception):
                    raise value
                return value
            return mock.Mock(side_effect=ask)
        self.x11.side_effect = answer(windows).side_effect
        self.logind = answer(logind)
        with mock.patch.object(session_lock, '_ask_logind', self.logind), \
                mock.patch.object(session_lock.wayland_session, 'is_wayland', lambda: wayland):
            return session_lock.is_locked()

    def test_either_yes_is_a_yes(self):
        for windows, logind, locked in ((True, False, True), (False, True, True),
                                        (False, False, False), (OSError(), True, True),
                                        (True, OSError(), True), (OSError(), False, None),
                                        (False, OSError(), None), (OSError(), OSError(), None)):
            with self.subTest(windows=windows, logind=logind):
                self.assertIs(self.ask(windows, logind), locked)

    def test_a_locker_is_seen_while_logind_hangs(self):
        self.assertIs(self.ask(True, False), True)
        self.logind.assert_not_called()

    def test_a_wayland_session_does_not_ask_xwayland(self):
        for locker in (False, True):
            with mock.patch.object(session_lock, '_ask_wayland_lockers', lambda: locker):
                self.assertIs(self.ask(True, False, wayland=True), locker)
            self.x11.assert_not_called()


@LINUX
class TheLockersProcess(unittest.TestCase):
    """_ask_wayland_lockers() over a sketch of /proc."""

    def ask(self, *processes, ours='wayland-1', uid=None):
        with tempfile.TemporaryDirectory() as proc:
            for number, (name, variables) in enumerate(processes, 1):
                os.makedirs(os.path.join(proc, str(number)))
                for file, data in (('comm', name + b'\n'), ('environ', variables)):
                    if data is not None:
                        with open(os.path.join(proc, str(number), file), 'wb') as f:
                            f.write(data)
            os.makedirs(os.path.join(proc, 'sys'))
            os.makedirs(os.path.join(proc, '99'))       # it ended before we looked
            with mock.patch.object(session_lock, '_PROC', proc), \
                    mock.patch.object(session_lock.os, 'getuid', lambda: os.stat(proc).st_uid if uid is None else uid), \
                    mock.patch.dict(os.environ, {'WAYLAND_DISPLAY': ours}):
                return session_lock._ask_wayland_lockers()

    HERE, THERE = b'A=1\0WAYLAND_DISPLAY=wayland-1\0', b'WAYLAND_DISPLAY=wayland-2\0'

    def test_a_known_locker_on_our_compositor(self):
        for name in (b'swaylock', b'hyprlock'):
            self.assertIs(self.ask((b'sway', self.HERE), (name, self.HERE)), True)
        self.assertIs(self.ask((b'swaylock', self.HERE), ours=''), True)      # we were not told which

    def test_anything_else_is_no_sign(self):
        for process in ((b'swayidle', self.HERE),       # it waits; it does not lock
                        (b'swaylock', self.THERE),      # another session of this user
                        (b'swaylock', b''),             # ended and not collected yet
                        (b'swaylock', None)):
            self.assertIs(self.ask(process), False, process)
        self.assertIs(self.ask((b'swaylock', self.HERE), uid=1), False)       # another user's


@LINUX
class TheLockersWindow(unittest.TestCase):
    """_ask_x11_windows() on a faked X server with two monitors, one upright beside the other (as
    on the maintainer's desk: the root has corners that no monitor shows)."""
    LEFT, RIGHT, ROOT = (0, 1120, 2560, 1440), (2560, 0, 1440, 2560), (0, 0, 4000, 2560)

    def window(self, at, name, override=True, shown=True, gone=False):
        from Xlib.error import BadWindow
        dead = BadWindow.__new__(BadWindow)

        def reply():
            if gone:
                raise dead
        wm_class = mock.Mock(return_value=name and (name.lower(), name))
        return SimpleNamespace(
            display=None, get_wm_class=wm_class, map_state=2 if shown else 0,
            override_redirect=override, reply=reply,
            **dict(zip(('x', 'y', 'width', 'height'), at)))

    def locked(self, *windows_topmost_first, monitors=None):
        from Xlib.protocol import request
        root = mock.Mock()
        root.query_tree.return_value.children = list(windows_topmost_first)[::-1]
        root.xrandr_get_monitors.return_value.monitors = [
            SimpleNamespace(x=x, y=y, width_in_pixels=w, height_in_pixels=h)
            for x, y, w, h in (monitors if monitors is not None else (self.LEFT, self.RIGHT))]
        self.display = mock.Mock()
        self.display.screen.return_value.root = root
        with mock.patch('Xlib.display.Display', return_value=self.display), \
                mock.patch.object(request, 'GetWindowAttributes',
                                  lambda display, defer, window: window), \
                mock.patch.object(request, 'GetGeometry', lambda display, defer, drawable: drawable):
            return session_lock._ask_x11_windows()

    def test_each_known_locker_over_the_whole_screen(self):
        for name in ('i3lock', 'XScreenSaver', 'xsecurelock', 'xlock'):
            self.assertIs(self.locked(self.window(self.ROOT, name)), True, name)
        self.display.close.assert_called_once_with()

    def test_one_window_for_each_monitor(self):
        left, right = (self.window(at, 'XScreenSaver') for at in (self.LEFT, self.RIGHT))
        self.assertIs(self.locked(left, right), True)
        self.assertIs(self.locked(left), False)

    def test_under_other_windows_the_locker_is_still_found(self):
        self.assertIs(self.locked(
            self.window((10, 10, 300, 80), 'Dunst'), self.window((0, 0, 1, 1), None, gone=True),
            self.window(self.ROOT, 'picom'), self.window(self.ROOT, 'i3lock'),
            self.window(self.LEFT, 'XTerm', override=False)), True)

    def test_a_full_screen_program_is_no_locker(self):
        self.assertIs(self.locked(self.window(self.ROOT, 'mpv'),
                                  self.window(self.ROOT, None)), False)

    def test_a_lockers_window_that_locks_nothing(self):
        for what in ({'at': (0, 0, 100, 100)}, {'shown': False}, {'override': False}, {'gone': True}):
            with self.subTest(**what):
                self.assertIs(self.locked(self.window(
                    **{'at': self.ROOT, 'name': 'i3lock'} | what)), False)

    def test_only_a_window_that_covers_a_monitor_is_asked_for_its_class(self):
        small = self.window((10, 10, 300, 80), 'Dunst')
        self.locked(small)
        small.get_wm_class.assert_not_called()

    def test_no_monitor_is_no_answer(self):
        with self.assertRaises(RuntimeError):
            self.locked(self.window(self.ROOT, 'i3lock'), monitors=())
        self.display.close.assert_called_once_with()


class NoAnswer(LogindOnly):
    @LINUX
    def test_no_bus_is_unknown(self):
        # (the sandbox's bus address leads nowhere)
        self.assertIsNone(session_lock.is_locked())

    @LINUX
    def test_a_logind_that_hangs_keeps_nobody_waiting_and_collects_no_threads(self):
        go_on, asked = threading.Event(), []

        def hang():
            asked.append(1)
            go_on.wait(60)
            return True
        with mock.patch.object(session_lock, '_ask_logind', hang):
            for _ in range(3):
                self.assertIsNone(session_lock.is_locked())     # returns while hang() still hangs
                self.assertFalse(go_on.is_set())
            self.assertEqual(len(asked), 1)
            question = session_lock._question
            go_on.set()
            self.assertTrue(question.done.wait(10))
        self.assertEqual(session_lock.TIMEOUT_S, 0.3)

    @LINUX
    def test_a_slow_answer_is_waited_for_by_the_next_question(self):
        go_on = threading.Event()
        with mock.patch.object(session_lock, '_ask_logind', lambda: go_on.wait(60)):
            self.assertIsNone(session_lock.is_locked())
            timer = threading.Timer(0.02, go_on.set)
            timer.start()
            self.addCleanup(timer.join)
            assert_within(self, lambda: session_lock.is_locked() is True, 'the late answer',
                          pump=sleep_pump)

    def test_windows_is_not_asked(self):
        ask = mock.Mock()
        with mock.patch.object(session_lock.sys, 'platform', 'win32'), \
                mock.patch.object(session_lock, '_ask_logind', ask):
            self.assertIsNone(session_lock.is_locked())
        ask.assert_not_called()


# -- the paste ------------------------------------------------------------------------------------

class PasteCase(unittest.TestCase):
    """An InputSimulator on a faked desktop; everything that happens is in `events`, in order.
    `locked` and `own` are the answers still to come; the last one repeats."""
    wayland = False

    def setUp(self):
        self.events, self.locked, self.own = [], [False], [False]
        self.config = {'input_method': 'clipboard', 'writing_key_press_delay': 0.0}

        def answer(name):
            def ask():
                self.events.append(f'{name}?')
                answers = getattr(self, name)
                return answers.pop(0) if len(answers) > 1 else answers[0]
            return ask

        def run(argv, **kwargs):
            self.events.append(list(argv))
            return SimpleNamespace(returncode=0)

        class Desk:
            """The compositor of a Wayland session: its clipboard writes are `copy` events too."""
            open = staticmethod(lambda: None)
            prepare_keys = staticmethod(mock.Mock(side_effect=Unsupported))     # as on KDE
            read_selections = staticmethod(
                lambda which: dict.fromkeys(which, data_control.text_content('OLD')))
            lend = staticmethod(lambda text, kept: self.events.append(('copy', text)) or FakeLoan())
            restore = staticmethod(lambda saved, loan: self.events.append(
                ('copy', saved['clipboard']['UTF8_STRING'].decode())) or ['clipboard'])

        for target, name, value in (
                (sim_mod, 'Compositor', Desk),
                (sim_mod, 'threading', no_threads),
                (session_lock, 'is_locked', answer('locked')),
                (sim_mod, 'own_window_has_focus', answer('own')),
                (sim_mod.wayland_session, 'is_wayland', lambda: self.wayland),
                (sim_mod.subprocess, 'run', run),
                (sim_mod.x11_keys, 'backspaces', fake_x11_keys.keyboard(
                    lambda number: number > 1 or self.events.append(fake_x11_keys.deleted(1)), lambda: '111')),
                (sim_mod, '_xdotool', lambda *a: ''),
                (sim_mod, 'window_class', lambda w: ''),
                (sim_mod, 'active_window_id', lambda: '111'),
                (sim_mod, 'read_clipboard_for_restore', lambda: 'OLD'),
                (sim_mod, 'wait_for_modifiers_released', lambda: True),
                (sim_mod, '_x11_clipboard', NoX11Clipboard()),
                (sim_mod.pyperclip, 'copy', lambda t: self.events.append(('copy', t))),
                (sim_mod.time, 'sleep', lambda s: None),
                (sim_mod.sys, 'platform', 'linux'),
                (ConfigManager, 'get_config_value', lambda *keys: self.config.get(keys[-1])),
                (ConfigManager, 'console_print', lambda m: None)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sim = self.make()

    def make(self, method='clipboard'):
        self.config['input_method'] = method
        with mock.patch.object(sim_mod, 'PynputController'), \
                mock.patch.object(sim_mod.subprocess, 'Popen'):
            sim = InputSimulator()
        sim.target_window_id = '111'
        sim.last_paste.monitor_ok = lambda: True
        return sim

    def runs(self):
        return [e for e in self.events if isinstance(e, list)]

    def copies(self):
        return [e[1] for e in self.events if isinstance(e, tuple)]

    def refused(self, reason, *args, **kwargs):
        with self.assertRaises(PasteNotSent) as caught:
            self.sim.typewrite(*args, **kwargs)
        self.assertEqual(caught.exception.paste_blocked, reason)
        self.assertEqual(self.copies()[-1], args[0])        # and the old clipboard is not put back


class TheLockedScreen(PasteCase):
    def test_locked_from_the_start_touches_only_the_clipboard(self):
        self.locked = [True]
        self.refused('screen-locked', '你好')
        self.assertEqual(self.events, ['locked?', ('copy', '你好')])

    def test_locked_during_the_settle_pause_sends_no_key(self):
        self.locked = [False, True]
        self.refused('screen-locked', '你好')
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.events.count('locked?'), 2)

    def test_the_last_thing_before_the_key_is_the_question(self):
        self.assertTrue(self.sim.typewrite('你好').pasted)
        self.assertEqual(self.events, ['locked?', ('copy', '你好'), 'locked?', PASTE,
                                       ('copy', 'OLD')])

    def test_nobody_knows_goes_on_as_before(self):
        self.locked = [None]
        self.assertTrue(self.sim.typewrite('你好').pasted)
        self.assertEqual(self.runs(), [PASTE])
        self.assertEqual(self.copies(), ['你好', 'OLD'])

    def test_locked_before_the_backspaces_deletes_nothing(self):
        self.sim.typewrite('舊的字')
        self.events.clear()
        self.locked = [False, True]
        self.refused('screen-locked', '新的字', replace=ReplaceRequest(3, lambda: None))
        self.assertEqual(self.runs(), [])
        self.assertTrue(self.sim.last_paste.armed)      # the old text is still there

    def test_locked_after_the_backspaces_does_not_paste_and_forgets_the_old_text(self):
        self.sim.typewrite('舊的字')
        self.events.clear()
        self.locked = [False, False, True]
        self.refused('screen-locked', '新的字', replace=ReplaceRequest(3, lambda: None))
        self.assertEqual([r[-1] for r in self.runs()], ['BackSpace'])
        self.assertFalse(self.sim.last_paste.armed)

    def test_each_run_of_keys_of_a_replace_is_asked_for(self):
        self.sim.typewrite('新的字', replace=ReplaceRequest(3, lambda: None))
        keys = [i for i, e in enumerate(self.events) if isinstance(e, list)]
        self.assertEqual(len(keys), 2)
        self.assertEqual([self.events[i - 1] for i in keys], ['locked?', 'locked?'])

    def test_the_typing_methods_type_nothing(self):
        for method in ('pynput', 'ydotool', 'dotool'):
            with self.subTest(method=method):
                self.sim = self.make(method)
                self.locked = [True]
                self.refused('screen-locked', '你好')
                self.assertEqual(self.runs(), [])
                if method == 'pynput':
                    self.sim.keyboard.press.assert_not_called()
                if method == 'dotool':
                    self.sim.dotool_process.stdin.write.assert_not_called()

    def test_a_long_text_stops_where_the_screen_was_locked(self):
        self.sim = self.make('pynput')
        self.locked = [False, False, True]
        clock = iter(range(1000))       # a second per look
        with mock.patch.object(sim_mod.time, 'monotonic', lambda: next(clock)), \
                mock.patch.object(sim_mod, 'X11_LOOK_S', 2):        # (one of them is not about typing)
            self.refused('typing-stopped', 'abcdef')        # (#448: 'a' is there, so not "screen-locked")
        self.assertEqual([c.args[0] for c in self.sim.keyboard.press.call_args_list], ['a'])

    def test_a_session_paste_is_covered(self):
        self.locked = [True]
        with mock.patch.object(sim_mod, 'window_exists', lambda w: True), \
                self.assertRaises(PasteNotSent):
            self.sim.paste_into('111', '整段')
        self.assertEqual((self.runs(), self.copies()), ([], ['整段']))

    def test_windows_never_stops(self):
        # SendInput cannot reach the lock screen (session_lock.py): the real is_locked() says None
        with mock.patch.object(sim_mod.sys, 'platform', 'win32'), \
                mock.patch.object(sim_mod, 'PynputController'), \
                mock.patch.object(sim_mod, '_windows_clipboard', RecordingClipboard(self.events)), \
                mock.patch.object(sim_mod, '_user32', mock.Mock()), \
                mock.patch.object(sim_mod, 'activate_window'):
            self.locked = [None]
            self.assertTrue(InputSimulator().typewrite('你好').pasted)
        self.assertEqual(self.events.count('locked?'), 1)
        self.assertNotIn('own?', self.events)


class OurOwnWindow(PasteCase):
    wayland = True

    def test_in_front_from_the_start(self):
        self.own = [True]
        self.refused('own-window', '你好')
        self.assertEqual(self.runs(), [])

    def test_coming_to_the_front_before_the_key(self):
        self.own = [False, True]
        self.refused('own-window', '你好')
        self.assertEqual(self.runs(), [])

    def test_another_window_in_front_gets_the_paste(self):
        self.assertTrue(self.sim.typewrite('你好').pasted)
        self.assertEqual(self.runs(), [WAYLAND_PASTE])

    def test_the_lock_is_asked_twice_here_too(self):
        self.locked = [False, True]
        self.refused('screen-locked', '你好')
        self.assertEqual(self.runs(), [])
        self.events.clear()
        self.locked = [False]
        self.assertTrue(self.sim.typewrite('你好').pasted)
        self.assertEqual(self.events, ['locked?', 'own?', ('copy', '你好'), 'locked?', 'own?',
                                       WAYLAND_PASTE, ('copy', 'OLD')])

    def test_x11_does_not_even_ask(self):
        self.wayland, self.own = False, [True]
        self.assertTrue(self.sim.typewrite('你好').pasted)
        self.assertNotIn('own?', self.events)


class OurOwnWindowHasTheFocus(unittest.TestCase):
    """own_window_has_focus(): Qt's word, or the X server's when the GUI thread is behind."""

    def ask(self, state, pids):
        """`pids`: the _NET_WM_PID of the window with the focus and of its parents."""
        class Window:
            def __init__(self, rest):
                self.rest = rest

            def get_full_property(self, atom, kind):
                return None if self.rest[0] is None else SimpleNamespace(value=[self.rest[0]])

            def query_tree(self):
                return SimpleNamespace(parent=Window(self.rest[1:]) if self.rest[1:] else 0)
        focus = Window(pids) if pids else 1         # PointerRoot: a number, not a window
        display = mock.Mock()
        display.get_input_focus.return_value = SimpleNamespace(focus=focus)
        from PySide6.QtGui import QGuiApplication
        with mock.patch.object(QGuiApplication, 'applicationState', lambda: state), \
                mock.patch('Xlib.display.Display', return_value=display):
            answer = sim_mod.own_window_has_focus()
        return answer

    def test_either_says_yes(self):
        active, inactive = Qt.ApplicationActive, Qt.ApplicationInactive
        ours, other = os.getpid(), os.getpid() + 1
        self.assertIs(self.ask(active, []), True)
        self.assertIs(self.ask(inactive, [ours]), True)
        self.assertIs(self.ask(inactive, [None, ours]), True)     # a child window without the property
        self.assertIs(self.ask(inactive, [other]), False)
        self.assertIs(self.ask(inactive, [None]), False)
        self.assertIs(self.ask(inactive, []), False)


class ReplacingInAWaylandSession(PasteCase):
    wayland = True

    def test_a_replace_is_a_plain_paste_whatever_the_guard_says(self):
        result = self.sim.typewrite('新的字', replace=ReplaceRequest(3, lambda: None))
        self.assertEqual((result.pasted, result.replaced), (True, 0))
        self.assertIn('Wayland', result.note)
        self.assertEqual(self.runs(), [WAYLAND_PASTE])

    def test_the_last_paste_says_it_is_not_supported(self):
        self.sim.typewrite('舊的字')
        self.assertTrue(self.sim.last_paste.replace_blocker('舊的字', '111', 0).startswith(
            'not-supported'))

    def test_the_x11_listener_does_not_claim_to_see_everything(self):
        for session_type, sees in (('wayland', False), ('x11', True)):
            with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': session_type}):
                self.assertIs(PynputBackend().reports_activity, sees, session_type)


# -- the correction window ------------------------------------------------------------------------

class TheCorrectionWindow(unittest.TestCase):
    def setUp(self):
        popup_case = self.popup_case = test_correction_popup.PopupCase()
        popup_case.setUp()
        self.addCleanup(popup_case.tearDown)
        self.popup, self.pasted = popup_case.popup, []
        self.popup.paste_requested.connect(
            lambda text, target: self.pasted.append(self.popup.isVisible()))
        self.wayland, self.state, self.held, self.looks = True, Qt.ApplicationActive, Qt.NoModifier, 0

        def state():
            self.looks += 1
            return self.state
        for target, name, value in (
                (cp, 'is_wayland', lambda: self.wayland),
                (cp.QApplication, 'applicationState', state),
                (cp.QApplication, 'queryKeyboardModifiers', lambda: self.held)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.popup.open_popup('111')

    def test_x11_stays_open_and_pastes_at_once(self):
        self.wayland = False
        self.popup.submit()
        assert_within(self, lambda: self.pasted, 'the paste')
        self.assertEqual((self.pasted, self.looks), ([True], 0))

    def test_wayland_hides_and_pastes_when_the_focus_has_left(self):
        for verified in (False, True):                  # Enter, Shift+Enter
            with self.subTest(verified=verified):
                self.pasted.clear()
                self.looks, self.state = 0, Qt.ApplicationActive
                self.popup.open_popup('111')
                self.popup._last_submit = 0.0
                self.popup.edit.setPlainText(f'corrected {verified}')
                self.popup.submit(verified)
                assert_within(self, lambda: self.looks >= 2, 'the wait for the focus to leave')
                self.assertFalse(self.popup.isVisible())
                self.assertEqual(self.pasted, [])
                self.state = Qt.ApplicationInactive
                assert_within(self, lambda: self.pasted, 'the paste')
                self.assertEqual(self.pasted, [False])

    def test_a_focus_that_never_leaves_is_handed_to_the_paste_after_the_limit(self):
        self.popup.submit()
        assert_within(self, lambda: self.pasted, 'the paste that will see it is not safe')
        self.assertEqual(self.pasted, [False])
        self.assertGreaterEqual(self.looks, cp.FOCUS_LEAVES_MS // cp.POLL_MS)
        self.assertEqual(cp.FOCUS_LEAVES_MS, 500)

    def test_it_stays_until_shift_is_let_go(self):
        self.held, self.state = Qt.ShiftModifier, Qt.ApplicationInactive
        self.popup.edit.setPlainText('corrected')
        self.popup.submit(verified=True)
        wait_out_timers(self, cp.PASTE_DELAY_MS + 5 * cp.POLL_MS)
        self.assertTrue(self.popup.isVisible())
        self.held = Qt.NoModifier
        assert_within(self, lambda: self.pasted, 'the paste')


# -- the user is told ---------------------------------------------------------------------------------

class TheUserIsTold(PasteCase):
    wayland = True

    def setUp(self):
        super().setUp()
        self.log = error_log.ErrorLog(os.path.join(os.environ['HOME'], 'safe-paste-errors.json'))
        patcher = mock.patch.object(error_log, 'default', lambda: self.log)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.log.clear)
        self.log.clear()

    def entry(self):
        (entry,) = self.log.entries()
        return entry['category'], entry['code'], entry['stage']

    def test_a_dictation(self):
        self.locked = [True]
        typist = OrderedWorker('test', on_error=lambda e: error_log.report(e, stage='paste'))
        self.addCleanup(typist.close)
        with mock.patch('whispernib.typing_worker.traceback.print_exc'):
            typist.submit(self.sim.typewrite, '你好')
            self.assertTrue(typist.drain(20))
        self.assertEqual(self.entry(), ('paste', 'screen-locked', 'paste'))

    def test_ydotool_that_fails_costs_neither_the_text_nor_the_next_dictation(self):
        # #300: sys.exit() ended the worker's thread, and nothing was ever typed again
        self.sim = self.make('ydotool')
        typist = OrderedWorker('test', on_error=lambda e: error_log.report(e, stage='paste'))
        self.addCleanup(typist.close)
        run, answers = sim_mod.subprocess.run, [subprocess.CalledProcessError(1, ['ydotool'])]

        def fails_once(command, **named):
            if answers:
                raise answers.pop()
            return run(command, **named)
        with mock.patch('whispernib.typing_worker.traceback.print_exc'), \
                mock.patch.object(sim_mod.subprocess, 'run', fails_once):
            typist.submit(self.sim.typewrite, '你好')
            typist.submit(self.sim.typewrite, '再來')
            self.assertTrue(typist.drain(20))
        self.assertEqual(self.entry(), ('paste', 'not-typed', 'paste'))
        self.assertEqual(self.copies(), ['你好'])
        self.assertEqual([command[-1] for command in self.runs()], ['再來'])

    def test_a_correction_with_enter_and_with_shift_enter(self):
        for verified in (False, True):
            for name, code in (('locked', 'screen-locked'), ('own', 'own-window')):
                with self.subTest(verified=verified, code=code):
                    self.log.clear()
                    self.events.clear()
                    self.locked, self.own = [False], [False]
                    setattr(self, name, [True])
                    host = SimpleNamespace(
                        input_simulator=self.sim, announce_paste=mock.Mock(),
                        correction_popup=SimpleNamespace(submission=cp.Submission(verified, 0, '舊')))
                    host._paste_correction = MethodType(main.WhisperWriterApp._paste_correction, host)
                    main.WhisperWriterApp.paste_correction(host, '新', '111')
                    self.assertEqual(self.entry(), ('paste', code, 'paste'))
                    self.assertEqual((self.runs(), self.copies()), ([], ['新']))
                    host.announce_paste.assert_not_called()

    def test_a_correction_whose_window_was_closed_meanwhile(self):
        # (WindowsRoute._back_to_the_target; here it is pasted on the GUI thread, where nobody else catches it)
        host = SimpleNamespace(input_simulator=self.sim)
        with mock.patch.object(main, 'paste_correction', side_effect=TargetWindowGone('111')):
            main.WhisperWriterApp._paste_correction(host, '新', '111', None, False, mock.Mock())
        self.assertEqual(self.entry(), ('paste', 'target-gone', 'paste'))

    def test_the_words(self):
        for code in ('screen-locked', 'own-window', 'no-paste-key', 'not-typed', 'paste-not-set-up', 'another-window',
                     'interrupted', 'program-busy', 'window-unknown'):
            self.assertIn(code, error_log.CODES)
            self.assertEqual(error_log.classify(PasteNotSent(code)), ('paste', code))
            self.assertIn(code, update_blockers.LEFT_ON_THE_CLIPBOARD)
            self.assertNotIn(code, error_log.QUIET_CODES)
            self.assertIn('clipboard', error_log.code_hint(code))
            self.assertIn('not be typed' if code == 'not-typed' else 'not pasted', error_log.code_summary(code))

    def test_the_words_when_a_part_was_typed(self):
        # #448: "not pasted" would be wrong, and the user has to look what is there
        code = 'typing-stopped'
        self.assertIn(code, error_log.CODES)
        self.assertEqual(error_log.classify(PasteNotSent(code)), ('paste', code))
        self.assertIn(code, update_blockers.LEFT_ON_THE_CLIPBOARD)
        self.assertNotIn(code, error_log.QUIET_CODES)
        self.assertIn('clipboard', error_log.code_hint(code))
        self.assertIn('only a part', error_log.code_summary(code))
        # another window, a locked screen and a window of ours all stop it
        self.assertNotIn('window', (error_log.code_title(code) + error_log.code_summary(code)).lower())

    def test_the_words_when_something_else_is_on_the_clipboard(self):
        # #301: they do not send the user to a clipboard that has not got the text
        code = 'paste-overtaken'
        self.assertIn(code, error_log.CODES)
        self.assertEqual(error_log.classify(sim_mod.PasteOvertaken()), ('paste', code))
        self.assertNotIn(code, update_blockers.LEFT_ON_THE_CLIPBOARD)
        self.assertNotIn(code, error_log.QUIET_CODES)
        self.assertEqual(error_log.code_hint(code), 'The text is in the correction window')
        self.assertIn('not pasted', error_log.code_summary(code))

    def test_not_set_up_says_where_to_set_it_up(self):
        # #180: the toast's next step is the button that ends it
        self.assertIn('Settings › Recording options › Wayland', error_log.code_hint('paste-not-set-up'))
        self.assertIn('"Set up"', error_log.code_hint('paste-not-set-up'))

    def test_the_dev_switch_takes_the_same_path(self):
        for kind in ('screen-locked', 'own-window'):
            simulate.arm(kind)
            self.addCleanup(simulate.disarm)
            self.refused(kind, '你好')
            self.assertEqual(simulate.armed(), [])


if __name__ == '__main__':
    unittest.main()
