# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「讓 Win+<letter> 可以使用」 in Settings → Correction popup (rc.4 wave D, item 7): the hotkey
controller (registration, the reason a hotkey is not in use, freeing / restoring a Win+letter
in DisabledHotkeys) and its block in the settings window, on Linux with fakes for user32,
winreg, Explorer and the timer.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_winq_settings.py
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
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import config_models  # noqa: E402
from whispernib import win_hotkey as wh  # noqa: E402
from test_win_hotkey import FakeWinreg  # noqa: E402

WIN = config_models.Environment('win32', frozenset({'updater'}))
LIN = config_models.Environment('linux', frozenset())


class FakeHotkey:
    """WinHotkey's interface; `taken` is the set of specs another program holds."""

    def __init__(self, taken=()):
        self.taken = {wh.parse_hotkey(s) for s in taken}
        self.registered = None

    def register(self, app, spec):
        self.unregister()
        if wh.parse_hotkey(spec) in self.taken:
            return False
        self.registered = spec
        return True

    def unregister(self):
        self.registered = None


def controller(taken=('win+q',), configured='win+q', registry=None):
    later = []
    reg = registry if registry is not None else FakeWinreg(value=None)
    restart = mock.Mock()
    c = wh.HotkeyController(FakeHotkey(taken), app=None, winreg=reg, restart=restart,
                            later=lambda ms, fn: later.append(fn))
    c.apply(configured)
    return c, reg, restart, later


class Controller(unittest.TestCase):
    def test_falls_back_and_explains_why(self):
        c, *_ = controller()
        self.assertEqual(c.registered, 'ctrl+alt+q')
        header, variant = c.explain()
        self.assertEqual(header, '目前使用 Ctrl+Alt+Q：Win+Q 被檔案總管佔用')
        self.assertEqual(variant, 'warning')

    def test_in_use_as_configured(self):
        c, *_ = controller(taken=())
        self.assertEqual(c.explain(), ('目前使用 Win+Q', 'positive'))

    def test_a_letter_already_freed_but_still_taken_is_another_program(self):
        c, *_ = controller(registry=FakeWinreg(value='Q'))
        self.assertEqual(c.explain()[0], '目前使用 Ctrl+Alt+Q：Win+Q 被其他程式佔用')

    def test_win_letter(self):
        self.assertEqual(controller(configured='win+w')[0].win_letter(), 'W')
        self.assertIsNone(controller(configured='ctrl+alt+q')[0].win_letter())
        self.assertIsNone(controller(configured='win+f9')[0].win_letter())
        self.assertIsNone(controller(configured='ctrl+win+q')[0].win_letter())

    def test_free_merges_restarts_explorer_and_registers_later(self):
        c, reg, restart, later = controller()
        c.hotkey.taken = set()          # Explorer let go of Win+Q after its restart
        c.free_letter()
        self.assertEqual(reg.value, 'Q')
        restart.assert_called_once()
        self.assertEqual(c.registered, 'ctrl+alt+q')   # not yet: Explorer is still starting
        later[0]()
        self.assertEqual(c.registered, 'win+q')

    def test_restore_removes_only_that_letter(self):
        c, reg, restart, later = controller(registry=FakeWinreg(value='SQX'))
        self.assertTrue(c.letter_freed())
        c.restore_letter()
        self.assertEqual(reg.value, 'SX')
        restart.assert_called_once()
        later[0]()

    def test_remove_disabled_hotkey(self):
        self.assertEqual(wh.remove_disabled_hotkey('SQX', 'q'), 'SX')
        self.assertEqual(wh.remove_disabled_hotkey('sx', 'Q'), 'sx')

    def test_changed_signal(self):
        c, *_ = controller()
        seen = []
        c.changed.connect(lambda: seen.append(c.registered))
        c.apply('ctrl+alt+f9')
        self.assertEqual(seen, ['ctrl+alt+f9'])


def settings(testcase, environment, c=None, **overrides):
    from test_settings_widgets import patched_config
    from whispernib.ui import settings_window as sw
    patched_config(testcase, **overrides)
    w = sw.SettingsWindow(environment=environment)
    testcase.addCleanup(w.deleteLater)
    if c is not None:
        w.set_hotkey_controller(c)
    return w


class Panel(unittest.TestCase):
    def test_shows_the_active_hotkey_and_why(self):
        c, *_ = controller()
        w = settings(self, WIN, c)
        panel = w.win_hotkey_panel
        self.assertEqual(panel.message.header_text(), '目前使用 Ctrl+Alt+Q：Win+Q 被檔案總管佔用')
        self.assertFalse(panel.free_button.isHidden())
        self.assertEqual(panel.free_button.text(), '讓 Win+Q 可以使用')
        self.assertIn('不是重新開機', panel.message.text())
        self.assertTrue(panel.restore_button.isHidden())

    def test_no_button_when_the_configured_hotkey_is_registered(self):
        c, *_ = controller(taken=())
        panel = settings(self, WIN, c).win_hotkey_panel
        self.assertTrue(panel.free_button.isHidden())
        self.assertEqual(panel.message.header_text(), '目前使用 Win+Q')

    def test_any_letter(self):
        c, *_ = controller(taken=('win+w',), configured='win+w')
        panel = settings(self, WIN, c, **{'correction_popup.hotkey': 'win+w'}).win_hotkey_panel
        self.assertEqual(panel.free_button.text(), '讓 Win+W 可以使用')

    def test_not_a_win_letter_no_button(self):
        c, *_ = controller(taken=('ctrl+alt+f9',), configured='ctrl+alt+f9')
        panel = settings(self, WIN, c, **{'correction_popup.hotkey': 'ctrl+alt+f9'}).win_hotkey_panel
        self.assertTrue(panel.free_button.isHidden())

    def test_the_button_confirms_with_a_modal_then_frees_and_re_registers(self):
        from whispernib.ui.widgets.modal import Modal
        c, reg, restart, later = controller()
        panel = settings(self, WIN, c).win_hotkey_panel
        with mock.patch.object(Modal, 'confirm', return_value=False) as ask:
            panel.free_button.click()
        ask.assert_called_once()
        self.assertIsNone(reg.value)                    # declined: nothing written
        c.hotkey.taken = set()
        with mock.patch.object(Modal, 'confirm', return_value=True), \
                mock.patch.object(Modal, 'message') as told:
            panel.free_button.click()
            later[0]()
        self.assertEqual(reg.value, 'Q')
        self.assertEqual(c.registered, 'win+q')
        self.assertEqual(panel.message.header_text(), '目前使用 Win+Q')
        self.assertTrue(panel.free_button.isHidden())
        self.assertFalse(panel.restore_button.isHidden())   # Q is in DisabledHotkeys now

    def test_restore(self):
        from whispernib.ui.widgets.modal import Modal
        c, reg, restart, later = controller(taken=(), registry=FakeWinreg(value='Q'))
        panel = settings(self, WIN, c).win_hotkey_panel
        self.assertFalse(panel.restore_button.isHidden())
        with mock.patch.object(Modal, 'confirm', return_value=True):
            panel.restore_button.click()
        self.assertEqual(reg.value, '')
        restart.assert_called_once()

    def test_a_hotkey_edit_re_registers_live(self):
        c, *_ = controller(taken=('win+q',))
        w = settings(self, WIN, c)
        w.settings['correction_popup.hotkey'].widget.set_text('ctrl+alt+f9')
        self.assertEqual(c.registered, 'ctrl+alt+f9')
        self.assertEqual(w.win_hotkey_panel.message.header_text(), '目前使用 Ctrl+Alt+F9')

    def test_windows_only(self):
        c, *_ = controller()
        w = settings(self, LIN, c)
        self.assertTrue(w.win_hotkey_panel.isHidden())
        w = settings(self, WIN, c)
        self.assertFalse(w.win_hotkey_panel.isHidden())


class NothingIsCutOff(unittest.TestCase):
    """The panel kept the height that its message has at its preferred width: narrower, the end of the text, the
    lower border and the button could be neither seen nor pressed (Windows, 0.5.0-rc.3)."""

    def look(self, base_pt, width, picture=None):
        from i18n_support import use_language
        from theme_support import apply_theme_fresh
        from whispernib.ui import theme
        with mock.patch.object(theme, 'BASE_FONT_PT', base_pt):
            apply_theme_fresh(APP, self.addCleanup)
        self.addCleanup(use_language, 'zh_TW')
        for language in ('zh_TW', 'en'):
            use_language(language)
            c, *_ = controller()
            w = settings(self, WIN, c)
            w.tabs.setCurrentIndex(w.tabs.indexOf(w.tab_pages[w.win_hotkey_setting.tab]))
            w.show()
            w.resize(width or w.minimumWidth(), 700)
            for _ in range(20):
                APP.processEvents()
            panel, message = w.win_hotkey_panel, w.win_hotkey_panel.message
            where = f'{language}, {base_pt} pt, {w.width()} px'
            if picture is not None:
                w.grab().save(picture.format(language=language, width=w.width(), base_pt=base_pt))
            with self.subTest(where):
                self.assertTrue(panel.free_button.isVisible(), 'control')
                self.assertGreaterEqual(message.height(), message.heightForWidth(message.width()))
                for child in panel.findChildren(QWidget):
                    if child.isVisible():
                        box = QRect(child.mapTo(panel, QPoint(0, 0)), child.size())
                        self.assertTrue(panel.rect().contains(box), f'{type(child).__name__} {box} in {panel.rect()}')
                self.assertTrue(panel.parentWidget().rect().contains(panel.geometry()))
                # and no more room than it needs, above or below
                self.assertLessEqual(panel.height(), panel.heightForWidth(panel.width()) + 1)
                above = w.win_hotkey_setting.field.geometry()
                self.assertLess(above.bottom(), panel.y(), 'control')
                self.assertLessEqual(panel.y() - above.bottom(), panel.parentWidget().layout().spacing() + 2)
            w.hide()

    def test_at_the_smallest_width(self):
        self.look(13, None)

    def test_at_a_wide_window(self):
        self.look(13, 1500)

    def test_with_a_larger_text(self):
        self.look(18, None)
        self.look(18, 1500)


class TrayAndPopup(unittest.TestCase):
    def test_the_tray_no_longer_has_the_action(self):
        with open(os.path.join(REPO, 'src', 'whispernib', 'main.py'), encoding='utf-8') as f:
            source = f.read()
        self.assertIn('create_tray_icon', source)          # control
        self.assertNotIn('enable_win_q_action', source)
        self.assertNotIn("QAction('啟用 Win+Q'", source)

    def test_the_popup_table_shows_the_registered_hotkey(self):
        from whispernib.ui import correction_popup as cp
        self.addCleanup(cp.set_active_hotkey, None)
        cp.set_active_hotkey('ctrl+alt+q')
        self.assertEqual(cp.popup_hotkey_keys(), ['Ctrl', 'Alt', 'Q'])
        cp.set_active_hotkey(None)
        self.assertEqual(cp.popup_hotkey_keys(), ['Win', 'Q'])     # configured / default


if __name__ == '__main__':
    unittest.main()
