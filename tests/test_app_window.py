# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.app_window: the one window (rc.4 wave E) -- the settings window with a status header and
the 「關於」 and 「診斷」 sections.

SECRETS: see tests/test_diagnostics.py; never assert on os.environ with assertIn/NotIn/Equal.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_app_window
"""
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import patched_config  # noqa: E402
from ui import app_window as aw  # noqa: E402

SENTINEL = 'sk-SENTINEL-4d1e-app-window'


def build(testcase, **overrides):
    patched_config(testcase, **overrides)
    w = aw.AppWindow()
    testcase.addCleanup(w.deleteLater)
    return w


def tab_titles(w):
    return [w.tabs.tabText(i) for i in range(w.tabs.count())]


def texts(widget):
    return '\n'.join(label.text() for label in widget.findChildren(QLabel))


class Header(unittest.TestCase):
    def setUp(self):
        self.w = build(self, **{'recording_options.activation_key': 'f13, ctrl+shift+space'})

    def test_listening_with_the_configured_keys_as_keycaps(self):
        header = self.w.header
        self.assertEqual(header.state_text(), '正在監聽')
        caps = [c.text() for c in header.findChildren(QLabel) if c.property('semanticRole') == 'key']
        self.assertEqual(caps, ['F13', 'Ctrl', 'Shift', 'Space'])
        self.assertTrue(header.dot.active)

    def test_pause_toggle(self):
        seen = []
        self.w.pauseToggled.connect(seen.append)
        button = self.w.findChild(QPushButton, 'status_pause_button')
        self.assertEqual(button.text(), '暫停')
        button.click()
        self.assertEqual(seen, [True])
        self.assertEqual(self.w.header.state_text(), '已暫停')
        self.assertFalse(self.w.header.dot.active)
        self.assertEqual(button.text(), '繼續')
        button.click()
        self.assertEqual(seen, [True, False])
        self.assertEqual(self.w.header.state_text(), '正在監聽')

    def test_set_paused_from_outside_does_not_echo(self):
        seen = []
        self.w.pauseToggled.connect(seen.append)
        self.w.set_paused(True)
        self.assertEqual(seen, [])
        self.assertEqual(self.w.header.state_text(), '已暫停')

    def test_no_start_button_anywhere(self):
        labels = [b.text().lower() for b in self.w.findChildren(QPushButton)]
        self.assertFalse(any('start' in t or '開始' in t for t in labels), labels)


class Sections(unittest.TestCase):
    def setUp(self):
        self.w = build(self)

    def test_about_and_diagnostics_are_the_last_tabs(self):
        self.assertEqual(tab_titles(self.w)[-2:], ['關於', '診斷'])
        self.assertEqual(self.w.windowTitle(), 'WhisperWriter')

    def test_settings_still_work(self):
        self.assertGreater(len(self.w.settings), 20)
        self.assertIsNotNone(self.w.findChild(QPushButton, 'settings_save_button'))

    def test_about_shows_the_facts_and_copies_them(self):
        about = self.w.about_page
        shown = texts(about)
        for label in ('版本', '更新管道', 'Commit', '建置日期', '模型', '辨識方式', 'Qt / PySide6'):
            self.assertIn(label, shown)
        self.assertIn('Sav Bell', shown)
        about.findChild(QPushButton, 'about_copy_button').click()
        copied = QApplication.clipboard().text()
        self.assertTrue(copied.startswith('WhisperWriter zh-TW\n版本：'), copied[:40])

    def test_check_updates_calls_the_controller_or_says_why_not(self):
        button = self.w.about_page.findChild(QPushButton, 'about_check_updates_button')
        self.assertFalse(button.isEnabled())             # no updater: source run
        self.assertTrue(button.toolTip())
        check = mock.MagicMock()
        self.w.set_update_check(check, '')
        self.assertTrue(button.isEnabled())
        button.click()
        check.assert_called_once_with()
        self.w.set_update_check(None, 'update token absent')
        self.assertFalse(button.isEnabled())
        self.assertIn('update token absent', button.toolTip())

    def test_licence_buttons_open_files_or_are_disabled(self):
        about = self.w.about_page
        gpl = about.findChild(QPushButton, 'about_licence_gpl_button')
        notices = about.findChild(QPushButton, 'about_licence_notices_button')
        self.assertTrue(gpl.isEnabled())                 # repo LICENSE
        self.assertFalse(notices.isEnabled())            # only the MSI has it
        with mock.patch.object(aw.QDesktopServices, 'openUrl', return_value=True) as open_url:
            gpl.click()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), os.path.join(REPO, 'LICENSE'))


class Diagnostics(unittest.TestCase):
    def test_sentinel_never_on_the_page_or_the_clipboard(self):
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': SENTINEL}):
            w = build(self)
            w.set_runtime_provider(lambda: {'key_listener_backend': 'PynputBackend'})
            page = w.diagnostics_page
            page.refresh()
            shown = texts(page)
            page.findChild(QPushButton, 'diagnostics_copy_button').click()
            copied = QApplication.clipboard().text()
        self.assertFalse(SENTINEL in shown, 'the sentinel secret is on the diagnostics page')
        self.assertFalse(SENTINEL in copied, 'the sentinel secret was copied')
        self.assertTrue('PynputBackend' in shown, 'control: the page shows the runtime facts')
        self.assertTrue(f'已設定（長度 {len(SENTINEL)}）' in copied, 'control: the key row is copied')

    def test_settings_api_key_field_value_is_not_on_the_diagnostics_page(self):
        # the API key input holds the key in clear (echo mode Password); the diagnostics page
        # must not repeat it from there either
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': SENTINEL}):
            w = build(self)
            w.diagnostics_page.refresh()
            self.assertFalse(SENTINEL in texts(w.diagnostics_page), 'secret on the page')

    def test_open_log_folder(self):
        w = build(self)
        opener = mock.MagicMock()
        w.set_log_folder_opener(opener)
        w.diagnostics_page.findChild(QPushButton, 'diagnostics_open_logs_button').click()
        opener.assert_called_once_with()

    def test_refreshed_when_its_tab_is_selected(self):
        w = build(self)
        calls = []
        w.set_runtime_provider(lambda: calls.append(1) or {})
        w.tabs.setCurrentIndex(tab_titles(w).index('診斷'))
        self.assertEqual(calls, [1])


if __name__ == '__main__':
    unittest.main()
