# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The held Ctrl+V of the Windows clipboard paste (#184, input_simulation.WindowsRoute).

A program that reads the keyboard once per frame misses a chord of about 4 ms. The chord is now
Ctrl down, wait h, V down, wait h, V up, wait h, Ctrl up, with h = `post_processing.paste_key_hold_ms`
(50 by default; 0 is the old chord, with no pause at all). Pinned here, on a fake clock and a fake
keyboard: the order and the timing of the keys, h = 0 giving the old sequence, a setting read per
paste, a key that fails never leaving Ctrl down, and the "these are our own keys" window of
LastPaste covering the whole longer sequence (a user key after it still disarms).

The setting's place (Misc page, section 「相容性」, Windows only, greyed unless the input method
is clipboard) is pinned at the end.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_paste_hold -v
"""
import contextlib
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import config_models, input_simulation as sim_mod  # noqa: E402
from whisperwriter.key_listener import KeyCode  # noqa: E402
from whisperwriter.last_paste import LastPaste, SUPPRESS_MARGIN  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

Key = sim_mod.Key


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeKeyboard:
    """pynput's Controller as far as the route uses it: every key goes into `events` with the
    time it was sent. `echo` is called with (key, is_press), as the keyboard hook would."""

    def __init__(self, clock, events, echo=None):
        self.clock, self.events, self.echo = clock, events, echo
        self.fail_on = None

    def _send(self, action, key):
        if self.fail_on == (action, key):
            raise OSError('SendInput failed')
        self.events.append((round(self.clock.now * 1000), action, key))
        if self.echo:
            self.echo(key, action == 'down')

    def press(self, key):
        self._send('down', key)

    def release(self, key):
        self._send('up', key)

    @contextlib.contextmanager
    def pressed(self, key):
        self.press(key)
        try:
            yield
        finally:
            self.release(key)


class HoldCase(unittest.TestCase):
    hold_ms = 50

    def setUp(self):
        self.clock = FakeClock()
        self.events = []
        self.sleeps = []
        self.values = {('post_processing', 'paste_key_hold_ms'): self.hold_ms}
        for target, name, value in (
                (sim_mod, 'active_window_id', lambda: '42'),        # the target of paste()
                (ConfigManager, 'get_config_value', lambda *keys: self.values.get(keys)),
                (sim_mod.time, 'sleep', self.sleep)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.last_paste = LastPaste(monitor_ok=lambda: True, clock=self.clock)
        self.keyboard = FakeKeyboard(self.clock, self.events, self.echo)
        self.typist = SimpleNamespace(keyboard=self.keyboard, last_paste=self.last_paste)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.clock.sleep(seconds)

    def echo(self, key, is_press):
        """The hook reports our own key at once (the worst case for the bracket)."""
        code = KeyCode.CTRL_LEFT if key == Key.ctrl else None
        self.last_paste.on_activity('key', code, is_press)

    def paste(self):
        return sim_mod.WindowsRoute().press_paste(
            self.typist, 'text', '42', 'ctrl+v', 0, None, None)


class TheHeldChord(HoldCase):
    def test_ctrl_v_waits_h_between_every_step_and_after_the_last_key_goes_up(self):
        self.assertEqual(self.paste(), (True, 0, None))
        self.assertEqual(self.events, [
            (0, 'down', Key.ctrl), (50, 'down', 'v'), (100, 'up', 'v'), (150, 'up', Key.ctrl)])
        self.assertEqual(self.sleeps, [0.05, 0.05, 0.05])

    def test_the_default_is_fifty_milliseconds(self):
        field = config_models.PostProcessing.model_fields['paste_key_hold_ms']
        self.assertEqual(field.default, 50)

    def test_another_h_is_used_for_every_step(self):
        self.values[('post_processing', 'paste_key_hold_ms')] = 80
        self.paste()
        self.assertEqual([e[0] for e in self.events], [0, 80, 160, 240])

    def test_the_setting_is_read_for_each_paste(self):
        self.paste()
        self.values[('post_processing', 'paste_key_hold_ms')] = 20
        self.events.clear()
        self.paste()
        self.assertEqual([e[0] - self.events[0][0] for e in self.events], [0, 20, 40, 60])

    def test_the_keys_are_pynputs_own_ctrl_and_v(self):
        # (not scan-code-only: pynput fills the virtual key and the layout's scan code)
        self.paste()
        self.assertEqual([e[2] for e in self.events], [Key.ctrl, 'v', 'v', Key.ctrl])

    def test_zero_is_the_old_chord_with_no_pause_at_all(self):
        self.values[('post_processing', 'paste_key_hold_ms')] = 0
        self.paste()
        self.assertEqual(self.sleeps, [])
        self.assertEqual(self.events, [
            (0, 'down', Key.ctrl), (0, 'down', 'v'), (0, 'up', 'v'), (0, 'up', Key.ctrl)])

    def test_a_missing_or_unreadable_value_is_the_old_chord(self):
        for value in (None, 'fast'):
            self.events.clear()
            self.values[('post_processing', 'paste_key_hold_ms')] = value
            self.paste()
            self.assertEqual(self.sleeps, [], value)
            self.assertEqual(len(self.events), 4)

    def test_a_negative_value_is_the_old_chord(self):
        self.values[('post_processing', 'paste_key_hold_ms')] = -5
        self.paste()
        self.assertEqual(self.sleeps, [])

    def test_the_paste_is_armed_after_the_chord(self):
        self.paste()
        self.assertTrue(self.last_paste.armed)
        self.assertEqual((self.last_paste.text, self.last_paste.target), ('text', '42'))


class AKeyThatFails(HoldCase):
    def test_v_that_will_not_go_down_still_lets_ctrl_up_and_disarms(self):
        self.keyboard.fail_on = ('down', 'v')
        with self.assertRaises(OSError):
            self.paste()
        self.assertEqual([e[1:] for e in self.events], [('down', Key.ctrl), ('up', Key.ctrl)])
        self.assertFalse(self.last_paste.armed)

    def test_a_wait_that_is_interrupted_lets_every_key_go(self):
        calls = []

        def interrupted(seconds):
            calls.append(seconds)
            if len(calls) == 2:           # while V is down
                raise KeyboardInterrupt
        with mock.patch.object(sim_mod.time, 'sleep', interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.paste()
        self.assertEqual([e[1:] for e in self.events], [
            ('down', Key.ctrl), ('down', 'v'), ('up', 'v'), ('up', Key.ctrl)])
        self.assertFalse(self.last_paste.armed)

    def test_v_that_will_not_come_up_still_lets_ctrl_up(self):
        self.keyboard.fail_on = ('up', 'v')
        with self.assertRaises(OSError):
            self.paste()
        self.assertEqual(self.events[-1][1:], ('up', Key.ctrl))


class TheOwnKeysWindow(HoldCase):
    """LastPaste.synthetic() is what tells the hook's reports of our keys from the user's."""

    def test_the_keys_of_the_whole_chord_do_not_disarm_the_paste(self):
        self.paste()
        self.assertEqual(len(self.events), 4)
        self.assertTrue(self.last_paste.armed, self.last_paste.disarm_reason)

    def test_the_last_key_up_may_be_reported_late_but_inside_the_margin(self):
        self.paste()
        self.clock.now += SUPPRESS_MARGIN * 0.9
        self.last_paste.on_activity('key', None, True)       # the echo of the last key
        self.assertTrue(self.last_paste.armed)

    def test_a_key_of_the_user_after_the_margin_still_disarms(self):
        self.paste()
        self.clock.now += SUPPRESS_MARGIN + 0.001
        self.last_paste.on_activity('key', None, True)
        self.assertFalse(self.last_paste.armed)

    def test_the_margin_starts_when_the_chord_is_over_not_when_it_began(self):
        # the chord takes 150 ms, longer than the margin: counted from its start, the echo of
        # the last key would already be outside the window
        self.paste()
        self.assertGreater(self.clock.now, SUPPRESS_MARGIN)
        self.clock.now += SUPPRESS_MARGIN / 2
        self.last_paste.on_activity('key', None, True)
        self.assertTrue(self.last_paste.armed)

    def test_the_whole_chord_is_inside_one_bracket(self):
        depths = []
        original = self.keyboard._send

        def watch(action, key):
            depths.append(self.last_paste._depth)
            original(action, key)
        self.keyboard._send = watch
        self.paste()
        self.assertEqual(depths, [1, 1, 1, 1])
        self.assertEqual(self.last_paste._depth, 0)

    def test_the_waits_are_inside_the_bracket_too(self):
        depths = []

        def watch(seconds):
            depths.append(self.last_paste._depth)
            self.clock.sleep(seconds)
        with mock.patch.object(sim_mod.time, 'sleep', watch):
            self.paste()
        self.assertEqual(depths, [1, 1, 1])


class TheSetting(unittest.TestCase):
    KEYS = ('post_processing', 'paste_key_hold_ms')
    WINDOWS = config_models.Environment('win32', frozenset())

    def meta(self):
        return config_models.field_meta_of(config_models.Config, self.KEYS)

    def test_zero_to_two_hundred_milliseconds_and_an_int(self):
        from pydantic import ValidationError
        model = config_models.PostProcessing
        for good in (0, 50, 200):
            self.assertEqual(model(paste_key_hold_ms=good).paste_key_hold_ms, good)
        for bad in (-1, 201):
            with self.assertRaises(ValidationError, msg=bad):
                model(paste_key_hold_ms=bad)

    def test_it_is_windows_only_a_misc_page_setting_in_the_compatibility_section(self):
        meta = self.meta()
        self.assertEqual(meta.get('platforms'), ['win32'])
        self.assertEqual(meta.get('tab'), 'misc')
        self.assertEqual(meta.get('section'), config_models.COMPATIBILITY)
        self.assertEqual(meta.get('portability'), config_models.PORTABLE)
        self.assertEqual(meta.get('apply'), 'live')

    def test_it_applies_only_to_the_clipboard_method(self):
        from test_config_models import config_with
        for method, applies in (('clipboard', True), ('pynput', False)):
            got = config_models.applicability(
                self.KEYS, config_with(**{'post_processing.input_method': method}), self.WINDOWS)
            self.assertEqual(got.applies, applies, method)
            if not applies:
                self.assertTrue(got.reason)
                self.assertFalse(got.hidden)

    def test_another_platform_does_not_show_it(self):
        from test_config_models import config_with
        got = config_models.applicability(
            self.KEYS, config_with(**{'post_processing.input_method': 'clipboard'}),
            config_models.Environment('linux', frozenset()))
        self.assertTrue(got.hidden)


if __name__ == '__main__':
    unittest.main()
