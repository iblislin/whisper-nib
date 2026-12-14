# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Correction-popup hotkey on Windows: parsing, Win+Q -> Ctrl+Alt+Q fallback, and the
DisabledHotkeys registry merge behind the tray action 「啟用 Win+Q」.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_win_hotkey

All of it runs on Linux: winreg, user32 and subprocess are fakes, so nothing touches a
registry, a real hotkey or Explorer.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import win_hotkey as wh  # noqa: E402


class Parse(unittest.TestCase):
    def test_win_q(self):
        self.assertEqual(wh.parse_hotkey('win+q'), (wh.MOD_WIN, 0x51))

    def test_ctrl_alt_q_any_case_and_spacing(self):
        self.assertEqual(wh.parse_hotkey(' Ctrl + ALT + q '), (wh.MOD_CONTROL | wh.MOD_ALT, 0x51))

    def test_aliases_digits_and_function_keys(self):
        self.assertEqual(wh.parse_hotkey('super+1'), (wh.MOD_WIN, ord('1')))
        self.assertEqual(wh.parse_hotkey('control+shift+f13'), (wh.MOD_CONTROL | wh.MOD_SHIFT, 0x7C))

    def test_invalid(self):
        for bad in ('', None, 'q', 'win+', 'win+q+w', 'win+space', 'ctrl+alt', 'win+f25'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wh.parse_hotkey(bad)

    def test_display(self):
        self.assertEqual(wh.display_hotkey('win+q'), 'Win+Q')
        self.assertEqual(wh.display_hotkey('alt+ctrl+q'), 'Ctrl+Alt+Q')
        self.assertEqual(wh.display_hotkey('win+f2'), 'Win+F2')

    def test_same_hotkey(self):
        self.assertTrue(wh.same_hotkey('Win+Q', 'win + q'))
        self.assertFalse(wh.same_hotkey('win+q', 'ctrl+alt+q'))
        self.assertFalse(wh.same_hotkey('garbage', 'garbage'))


class Fallback(unittest.TestCase):
    def registrar(self, free):
        tried = []

        def try_register(spec):
            tried.append(spec)
            return any(wh.same_hotkey(spec, f) for f in free)
        return try_register, tried

    def test_win_q_free_is_used(self):
        reg, tried = self.registrar(free=['win+q', 'ctrl+alt+q'])
        self.assertEqual(wh.choose_hotkey('win+q', reg), ('win+q', []))
        self.assertEqual(tried, ['win+q'])

    def test_win_q_taken_falls_back_to_ctrl_alt_q(self):
        reg, tried = self.registrar(free=['ctrl+alt+q'])
        active, failures = wh.choose_hotkey('win+q', reg)
        self.assertEqual(active, 'ctrl+alt+q')
        self.assertEqual([s for s, _ in failures], ['win+q'])
        self.assertEqual(tried, ['win+q', 'ctrl+alt+q'])

    def test_unset_means_win_q(self):
        reg, tried = self.registrar(free=['win+q'])
        self.assertEqual(wh.choose_hotkey(None, reg)[0], 'win+q')
        self.assertEqual(wh.choose_hotkey('  ', reg)[0], 'win+q')

    def test_both_taken(self):
        reg, _ = self.registrar(free=[])
        active, failures = wh.choose_hotkey('win+q', reg)
        self.assertIsNone(active)
        self.assertEqual(len(failures), 2)

    def test_invalid_configured_hotkey_still_gets_the_fallback(self):
        reg, tried = self.registrar(free=['ctrl+alt+q'])
        active, failures = wh.choose_hotkey('win+space', reg)
        self.assertEqual(active, 'ctrl+alt+q')
        self.assertEqual(tried, ['ctrl+alt+q'], 'an unparsable spec is never registered')
        self.assertIn('unsupported', failures[0][1])

    def test_configured_fallback_is_not_tried_twice(self):
        reg, tried = self.registrar(free=[])
        wh.choose_hotkey('Ctrl+Alt+Q', reg)
        self.assertEqual(tried, ['Ctrl+Alt+Q'])


class Merge(unittest.TestCase):
    def test_merge(self):
        self.assertEqual(wh.merge_disabled_hotkeys('', 'Q'), 'Q')
        self.assertEqual(wh.merge_disabled_hotkeys(None, 'q'), 'Q')
        self.assertEqual(wh.merge_disabled_hotkeys('SX', 'Q'), 'SXQ', 'existing letters are kept')
        self.assertEqual(wh.merge_disabled_hotkeys('sqx', 'Q'), 'sqx', 'already there: unchanged')


class FakeKey:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    """The slice of winreg that enable_win_letter uses, over one in-memory value."""
    HKEY_CURRENT_USER = 'HKCU'
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1
    REG_EXPAND_SZ = 2
    REG_DWORD = 4

    def __init__(self, value=None, kind=1, key_exists=True):
        self.value, self.kind, self.key_exists = value, kind, key_exists
        self.writes = []

    def OpenKey(self, root, path, reserved, access):
        assert (root, path) == ('HKCU', wh.EXPLORER_ADVANCED_KEY)
        if not self.key_exists:
            raise FileNotFoundError(path)
        return FakeKey()

    def CreateKeyEx(self, root, path, reserved, access):
        assert (root, path) == ('HKCU', wh.EXPLORER_ADVANCED_KEY)
        assert access & self.KEY_SET_VALUE
        self.key_exists = True
        return FakeKey()

    def QueryValueEx(self, key, name):
        assert name == wh.DISABLED_HOTKEYS_VALUE
        if self.value is None:
            raise FileNotFoundError(name)
        return self.value, self.kind

    def SetValueEx(self, key, name, reserved, kind, value):
        self.writes.append((name, kind, value))
        self.value, self.kind = value, kind


class Registry(unittest.TestCase):
    def test_missing_value_is_created_as_reg_sz_q(self):
        reg = FakeWinreg(value=None)
        self.assertEqual(wh.enable_win_letter('Q', winreg=reg), (True, 'Q'))
        self.assertEqual(reg.writes, [('DisabledHotkeys', FakeWinreg.REG_SZ, 'Q')])

    def test_missing_key_is_created(self):
        reg = FakeWinreg(value=None, key_exists=False)
        self.assertEqual(wh.enable_win_letter('Q', winreg=reg), (True, 'Q'))

    def test_existing_letters_are_merged_never_overwritten(self):
        reg = FakeWinreg(value='VX')
        self.assertEqual(wh.enable_win_letter('Q', winreg=reg), (True, 'VXQ'))
        self.assertEqual(reg.writes, [('DisabledHotkeys', FakeWinreg.REG_SZ, 'VXQ')])

    def test_already_present_writes_nothing(self):
        reg = FakeWinreg(value='xq')
        self.assertEqual(wh.enable_win_letter('Q', winreg=reg), (False, 'xq'))
        self.assertEqual(reg.writes, [])

    def test_non_string_value_is_left_alone(self):
        reg = FakeWinreg(value=5, kind=FakeWinreg.REG_DWORD)
        with self.assertRaises(ValueError):
            wh.enable_win_letter('Q', winreg=reg)
        self.assertEqual(reg.writes, [])


class Explorer(unittest.TestCase):
    def test_restart_kills_then_starts_detached(self):
        run, popen = mock.Mock(), mock.Mock()
        wh.restart_explorer(run=run, popen=popen)
        self.assertEqual(run.call_args.args[0], ['taskkill', '/f', '/im', 'explorer.exe'])
        self.assertEqual(popen.call_args.args[0], ['explorer.exe'])


class Registration(unittest.TestCase):
    def setUp(self):
        self.user32 = mock.Mock()
        self.app = mock.Mock()
        self.hk = wh.WinHotkey(lambda: None, user32=self.user32)

    def test_register_passes_parsed_modifiers_and_norepeat(self):
        self.user32.RegisterHotKey.return_value = 1
        self.assertTrue(self.hk.register(self.app, 'ctrl+alt+q'))
        self.user32.RegisterHotKey.assert_called_once_with(
            None, wh.HOTKEY_ID, wh.MOD_CONTROL | wh.MOD_ALT | wh.MOD_NOREPEAT, 0x51)
        self.assertEqual(self.hk.registered, 'ctrl+alt+q')
        self.app.installNativeEventFilter.assert_called_once()

    def test_failure_leaves_nothing_registered(self):
        self.user32.RegisterHotKey.return_value = 0
        self.assertFalse(self.hk.register(self.app, 'win+q'))
        self.assertIsNone(self.hk.registered)

    def test_re_registering_releases_the_previous_hotkey_first(self):
        self.user32.RegisterHotKey.return_value = 1
        self.hk.register(self.app, 'ctrl+alt+q')
        self.hk.register(self.app, 'win+q')
        self.user32.UnregisterHotKey.assert_called_once_with(None, wh.HOTKEY_ID)
        self.assertEqual(self.hk.registered, 'win+q')
        self.app.installNativeEventFilter.assert_called_once()


if __name__ == '__main__':
    unittest.main()
