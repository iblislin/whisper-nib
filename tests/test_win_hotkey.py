# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Correction-popup hotkey on Windows: parsing, Win+Q -> Ctrl+Alt+Q fallback, and the
DisabledHotkeys registry merge behind the tray action 「啟用 Win+Q」.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_win_hotkey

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


US_PUNCTUATION_VK = {
    'minus': 0xBD, 'equals': 0xBB, 'left_bracket': 0xDB, 'right_bracket': 0xDD,
    'semicolon': 0xBA, 'quote': 0xDE, 'backquote': 0xC0, 'backslash': 0xDC,
    'comma': 0xBC, 'period': 0xBE, 'slash': 0xBF,
}


class PunctuationKeys(unittest.TestCase):
    """#161: Ctrl+/ and the other punctuation keys; the VK comes from the keyboard layout."""

    def test_ctrl_slash_is_vk_oem_2_on_the_us_layout(self):
        self.assertEqual(wh.parse_hotkey('ctrl+slash'), (wh.MOD_CONTROL, 0xBF))

    def test_every_punctuation_key_maps_to_its_us_vk(self):
        for name, vk in US_PUNCTUATION_VK.items():
            with self.subTest(name=name):
                self.assertEqual(wh.parse_hotkey(f'ctrl+{name}'), (wh.MOD_CONTROL, vk))

    def test_the_character_itself_is_accepted_too(self):
        self.assertEqual(wh.parse_hotkey('Ctrl+/'), wh.parse_hotkey('ctrl+slash'))
        self.assertEqual(wh.parse_hotkey('alt+['), wh.parse_hotkey('alt+left_bracket'))

    def test_the_vk_follows_the_layout_not_the_us_table(self):
        azerty_comma = lambda char: {',': 0x4D}.get(char)      # AZERTY: ',' sits on the M key
        self.assertEqual(wh.parse_hotkey('ctrl+comma', vk_of_char=azerty_comma),
                         (wh.MOD_CONTROL, 0x4D))

    def test_the_default_resolver_is_the_layout_lookup(self):
        with mock.patch.object(wh, 'layout_vk', lambda char: 0x99):
            self.assertEqual(wh.parse_hotkey('ctrl+slash'), (wh.MOD_CONTROL, 0x99))

    def test_a_key_the_layout_lacks_says_so(self):
        with self.assertRaises(ValueError) as caught:
            wh.parse_hotkey('ctrl+slash', vk_of_char=lambda char: None)
        self.assertIn('/', str(caught.exception))
        self.assertIn('layout', str(caught.exception))

    def test_unlisted_punctuation_is_still_refused(self):
        for bad in ('ctrl+space', 'ctrl+~', 'ctrl+slashes', 'ctrl+?'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wh.parse_hotkey(bad)

    def test_display_shows_the_character_on_the_keycap(self):
        self.assertEqual(wh.display_hotkey('ctrl+slash'), 'Ctrl+/')
        self.assertEqual(wh.display_hotkey('win+alt+left_bracket'), 'Alt+Win+[')
        # what the layout resolves to never reaches the display (no '¿' for VK_OEM_2)
        with mock.patch.object(wh, 'layout_vk', lambda char: 0xBF):
            self.assertEqual(wh.display_hotkey('ctrl+period'), 'Ctrl+.')

    def test_display_still_names_letters_digits_and_function_keys(self):
        self.assertEqual(wh.display_hotkey('ctrl+alt+q'), 'Ctrl+Alt+Q')
        self.assertEqual(wh.display_hotkey('ctrl+1'), 'Ctrl+1')
        self.assertEqual(wh.display_hotkey('ctrl+f13'), 'Ctrl+F13')

    def test_same_hotkey_compares_the_key_not_the_layout(self):
        self.assertTrue(wh.same_hotkey('ctrl+slash', 'Ctrl + /'))
        self.assertFalse(wh.same_hotkey('ctrl+slash', 'ctrl+period'))

    def test_a_punctuation_key_on_a_letter_vk_is_not_a_win_letter(self):
        # AZERTY puts ',' on VK_M: Win+, must not be offered as "make Win+M available".
        controller = wh.HotkeyController(mock.Mock(), winreg=mock.Mock())
        controller.configured = 'win+comma'
        with mock.patch.object(wh, 'layout_vk', lambda char: 0x4D):
            self.assertIsNone(controller.win_letter())
        controller.configured = 'win+m'
        self.assertEqual(controller.win_letter(), 'M')

    def test_the_recorder_output_for_every_punctuation_key_parses(self):
        from whisperwriter.key_capture import win_hotkey_name
        from whisperwriter.key_listener import KeyCode
        for name in US_PUNCTUATION_VK:
            with self.subTest(name=name):
                spec = win_hotkey_name({KeyCode.CTRL_RIGHT, KeyCode[name.upper()]})
                self.assertEqual(spec, f'ctrl+{name}')
                self.assertEqual(wh.parse_hotkey(spec)[1], US_PUNCTUATION_VK[name])

    def test_the_characters_are_the_ones_key_capture_shows(self):
        from whisperwriter.key_capture import _PUNCTUATION_NAMES
        self.assertEqual(wh.PUNCTUATION_KEYS, _PUNCTUATION_NAMES)


class LayoutLookup(unittest.TestCase):
    """layout_vk asks VkKeyScanExW for the layout of the calling thread."""

    def api(self, scan):
        user32 = mock.Mock()
        user32.GetKeyboardLayout.return_value = 0x4090409
        user32.VkKeyScanExW.return_value = scan
        return user32

    def test_the_unshifted_vk_of_the_character(self):
        user32 = self.api(0x00BF)
        self.assertEqual(wh.layout_vk('/', user32=user32), 0xBF)
        user32.GetKeyboardLayout.assert_called_once_with(0)
        user32.VkKeyScanExW.assert_called_once_with('/', 0x4090409)

    def test_no_such_character_on_the_layout(self):
        self.assertIsNone(wh.layout_vk('/', user32=self.api(-1)))
        self.assertIsNone(wh.layout_vk('/', user32=self.api(0xFFFF)))

    def test_a_character_that_needs_shift_is_not_a_key_of_its_own(self):
        # German: '/' is Shift+7 (0x0137). RegisterHotKey(Ctrl, '7') would be Ctrl+7.
        self.assertIsNone(wh.layout_vk('/', user32=self.api(0x0137)))

    def test_off_windows_the_us_layout_answers(self):
        with mock.patch.object(wh.sys, 'platform', 'linux'):
            self.assertEqual(wh.layout_vk('/'), 0xBF)
            self.assertEqual(wh.layout_vk(','), 0xBC)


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

    def test_ctrl_slash_registers_the_vk_the_layout_gives(self):
        self.user32.RegisterHotKey.return_value = 1
        self.user32.GetKeyboardLayout.return_value = 0x4090409
        self.user32.VkKeyScanExW.return_value = 0x00BF
        self.assertTrue(self.hk.register(self.app, 'ctrl+slash'))
        self.user32.RegisterHotKey.assert_called_once_with(
            None, wh.HOTKEY_ID, wh.MOD_CONTROL | wh.MOD_NOREPEAT, 0xBF)
        self.assertEqual(self.hk.registered, 'ctrl+slash')

    def test_a_layout_with_the_key_elsewhere_registers_that_vk(self):
        self.user32.RegisterHotKey.return_value = 1
        self.user32.VkKeyScanExW.return_value = 0x004D
        self.hk.register(self.app, 'ctrl+comma')
        self.assertEqual(self.user32.RegisterHotKey.call_args.args[3], 0x4D)

    def test_a_key_the_layout_lacks_registers_nothing(self):
        self.user32.VkKeyScanExW.return_value = -1
        with self.assertRaises(ValueError):
            self.hk.register(self.app, 'ctrl+slash')
        self.user32.RegisterHotKey.assert_not_called()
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
