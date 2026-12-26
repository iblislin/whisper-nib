# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whisperwriter/input_simulation.py (clean-room rewrite, issue #2).

They pin the behaviour described in docs/rewrite-specs/input_simulation.md through the module's
public names only. Every operating-system effect is faked: subprocess (xdotool, xclip, ydotool,
dotool), pyperclip, Xlib, the pynput keyboard controller, the Windows user32 API, os.kill and
time.sleep. Nothing here touches the real keyboard, clipboard or windows.

Tests whose names contain `windows` run the Windows code path on any OS by patching
sys.platform and supplying a fake user32.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_input_simulation_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import contextlib
import ctypes
import io
import os
import signal
import subprocess
import sys
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fake_windows_clipboard import RecordingClipboard  # noqa: E402
import fake_x11_keys  # noqa: E402
from fake_x11_clipboard import NoX11Clipboard  # noqa: E402
from whisperwriter import input_simulation as sim_mod, win_clipboard  # noqa: E402
from whisperwriter.input_simulation import (  # noqa: E402
    InputSimulator, PasteResult, ReplaceRequest,
)
from whisperwriter.last_paste import LastPaste  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


# --------------------------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------------------------

def fake_xlib(pressed, modifier_groups, fail=False, log=None, desktop=None):
    """A stand-in for the `Xlib` package: `pressed` keycodes are down, `modifier_groups` is
    what get_modifier_mapping() returns. `desktop` answers the question for a window's class."""
    log = log if log is not None else []

    class Display:
        def __init__(self):
            if fail == 'open':
                raise RuntimeError('no X')
            log.append('open')

        def query_keymap(self):
            if fail == 'read':
                raise RuntimeError('read failed')
            keymap = [0] * 32
            for kc in pressed:
                keymap[kc // 8] |= 1 << (kc % 8)
            return keymap

        def get_modifier_mapping(self):
            return modifier_groups

        def create_resource_object(self, kind, window):
            assert kind == 'window' and isinstance(window, int), (kind, window)
            return SimpleNamespace(get_wm_class=lambda: desktop.wm_class(window))

        def close(self):
            log.append('close')

    display = types.ModuleType('Xlib.display')
    display.Display = Display
    xlib = types.ModuleType('Xlib')
    xlib.display = display
    return {'Xlib': xlib, 'Xlib.display': display}


class FakeQtClipboard:
    def __init__(self, owns=False, text=''):
        self.owns = owns
        self._text = text

    def ownsClipboard(self):
        return self.owns

    def text(self):
        return self._text


class RecordingLastPaste:
    """Records arm / disarm / synthetic brackets into a shared event list."""

    moves = 0                   # nobody clicks here (#353: tests/test_paste_where_meant.py)

    def __init__(self, events):
        self.events = events

    def arm(self, text, target):
        self.events.append(('arm', text, target))

    def disarm(self, reason):
        self.events.append(('disarm', reason))

    def mark_unsupported(self, reason):
        self.events.append(('unsupported', reason))

    @contextlib.contextmanager
    def synthetic(self, guard=None, only=None):
        reason = guard() if guard else None
        self.events.append(('synthetic-enter', guard is not None, reason))
        try:
            yield reason
        finally:
            self.events.append(('synthetic-exit',))


class Desktop:
    """A fake X11 desktop behind subprocess.run (xdotool, xclip, ydotool) and Xlib (WM_CLASS)."""

    def __init__(self, events):
        self.events = events
        self.active = '111'           # what `xdotool getactivewindow` prints
        self.classes = {}             # window id -> class name; a window without one has no class
        self.clipboard_out = (0, b'OLD')   # xclip -o (returncode, stdout)
        self.key_rc = {}              # tuple(argv) -> returncode for `xdotool key ...`
        self.activate_moves_focus = True

    def wm_class(self, window):
        """What python-xlib's get_wm_class() gives: (instance, class), or None without a class."""
        self.events.append(('wm-class', str(window)))
        name = self.classes.get(str(window))
        return None if name is None else (name.lower(), name)

    backspace_fails = False

    def backspace(self, number):
        """x11_keys.py presses one (#353); one event for all of a deletion."""
        if self.backspace_fails:
            return False
        if number > 1:
            self.events.pop()
        self.events.append(('run', fake_x11_keys.deleted(number)))
        return True

    def run(self, argv, **kwargs):
        argv = list(argv)
        self.events.append(('run', argv))
        rc, out = 0, ''
        if argv[0] == 'xclip':
            rc, out = self.clipboard_out
        elif argv[:2] == ['xdotool', 'getactivewindow']:
            out = (self.active or '') + '\n'
        elif argv[:2] == ['xdotool', 'getwindowclassname']:
            raise AssertionError('crashes on a window without a class (#140)')
        elif argv[:2] == ['xdotool', 'windowactivate']:
            if self.activate_moves_focus:
                self.active = argv[-1]
        elif argv[:2] == ['xdotool', 'key']:
            rc = self.key_rc.get(tuple(argv), 0)
        if kwargs.get('check') and rc != 0:
            raise subprocess.CalledProcessError(rc, argv)
        return SimpleNamespace(returncode=rc, stdout=out, stderr='')


class Base(unittest.TestCase):
    """Common fakes: config, console, sleep, Qt clipboard (not owned), Xlib (nothing held)."""

    config = {'input_method': 'clipboard', 'writing_key_press_delay': 0.005,
              'exact_replace': False,       # its default (#85: tests/test_exact_replace.py)
              'paste_key_hold_ms': 0}       # 0: the chord these specs pin (#184: tests/test_paste_hold.py)

    def setUp(self):
        self.events = []
        self.console = []
        self.desktop = Desktop(self.events)
        cfg = dict(self.config)

        def get_config_value(*keys):
            self.events.append(('config', keys))
            return cfg[keys[-1]]
        self.cfg = cfg

        patches = [
            mock.patch.object(ConfigManager, 'get_config_value', get_config_value),
            mock.patch.object(ConfigManager, 'console_print', lambda m: self.console.append(m)),
            mock.patch.object(sim_mod.time, 'sleep', lambda s: self.events.append(('sleep', s))),
            mock.patch.object(sim_mod.subprocess, 'run', self.desktop.run),
            mock.patch.object(sim_mod.x11_keys, 'backspaces', fake_x11_keys.keyboard(
                self.desktop.backspace, lambda: self.desktop.active)),
            mock.patch.object(sim_mod.pyperclip, 'copy', lambda t: self.events.append(('copy', t))),
            # (#263: the way without a clipboard of our own; the other one is tests/test_x11_loan.py)
            mock.patch.object(sim_mod, '_x11_clipboard', NoX11Clipboard()),
            mock.patch.object(QApplication, 'clipboard', lambda *a: FakeQtClipboard(False)),
            # (the developer's own screen may be locked; tests/test_safe_paste.py has the rules)
            mock.patch.object(sim_mod.session_lock, 'is_locked', lambda: None),
            mock.patch.dict(sys.modules, fake_xlib(pressed=(), modifier_groups=[],
                                                   desktop=self.desktop)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def runs(self):
        return [e[1] for e in self.events if e[0] == 'run']

    def effects(self):
        """Only the externally visible effects: subprocess runs, clipboard writes, last_paste."""
        keep = ('run', 'copy', 'arm', 'disarm', 'unsupported', 'synthetic-enter', 'synthetic-exit')
        return [e for e in self.events if e[0] in keep]


# --------------------------------------------------------------------------------------------
# Constants and record types
# --------------------------------------------------------------------------------------------

class ConstantsSpec(unittest.TestCase):
    def test_public_constants(self):
        self.assertEqual(sim_mod.CLIPBOARD_READ_TIMEOUT_S, 1.0)
        self.assertEqual(sim_mod.MODIFIER_RELEASE_TIMEOUT_S, 1.5)
        self.assertEqual(sim_mod.MODIFIER_POLL_S, 0.02)
        self.assertEqual(sim_mod.BACKSPACE_DELAY_MS, 8)
        self.assertEqual(sim_mod.CLIPBOARD_SETTLE_DELAY, 0.15)
        self.assertEqual(sim_mod.CLIPBOARD_RESTORE_DELAY, 0.4)
        self.assertEqual(sim_mod.WINDOWS_SETTLE_DELAY, 0.05)
        self.assertEqual(sim_mod.WINDOWS_FREE_TIMEOUT_S, 2.0)
        self.assertEqual(sim_mod.WINDOWS_FREE_AT_KEY_S, 0.3)
        self.assertEqual(sim_mod.WINDOWS_READ_TIMEOUT_S, 3.4)
        self.assertEqual(sim_mod.WINDOWS_LEAVE_S, 4.0)
        self.assertEqual(sim_mod.X11_GUI_WAITS_S, 0.5)
        self.assertEqual(sim_mod.X11_LOOK_S, 0.5)
        self.assertEqual(sim_mod.DEFAULT_PASTE_KEY, 'ctrl+v')
        self.assertEqual(sim_mod.PASTE_KEY_BY_WINDOW_CLASS, {'urxvt': 'ctrl+Meta_L+v'})

    def test_record_types_are_named_tuples_with_these_fields(self):
        r = PasteResult(True, 3, None)
        # exact, old: #85; ending: #352
        self.assertEqual(r._fields, ('pasted', 'replaced', 'note', 'exact', 'ending'))
        self.assertEqual(tuple(r), (True, 3, None, None, None))
        q = ReplaceRequest(4, None)
        self.assertEqual(q._fields, ('chars', 'guard', 'old'))
        self.assertEqual((q.chars, q.guard, q.old), (4, None, None))


# --------------------------------------------------------------------------------------------
# held_modifier_keycodes / wait_for_modifiers_released
# --------------------------------------------------------------------------------------------

class HeldModifiersSpec(unittest.TestCase):
    def call(self, **kw):
        log = []
        with mock.patch.dict(sys.modules, fake_xlib(log=log, **kw)):
            return sim_mod.held_modifier_keycodes(), log

    def test_only_held_modifiers_are_reported(self):
        # 50 = Shift_L and 37 = Control_L are modifiers; 38 (a letter) is held but not one.
        held, log = self.call(pressed=(50, 38), modifier_groups=[[50, 62], [37, 0], [0, 0]])
        self.assertEqual(held, {50})
        self.assertEqual(log, ['open', 'close'])

    def test_nothing_held_is_an_empty_set(self):
        held, _ = self.call(pressed=(), modifier_groups=[[50], [37]])
        self.assertEqual(held, set())

    def test_zero_keycode_padding_is_ignored_even_if_its_bit_were_set(self):
        held, _ = self.call(pressed=(0,), modifier_groups=[[0, 0]])
        self.assertEqual(held, set())

    def test_any_failure_is_an_empty_set_and_the_display_is_closed(self):
        held, log = self.call(pressed=(50,), modifier_groups=[[50]], fail='read')
        self.assertEqual(held, set())
        self.assertEqual(log, ['open', 'close'])
        held, log = self.call(pressed=(50,), modifier_groups=[[50]], fail='open')
        self.assertEqual(held, set())

    def test_missing_xlib_is_an_empty_set(self):
        with mock.patch.dict(sys.modules, {'Xlib': None, 'Xlib.display': None}):
            self.assertEqual(sim_mod.held_modifier_keycodes(), set())


class WaitForModifiersSpec(unittest.TestCase):
    def run_wait(self, held_sequence, timeout=1.5, platform='linux'):
        clock = {'t': 100.0}
        sleeps = []
        seq = list(held_sequence)

        def held():
            return seq.pop(0) if seq else set()

        def sleep(s):
            sleeps.append(s)
            clock['t'] += s

        with mock.patch.object(sim_mod, 'held_modifier_keycodes', held), \
                mock.patch.object(sim_mod.time, 'sleep', sleep), \
                mock.patch.object(sim_mod.time, 'monotonic', lambda: clock['t']), \
                mock.patch.object(sim_mod.sys, 'platform', platform):
            return sim_mod.wait_for_modifiers_released(timeout), sleeps

    def test_returns_true_at_once_when_nothing_is_held(self):
        ok, sleeps = self.run_wait([set()])
        self.assertTrue(ok)
        self.assertEqual(sleeps, [])

    def test_polls_until_released(self):
        ok, sleeps = self.run_wait([{50}, {50}, set()])
        self.assertTrue(ok)
        self.assertEqual(sleeps, [sim_mod.MODIFIER_POLL_S] * 2)

    def test_gives_up_after_the_timeout(self):
        ok, sleeps = self.run_wait([{50}] * 1000, timeout=0.1)
        self.assertFalse(ok)
        self.assertAlmostEqual(sum(sleeps), 0.1, delta=sim_mod.MODIFIER_POLL_S + 1e-9)

    def test_default_timeout_is_the_module_constant(self):
        ok, sleeps = self.run_wait([{50}] * 1000)
        self.assertFalse(ok)
        self.assertAlmostEqual(sum(sleeps), sim_mod.MODIFIER_RELEASE_TIMEOUT_S,
                               delta=sim_mod.MODIFIER_POLL_S + 1e-9)

    def test_windows_returns_true_without_polling(self):
        ok, sleeps = self.run_wait([{50}] * 1000, platform='win32')
        self.assertTrue(ok)
        self.assertEqual(sleeps, [])


# --------------------------------------------------------------------------------------------
# read_clipboard_for_restore
# --------------------------------------------------------------------------------------------

class ReadClipboardSpec(unittest.TestCase):
    def read(self, run=None, qt=None, platform='linux', paste=None):
        qt = qt or FakeQtClipboard(False)
        run = run or mock.Mock(side_effect=AssertionError('xclip must not run'))
        with mock.patch.object(QApplication, 'clipboard', lambda *a: qt), \
                mock.patch.object(sim_mod.x11_clipboard, 'read', lambda seconds: None), \
                mock.patch.object(sim_mod.subprocess, 'run', run), \
                mock.patch.object(sim_mod.sys, 'platform', platform), \
                mock.patch.object(sim_mod.pyperclip, 'paste', paste or (lambda: 'PYPERCLIP')):
            return sim_mod.read_clipboard_for_restore()

    def test_qt_owned_clipboard_is_read_from_qt_without_xclip(self):
        self.assertEqual(self.read(qt=FakeQtClipboard(True, 'mine')), 'mine')

    def test_xclip_invocation(self):
        run = mock.Mock(return_value=SimpleNamespace(returncode=0, stdout='文字'.encode()))
        self.assertEqual(self.read(run=run), '文字')
        args, kwargs = run.call_args
        self.assertEqual(args[0], ['xclip', '-selection', 'clipboard', '-o'])
        self.assertTrue(kwargs['capture_output'])
        self.assertEqual(kwargs['timeout'], sim_mod.CLIPBOARD_READ_TIMEOUT_S)
        self.assertNotIn('text', kwargs)   # bytes, decoded by the caller

    def test_xclip_failures_give_none(self):
        for effect in (subprocess.TimeoutExpired(['xclip'], 1.0), FileNotFoundError('xclip')):
            self.assertIsNone(self.read(run=mock.Mock(side_effect=effect)), effect)
        self.assertIsNone(self.read(run=mock.Mock(
            return_value=SimpleNamespace(returncode=1, stdout=b'ignored'))))

    def test_non_text_clipboard_gives_none(self):
        png = SimpleNamespace(returncode=0, stdout=b'\x89PNG\r\n\x1a\n\x00')
        self.assertIsNone(self.read(run=mock.Mock(return_value=png)))

    def test_qt_error_falls_through_to_xclip(self):
        class Broken:
            def ownsClipboard(self):
                raise RuntimeError('qt')
        run = mock.Mock(return_value=SimpleNamespace(returncode=0, stdout=b'x'))
        self.assertEqual(self.read(run=run, qt=Broken()), 'x')


# --------------------------------------------------------------------------------------------
# Window helpers (X11)
# --------------------------------------------------------------------------------------------

class WindowHelpersX11Spec(Base):
    def test_active_window_id_runs_xdotool_and_strips(self):
        self.desktop.active = '0x4200007'
        self.assertEqual(sim_mod.active_window_id(), '0x4200007')
        self.assertEqual(self.runs(), [['xdotool', 'getactivewindow']])

    def test_xdotool_invocation_options(self):
        run = mock.Mock(return_value=SimpleNamespace(returncode=0, stdout='5\n'))
        with mock.patch.object(sim_mod.subprocess, 'run', run):
            sim_mod.active_window_id()
        kwargs = run.call_args.kwargs
        self.assertEqual((kwargs['capture_output'], kwargs['text'], kwargs['timeout'], kwargs['check']),
                         (True, True, 3, True))

    def test_active_window_id_failures_give_none(self):
        self.desktop.active = ''
        self.assertIsNone(sim_mod.active_window_id())
        for effect in (subprocess.CalledProcessError(1, ['xdotool']),
                       subprocess.TimeoutExpired(['xdotool'], 3), FileNotFoundError('xdotool')):
            with mock.patch.object(sim_mod.subprocess, 'run', mock.Mock(side_effect=effect)):
                self.assertIsNone(sim_mod.active_window_id(), effect)

    def test_window_class_is_lower_cased(self):
        self.desktop.classes['9'] = 'URxvt'
        self.assertEqual(sim_mod.window_class('9'), 'urxvt')
        self.assertEqual(self.events, [('wm-class', '9')])

    def test_window_class_of_nothing_is_empty_without_asking(self):
        self.assertEqual(sim_mod.window_class(None), '')
        self.assertEqual(sim_mod.window_class(''), '')
        self.assertEqual(self.events, [])

    def test_a_window_without_a_class_is_an_unknown_program(self):
        # #140: KDE focuses such a window while a native Wayland program is in front
        self.assertEqual(sim_mod.window_class('2097152'), '')
        self.assertEqual(sim_mod.paste_key_for_window('2097152'), 'ctrl+v')
        self.assertEqual(self.events, [('wm-class', '2097152')] * 2)

    def test_window_class_failure_is_empty(self):
        self.assertEqual(sim_mod.window_class('not a number'), '')
        with mock.patch.object(self.desktop, 'wm_class', side_effect=RuntimeError('BadWindow')):
            self.assertEqual(sim_mod.window_class('9'), '')
        for broken in ({'Xlib': None, 'Xlib.display': None},
                       fake_xlib(pressed=(), modifier_groups=[], fail='open')):
            with mock.patch.dict(sys.modules, broken):
                self.assertEqual(sim_mod.window_class('9'), '')

    def test_window_class_closes_its_display(self):
        self.desktop.classes['9'] = 'URxvt'
        for window in ('9', '404', 'not a number'):
            log = []
            with mock.patch.dict(sys.modules, fake_xlib(pressed=(), modifier_groups=[], log=log,
                                                        desktop=self.desktop)):
                sim_mod.window_class(window)
            self.assertEqual(log, ['open', 'close'], window)

    def test_activate_window_runs_windowactivate_sync(self):
        self.assertIsNone(sim_mod.activate_window('77'))
        self.assertEqual(self.runs(), [['xdotool', 'windowactivate', '--sync', '77']])

    def test_activate_window_failure_is_silent(self):
        with mock.patch.object(sim_mod.subprocess, 'run',
                               mock.Mock(side_effect=subprocess.CalledProcessError(1, 'x'))):
            self.assertIsNone(sim_mod.activate_window('77'))

    def test_paste_key_by_class(self):
        self.desktop.classes.update({'1': 'URxvt', '2': 'firefox'})
        self.assertEqual(sim_mod.paste_key_for_window('1'), 'ctrl+Meta_L+v')
        self.assertEqual(sim_mod.paste_key_for_window('2'), 'ctrl+v')
        self.assertEqual(sim_mod.paste_key_for_window(None), 'ctrl+v')
        self.assertEqual(sim_mod.paste_key_for_window('404'), 'ctrl+v')


# --------------------------------------------------------------------------------------------
# Window helpers (Windows; run on any OS with a fake user32)
# --------------------------------------------------------------------------------------------

class FakeUser32:
    def __init__(self, foreground=0, iconic=False, class_name='Notepad', focus_after=0):
        self.foreground = foreground
        self.iconic = iconic
        self.class_name = class_name
        self.focus_after = focus_after    # GetForegroundWindow calls before focus moves
        self.calls = []
        self._pending = None

    def GetForegroundWindow(self):
        self.calls.append(('GetForegroundWindow',))
        if self._pending is not None:
            if self.focus_after <= 0:
                self.foreground, self._pending = self._pending, None
            else:
                self.focus_after -= 1
        return self.foreground

    def GetClassNameW(self, hwnd, buf, size):
        self.calls.append(('GetClassNameW', hwnd, size))
        buf.value = self.class_name
        return len(self.class_name)

    def IsIconic(self, hwnd):
        self.calls.append(('IsIconic', hwnd))
        return self.iconic

    def ShowWindow(self, hwnd, cmd):
        self.calls.append(('ShowWindow', hwnd, cmd))

    def SetForegroundWindow(self, hwnd):
        self.calls.append(('SetForegroundWindow', hwnd))
        self._pending = hwnd
        return 1

    def IsWindow(self, hwnd):
        return 1

    def GetAsyncKeyState(self, key):
        return 0


class WindowHelpersWindowsSpec(unittest.TestCase):
    """Platform-specific: the Windows branches, with sys.platform patched to win32."""

    def windows(self, user32):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(sim_mod.sys, 'platform', 'win32'))
        stack.enter_context(mock.patch.object(sim_mod, '_user32', user32, create=True))
        stack.enter_context(mock.patch.object(sim_mod, 'ctypes', ctypes, create=True))
        sleeps = []
        stack.enter_context(mock.patch.object(sim_mod.time, 'sleep', sleeps.append))
        self.addCleanup(stack.close)
        return sleeps

    def test_windows_active_window_id_is_the_decimal_handle(self):
        self.windows(FakeUser32(foreground=0x1234))
        self.assertEqual(sim_mod.active_window_id(), str(0x1234))

    def test_windows_no_foreground_window_is_none(self):
        self.windows(FakeUser32(foreground=0))
        self.assertIsNone(sim_mod.active_window_id())

    def test_windows_window_class_is_lower_cased_from_a_256_buffer(self):
        u = FakeUser32(class_name='Chrome_WidgetWin_1')
        self.windows(u)
        self.assertEqual(sim_mod.window_class('42'), 'chrome_widgetwin_1')
        self.assertIn(('GetClassNameW', 42, 256), u.calls)
        self.assertEqual(sim_mod.window_class(None), '')

    def test_windows_activate_restores_a_minimised_window_then_waits_for_focus(self):
        u = FakeUser32(foreground=1, iconic=True, focus_after=3)
        sleeps = self.windows(u)
        sim_mod.activate_window('42')
        names = [c[0] for c in u.calls]
        self.assertEqual(u.calls[:3], [('IsIconic', 42), ('ShowWindow', 42, 9),
                                       ('SetForegroundWindow', 42)])
        self.assertEqual(names.count('GetForegroundWindow'), 4)
        self.assertEqual(sleeps, [0.01] * 3)

    def test_windows_activate_does_not_restore_a_normal_window(self):
        u = FakeUser32(foreground=1, iconic=False)
        self.windows(u)
        sim_mod.activate_window('42')
        self.assertNotIn('ShowWindow', [c[0] for c in u.calls])

    def test_windows_activate_gives_up_after_twenty_polls(self):
        u = FakeUser32(foreground=1, focus_after=10 ** 6)
        sleeps = self.windows(u)
        self.assertIsNone(sim_mod.activate_window('42'))
        self.assertEqual([c[0] for c in u.calls].count('GetForegroundWindow'), 20)
        self.assertEqual(len(sleeps), 20)


# --------------------------------------------------------------------------------------------
# run_command
# --------------------------------------------------------------------------------------------

class RunCommandSpec(unittest.TestCase):
    def test_success_runs_with_check(self):
        run = mock.Mock(return_value=SimpleNamespace(returncode=0))
        with mock.patch.object(sim_mod.subprocess, 'run', run):
            self.assertIs(sim_mod.run_command(['true']), True)
        run.assert_called_once_with(['true'], check=True)

    def test_failure_prints_and_is_false(self):
        err = subprocess.CalledProcessError(2, ['ydotool'])
        with mock.patch.object(sim_mod.subprocess, 'run', mock.Mock(side_effect=err)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIs(sim_mod.run_command(['ydotool']), False)
        self.assertTrue(out.getvalue().startswith('Error running command: '))

    def test_a_missing_program_is_a_failure_too(self):
        with mock.patch.object(sim_mod.subprocess, 'run',
                               mock.Mock(side_effect=FileNotFoundError('ydotool'))), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertIs(sim_mod.run_command(['ydotool']), False)
        self.assertTrue(out.getvalue().startswith('Error running command: '))


# --------------------------------------------------------------------------------------------
# InputSimulator: construction, remember_target_window, cleanup
# --------------------------------------------------------------------------------------------

class ConstructionSpec(Base):
    def make(self, method, platform='linux'):
        self.cfg['input_method'] = method
        controller = mock.Mock(name='Controller')
        popen = mock.Mock(name='Popen')
        with mock.patch.object(sim_mod, 'PynputController', controller), \
                mock.patch.object(sim_mod.subprocess, 'Popen', popen), \
                mock.patch.object(sim_mod.sys, 'platform', platform):
            sim = InputSimulator()
        return sim, controller, popen

    def test_reads_the_input_method(self):
        sim, _, _ = self.make('ydotool')
        self.assertEqual(sim.input_method, 'ydotool')
        self.assertIn(('config', ('post_processing', 'input_method')), self.events)

    def test_initial_state(self):
        sim, controller, popen = self.make('clipboard')
        self.assertIsNone(sim.target_window_id)
        self.assertIsNone(sim.dotool_process)
        self.assertIsInstance(sim.last_paste, LastPaste)
        self.assertFalse(sim.last_paste.armed)
        controller.assert_not_called()
        popen.assert_not_called()
        self.assertFalse(hasattr(sim, 'keyboard'))
        self.assertEqual(self.runs(), [])

    def test_pynput_creates_a_controller(self):
        sim, controller, popen = self.make('pynput')
        controller.assert_called_once_with()
        self.assertIs(sim.keyboard, controller.return_value)
        popen.assert_not_called()

    def test_windows_clipboard_creates_a_controller(self):
        sim, controller, _ = self.make('clipboard', platform='win32')
        controller.assert_called_once_with()
        self.assertIs(sim.keyboard, controller.return_value)

    def test_dotool_starts_a_child_process(self):
        sim, controller, popen = self.make('dotool')
        popen.assert_called_once_with('dotool', stdin=subprocess.PIPE, text=True)
        self.assertIs(sim.dotool_process, popen.return_value)
        controller.assert_not_called()

    def test_ydotool_starts_nothing(self):
        sim, controller, popen = self.make('ydotool')
        controller.assert_not_called()
        popen.assert_not_called()

    def test_remember_target_window(self):
        sim, _, _ = self.make('clipboard')
        self.desktop.active = '0xABC'
        sim.remember_target_window()
        self.assertEqual(sim.target_window_id, '0xABC')
        self.desktop.active = ''
        sim.remember_target_window()
        self.assertIsNone(sim.target_window_id)

    def test_windows_a_recording_reads_the_clipboard_only_for_the_method_that_lends_it(self):
        for method, reads in (('clipboard', 1), ('pynput', 0)):
            with self.subTest(method):
                sim, _, _ = self.make(method, platform='win32')
                with mock.patch.object(sim_mod, '_windows_clipboard') as clipboard:
                    sim.remember_target_window()
                self.assertEqual(clipboard.read_ahead.call_count, reads)

    def test_cleanup_interrupts_dotool_once(self):
        sim, _, popen = self.make('dotool')
        popen.return_value.pid = 4242
        with mock.patch.object(sim_mod.os, 'kill') as kill:
            sim.cleanup()
            sim.cleanup()
        kill.assert_called_once_with(4242, signal.SIGINT)
        self.assertIsNone(sim.dotool_process)

    def test_cleanup_is_a_no_op_for_other_methods(self):
        for method in ('clipboard', 'pynput', 'ydotool'):
            sim, _, _ = self.make(method)
            with mock.patch.object(sim_mod.os, 'kill') as kill:
                sim.cleanup()
            kill.assert_not_called()


# --------------------------------------------------------------------------------------------
# typewrite: blank text and the typing methods
# --------------------------------------------------------------------------------------------

class TypedMethodsSpec(Base):
    def make(self, method):
        self.cfg['input_method'] = method
        self.controller = mock.Mock(name='controller')
        self.dotool = mock.Mock(name='dotool')
        with mock.patch.object(sim_mod, 'PynputController', lambda: self.controller), \
                mock.patch.object(sim_mod.subprocess, 'Popen', lambda *a, **k: self.dotool):
            sim = InputSimulator()
        sim.last_paste = RecordingLastPaste(self.events)
        self.events.clear()
        return sim

    def test_blank_text_does_nothing_for_every_method(self):
        for method in ('clipboard', 'pynput', 'ydotool', 'dotool'):
            sim = self.make(method)
            self.console.clear()
            for text in ('', '   ', '\n\t '):
                self.assertEqual(sim.typewrite(text), PasteResult(False, 0, None))
                self.assertEqual(sim.typewrite(text, replace=ReplaceRequest(3, None)),
                                 PasteResult(False, 0, None))
            self.assertEqual(self.effects(), [], method)
            self.assertEqual(self.controller.mock_calls, [], method)
            self.assertEqual(self.dotool.stdin.mock_calls, [], method)
            self.assertEqual(self.console, ['Nothing to insert; skipping.'] * 6)

    def test_a_take_begun_in_a_window_of_own_targets_types_nothing(self):
        # #254: the text stays on the clipboard, as when one of our windows has the focus
        sim = self.make('pynput')
        sim.route.target = mock.Mock(return_value='42')
        sim.route.set_selections = mock.Mock()
        sim.own_targets = frozenset({'42'})
        sim.remember_target_window()
        sim.own_targets = frozenset()               # the window is gone by the time of the paste
        with self.assertRaises(sim_mod.PasteNotSent) as refused:
            sim.typewrite('hello')
        self.assertEqual(refused.exception.paste_blocked, sim_mod.OWN_WINDOW)
        with self.assertRaises(sim_mod.PasteNotSent):
            sim.paste_into(sim.target_window_id, 'a session')       # not TargetWindowGone
        self.assertEqual(sim.route.set_selections.call_args_list,
                         [mock.call('hello'), mock.call('a session')])
        self.assertEqual(self.controller.mock_calls, [])

    def test_target_for_marks_the_windows_of_own_targets_only(self):
        sim = sim_mod.InputSimulator.__new__(sim_mod.InputSimulator)
        self.assertEqual([sim.target_for(w) for w in ('42', None)], ['42', None])
        sim.own_targets = frozenset({'42'})
        self.assertEqual([sim.target_for(w) for w in ('42', '43', None)], [sim_mod.OWN_TARGET, '43', None])

    def test_a_target_that_is_in_own_targets_now_types_nothing(self):
        sim = self.make('pynput')
        sim.route.set_selections = mock.Mock()
        sim.own_targets = frozenset({'42'})
        sim.target_window_id = '42'
        with self.assertRaises(sim_mod.PasteNotSent):
            sim.typewrite('hello')
        sim.route.set_selections.assert_called_once_with('hello')
        self.assertEqual(self.controller.mock_calls, [])

    def test_the_window_of_the_text_counts_not_that_of_a_newer_recording(self):
        # #254 with #296: each text brings its own window, and target_window_id may be newer
        sim = self.make('pynput')
        sim.route.set_selections = mock.Mock()
        sim.target_window_id = '43'
        for call in (lambda: sim.typewrite('hello', target=sim_mod.OWN_TARGET),
                     lambda: sim.paste_into(sim_mod.OWN_TARGET, 'hello')):
            with self.assertRaises(sim_mod.PasteNotSent) as refused:
                call()
            self.assertEqual(refused.exception.paste_blocked, sim_mod.OWN_WINDOW)
        self.assertEqual(self.controller.mock_calls, [])
        sim.target_window_id = sim_mod.OWN_TARGET
        sim.typewrite('hi', target=None)
        self.assertEqual([c.args[0] for c in self.controller.press.call_args_list], ['h', 'i'])

    def test_pynput_types_each_character_with_the_delay_after_each(self):
        sim = self.make('pynput')
        self.cfg['writing_key_press_delay'] = 0.25
        result = sim.typewrite('a中')
        self.assertEqual(self.controller.mock_calls, [
            mock.call.press('a'), mock.call.release('a'), mock.call.press('中'), mock.call.release('中')])
        self.assertEqual([e for e in self.events if e[0] == 'sleep'], [('sleep', 0.25)] * 2)
        self.assertIn(('config', ('post_processing', 'writing_key_press_delay')), self.events)
        self.assertEqual(result, PasteResult(True, 0, None))
        self.assertEqual(self.effects(), [('unsupported', 'input_method pynput cannot be replaced')])

    def test_ydotool_command(self):
        sim = self.make('ydotool')
        with mock.patch.object(sim_mod, 'run_command') as run:
            result = sim.typewrite('hi there')
        run.assert_called_once_with(['ydotool', 'type', '--key-delay', '5.0', '--', 'hi there'])
        self.assertEqual(result, PasteResult(True, 0, None))
        self.assertEqual(self.effects(), [('unsupported', 'input_method ydotool cannot be replaced')])

    def test_ydotool_failure_leaves_the_text_and_says_so(self):
        sim = self.make('ydotool')
        with mock.patch.object(sim_mod, 'run_command', return_value=False), \
                self.assertRaises(sim_mod.PasteNotSent) as caught:
            sim.typewrite('x')
        self.assertEqual(caught.exception.paste_blocked, 'not-typed')
        self.assertIn(('copy', 'x'), self.events)

    def test_dotool_writes_two_lines_and_flushes(self):
        sim = self.make('dotool')
        self.cfg['writing_key_press_delay'] = 0.01
        result = sim.typewrite('你好 ok')
        self.assertEqual(self.dotool.stdin.mock_calls, [
            mock.call.write('typedelay 10.0\n'), mock.call.write('type 你好 ok\n'), mock.call.flush()])
        self.assertEqual(result, PasteResult(True, 0, None))
        self.assertEqual(self.effects(), [('unsupported', 'input_method dotool cannot be replaced')])

    def test_quirk_dotool_passes_newlines_through(self):
        sim = self.make('dotool')
        sim.typewrite('one\ntwo')
        self.assertIn(mock.call.write('type one\ntwo\n'), self.dotool.stdin.mock_calls)

    def test_typed_methods_never_replace_and_say_why(self):
        for method in ('pynput', 'ydotool', 'dotool'):
            sim = self.make(method)
            guard = mock.Mock(return_value=None)
            with mock.patch.object(sim_mod, 'run_command'):
                result = sim.typewrite('x', replace=ReplaceRequest(5, guard))
            self.assertEqual(result, PasteResult(True, 0, f'input_method is {method}, not clipboard'))
            guard.assert_not_called()
            self.assertNotIn('BackSpace', str(self.runs()))

    def test_quirk_unknown_method_types_nothing_but_reports_pasted(self):
        sim = self.make('carrier-pigeon')
        result = sim.typewrite('x')
        self.assertEqual(result, PasteResult(True, 0, None))
        self.assertEqual(self.effects(), [
            ('unsupported', 'input_method carrier-pigeon cannot be replaced')])


# --------------------------------------------------------------------------------------------
# typewrite: clipboard method on X11
# --------------------------------------------------------------------------------------------

PASTE = ['xdotool', 'key', '--clearmodifiers', 'ctrl+v']
# the clipboard could not be had (#263)
WITHOUT = ('Clipboard: not in this test, so nobody can tell who reads the text; the old content goes back '
           'after 0.4 s.')


def backspaces(n):
    return ['xdotool', 'key', '--clearmodifiers', '--repeat', str(n), '--delay', '8', 'BackSpace']


class ClipboardX11Spec(Base):
    def make(self, target='111'):
        with mock.patch.object(sim_mod.sys, 'platform', 'linux'):
            sim = InputSimulator()
        sim.last_paste = RecordingLastPaste(self.events)
        sim.target_window_id = target
        self.events.clear()
        p = mock.patch.object(sim_mod.sys, 'platform', 'linux')
        p.start()
        self.addCleanup(p.stop)
        return sim

    def test_plain_paste_full_sequence(self):
        sim = self.make(target='111')
        self.desktop.active = '999'   # focus moved away since the hotkey
        result = sim.typewrite('你好 ')
        self.assertEqual(result, PasteResult(True, 0, None))
        seq = [e for e in self.events if e[0] in ('run', 'wm-class', 'copy', 'sleep', 'arm', 'disarm',
                                                  'synthetic-enter', 'synthetic-exit')]
        self.assertEqual(seq, [
            ('run', ['xclip', '-selection', 'clipboard', '-o']),
            ('run', ['xdotool', 'windowactivate', '--sync', '111']),
            ('sleep', 0.05),
            ('wm-class', '111'),   # paste_key_for_window
            ('wm-class', '111'),   # the log line
            ('copy', '你好 '),
            ('sleep', 0.15),
            ('run', ['xdotool', 'getactivewindow']),     # #353: is it in front?
            ('synthetic-enter', False, None),
            ('run', PASTE),
            ('arm', '你好 ', '111'),
            ('synthetic-exit',),
            ('sleep', 0.4),
            ('copy', 'OLD'),
        ])
        self.assertEqual(self.console, ['Pasting into window 111 (class unknown) with ctrl+v.', WITHOUT])

    def test_writing_key_press_delay_is_read_even_for_clipboard(self):
        sim = self.make()
        sim.typewrite('x')
        self.assertIn(('config', ('post_processing', 'writing_key_press_delay')), self.events)

    def test_falls_back_to_the_focused_window_when_none_was_remembered(self):
        sim = self.make(target=None)
        self.desktop.active = '555'
        sim.typewrite('x')
        self.assertIn(['xdotool', 'getactivewindow'], self.runs())
        self.assertIn(['xdotool', 'windowactivate', '--sync', '555'], self.runs())
        self.assertIn(('arm', 'x', '555'), self.events)

    def test_no_window_at_all_pastes_with_ctrl_v_without_activation(self):
        sim = self.make(target=None)
        self.desktop.active = ''
        result = sim.typewrite('x')
        self.assertEqual(result, PasteResult(True, 0, None))
        self.assertFalse(any(r[:2] == ['xdotool', 'windowactivate'] for r in self.runs()))
        self.assertNotIn(('sleep', 0.05), self.events)
        self.assertIn(PASTE, self.runs())
        self.assertIn(('arm', 'x', None), self.events)
        self.assertEqual(self.console, ['Pasting into window None (class unknown) with ctrl+v.', WITHOUT])

    def test_urxvt_gets_its_own_paste_key(self):
        sim = self.make(target='7')
        self.desktop.classes['7'] = 'URxvt'
        sim.typewrite('x')
        self.assertIn(['xdotool', 'key', '--clearmodifiers', 'ctrl+Meta_L+v'], self.runs())
        self.assertNotIn(PASTE, self.runs())
        self.assertEqual(self.console, ['Pasting into window 7 (class urxvt) with ctrl+Meta_L+v.', WITHOUT])

    def test_unreadable_clipboard_is_not_restored(self):
        sim = self.make()
        self.desktop.clipboard_out = (1, b'')
        sim.typewrite('x')
        self.assertEqual([e for e in self.events if e[0] == 'copy'], [('copy', 'x')])
        self.assertNotIn(('sleep', 0.4), self.events)

    def test_empty_but_readable_clipboard_is_restored(self):
        sim = self.make()
        self.desktop.clipboard_out = (0, b'')
        sim.typewrite('x')
        self.assertEqual([e for e in self.events if e[0] == 'copy'], [('copy', 'x'), ('copy', '')])

    def test_failed_paste_keystroke_disarms_and_leaves_the_text(self):
        sim = self.make()
        self.desktop.key_rc[tuple(PASTE)] = 1
        with self.assertRaises(sim_mod.PasteNotSent) as caught:
            sim.typewrite('x')
        self.assertEqual(caught.exception.paste_blocked, 'no-paste-key')
        self.assertIn(('disarm', 'the paste did not go out cleanly'), self.events)
        self.assertFalse(any(e[0] == 'arm' for e in self.events))
        self.assertNotIn(('copy', 'OLD'), self.events)

    def test_held_modifier_timeout_is_reported_and_the_paste_goes_on(self):
        sim = self.make()
        with mock.patch.object(sim_mod, 'wait_for_modifiers_released', lambda: False):
            result = sim.typewrite('x')
        self.assertTrue(result.pasted)
        self.assertEqual(self.console[0], 'A modifier key is still held after 1.5 s; pasting anyway.')

    def test_modifiers_are_awaited_before_the_clipboard_is_read(self):
        sim = self.make()
        order = []
        with mock.patch.object(sim_mod, 'wait_for_modifiers_released',
                               lambda: order.append('wait') or True), \
                mock.patch.object(sim_mod, 'read_clipboard_for_restore',
                                  lambda: order.append('read') or 'OLD'):
            sim.typewrite('x')
        self.assertEqual(order, ['wait', 'read'])

    def test_target_is_kept_after_the_paste(self):
        sim = self.make(target='111')
        sim.typewrite('x')
        self.assertEqual(sim.target_window_id, '111')

    # -- replace -----------------------------------------------------------------------------

    def test_a_target_of_its_own_and_the_remembered_one_stays(self):
        sim = self.make(target='222')               # of a newer recording
        for target, window in (('111', '111'), (None, '333')):
            with self.subTest(target=target):
                self.events.clear()
                self.desktop.active = '333'
                sim.typewrite('x', target=target)
                self.assertIn(['xdotool', 'windowactivate', '--sync', window], self.runs())
                self.assertEqual(sim.target_window_id, '222')

    def test_replace_sends_backspaces_inside_the_guarded_bracket_then_pastes(self):
        sim = self.make(target='111')
        guard = mock.Mock(return_value=None)
        result = sim.typewrite('new', replace=ReplaceRequest(4, guard))
        self.assertEqual(result._replace(ending=None), PasteResult(True, 4, None))
        guard.assert_called_once_with()
        self.assertEqual(self.effects(), [
            ('run', ['xclip', '-selection', 'clipboard', '-o']),
            ('run', ['xdotool', 'windowactivate', '--sync', '111']),
            ('run', ['xdotool', 'getactivewindow']),     # focus read back after activation
            ('copy', 'new'),
            ('run', ['xdotool', 'getactivewindow']),     # #343: still in front (part of the guard)
            ('synthetic-enter', True, None),
            ('run', backspaces(4)),                      # (x11_keys.py, which looks before each: #353)
            ('synthetic-exit',),
            ('run', ['xdotool', 'getactivewindow']),     # and before the paste key
            ('synthetic-enter', False, None),
            ('run', PASTE),
            ('arm', 'new', '111'),
            ('synthetic-exit',),
            ('copy', 'OLD'),
        ])

    def test_replace_refused_by_the_guard_degrades_to_a_plain_paste(self):
        sim = self.make()
        result = sim.typewrite('new', replace=ReplaceRequest(4, lambda: 'user-typed'))
        self.assertEqual(result, PasteResult(
            True, 0, 'the guard changed before the first BackSpace: user-typed'))
        self.assertNotIn(backspaces(4), self.runs())
        self.assertIn(PASTE, self.runs())
        self.assertIn(('arm', 'new', '111'), self.events)

    def test_replace_without_a_target(self):
        sim = self.make(target=None)
        self.desktop.active = ''
        guard = mock.Mock(return_value=None)
        result = sim.typewrite('new', replace=ReplaceRequest(4, guard))
        self.assertEqual(result, PasteResult(True, 0, 'no target window is known'))
        guard.assert_not_called()
        self.assertNotIn(backspaces(4), self.runs())

    def test_replace_when_the_target_did_not_take_focus(self):
        sim = self.make(target='111')
        self.desktop.active = '222'
        self.desktop.activate_moves_focus = False
        guard = mock.Mock(return_value=None)
        # #353: nor the paste, which would go to the other window (before: a plain paste into it)
        with self.assertRaises(sim_mod.PasteNotSent) as raised:
            sim.typewrite('new', replace=ReplaceRequest(4, guard))
        self.assertEqual(raised.exception.paste_blocked, sim_mod.ANOTHER_WINDOW)
        guard.assert_not_called()
        self.assertNotIn(backspaces(4), self.runs())
        self.assertNotIn(PASTE, self.runs())
        self.assertEqual([e for e in self.events if e[0] == 'copy'][-1], ('copy', 'new'))

    def test_failed_backspace_burst_pastes_but_does_not_arm(self):
        sim = self.make()
        self.desktop.backspace_fails = True
        result = sim.typewrite('new', replace=ReplaceRequest(4, lambda: None))
        self.assertEqual(result, PasteResult(True, 0, 'the BackSpaces could not be sent'))
        self.assertIn(PASTE, self.runs())
        self.assertIn(('disarm', 'the paste did not go out cleanly'), self.events)
        self.assertFalse(any(e[0] == 'arm' for e in self.events))

    def test_replace_of_zero_chars_sends_no_burst(self):
        sim = self.make()
        guard = mock.Mock(return_value=None)
        result = sim.typewrite('new', replace=ReplaceRequest(0, guard))
        self.assertEqual(result, PasteResult(True, 0, None))
        guard.assert_not_called()
        self.assertFalse(any('BackSpace' in r for r in self.runs()))

    def test_text_goes_through_argv_never_a_shell(self):
        sim = self.make()
        calls = []
        real = self.desktop.run

        def run(argv, **kw):
            calls.append(kw)
            return real(argv, **kw)
        with mock.patch.object(sim_mod.subprocess, 'run', run):
            sim.typewrite('$(rm -rf ~) `x`', replace=ReplaceRequest(2, lambda: None))
        self.assertTrue(calls)
        self.assertFalse(any(kw.get('shell') for kw in calls))


# --------------------------------------------------------------------------------------------
# typewrite: clipboard method on Windows (platform-specific)
# --------------------------------------------------------------------------------------------

class ClipboardWindowsSpec(Base):
    def setUp(self):
        super().setUp()
        self.user32 = FakeUser32(foreground=0)
        self.clipboard = RecordingClipboard(self.events)
        self.controller = mock.Mock(name='controller')
        self.controller.pressed.return_value.__enter__ = lambda s: self.events.append(('ctrl-down',))
        self.controller.pressed.return_value.__exit__ = lambda s, *a: self.events.append(('ctrl-up',))
        self.controller.press.side_effect = lambda k: self.events.append(('press', k))
        self.controller.release.side_effect = lambda k: self.events.append(('release', k))
        for p in (mock.patch.object(sim_mod.sys, 'platform', 'win32'),
                  mock.patch.object(sim_mod, '_user32', self.user32, create=True),
                  mock.patch.object(sim_mod, 'ctypes', ctypes, create=True),
                  mock.patch.object(sim_mod, 'PynputController', lambda: self.controller),
                  mock.patch.object(sim_mod, '_windows_clipboard', self.clipboard),
                  mock.patch.object(sim_mod.subprocess, 'run',
                                    mock.Mock(side_effect=AssertionError('no subprocess on Windows')))):
            p.start()
            self.addCleanup(p.stop)
        self.sim = InputSimulator()
        self.sim.last_paste = RecordingLastPaste(self.events)
        self.events.clear()

    def test_windows_paste_is_ctrl_v_through_pynput_and_arms_inside_the_bracket(self):
        self.sim.target_window_id = '42'
        result = self.sim.typewrite('中文')
        self.assertEqual(result, PasteResult(True, 0, None))
        seq = [e for e in self.events if e[0] in
               ('copy', 'sleep', 'ctrl-down', 'press', 'release', 'ctrl-up', 'arm', 'disarm',
                'synthetic-enter', 'synthetic-exit')]
        self.assertEqual(seq, [
            ('sleep', 0.05),                 # after activating the target
            ('copy', '中文'),
            ('sleep', 0.05), ('synthetic-enter', False, None),
            ('ctrl-down',), ('press', 'v'), ('release', 'v'), ('ctrl-up',),
            ('arm', '中文', '42'), ('synthetic-exit',),
            ('copy', 'OLD')])                # (win_clipboard.py waits for the reader, #387)
        self.assertEqual(self.controller.pressed.call_args, mock.call(sim_mod.Key.ctrl))
        self.assertIn(('SetForegroundWindow', 42), self.user32.calls)

    def paste_effects(self):
        keep = ('copy', 'ctrl-down', 'press', 'release', 'ctrl-up', 'arm', 'disarm',
                'synthetic-enter', 'synthetic-exit')
        return [e for e in self.events if e[0] in keep]

    def test_windows_replace_sends_backspaces_inside_the_guarded_bracket_then_pastes(self):
        # #84: the Windows quirk "a replace is never honoured" is gone
        self.sim.target_window_id = '42'
        guard = mock.Mock(return_value=None)
        result = self.sim.typewrite('new', replace=ReplaceRequest(2, guard))
        self.assertEqual(result._replace(ending=None), PasteResult(True, 2, None))
        guard.assert_called_once_with()
        backspace = sim_mod.Key.backspace
        self.assertEqual(self.paste_effects(), [
            ('copy', 'new'),
            ('synthetic-enter', True, None),
            ('press', backspace), ('release', backspace),
            ('press', backspace), ('release', backspace),
            ('synthetic-exit',),
            ('synthetic-enter', False, None),
            ('ctrl-down',), ('press', 'v'), ('release', 'v'), ('ctrl-up',),
            ('arm', 'new', '42'), ('synthetic-exit',),
            ('copy', 'OLD')])

    def test_windows_replace_without_a_target_is_not_attempted(self):
        self.sim.target_window_id = None
        guard = mock.Mock(return_value=None)
        result = self.sim.typewrite('x', replace=ReplaceRequest(3, guard))
        self.assertEqual(result, PasteResult(True, 0, 'no target window is known'))
        guard.assert_not_called()
        self.assertNotIn(('press', sim_mod.Key.backspace), self.events)

    def test_windows_replace_checks_the_foreground_window_again_inside_the_bracket(self):
        self.sim.target_window_id = '42'

        def other_window_took_the_focus():
            self.user32.foreground = 99
            return None

        guard = mock.Mock(side_effect=other_window_took_the_focus)
        # #343: nor the paste, which would go to the other window (before: a plain paste into it)
        with self.assertRaises(sim_mod.PasteNotSent) as raised:
            self.sim.typewrite('new', replace=ReplaceRequest(2, guard))
        self.assertEqual(raised.exception.paste_blocked, sim_mod.ANOTHER_WINDOW)
        self.assertNotIn(('press', sim_mod.Key.backspace), self.events)
        self.assertNotIn(('press', 'v'), self.events)

    def test_windows_replace_refused_by_the_guard_degrades_to_a_plain_paste(self):
        self.sim.target_window_id = '42'
        result = self.sim.typewrite('new', replace=ReplaceRequest(2, lambda: 'user-typed'))
        self.assertEqual(result, PasteResult(
            True, 0, 'the guard changed before the first BackSpace: user-typed'))
        self.assertNotIn(('press', sim_mod.Key.backspace), self.events)
        self.assertIn(('arm', 'new', '42'), self.events)

    def test_windows_a_key_that_fails_to_send_disarms_and_raises(self):
        self.sim.target_window_id = '42'
        self.controller.press.side_effect = OSError('SendInput failed')
        with self.assertRaises(OSError):
            self.sim.typewrite('x')
        self.assertIn(('disarm', 'the paste did not go out cleanly'), self.events)
        self.assertFalse(any(e[0] == 'arm' for e in self.events))

    def test_windows_a_text_nobody_read_stays_on_the_clipboard_and_is_reported(self):
        # #256: on the typing worker, as a dictation's paste is
        self.clipboard.verdict = win_clipboard.UNREAD
        self.sim.target_window_id = '42'
        raised = []

        def paste():
            try:
                self.sim.typewrite('x')
            except sim_mod.PasteNotSent as error:
                raised.append(error)
        worker = threading.Thread(target=paste)
        worker.start()
        worker.join()
        self.assertEqual([error.paste_blocked for error in raised], ['paste-not-read'])
        self.assertEqual([e for e in self.events if e[0] == 'copy'], [('copy', 'x')])
        self.assertEqual([e for e in self.events if e[0] in ('arm', 'disarm')],
                         [('arm', 'x', '42'), ('disarm', 'no program read the pasted text')])

    def test_windows_quirk_paste_key_override_is_logged_but_not_used(self):
        self.user32.class_name = 'URxvt'
        self.sim.target_window_id = '42'
        self.sim.typewrite('x')
        self.assertEqual(self.console[0], 'Pasting into window 42 (class urxvt) with ctrl+Meta_L+v.')
        self.assertIn(('press', 'v'), self.events)


if __name__ == '__main__':
    unittest.main()
