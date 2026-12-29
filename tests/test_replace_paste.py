# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless tests for Shift+Enter "replace the last paste in place".

Run:  DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen \
          ~/venv/whisper-nib-314/bin/python -m unittest tests.test_replace_paste

A wrong replace deletes the user's text for good, so these tests concentrate on the ways
it must NOT happen. Nothing here touches the desktop: xdotool, the clipboard and sleeping
are all stubbed and the exact command sequence is asserted, the key listener's pynput
callbacks are driven by hand, and the correction popup runs on the offscreen platform
against a temp directory of synthetic text (never the real recordings/).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from whispernib import error_log, input_simulation, win_clipboard
from whispernib import last_paste as lp
from whispernib.ui import correction_popup as cp
from whispernib.ui import motion
from whispernib.click_place import OWN
from whispernib.correction_paste import ReplaceRefused, paste_correction
from whispernib.input_simulation import InputSimulator, PasteNotSent, ReplaceRequest
from whispernib.key_listener import AnyKeyChord, KeyChord, KeyCode, KeyListener, PynputBackend
from whispernib.last_paste import LastPaste
from fake_windows_clipboard import RecordingClipboard
import fake_x11_keys
from fake_x11_clipboard import NoX11Clipboard
from test_correction_popup import make_recordings
from wait_support import assert_within
from widget_support import close_and_delete
from whispernib.ui.rec_indicator import RecIndicator
from whispernib.utils import ConfigManager

# python-xlib runs `uname -p` at its first import. Inside the Rig, which stands in for subprocess.run, that
# was recorded as a key of ours, and with the false answer the import failed and came again at each paste.
with contextlib.suppress(ImportError):
    import Xlib.support.unix_connect  # noqa: F401

APP = QApplication.instance() or QApplication(sys.argv)

# What the newest synthetic index.tsv line (test_correction_popup.make_recordings) pastes as.
NEWEST = '測試句子編號11 hello 11 '
BACKSPACE = ['xdotool', 'key', '--clearmodifiers', '--repeat', str(len(NEWEST)),
             '--delay', '8', 'BackSpace']
PASTE = ['xdotool', 'key', '--clearmodifiers', 'ctrl+v']


class Desktop:
    """What click_place.py would answer."""

    def __init__(self, at=None, front='111', drag=False, touch=False):
        self.place, self.front, self.drag, self.touch = at, front, drag, touch

    def at(self, x, y, target):
        return self.place

    def foreground(self):
        return self.front

    def dragging(self):
        return self.drag

    def unseen_input(self):
        return self.touch


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class Rig:
    """An InputSimulator whose every outside effect is recorded, in order, in `events`."""

    def __init__(self, test, clock=None):
        self.events = []
        self.messages = []  # what the user was told (announce)
        self.refusals = []  # what went to error_log (report)
        self.console = []  # the simulator's own chatter
        self.active = '111'
        self.returncodes = {}  # tuple(argv) -> returncode
        self.clock = clock or FakeClock()
        self.on_run = None  # called with argv just before a stubbed subprocess.run answers

        sim = InputSimulator.__new__(InputSimulator)
        sim.input_method = 'clipboard'
        sim.dotool_process = None
        sim.target_window_id = '111'
        sim.last_paste = LastPaste(clock=self.clock.now, monitor_ok=lambda: True)
        self.sim = sim

        def run(argv, **kwargs):
            before = self.events[-1] if self.events else ('', [''])
            if argv[-1] == 'BackSpace' and before[0] == 'run' and before[1][-1] == 'BackSpace':
                before[1][4] = str(int(before[1][4]) + 1)       # one event for the whole deletion
            else:
                self.events.append(('run', list(argv)))
            if self.on_run:
                self.on_run(list(argv))
            return SimpleNamespace(returncode=self.returncodes.get(tuple(argv), 0))

        def xdotool(*args, **kwargs):
            self.events.append(('xdotool', list(args)))
            return ''

        patches = [
            mock.patch.object(input_simulation.subprocess, 'run', run),
            mock.patch.object(input_simulation.x11_keys, 'backspaces', fake_x11_keys.keyboard(
                lambda _number: run(fake_x11_keys.deleted(1)).returncode == 0,
                lambda: input_simulation.active_window_id())),
            # (a correction panel asks the desktop for less motion, with a program of its own)
            mock.patch.object(motion, 'client_animations_enabled', lambda: None),
            mock.patch.object(input_simulation, '_xdotool', xdotool),
            mock.patch.object(input_simulation, 'active_window_id', lambda: self.active),
            mock.patch.object(input_simulation.pyperclip, 'paste', lambda: 'OLD'),
            mock.patch.object(input_simulation, 'read_clipboard_for_restore', lambda: 'OLD'),
            mock.patch.object(input_simulation, 'wait_for_modifiers_released', lambda: True),
            mock.patch.object(input_simulation, 'wait_for_keys_before_deletion', lambda: True),
            mock.patch.object(input_simulation, '_x11_clipboard', NoX11Clipboard()),
            mock.patch.object(input_simulation.pyperclip, 'copy',
                              lambda t: self.events.append(('copy', t))),
            mock.patch.object(input_simulation.time, 'sleep', lambda s: None),
            # (the developer's own screen may be locked)
            mock.patch.object(input_simulation.session_lock, 'is_locked', lambda: None),
            mock.patch.object(ConfigManager, 'get_config_value', lambda *a, **k: 0.0),
            mock.patch.object(ConfigManager, 'console_print', lambda m: self.console.append(m)),
        ]
        for patch in patches:
            patch.start()
            test.addCleanup(patch.stop)

    def sends(self):
        """Just the clipboard writes and xdotool key bursts, in order."""
        return [e for e in self.events if e[0] in ('copy', 'run')]

    def announce(self, kind, message):
        self.messages.append(f'[{kind}] {message}')

    def correct(self, text='fixed text', target='111', row=0, verified=True,
                original='測試句子編號11 hello 11', add_space=True):
        sub = cp.Submission(verified, row, original)
        paste_correction(self.sim, text, target, sub, add_space, self.announce,
                         self.refusals.append)

    def key(self, code=KeyCode.A, press=True, activation=False):
        self.sim.last_paste.on_activity('key', code, press, activation)

    def click(self, press=True):
        self.sim.last_paste.on_activity('mouse', KeyCode.MOUSE_LEFT, press, point=(5, 5))

    def dictate(self, text=NEWEST):
        self.sim.typewrite(text)
        self.clock.advance(1.0)  # the user acts well after the paste's echo window
        self.events.clear()
        self.messages.clear()


class LastPasteStateTests(unittest.TestCase):
    """The tracker alone: which events disarm it and which guard refuses a replace."""

    def setUp(self):
        self.clock = FakeClock()
        self.popup_open = False
        self.lp = LastPaste(popup_active=lambda: self.popup_open, monitor_ok=lambda: True,
                            clock=self.clock.now)
        self.lp.arm(NEWEST, '111')

    def ok(self, **overrides):
        args = dict(expected_text=NEWEST, target='111', row=0)
        args.update(overrides)
        return self.lp.replace_blocker(**args)

    def test_a_fresh_armed_paste_may_be_replaced(self):
        self.assertIsNone(self.ok())

    # -- one guard each --------------------------------------------------------

    def test_guard_not_newest_row(self):
        self.assertIn('not-newest-row', self.ok(row=1))

    def test_guard_nothing_pasted(self):
        self.assertIn('nothing-pasted', LastPaste(monitor_ok=lambda: True).replace_blocker(NEWEST, '111', 0))

    def test_guard_disarmed(self):
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertIn('disarmed', self.ok())

    def test_guard_text_mismatch(self):
        self.assertIn('text-mismatch', self.ok(expected_text=NEWEST + 'x'))
        self.assertIn('text-mismatch', self.ok(expected_text=NEWEST.rstrip()))

    def test_guard_target_mismatch(self):
        self.assertIn('target-mismatch', self.ok(target='222'))
        self.assertIn('target-mismatch', self.ok(target=None))

    def test_guard_no_activity_monitor(self):
        self.lp.monitor_ok = lambda: False
        self.assertIn('no-activity-monitor', self.ok())

    def test_guard_unsafe_text(self):
        for text in ('é combining ', 'line\nbreak ', 'family \U0001F468‍\U0001F469 ',
                     'thumb \U0001F44D\U0001F3FD ', 'flag \U0001F1F9\U0001F1FC ', '각 '):
            self.lp.arm(text, '111')
            self.assertIn('unsafe-text', self.ok(expected_text=text), repr(text))

    def test_no_character_that_joins_its_neighbour_is_safe(self):
        # #353: halfwidth katakana with a voiced mark were let through. So all of Unicode, asked of Qt; and of
        # the Unicode standard for the Thai one, which Qt cuts off.
        from PySide6.QtCore import QTextBoundaryFinder

        def one_cluster(text):
            finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
            return finder.toNextBoundary() == len(text.encode('utf-16-le')) // 2
        self.assertTrue(one_cluster('\uff76\uff9e'), 'control')
        joining = [f'{cp:X}' for cp in (*range(0x20, 0xD800), *range(0xE000, 0x110000))
                   if lp.backspace_unsafe(char := chr(cp)) is None
                   and any(map(one_cluster, ('a' + char, char * 2, char + 'a')))]
        self.assertEqual(joining, [])
        self.assertIsNotNone(lp.backspace_unsafe('\u0e01\u0e33'))

    def test_guard_too_long(self):
        text = 'a' * (lp.MAX_REPLACE_CHARS + 1)
        self.lp.arm(text, '111')
        self.assertIn('too-long', self.ok(expected_text=text))

    def test_cjk_ascii_and_punctuation_are_safe(self):
        text = '這是測試，OK? 12 `^ '
        self.lp.arm(text, '111')
        self.assertIsNone(self.ok(expected_text=text))

    # -- what disarms ----------------------------------------------------------

    def test_a_plain_letter_disarms(self):
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertFalse(self.lp.armed)

    def test_an_unmapped_key_disarms(self):
        self.lp.on_activity('key', None, True)
        self.assertFalse(self.lp.armed)

    def test_a_mouse_press_disarms_any_button_even_an_unmapped_one(self):
        self.lp.on_activity('mouse', None, True)
        self.assertFalse(self.lp.armed)

    def test_a_release_alone_does_not_disarm(self):
        self.lp.on_activity('key', KeyCode.A, False)
        self.lp.on_activity('mouse', KeyCode.MOUSE_LEFT, False)
        self.assertTrue(self.lp.armed)

    # -- what does not -----------------------------------------------------------

    def test_a_key_while_the_popup_is_in_use_does_not_disarm(self):
        self.popup_open = True
        self.lp.desktop = Desktop(front='222')
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertTrue(self.lp.armed)
        self.popup_open = False
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertFalse(self.lp.armed)

    def test_a_click_while_the_popup_is_in_use_does_not_disarm(self):
        self.popup_open = True
        self.lp.desktop = Desktop(at=OWN)
        self.lp.on_activity('mouse', KeyCode.MOUSE_LEFT, True, point=(5, 5))
        self.assertTrue(self.lp.armed)

    def test_a_click_with_the_popup_closed_disarms(self):
        self.lp.on_activity('mouse', KeyCode.MOUSE_LEFT, True)
        self.assertFalse(self.lp.armed)

    def test_a_key_inside_a_synthetic_send_does_not_disarm(self):
        with self.lp.synthetic():
            self.lp.on_activity('key', KeyCode.A, True)
        self.assertTrue(self.lp.armed)

    def test_a_key_inside_the_echo_window_does_not_disarm_but_one_after_it_does(self):
        with self.lp.synthetic():
            pass
        self.clock.advance(lp.SUPPRESS_MARGIN / 2)
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertTrue(self.lp.armed)
        self.clock.advance(lp.SUPPRESS_MARGIN)  # now well past the window
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertFalse(self.lp.armed)

    def test_bare_modifiers_do_not_disarm(self):
        for code in lp.MODIFIER_KEYS:
            self.lp.on_activity('key', code, True)
        self.assertTrue(self.lp.armed)

    def test_super_q_does_not_disarm(self):
        self.lp.on_activity('key', KeyCode.META_LEFT, True)
        self.lp.on_activity('key', KeyCode.Q, True)
        self.assertTrue(self.lp.armed)

    def test_a_key_after_super_is_released_disarms(self):
        self.lp.on_activity('key', KeyCode.META_RIGHT, True)
        self.lp.on_activity('key', KeyCode.META_RIGHT, False)
        self.lp.on_activity('key', KeyCode.Q, True)
        self.assertFalse(self.lp.armed)

    def test_a_super_whose_release_was_lost_stops_excusing_keys_after_the_ttl(self):
        self.lp.on_activity('key', KeyCode.META_LEFT, True)
        self.clock.advance(lp.META_HOLD_TTL + 1)
        self.lp.on_activity('key', KeyCode.A, True)
        self.assertFalse(self.lp.armed)

    def test_activation_keys_do_not_disarm_but_the_same_key_typed_does(self):
        self.lp.on_activity('key', KeyCode.F13, True, True)
        self.lp.on_activity('key', KeyCode.SPACE, True, True)  # ctrl+shift+space completed
        self.assertTrue(self.lp.armed)
        self.lp.on_activity('key', KeyCode.SPACE, True, False)  # an ordinary space
        self.assertFalse(self.lp.armed)

    def test_an_error_in_the_handler_fails_closed(self):
        self.lp.popup_active = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            self.lp.on_activity('key', KeyCode.A, True)
        self.assertFalse(self.lp.armed)


class ReplaceSequenceTests(unittest.TestCase):
    """Exact xdotool/clipboard command sequences through the real InputSimulator."""

    def setUp(self):
        self.rig = Rig(self)

    def test_dictation_paste_arms_with_the_exact_text_and_target(self):
        self.rig.sim.typewrite(NEWEST)
        last = self.rig.sim.last_paste
        self.assertEqual((last.text, last.target, last.armed), (NEWEST, '111', True))
        self.assertEqual(self.rig.sends(), [('copy', NEWEST), ('run', PASTE), ('copy', 'OLD')])

    def test_nothing_to_insert_arms_nothing(self):
        self.rig.sim.typewrite('   ')
        self.assertIsNone(self.rig.sim.last_paste.text)
        self.assertEqual(self.rig.sends(), [])

    def test_a_failed_paste_keystroke_does_not_arm(self):
        self.rig.returncodes[tuple(PASTE)] = 1
        with self.assertRaises(PasteNotSent):
            self.rig.sim.typewrite(NEWEST)
        self.assertFalse(self.rig.sim.last_paste.armed)
        self.assertEqual(self.rig.sends()[-2:], [('copy', NEWEST), ('run', PASTE)], 'the text stays')

    def test_replace_sends_one_backspace_burst_then_pastes(self):
        self.rig.dictate()
        self.rig.correct('fixed text')
        self.assertEqual(self.rig.sends(), [
            ('copy', 'fixed text '), ('run', BACKSPACE), ('run', PASTE), ('copy', 'OLD')])
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(NEWEST)} chars'])

    def test_replace_burst_length_counts_code_points_including_the_trailing_space(self):
        text = '共七個字 abc '
        self.rig.dictate(text)
        self.rig.correct('x', original=text[:-1])
        burst = [e for e in self.rig.sends() if e[0] == 'run'][0][1]
        self.assertEqual(burst[burst.index('--repeat') + 1], str(len(text)))
        self.assertEqual(len(text), 9)

    def test_replace_never_uses_ctrl_h(self):
        self.rig.dictate()
        self.rig.correct()
        flat = [a for e in self.rig.events if e[0] == 'run' for a in e[1]]
        self.assertIn('BackSpace', flat)
        self.assertNotIn('ctrl+h', flat)

    def test_replace_without_a_trailing_space_setting(self):
        self.rig.dictate('no trailing space')
        self.rig.correct('fixed', original='no trailing space', add_space=False)
        burst = [e for e in self.rig.sends() if e[0] == 'run'][0][1]
        self.assertEqual(burst[burst.index('--repeat') + 1], str(len('no trailing space')))
        self.assertEqual(self.rig.sends()[0], ('copy', 'fixed'))

    def test_after_a_replace_the_last_paste_is_the_new_text_and_still_armed(self):
        self.rig.dictate()
        self.rig.correct('fixed text')
        last = self.rig.sim.last_paste
        self.assertEqual((last.text, last.target, last.armed), ('fixed text ', '111', True))

    def test_correcting_the_same_entry_twice_replaces_the_previous_correction(self):
        # The second Shift+Enter must delete the FIRST correction (now on screen), not
        # fall back to a plain paste that leaves two copies side by side.
        self.rig.dictate()
        self.rig.correct('first fix')
        self.rig.events.clear()
        self.rig.messages.clear()
        self.rig.correct('second fix')
        burst = [e for e in self.rig.sends() if e[0] == 'run'][0][1]
        self.assertIn('BackSpace', burst)
        self.assertEqual(burst[burst.index('--repeat') + 1], str(len('first fix ')))
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len("first fix ")} chars'])

    def test_a_new_dictation_clears_the_correction_link(self):
        self.rig.dictate()
        self.rig.correct('first fix')
        self.rig.dictate('another dictation ')
        self.assertIsNone(self.rig.sim.last_paste.correction_of)

    def test_the_window_is_activated_before_any_backspace(self):
        self.rig.dictate()
        self.rig.correct()
        kinds = [(e[0], e[1][0] if e[0] == 'xdotool' else None) for e in self.rig.events]
        self.assertEqual(kinds[0], ('xdotool', 'windowactivate'))

    # -- each guard independently forces a plain paste, and is named -------------

    def assert_plain(self, reason, **kw):
        self.rig.correct(**kw)
        self.assertEqual(self.rig.sends(), [
            ('copy', 'fixed text '), ('run', PASTE), ('copy', 'OLD')])
        self.assertEqual(len(self.rig.messages), 1)
        self.assertTrue(self.rig.messages[0].startswith('[plain] plain paste (reason: '), self.rig.messages)
        self.assertIn(reason, self.rig.messages[0])

    def test_not_the_newest_row_is_a_plain_paste(self):
        self.rig.dictate()
        self.assert_plain('not-newest-row', row=3)

    def test_a_keystroke_since_the_paste_is_a_plain_paste(self):
        self.rig.dictate()
        self.rig.key(KeyCode.A)
        self.assert_plain('disarmed', row=0)

    def test_a_click_since_the_paste_is_a_plain_paste(self):
        self.rig.dictate()
        self.rig.click()
        self.assert_plain('disarmed')

    def test_a_text_mismatch_is_a_plain_paste(self):
        self.rig.dictate()
        self.assert_plain('text-mismatch', original='something else entirely')

    def test_a_different_target_is_a_plain_paste(self):
        self.rig.dictate()
        self.rig.active = '222'
        self.assert_plain('target-mismatch', target='222')

    def test_nothing_pasted_yet_is_a_plain_paste(self):
        self.assert_plain('nothing-pasted')

    def test_unsafe_text_is_a_plain_paste(self):
        self.rig.dictate('é ')
        self.assert_plain('unsafe-text', original='é')

    def test_plain_enter_never_replaces(self):
        self.rig.dictate()
        self.rig.correct(verified=False)
        self.assertEqual(self.rig.sends(), [
            ('copy', 'fixed text '), ('run', PASTE), ('copy', 'OLD')])
        self.assertEqual(self.rig.messages, [])

    def test_a_plain_popup_paste_becomes_the_new_last_paste(self):
        self.rig.dictate()
        self.rig.correct(verified=False)
        last = self.rig.sim.last_paste
        self.assertEqual((last.text, last.armed), ('fixed text ', True))

    # -- Shift is still down from Shift+Enter ------------------------------------------

    def in_order(self, verified=True, window='urxvt'):
        """What is waited for and sent, in order: 'any' (every modifier up), 'deletion' (all but Shift), a pause."""
        found = []
        patch = mock.patch.object(input_simulation, 'window_class', lambda _window: window)
        patch.start()
        self.addCleanup(patch.stop)
        with mock.patch.object(input_simulation, 'wait_for_modifiers_released', lambda: found.append('any') or True), \
                mock.patch.object(input_simulation, 'wait_for_keys_before_deletion',
                                  lambda: found.append('deletion') or True), \
                mock.patch.object(input_simulation.time, 'sleep', lambda s: found.append(('pause', s))):
            self.rig.on_run = lambda argv: found.append(argv[-1])
            self.rig.correct(verified=verified)
        # (between two BackSpaces nothing is waited for; and what comes after the paste key is not asked here)
        found = ['paste key' if e in ('ctrl+v', 'ctrl+Meta_L+v') else e for e in found]
        found = found[:found.index('paste key') + 1]
        return [e for i, e in enumerate(found) if i == 0 or e != 'BackSpace' or found[i - 1] != 'BackSpace']

    def test_the_deletion_does_not_wait_for_shift_and_the_paste_key_does(self):
        self.rig.dictate()
        order = [e for e in self.in_order() if not isinstance(e, tuple)]
        self.assertEqual(order, ['deletion', 'BackSpace', 'any', 'paste key'])

    def test_where_shift_backspace_may_be_another_key_shift_is_waited_for_first(self):
        for window in ('xterm', 'org.wezfurlong.wezterm', 'firefox', ''):
            with self.subTest(window):
                self.rig.dictate()
                order = [e for e in self.in_order(window=window) if not isinstance(e, tuple)]
                self.assertEqual(order[:2], ['any', 'BackSpace'])
                self.assertNotIn('deletion', order)

    def test_the_clipboard_gets_its_time_while_the_old_text_is_deleted(self):
        self.rig.dictate()
        order = self.in_order()
        first, key = order.index('BackSpace'), order.index('paste key')
        before = sum(e[1] for e in order[:first] if isinstance(e, tuple))
        self.assertLess(before, .1, 'what the user waits for after the window is in front')
        with self.subTest('and the paste key comes no sooner after the text is on the clipboard than before'):
            pauses = [e[1] for e in order[first:key] if isinstance(e, tuple)]
            self.assertAlmostEqual(sum(pauses), input_simulation.CLIPBOARD_SETTLE_DELAY, delta=.05)

    def test_a_replacement_that_is_refused_waits_before_its_plain_paste(self):
        self.rig.dictate()
        real, asked = self.rig.active, []

        def in_front():         # another window came between: nothing is deleted
            asked.append(1)
            return '222' if len(asked) == 1 else real
        with mock.patch.object(input_simulation, 'active_window_id', in_front):
            order = [e for e in self.in_order() if not isinstance(e, tuple)]
        self.assertEqual(order, ['deletion', 'any', 'paste key'])

    def test_enter_waits_as_before(self):
        self.rig.dictate()
        order = [e for e in self.in_order(verified=False) if not isinstance(e, tuple)]
        self.assertEqual(order, ['any', 'paste key'])

    # -- last-moment safety --------------------------------------------------------

    def test_a_key_typed_between_the_decision_and_the_first_backspace_wins(self):
        self.rig.dictate()
        # The window activation is the last thing before the burst; a key arrives then.

        def typing_in_the_gap():
            self.rig.key(KeyCode.A)
            return self.rig.active

        with mock.patch.object(input_simulation, 'active_window_id', typing_in_the_gap):
            self.rig.correct()
        self.assertEqual(self.rig.sends(), [
            ('copy', 'fixed text '), ('run', PASTE), ('copy', 'OLD')])
        self.assertIn('the guard changed before the first BackSpace', self.rig.messages[0])
        self.assertIn('disarmed', self.rig.messages[0])

    def test_no_key_if_the_target_did_not_take_focus(self):
        # (#353: before, a plain paste, into the other window)
        self.rig.dictate()
        self.rig.active = '999'
        with self.assertRaises(PasteNotSent) as raised:
            self.rig.correct()
        self.assertEqual(raised.exception.paste_blocked, input_simulation.ANOTHER_WINDOW)
        self.assertEqual(self.rig.sends(), [('copy', 'fixed text '), ('copy', 'fixed text ')])
        last = self.rig.sim.last_paste
        self.assertEqual((last.text, last.armed), (NEWEST, True), 'the user can try again')

    def correct_while_the_window_changes(self, fronts):
        """`fronts`: which window is in front at each look, the last one for all later looks."""
        self.rig.dictate()
        self.rig.events.clear()
        with mock.patch.object(input_simulation, 'active_window_id',
                               lambda: fronts.pop(0) if len(fronts) > 1 else fronts[0]):
            with self.assertRaises(PasteNotSent) as raised:
                self.rig.correct()
        self.assertEqual(raised.exception.paste_blocked, input_simulation.ANOTHER_WINDOW)
        self.assertNotIn(('run', PASTE), self.rig.events)
        self.assertEqual(self.rig.sends()[-1], ('copy', 'fixed text '))     # it stays on the clipboard

    def test_no_key_at_all_if_the_window_changed_before_the_first_backspace(self):
        for front in ('999', None):         # None: nobody can tell
            with self.subTest(front):
                self.correct_while_the_window_changes(['111', front])
                self.assertEqual([e for e in self.rig.sends() if e[0] == 'run'], [])

    def test_no_paste_if_the_window_changed_after_the_backspaces(self):
        # (looks: after the activation, before the deletion, before each BackSpace)
        self.correct_while_the_window_changes(['111'] * (2 + len(NEWEST)) + ['999'])
        self.assertIn(('run', BACKSPACE), self.rig.events)
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_backspaces_that_fail_half_way_are_followed_by_no_paste(self):
        # #353: a part of the old text, and the new one behind it
        self.rig.dictate()

        def run(argv):
            if argv == fake_x11_keys.deleted(1):
                sent.append(1)
                self.rig.returncodes[tuple(argv)] = int(len(sent) > 3)
        sent, self.rig.on_run = [], run
        with self.assertRaises(input_simulation.PasteNotSent) as caught:
            self.rig.correct()
        self.assertEqual((caught.exception.paste_blocked, caught.exception.replaced),
                         (input_simulation.NO_PASTE_KEY, 3))
        self.assertNotIn(('run', PASTE), self.rig.events)
        self.assertEqual(self.rig.sends()[-1], ('copy', 'fixed text '))
        self.assertIn('deleted 3 chars but the paste failed', self.rig.messages[0])
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_when_not_even_the_first_backspace_goes_out_it_pastes_but_disarms(self):
        self.rig.dictate()
        piece = fake_x11_keys.deleted(1)
        self.rig.returncodes[tuple(piece)] = 1
        self.rig.correct()
        self.assertEqual(self.rig.sends()[1:3], [('run', piece), ('run', PASTE)])
        self.assertFalse(self.rig.sim.last_paste.armed)
        self.assertIn('the BackSpaces could not be sent', self.rig.messages[0])

    def test_backspaces_sent_but_paste_failed_is_not_reported_as_a_replace(self):
        self.rig.dictate()
        self.rig.returncodes[tuple(PASTE)] = 1
        with self.assertRaises(PasteNotSent):       # the caller tells why
            self.rig.correct()
        self.assertEqual(len(self.rig.messages), 1)
        self.assertTrue(self.rig.messages[0].startswith('[failed] deleted 18 chars but the paste failed'))
        self.assertEqual(self.rig.sends()[-1], ('run', PASTE), 'the text stays on the clipboard, as it says')
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_a_screen_that_locks_after_the_deletion_is_told_with_the_count(self):
        self.rig.dictate()
        with mock.patch.object(input_simulation.session_lock, 'is_locked',
                               lambda: ('run', BACKSPACE) in self.rig.events):
            with self.assertRaises(input_simulation.PasteNotSent):
                self.rig.correct()
        self.assertIn(('run', BACKSPACE), self.rig.events)
        self.assertEqual(len(self.rig.messages), 1)
        self.assertIn(f'deleted {len(NEWEST)} chars but the paste failed', self.rig.messages[0])
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_a_paste_key_that_cannot_even_be_started_is_told_with_the_count(self):
        self.rig.dictate()

        def run(argv):
            if argv == PASTE:
                raise FileNotFoundError('xdotool')
        self.rig.on_run = run
        with self.assertRaises(PasteNotSent) as raised:
            self.rig.correct()
        self.assertEqual(raised.exception.paste_blocked, input_simulation.NO_PASTE_KEY)     # #300
        self.assertIn(f'deleted {len(NEWEST)} chars but the paste failed', self.rig.messages[0])
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_everybody_who_waits_for_the_ending_hears_the_first_answer(self):
        ending, told, error = input_simulation.Ending(), [], input_simulation.PasteNotRead()
        ending.then(lambda e: told.append(('one', e)))
        ending.then(lambda e: told.append(('two', e)))
        ending.settle(error)
        ending.settle()
        ending.then(lambda e: told.append(('late', e)))
        self.assertEqual(told, [('one', error), ('two', error), ('late', error)])

    def test_x11_how_it_ended_is_told_by_who_read_the_text(self):
        from whispernib import x11_loan
        for verdict, ours, wanted in ((x11_loan.READ, False, None), (x11_loan.UNREAD, True, False),
                                      (x11_loan.UNREAD, False, True)):
            with self.subTest(verdict=verdict, ours=ours):
                loan = mock.Mock(sent=True, saved='OLD', left=False)
                ending, told, reported = input_simulation.Ending(), [], []
                loan.wait_read.return_value, loan.ours.return_value = verdict, ours
                loan.still_there.return_value, loan.give_back.return_value = ours, False
                ending.then(told.append)
                self.assertEqual(told, [])
                with mock.patch.object(input_simulation, '_x11_clipboard') as clipboard, \
                        mock.patch.object(input_simulation, '_what_became_of', lambda *a: ''):
                    clipboard.echo.return_value = None
                    input_simulation.X11Route._take_back(loan, reported.append, ending)
                self.assertEqual([None if e is None else e.text_gone for e in told], [wanted])
                # and the notice of the paste says the same (#301)
                self.assertEqual(reported, [e for e in told if e is not None])
                self.assertEqual([isinstance(e, input_simulation.PasteOvertaken) for e in reported],
                                 [wanted] if wanted is not None else [])

    def test_a_screen_that_is_locked_before_the_deletion_deletes_nothing(self):
        self.rig.dictate()
        self.rig.events.clear()
        with mock.patch.object(input_simulation.session_lock, 'is_locked', lambda: True):
            with self.assertRaises(input_simulation.PasteNotSent):
                self.rig.correct()
        self.assertEqual([e for e in self.rig.sends() if e[0] == 'run'], [])
        self.assertEqual(self.rig.messages, [])

    def test_the_notice_does_not_offer_what_somebody_else_has_copied(self):
        said = ('[failed] deleted 18 chars but the paste failed; something else is on the clipboard, the corrected '
                'text is in the correction window')
        self.rig.dictate()
        overtaken = input_simulation.PasteOvertaken()
        overtaken.replaced = 18
        with mock.patch.object(self.rig.sim, 'typewrite', side_effect=overtaken), \
                self.assertRaises(input_simulation.PasteOvertaken):     # the caller tells why
            self.rig.correct()
        self.assertEqual(self.rig.messages, [said])
        # the key went out, and it is known only later that nobody read the text (#301 with #352)
        self.rig.messages.clear()
        ending = input_simulation.Ending()
        result = input_simulation.PasteResult(True, 18, None, ending=ending)
        with mock.patch.object(self.rig.sim, 'typewrite', return_value=result):
            self.rig.correct()
        self.assertEqual(self.rig.messages, [])
        ending.settle(input_simulation.PasteOvertaken())
        self.assertEqual(self.rig.messages, [said])

    def test_the_notice_names_no_number_when_the_user_came_between(self):
        # #353: "deleted 9 chars" was said when Ctrl + A had come between and everything was gone
        for reason, number in ((input_simulation.INTERRUPTED, False), (input_simulation.ANOTHER_WINDOW, True)):
            with self.subTest(reason):
                self.rig.dictate()
                self.rig.messages.clear()
                error = PasteNotSent(reason)
                error.replaced = 9
                with mock.patch.object(self.rig.sim, 'typewrite', side_effect=error), \
                        self.assertRaises(PasteNotSent):
                    self.rig.correct()
                (said,) = self.rig.messages
                self.assertEqual('9' in said, number, said)
                self.assertEqual('look how much' in said, not number, said)
                self.assertIn('on the clipboard, press Ctrl+V', said)

    def test_our_own_sends_do_not_disarm_through_the_echo(self):
        self.rig.dictate()

        armed_when_each_burst_starts = []

        def echo(argv):  # pynput reports our synthetic keys while xdotool runs
            armed_when_each_burst_starts.append(self.rig.sim.last_paste.armed)
            self.rig.key(KeyCode.BACKSPACE if 'BackSpace' in argv else KeyCode.V)

        self.rig.on_run = echo
        self.rig.correct()
        # The paste burst starts only after the BackSpace burst's echo has been reported:
        # that echo must not have disarmed anything in between.
        self.assertEqual(armed_when_each_burst_starts, [True] * (len(NEWEST) + 1))
        self.assertTrue(self.rig.sim.last_paste.armed)
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(NEWEST)} chars'])

    def test_a_key_after_the_echo_window_disarms_the_new_paste(self):
        self.rig.dictate()
        self.rig.correct()
        self.rig.clock.advance(lp.SUPPRESS_MARGIN * 3)
        self.rig.key(KeyCode.A)
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_other_input_methods_disarm_and_say_so(self):
        self.rig.dictate()
        self.rig.sim.input_method = 'ydotool'
        with mock.patch.object(input_simulation, 'run_command'):
            result = self.rig.sim.typewrite('typed ', replace=ReplaceRequest(3, lambda: None))
        self.assertEqual((result.pasted, result.replaced), (True, 0))
        self.assertIn('not clipboard', result.note)
        self.assertFalse(self.rig.sim.last_paste.armed)


class PopupIntegrationTests(unittest.TestCase):
    """The popup's Shift+Enter through main's paste_correction wiring."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        os.environ[cp.RECORDINGS_DIR_ENV] = self._tmp.name
        make_recordings(self._tmp.name)
        self.rig = Rig(self)
        self.orig_active = cp.active_window_id
        cp.active_window_id = lambda: '111'
        self.popup = cp.CorrectionPopup()
        self.rig.sim.last_paste.popup_active = self.popup.in_use
        self.popup.paste_requested.connect(
            lambda text, target: paste_correction(
                self.rig.sim, text, target, self.popup.submission, True, self.rig.announce))
        identity = mock.patch.object(input_simulation, 'window_identity', lambda window: (1, 'editor'))
        identity.start()
        self.addCleanup(identity.stop)
        for wav, _text in cp.read_recent():     # each was dictated into the one window (#289)
            self.rig.sim.entry_windows.note(wav, window=input_simulation.EntryWindow('111', (1, 'editor')))
        self.rig.dictate(NEWEST)

    def tearDown(self):
        close_and_delete(self.popup)
        cp.active_window_id = self.orig_active
        os.environ.pop(cp.RECORDINGS_DIR_ENV, None)
        self._tmp.cleanup()

    def set_keyboard(self, has):
        """The offscreen platform never activates windows, so report the activation change
        the way an X11 window manager's focus event would."""
        with mock.patch.object(self.popup, 'isActiveWindow', return_value=has):
            QApplication.sendEvent(self.popup, QEvent(QEvent.ActivationChange))

    def submit(self, modifier):
        self.popup.open_popup()
        self.popup.edit.setPlainText('fixed text')
        QTest.keyClick(self.popup.edit, Qt.Key_Return, modifier)
        self.wait_for_the_paste()

    def wait_for_the_paste(self):
        """The popup hands the text over after PASTE_DELAY_MS; paste_correction then runs to the
        end inside that one call, so its first clipboard write means the whole send is recorded."""
        assert_within(self, lambda: self.rig.sends(), 'the delayed paste to reach the simulator')

    def test_shift_enter_on_the_newest_row_replaces(self):
        self.submit(Qt.ShiftModifier)
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(NEWEST)} chars'])
        self.assertEqual(self.rig.sends()[1:3], [('run', BACKSPACE), ('run', PASTE)])

    def test_enter_on_the_newest_row_is_a_plain_paste_with_no_message(self):
        self.submit(Qt.NoModifier)
        self.assertEqual(self.rig.messages, [])
        self.assertEqual(self.rig.sends(), [
            ('copy', 'fixed text '), ('run', PASTE), ('copy', 'OLD')])

    def test_shift_enter_on_an_older_row_is_a_plain_paste_naming_the_row_guard(self):
        self.popup.open_popup()
        self.popup.list.setCurrentRow(1)
        self.popup.edit.setPlainText('corrected')
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.wait_for_the_paste()
        self.assertIn('not-newest-row', self.rig.messages[0])
        self.assertEqual([e for e in self.rig.sends() if e[0] == 'run'], [('run', PASTE)])

    def test_the_submission_is_only_visible_during_the_emission(self):
        self.submit(Qt.ShiftModifier)
        self.assertIsNone(self.popup.submission)

    def test_the_popup_counts_as_in_use_while_open_and_briefly_after_closing(self):
        self.assertFalse(self.popup.in_use())
        self.popup.open_popup()
        self.set_keyboard(True)
        self.assertTrue(self.popup.in_use())
        self.popup.close()
        self.assertTrue(self.popup.in_use())  # the Enter that closed it is still in flight
        self.popup._lost_keyboard_at -= cp.IN_USE_GRACE_S * 2
        self.assertFalse(self.popup.in_use())

    def test_a_visible_popup_that_lost_the_keyboard_is_not_in_use(self):
        self.popup.open_popup()
        self.set_keyboard(True)
        self.set_keyboard(False)  # focus-follows-mouse moved the keyboard to another window
        self.assertTrue(self.popup.isVisible())
        self.popup._lost_keyboard_at -= cp.IN_USE_GRACE_S * 2
        self.assertFalse(self.popup.in_use())

    def test_keys_for_the_popup_do_not_disarm_but_keys_elsewhere_do(self):
        self.popup.open_popup()
        self.set_keyboard(True)
        self.rig.sim.last_paste.desktop = Desktop(at=OWN, front='222')
        self.rig.key(KeyCode.A)
        self.rig.click()
        self.assertTrue(self.rig.sim.last_paste.armed)
        self.popup.close()
        self.popup._lost_keyboard_at -= cp.IN_USE_GRACE_S * 2
        self.rig.key(KeyCode.A)
        self.assertFalse(self.rig.sim.last_paste.armed)


class FakeListener:
    log = []

    def __init__(self, name, **callbacks):
        self.name = name

    def start(self):
        FakeListener.log.append(('start', self.name))

    def wait(self):
        FakeListener.log.append(('wait', self.name))

    def stop(self):
        FakeListener.log.append(('stop', self.name))


class BackendTests(unittest.TestCase):
    def make_backend(self):
        backend = PynputBackend()
        backend.key_map = {'a': KeyCode.A, 'shift': KeyCode.SHIFT_LEFT, 'f13': KeyCode.F13,
                           'left': KeyCode.MOUSE_LEFT}
        self.reports = []
        backend.on_activity = lambda *args, **where: self.reports.append((*args, *where.values()))
        backend.on_input_event = lambda event: None
        return backend

    def test_every_key_is_reported_mapped_or_not(self):
        backend = self.make_backend()
        backend._on_keyboard_press('a')
        backend._on_keyboard_press('some-unmapped-key')
        backend._on_keyboard_release('a')
        self.assertEqual(self.reports, [
            ('key', KeyCode.A, True), ('key', None, True), ('key', KeyCode.A, False)])

    def test_mouse_presses_are_reported_including_unmapped_buttons(self):
        backend = self.make_backend()
        backend._on_mouse_click(3, 4, 'left', True)
        backend._on_mouse_click(3, 4, 'side-button', True)
        backend._on_mouse_click(3, 4, 'left', False)
        self.assertEqual(self.reports, [
            ('mouse', KeyCode.MOUSE_LEFT, True, (3, 4)), ('mouse', None, True, (3, 4)),
            ('mouse', KeyCode.MOUSE_LEFT, False, (3, 4))])

    def test_the_chord_sees_the_event_before_the_activity_callback(self):
        listener = KeyListener.__new__(KeyListener)
        listener.active_backend = object()
        listener.key_chord = AnyKeyChord([KeyChord({KeyCode.F13}),
                                          KeyChord({frozenset({KeyCode.CTRL_LEFT}),
                                                    frozenset({KeyCode.SHIFT_LEFT}), KeyCode.SPACE})])
        listener.callbacks = {'on_activate': [], 'on_deactivate': [], 'on_activity': []}
        seen = []
        listener.add_callback('on_activity', lambda *args: seen.append(args))
        backend = PynputBackend()
        backend.key_map = {'f13': KeyCode.F13, 'x': KeyCode.X}
        backend.on_input_event = listener.on_input_event
        backend.on_activity = listener.on_activity
        backend._on_keyboard_press('f13')
        backend._on_keyboard_release('f13')
        backend._on_keyboard_press('x')
        self.assertEqual(seen, [
            ('key', KeyCode.F13, True, True), ('key', KeyCode.F13, False, False),
            ('key', KeyCode.X, True, False)])

    def test_a_raising_activity_callback_does_not_kill_the_listener_thread(self):
        backend = self.make_backend()
        backend.on_activity = mock.Mock(side_effect=RuntimeError('boom'))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            backend._on_keyboard_press('a')  # must not propagate into pynput
        self.assertIn('activity callback failed', out.getvalue())

    def test_only_pynput_claims_to_report_activity(self):
        self.assertTrue(PynputBackend.reports_activity)
        from whispernib.key_listener import EvdevBackend
        self.assertFalse(EvdevBackend.reports_activity)

    def test_it_is_listening_only_while_both_listeners_really_run(self):
        backend = self.make_backend()
        self.assertFalse(backend.listening)  # never started
        keyboard = SimpleNamespace(running=True, is_alive=lambda: True, stop=lambda: None)
        mouse = SimpleNamespace(running=True, is_alive=lambda: True, stop=lambda: None)
        backend.keyboard_listener, backend.mouse_listener = keyboard, mouse
        self.assertTrue(backend.listening)
        keyboard.running = False  # stopped, or its callback raised
        self.assertFalse(backend.listening)
        keyboard.running = True
        mouse.is_alive = lambda: False  # the hook thread died
        self.assertFalse(backend.listening)
        backend.stop()
        self.assertFalse(backend.listening)

    def test_a_restart_stops_the_old_listeners_only_after_the_new_ones_listen(self):
        backend = self.make_backend()
        backend.keyboard = SimpleNamespace(Listener=lambda **kw: FakeListener('kb2', **kw))
        backend.mouse = SimpleNamespace(Listener=lambda **kw: FakeListener('mouse2', **kw))
        backend.keyboard_listener = FakeListener('kb1')
        backend.mouse_listener = FakeListener('mouse1')
        FakeListener.log = []
        backend.start()
        log = FakeListener.log
        stops = [i for i, e in enumerate(log) if e[0] == 'stop']
        waits = [i for i, e in enumerate(log) if e[0] == 'wait']
        self.assertEqual(sorted(log[i][1] for i in stops), ['kb1', 'mouse1'])
        self.assertEqual(sorted(log[i][1] for i in waits), ['kb2', 'mouse2'])
        self.assertLess(max(waits), min(stops))
        self.assertEqual((backend.keyboard_listener.name, backend.mouse_listener.name),
                         ('kb2', 'mouse2'))

    def test_a_listener_that_never_becomes_ready_does_not_hang_start(self):
        class NeverReady(FakeListener):
            def wait(self):
                threading.Event().wait(3)

        backend = self.make_backend()
        backend.keyboard = SimpleNamespace(Listener=lambda **kw: NeverReady('kb'))
        backend.mouse = SimpleNamespace(Listener=lambda **kw: NeverReady('mouse'))
        real_wait = PynputBackend._wait_until_listening
        with mock.patch.object(PynputBackend, '_wait_until_listening',
                               staticmethod(lambda listener, timeout=0.05: real_wait(listener, timeout))):
            started = time.monotonic()
            backend.start()
        # not the 3 s each wait() takes; halfway to that, out of reach of a stall (0.4 s at most)
        self.assertLess(time.monotonic() - started, 2.0)


class FakeWindowsKeyboard:
    """The pynput Controller on Windows. Like the low-level keyboard hook, it reports every key
    it sends to the activity handler (when the rig's `echo` is on)."""

    CODES = {input_simulation.Key.backspace: KeyCode.BACKSPACE,
             input_simulation.Key.ctrl: KeyCode.CTRL_LEFT, 'v': KeyCode.V}

    def __init__(self, rig):
        self.rig = rig
        self.fail_on = None

    def press(self, key):
        if key == self.fail_on:
            raise OSError('SendInput failed')
        self.rig.armed_at_press.append(self.rig.sim.last_paste.armed)
        self.rig.events.append(('press', key))
        self.rig.echo_key(self.CODES.get(key), True)

    def release(self, key):
        self.rig.events.append(('release', key))
        self.rig.echo_key(self.CODES.get(key), False)

    @contextlib.contextmanager
    def pressed(self, *keys):
        for key in keys:
            self.press(key)
        try:
            yield
        finally:
            for key in reversed(keys):
                self.release(key)


class WindowsRig:
    """An InputSimulator on a fake Windows: pynput for the keys, no subprocess, no user32."""

    HWND = '4242'

    def __init__(self, test):
        self.events = []
        self.messages = []
        self.refusals = []
        self.echo = True
        self.popup_open = False
        self.focus = [self.HWND]  # what the foreground window is, one answer per read
        self.on_foreground = None  # called on every read of the foreground window
        self.armed_at_press = []  # was the paste still armed when each of our keys went out
        self.clock = FakeClock()

        sim = InputSimulator.__new__(InputSimulator)
        sim.input_method = 'clipboard'
        sim.dotool_process = None
        sim.target_window_id = self.HWND
        sim.last_paste = LastPaste(popup_active=lambda: self.popup_open,
                                   monitor_ok=lambda: True, clock=self.clock.now)
        sim.keyboard = FakeWindowsKeyboard(self)
        self.sim = sim

        def foreground():
            if self.on_foreground:
                self.on_foreground()
            return self.focus.pop(0) if len(self.focus) > 1 else self.focus[0]

        patches = [
            mock.patch.object(input_simulation.sys, 'platform', 'win32'),
            mock.patch.object(input_simulation.subprocess, 'run',
                              mock.Mock(side_effect=AssertionError('no subprocess on Windows'))),
            mock.patch.object(input_simulation, 'active_window_id', foreground),
            mock.patch.object(input_simulation, 'activate_window', lambda hwnd: None),
            mock.patch.object(input_simulation, 'window_exists', lambda hwnd: True),
            mock.patch.object(input_simulation, 'window_class', lambda hwnd: ''),
            mock.patch.object(input_simulation, '_windows_clipboard', RecordingClipboard(self.events)),
            mock.patch.object(input_simulation.time, 'sleep', lambda s: None),
            # (the developer's own screen may be locked)
            mock.patch.object(input_simulation.session_lock, 'is_locked', lambda: None),
            mock.patch.object(ConfigManager, 'get_config_value', lambda *a, **k: 0.0),
            mock.patch.object(ConfigManager, 'console_print', lambda m: None),
        ]
        for patch in patches:
            patch.start()
            test.addCleanup(patch.stop)

    def echo_key(self, code, is_press):
        if self.echo:
            self.sim.last_paste.on_activity('key', code, is_press, False)

    def keys(self):
        """The copies and the keys sent, in order."""
        return [e for e in self.events if e[0] in ('copy', 'press', 'release')]

    def backspaces(self):
        return [e for e in self.events if e == ('press', input_simulation.Key.backspace)]

    def announce(self, kind, message):
        self.messages.append(f'[{kind}] {message}')

    def correct(self, text='fixed text', target=HWND, row=0, original='測試句子編號11 hello 11', wait=True):
        sub = cp.Submission(True, row, original)
        try:
            paste_correction(self.sim, text, target, sub, True, self.announce, self.refusals.append)
        finally:
            if wait:
                self.wait_until_it_is_known()

    @staticmethod
    def wait_until_it_is_known():
        for thread in threading.enumerate():
            if thread.name == 'clipboard-later':
                thread.join(20)

    def key(self, code=KeyCode.A):
        """A key the user really pressed (the hook reports it; nothing of ours is sending)."""
        self.sim.last_paste.on_activity('key', code, True, False)

    def dictate(self, text=NEWEST):
        self.sim.typewrite(text)
        self.clock.advance(1.0)  # the user acts well after the paste's echo window
        self.events.clear()
        self.messages.clear()


CTRL_V = [('press', input_simulation.Key.ctrl), ('press', 'v'), ('release', 'v'),
          ('release', input_simulation.Key.ctrl)]


class WindowsReplaceTests(unittest.TestCase):
    """#84: Shift+Enter replaces the last paste on Windows, with pynput and a fake keyboard."""

    def setUp(self):
        self.rig = WindowsRig(self)

    def test_a_dictation_paste_arms_with_the_text_and_the_foreground_window(self):
        self.rig.sim.target_window_id = None
        self.rig.focus = ['777']
        self.rig.sim.typewrite(NEWEST)
        last = self.rig.sim.last_paste
        self.assertEqual((last.text, last.target, last.armed), (NEWEST, '777', True))
        self.assertEqual(self.rig.keys(), [('copy', NEWEST), *CTRL_V, ('copy', 'OLD')])

    def test_our_own_keys_do_not_disarm_even_when_the_hook_reports_them_late(self):
        self.rig.sim.typewrite(NEWEST)
        self.assertTrue(self.rig.sim.last_paste.armed)  # the echo came while pasting
        self.rig.clock.advance(lp.SUPPRESS_MARGIN / 2)
        self.rig.key(KeyCode.V)  # the hook thread is a little behind
        self.assertTrue(self.rig.sim.last_paste.armed)

    def test_a_key_pressed_after_the_paste_disarms(self):
        self.rig.dictate()
        self.rig.key(KeyCode.A)
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_enter_after_the_paste_refuses_the_replace_and_deletes_nothing(self):
        # Windows Terminal: Enter runs the command, the caret is on a new line, and N
        # BackSpaces would eat the new prompt.
        self.rig.dictate()
        self.rig.key(KeyCode.ENTER)
        self.rig.correct()
        self.assertEqual(self.rig.backspaces(), [])
        self.assertEqual(self.rig.keys(), [('copy', 'fixed text '), *CTRL_V, ('copy', 'OLD')])
        self.assertIn('a key was pressed after the paste', self.rig.messages[0])
        self.assertEqual(len(self.rig.refusals), 1)

    def test_typing_in_the_popup_keeps_the_paste_armed_and_the_replace_goes_ahead(self):
        self.rig.dictate()
        self.rig.popup_open = True
        self.rig.sim.last_paste.desktop = Desktop(front='222')
        for code in (KeyCode.A, KeyCode.BACKSPACE, KeyCode.ENTER):
            self.rig.key(code)
        self.rig.correct()
        self.assertEqual(len(self.rig.backspaces()), len(NEWEST))
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(NEWEST)} chars'])
        self.assertEqual(self.rig.refusals, [])

    def test_typing_outside_the_popup_disarms(self):
        self.rig.dictate()
        self.rig.popup_open = False
        self.rig.key(KeyCode.A)
        self.rig.correct()
        self.assertEqual(self.rig.backspaces(), [])

    def test_replace_sends_n_backspaces_then_ctrl_v(self):
        self.rig.dictate()
        self.rig.correct()
        backspace = input_simulation.Key.backspace
        self.assertEqual(self.rig.keys(), [
            ('copy', 'fixed text '),
            *[(action, backspace) for _ in NEWEST for action in ('press', 'release')],
            *CTRL_V, ('copy', 'OLD')])
        self.assertEqual(len(self.rig.backspaces()), len(NEWEST))

    def test_our_own_backspaces_do_not_disarm_while_they_are_sent(self):
        self.rig.dictate()
        self.rig.correct()
        # N BackSpaces and the Ctrl+V: the paste is armed at the moment every one goes out
        self.assertEqual(self.rig.armed_at_press[-(len(NEWEST) + 2):],
                         [True] * (len(NEWEST) + 2))

    def test_a_key_typed_between_the_decision_and_the_first_backspace_wins(self):
        self.rig.dictate()
        self.rig.on_foreground = lambda: self.rig.key(KeyCode.A)  # during the focus read-back
        self.rig.correct()
        self.assertEqual(self.rig.backspaces(), [])
        self.assertIn('the guard changed before the first BackSpace', self.rig.messages[0])
        self.assertIn('disarmed', self.rig.messages[0])

    def test_our_own_backspaces_and_paste_do_not_disarm_and_the_new_text_is_replaceable(self):
        self.rig.dictate()
        self.rig.correct()
        last = self.rig.sim.last_paste
        self.assertEqual((last.text, last.armed), ('fixed text ', True))
        self.rig.events.clear()
        self.rig.messages.clear()
        self.rig.correct('second fix')  # the same entry again replaces the correction
        self.assertEqual(len(self.rig.backspaces()), len('fixed text '))
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len("fixed text ")} chars'])

    def test_a_key_after_a_replace_disarms_the_new_paste(self):
        self.rig.dictate()
        self.rig.correct()
        self.rig.clock.advance(lp.SUPPRESS_MARGIN * 3)
        self.rig.key(KeyCode.A)
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_no_backspace_if_the_foreground_window_changed_before_the_first_one(self):
        self.rig.dictate()
        # the read after activation still says the target; the one inside the guarded
        # bracket, right before the first BackSpace, says another window took the focus
        for front in ('9999', None):        # None: Windows names no window in front
            with self.subTest(front):
                self.correct_while_the_window_changes([self.rig.HWND, front])
                self.assertEqual(self.rig.backspaces(), [])

    def correct_while_the_window_changes(self, fronts):
        self.rig.events.clear()
        self.rig.focus = fronts
        with self.assertRaises(PasteNotSent) as raised:
            self.rig.correct()
        self.assertEqual(raised.exception.paste_blocked, input_simulation.ANOTHER_WINDOW)
        self.assertNotIn(('press', 'v'), self.rig.events)
        self.assertEqual([e for e in self.rig.keys() if e[0] == 'copy'][-1], ('copy', 'fixed text '))
        self.assertFalse(self.rig.sim.last_paste.armed)
        self.rig.focus = [self.rig.HWND]
        self.rig.sim.typewrite(NEWEST)

    def test_the_backspaces_end_where_the_window_changes(self):
        self.another_window_after(3)

    def test_no_paste_if_the_window_changed_after_the_backspaces(self):
        self.another_window_after(len(NEWEST))

    def another_window_after(self, count):
        self.rig.dictate()
        self.rig.events.clear()

        def look():
            if len(self.rig.backspaces()) == count:
                self.rig.focus = ['9999']
        self.rig.on_foreground = look
        with self.assertRaises(PasteNotSent):
            self.rig.correct()
        self.assertEqual(len(self.rig.backspaces()), count)
        self.assertNotIn(('press', 'v'), self.rig.events)
        self.assertFalse(self.rig.sim.last_paste.armed)
        self.assertEqual(self.rig.messages, [self.deleted(count)])      # #352

    def test_no_key_if_the_target_did_not_take_focus(self):
        # (#353: before, a plain paste, into the other window)
        self.rig.dictate()
        self.correct_while_the_window_changes(['9999'])
        self.assertEqual(self.rig.backspaces(), [])

    def test_the_existing_guards_still_apply(self):
        for reason, kwargs in (('not-newest-row', dict(row=2)),
                               ('target-mismatch', dict(target='5555')),
                               ('text-mismatch', dict(original='something else entirely'))):
            with self.subTest(reason=reason):
                self.rig.dictate()
                self.rig.focus = [kwargs.get('target', self.rig.HWND)]
                self.rig.correct(**kwargs)
                self.assertEqual(self.rig.backspaces(), [])
                self.assertIn(reason, self.rig.messages[0])
                self.rig.focus = [self.rig.HWND]
        self.rig.dictate('e\u0301 ')  # a combining accent: one BackSpace may remove both
        self.rig.correct(original='e\u0301')
        self.assertIn('unsafe-text', self.rig.messages[0])

    def test_a_text_over_the_length_cap_is_not_replaced(self):
        original = 'a' * lp.MAX_REPLACE_CHARS
        self.rig.dictate(original + ' ')
        self.rig.correct(original=original)
        self.assertEqual(self.rig.backspaces(), [])
        self.assertIn('too-long', self.rig.messages[0])

    def test_without_a_keystroke_monitor_the_replace_is_refused_and_says_so(self):
        self.rig.dictate()
        self.rig.sim.last_paste.monitor_ok = lambda: False
        self.rig.correct()
        self.assertEqual(self.rig.backspaces(), [])
        self.assertIn('no-activity-monitor', self.rig.messages[0])

    def test_a_key_that_fails_to_send_leaves_nothing_armed(self):
        self.rig.sim.keyboard.fail_on = 'v'
        with self.assertRaises(OSError):
            self.rig.sim.typewrite(NEWEST)
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_a_failure_part_way_through_the_backspaces_disarms(self):
        self.rig.dictate()
        presses = []
        real_press = self.rig.sim.keyboard.press

        def flaky(key):
            presses.append(key)
            if len(presses) == 3:
                raise OSError('SendInput failed')
            real_press(key)

        self.rig.sim.keyboard.press = flaky
        with self.assertRaises(OSError):
            self.rig.correct()
        self.assertFalse(self.rig.sim.last_paste.armed)
        self.assertEqual(self.rig.messages, [self.deleted(2)])

    # -- #352: the old text goes only when the new one can come -------------------

    @staticmethod
    def deleted(count):
        return (f'[failed] deleted {count} chars but the paste failed; the corrected text is on the clipboard, '
                f'press Ctrl+V')

    def clipboard(self, **answers):
        """What the clipboard says, one answer for each question, the last one for all later ones."""
        for name, given in answers.items():
            if not isinstance(given, list):
                patch = mock.patch.object(input_simulation._windows_clipboard, name, given)
                patch.start()
                self.addCleanup(patch.stop)
                continue
            patch = mock.patch.object(input_simulation._windows_clipboard, name,
                                      lambda *a, given=given: given.pop(0) if len(given) > 1 else given[0],
                                      create=True)
            patch.start()
            self.addCleanup(patch.stop)

    def test_nothing_is_deleted_while_another_program_holds_the_clipboard(self):
        self.rig.dictate()
        self.rig.events.clear()
        self.clipboard(free=[False])
        with self.assertRaises(input_simulation.ClipboardBusy):
            self.rig.correct()
        self.assertEqual([e for e in self.rig.keys() if e[0] != 'copy'], [])
        self.assertEqual(self.rig.messages, [])
        # and once it is free, the same key replaces after all
        self.clipboard(free=[True])
        self.rig.correct()
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(NEWEST)} chars'])

    def test_what_was_copied_meanwhile_is_put_aside_before_anything_is_deleted(self):
        self.rig.dictate()
        self.rig.events.clear()
        self.clipboard(ours=[False, True])
        self.rig.correct()
        self.assertEqual(self.rig.keys()[:3], [
            ('copy', 'fixed text '), ('copy', 'fixed text '), ('press', input_simulation.Key.backspace)])

    def test_a_program_that_opened_the_clipboard_without_a_window_is_noticed(self):
        self.rig.dictate()
        self.rig.events.clear()
        self.clipboard(can_open=[False])        # and free() says True: it asks for the window
        with self.assertRaises(input_simulation.ClipboardBusy):
            self.rig.correct()
        self.assertEqual([e for e in self.rig.keys() if e[0] != 'copy'], [])
        self.assertTrue(self.rig.sim.last_paste.armed)

    def nobody_reads(self, **clipboard):
        self.rig.dictate()
        self.clipboard(wait_read=[win_clipboard.UNREAD], **clipboard)
        reported = []
        with mock.patch.object(error_log, 'report', lambda error, stage: reported.append(type(error).__name__)):
            self.rig.correct()                          # on this thread: another one waits for the reader
        self.assertEqual(len(reported), 1)
        self.assertFalse(self.rig.sim.last_paste.armed)
        return self.rig.messages

    def test_a_correction_that_nobody_read_is_no_success(self):
        self.assertEqual(self.nobody_reads(), [self.deleted(len(NEWEST))])

    def test_when_the_text_is_not_on_the_clipboard_any_more_it_says_where_it_is(self):
        said, = self.nobody_reads(keep=[False], crowded=True)
        self.assertIn(f'deleted {len(NEWEST)} chars but the paste failed; the corrected text is in the '
                      f'correction window', said)

    def unread_and_something_else_copied(self, work):
        """What `work()` does while nobody reads and the user copies: (messages, reported)."""
        self.clipboard(wait_read=[win_clipboard.UNREAD], keep=[False])
        reported = []
        with mock.patch.object(error_log, 'report', lambda error, stage: reported.append(error)):
            work()
            self.rig.wait_until_it_is_known()
        return self.rig.messages, reported

    def test_something_else_copied_before_anybody_read_it_is_no_success(self):
        # #353: "replaced" was said, although the old text is gone and the new one nowhere
        def on_the_typing_worker():
            worker = threading.Thread(target=self.rig.correct, kwargs=dict(wait=False))
            worker.start()
            worker.join(20)
        for way in (lambda: self.rig.correct(), on_the_typing_worker):
            with self.subTest(way):
                self.doCleanups()       # (the dictation has to be read)
                self.setUp()
                self.rig.dictate()
                (said,), _reported = self.unread_and_something_else_copied(way)
                self.assertIn(f'deleted {len(NEWEST)} chars but the paste failed; something else is on the '
                              f'clipboard, the corrected text is in the correction window', said)
                self.assertFalse(self.rig.sim.last_paste.armed)

    def test_a_dictation_nobody_read_cannot_be_replaced_when_something_else_was_copied(self):
        # it is not in the document: the BackSpaces would delete what stands there
        messages, reported = self.unread_and_something_else_copied(lambda: self.rig.sim.typewrite(NEWEST))
        self.assertEqual((messages, reported), ([], []), 'as before: the user went on to something else')
        self.assertFalse(self.rig.sim.last_paste.armed)

    def test_the_same_on_the_typing_worker_which_waits_itself(self):
        self.rig.dictate()
        self.clipboard(wait_read=[win_clipboard.UNREAD])
        raised = []

        def work():
            try:
                self.rig.correct(wait=False)
            except input_simulation.PasteNotRead as error:
                raised.append(error.replaced)
        worker = threading.Thread(target=work)
        worker.start()
        worker.join(20)
        self.assertEqual((raised, self.rig.messages), ([len(NEWEST)], [self.deleted(len(NEWEST))]))

    def test_success_is_told_when_the_text_has_been_read_and_not_before(self):
        self.rig.dictate()
        read = threading.Event()
        self.addCleanup(read.set)

        def wait_read(*_arguments):
            read.wait(20)
            return win_clipboard.READ
        with mock.patch.object(input_simulation._windows_clipboard, 'wait_read', wait_read):
            self.rig.correct(wait=False)
            self.assertEqual(self.rig.messages, [])
            read.set()
            self.rig.wait_until_it_is_known()
        self.assertEqual(self.rig.messages, [f'[replaced] replaced {len(NEWEST)} chars'])

    def test_a_clipboard_that_is_taken_after_the_deletion_is_told_with_the_count(self):
        self.rig.dictate()
        self.rig.events.clear()
        self.clipboard(free=[True, False])
        with self.assertRaises(input_simulation.ClipboardBusy):
            self.rig.correct()
        self.assertEqual(len(self.rig.backspaces()), len(NEWEST))
        self.assertNotIn(('press', 'v'), self.rig.events)
        self.assertEqual(self.rig.messages, [self.deleted(len(NEWEST))])
        self.assertFalse(self.rig.sim.last_paste.armed)


class RefusalNoticeTests(unittest.TestCase):
    """#84: a refused replace says the TRUE reason, and the event lands in error_log."""

    def setUp(self):
        self.rig = Rig(self)

    def type_with(self, method):
        self.rig.sim.input_method = method
        with mock.patch.object(input_simulation, 'run_command'):
            self.rig.sim.typewrite('typed ')
        self.rig.events.clear()

    def test_a_method_that_cannot_replace_says_so_plainly_not_nothing_pasted(self):
        self.type_with('ydotool')
        self.rig.correct(original='typed')
        self.assertEqual(len(self.rig.messages), 1)
        self.assertIn('replace is not supported here; delete the old text by hand',
                      self.rig.messages[0])
        self.assertNotIn('nothing-pasted', self.rig.messages[0])
        self.assertIn('ydotool', str(self.rig.refusals[0]))

    def test_the_chinese_notice_is_natural_wording_now_the_full_font_is_shipped(self):
        from i18n_support import use_language
        from whispernib import i18n
        self.addCleanup(i18n.uninstall)
        use_language('zh_TW')
        self.type_with('ydotool')
        self.rig.correct(original='typed')
        self.assertIn('沒有取代，請手動刪除原本的文字', self.rig.messages[0])
        self.assertNotIn('手刪', self.rig.messages[0])

    def test_the_unsupported_notice_wins_over_the_row_guard(self):
        self.type_with('ydotool')
        self.rig.correct(original='typed', row=3)
        self.assertIn('not supported here', self.rig.messages[0])

    def test_nothing_pasted_yet_still_says_so(self):
        self.rig.correct()
        self.assertIn('nothing-pasted', self.rig.messages[0])

    def test_every_refusal_is_reported_to_error_log_as_a_paste_event(self):
        self.rig.dictate()
        self.rig.key(KeyCode.A)
        self.rig.correct()
        self.assertEqual(len(self.rig.refusals), 1)
        error = self.rig.refusals[0]
        self.assertIsInstance(error, ReplaceRefused)
        self.assertIn('a key was pressed after the paste', str(error))
        self.assertEqual(error_log.classify(error, stage='replace'),
                         ('paste', 'replace-refused'))

    def test_a_refusal_found_inside_the_guarded_bracket_is_reported_too(self):
        self.rig.dictate()

        def typing_in_the_gap():
            self.rig.key(KeyCode.A)
            return self.rig.active
        with mock.patch.object(input_simulation, 'active_window_id', typing_in_the_gap):
            self.rig.correct()
        self.assertEqual(len(self.rig.refusals), 1)
        self.assertIn('the guard changed before the first BackSpace', str(self.rig.refusals[0]))

    def test_a_replace_that_went_through_reports_nothing(self):
        self.rig.dictate()
        self.rig.correct()
        self.assertEqual(self.rig.refusals, [])

    def test_a_plain_enter_reports_nothing(self):
        self.rig.dictate()
        self.rig.key(KeyCode.A)
        self.rig.correct(verified=False)
        self.assertEqual(self.rig.refusals, [])
        self.assertEqual(self.rig.messages, [])

    def test_the_error_code_has_every_sentence(self):
        self.assertIn('replace-refused', error_log.CODES)
        for sentence in (error_log.code_title, error_log.code_summary, error_log.code_advice,
                         error_log.code_hint):
            self.assertTrue(sentence('replace-refused'))
        self.assertIn('by hand', error_log.code_advice('replace-refused'))


class SessionPasteReplaceTests(unittest.TestCase):
    """#84 (follow-up of #75): only a session that pasted ONE segment can be replaced."""

    def setUp(self):
        self.rig = Rig(self)

    def test_a_single_segment_session_paste_is_replaceable(self):
        self.rig.sim.paste_into('111', NEWEST)
        self.rig.sim.last_paste.note_session_paste(1)
        self.rig.clock.advance(1.0)
        self.rig.events.clear()
        self.rig.correct()
        self.assertEqual(self.rig.sends()[1:3], [('run', BACKSPACE), ('run', PASTE)])

    def test_a_session_of_several_segments_is_refused_with_the_reason(self):
        whole = '第一段 第二段 第三段 '
        with mock.patch.object(input_simulation, 'window_exists', lambda target: True):
            self.rig.sim.paste_into('111', whole)
        self.rig.sim.last_paste.note_session_paste(3)
        self.rig.clock.advance(1.0)
        self.rig.events.clear()
        self.rig.correct(original='第三段')
        self.assertEqual(self.rig.sends(), [
            ('copy', 'fixed text '), ('run', PASTE), ('copy', 'OLD')])
        message = self.rig.messages[0]
        self.assertIn('3', message)
        self.assertIn('whole session', message)
        self.assertNotIn('text-mismatch', message)
        self.assertEqual(len(self.rig.refusals), 1)


class NoticeBadgeTests(unittest.TestCase):
    def test_show_notice_shows_the_text_and_hides_itself(self):
        badge = RecIndicator()
        badge.show_notice('↻ replaced 5 chars', '#2e7d32', hide_ms=50)
        self.assertEqual(badge.text(), '↻ replaced 5 chars')
        self.assertTrue(badge.isVisible())
        # The hide is armed for the requested delay (what a fixed sleep used to infer) ...
        self.assertTrue(badge._hide_timer.isActive())
        self.assertEqual(badge._hide_timer.interval(), 50)
        # ... and then happens. Wait on the state with a generous deadline instead of a fixed
        # 200 ms: a starved process may run a 50 ms timer much later than 150 ms after it is due.
        assert_within(self, lambda: not badge.isVisible(), 'the 50 ms notice timer to hide the badge')
        self.assertFalse(badge.isVisible())


if __name__ == '__main__':
    unittest.main()
