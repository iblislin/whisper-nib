# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#67: Settings > API has a button 「下載伺服器架設 skill」 that saves the server setup skill as a zip,
without network access (ui/setting_actions.py `download_server_skill`, declared on the Base URL
field with `ui(action=...)`; the zip itself is tests/test_skill_export.py).

What is pinned: the button is on the API page in both languages and the page never asks for more
than its viewport at the window's minimum width (with the feedback line and 「開啟資料夾」 shown
too); the native save dialog is brought up named after the app's version; cancelling writes
nothing and says so in the log; a written file is confirmed with 「已匯出到〈檔名〉」, the one line
about where a coding agent keeps skills and 「開啟資料夾」; a write that fails goes through
error_log.report (stage 'export', the same path `--simulate-error export` takes) and leaves no file.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_settings_skill_download
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import tempfile
import unittest
import zipfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from whispernib import error_log, simulate, skill_export  # noqa: E402
from whispernib.ui import setting_actions  # noqa: E402

WIN = ENVIRONMENTS['win32']
BASE_URL = 'model_options.api.base_url'
API = {'model_options.use_api': True}
BUTTON = 'download_server_skill_button'
OPEN_FOLDER = 'download_server_skill_open_folder_button'
ENGLISH = 'Download the server setup skill'
CHINESE = '下載伺服器架設 skill'


class Case(unittest.TestCase):
    language = None

    def setUp(self):
        themed(self)
        if self.language:
            use_language(self.language)
            self.addCleanup(back_to_source)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = os.path.join(self.tmp.name, 'skill.zip')
        version = mock.patch.object(skill_export, 'app_version', return_value='0.3.0-rc.12')
        version.start()
        self.addCleanup(version.stop)
        self.window = env_window(self, WIN, **API)
        self.window.show()
        self.addCleanup(self.window.hide)
        APP.processEvents()
        self.field = self.window.settings[BASE_URL].field

    def button(self, name=BUTTON):
        return self.field.findChild(Button, name)

    def click(self, dialog_result):
        """Click the button with the save dialog answering `dialog_result`; returns the dialog
        mock and what was printed."""
        out = io.StringIO()
        with mock.patch.object(setting_actions.QFileDialog, 'getSaveFileName',
                               return_value=(dialog_result, '')) as dialog, \
                contextlib.redirect_stdout(out):
            self.button().click()
            APP.processEvents()
        return dialog, out.getvalue()

    def no_files(self):
        return os.listdir(self.tmp.name)


class OnTheApiPage(Case):
    def test_the_button_is_on_the_base_url_field_and_visible_in_english(self):
        button = self.button()
        self.assertIsNotNone(button)
        self.assertTrue(button.isVisible())
        self.assertEqual(button.text(), ENGLISH)
        self.assertIn(button, self.field.action_buttons)

    def test_the_window_names_no_setting_for_it(self):
        # the declaration is the field's metadata; control: the metadata is there
        # #112 added two more actions after it: the first is the one beside the control
        self.assertEqual(self.window.settings[BASE_URL].meta.get('action')[0], 'download_server_skill')
        source = open(os.path.join(REPO, 'src', 'whispernib', 'ui', 'settings_window.py'),
                      encoding='utf-8').read()
        self.assertNotIn('download_server_skill', source)

    def test_the_page_does_not_ask_for_more_than_its_viewport_at_the_minimum_width(self):
        self.window.resize(self.window.minimumSize())
        APP.processEvents()
        index = self.window.tab_categories.index('model_options')
        self.window.tabs.setCurrentIndex(index)
        APP.processEvents()
        page = self.window.tab_pages['model_options']
        self.assertTrue(self.button().isVisible())                 # control: it is laid out
        self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                             page.viewport().width())
        # ... and after a save, with the feedback lines and 「開啟資料夾」 in
        self.click(self.dest)
        APP.processEvents()
        self.assertTrue(self.button(OPEN_FOLDER).isVisible())
        self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                             page.viewport().width())


class OnTheApiPageInChinese(Case):
    language = 'zh_TW'

    def test_the_button_reads_the_issues_words(self):
        self.assertEqual(self.button().text(), CHINESE)

    def test_the_page_does_not_ask_for_more_than_its_viewport_at_the_minimum_width(self):
        self.window.resize(self.window.minimumSize())
        APP.processEvents()
        self.window.tabs.setCurrentIndex(self.window.tab_categories.index('model_options'))
        APP.processEvents()
        page = self.window.tab_pages['model_options']
        self.click(self.dest)
        APP.processEvents()
        self.assertTrue(self.button(OPEN_FOLDER).isVisible())
        self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                             page.viewport().width())

    def test_a_save_says_where_the_file_went_and_where_a_coding_agent_keeps_skills(self):
        self.click(self.dest)
        hint = self.field.hint()
        self.assertIn('已匯出到〈skill.zip〉', hint)
        self.assertIn('把解壓後的 whisper-server-setup 資料夾放到你的 coding agent 的 skills 資料夾'
                      '（例如 Claude Code 是 ~/.claude/skills/），再請它『幫我架設 WhisperNib 伺服器』。',
                      hint)
        self.assertEqual(self.button(OPEN_FOLDER).text(), '開啟資料夾')


class Saving(Case):
    def test_the_dialog_is_named_after_the_apps_version(self):
        dialog, _ = self.click('')
        start = dialog.call_args.args[2]
        self.assertEqual(os.path.basename(start), 'whisper-server-setup-0.3.0-rc.12.zip')
        self.assertTrue(os.path.isabs(start), start)     # never the working directory (#488)

    def test_a_save_writes_the_zip_stamped_with_the_apps_version(self):
        _, out = self.click(self.dest)
        self.assertEqual(self.no_files(), ['skill.zip'])           # no .part left behind
        with zipfile.ZipFile(self.dest) as z:
            names = sorted(z.namelist())
            skill_md = z.read('whisper-server-setup/SKILL.md').decode('utf-8')
        self.assertEqual(names, [f'whisper-server-setup/{n}' for n in skill_export.skill_files()])
        self.assertIn('whispernib-version: "0.3.0-rc.12"', skill_md)
        self.assertIn(f'wrote {self.dest}', out)

    def test_a_save_confirms_in_english_and_offers_the_folder(self):
        self.click(self.dest)
        hint = self.field.hint()
        self.assertIn('Exported to skill.zip', hint)
        self.assertIn('~/.claude/skills/', hint)
        self.assertEqual(hint.count('\n'), 1)                      # the confirmation, then the one line
        self.assertTrue(self.button(OPEN_FOLDER).isVisible())

    def test_a_name_without_an_extension_gets_the_zip_one(self):
        self.click(os.path.join(self.tmp.name, 'skill'))
        self.assertEqual(self.no_files(), ['skill.zip'])

    def test_open_folder_opens_the_folder_the_file_went_to(self):
        self.click(self.dest)
        with mock.patch.object(setting_actions.QDesktopServices, 'openUrl') as opened:
            self.button(OPEN_FOLDER).click()
        (url,), _ = opened.call_args
        self.assertEqual(url.toLocalFile(), self.tmp.name)

    def test_cancel_writes_nothing_and_says_so_in_the_log(self):
        _, out = self.click('')
        self.assertEqual(self.no_files(), [])
        self.assertEqual(self.field.hint(), '')
        self.assertIsNone(self.button(OPEN_FOLDER))
        self.assertIn('save cancelled', out)

    def test_a_cancel_after_a_save_leaves_the_confirmation_of_the_file_that_was_written(self):
        self.click(self.dest)
        before = self.field.hint()
        self.click('')
        self.assertEqual(self.field.hint(), before)
        self.assertTrue(self.button(OPEN_FOLDER).isVisible())


class WhenTheWriteFails(Case):
    def setUp(self):
        super().setUp()
        self.log = error_log.ErrorLog(os.path.join(self.tmp.name, 'errors.json'))
        patch = mock.patch.object(error_log, 'default', return_value=self.log)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(simulate.disarm)

    def test_a_folder_that_does_not_exist_is_reported_and_shown_as_a_save_failure(self):
        gone = os.path.join(self.tmp.name, 'gone', 'skill.zip')
        _, out = self.click(gone)
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['stage']), ('export', 'export'))
        self.assertEqual(entry['error_type'], 'FileNotFoundError')
        self.assertIn('failed', out)
        self.assertIn(gone, out)
        self.assertEqual(self.field.hint(), '')
        self.assertIsNone(self.button(OPEN_FOLDER))

    def test_the_simulated_full_disk_takes_the_same_path(self):
        simulate.arm('export')
        self.click(self.dest)
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('export', 'export'))
        self.assertIn('No space left on device', entry['message'])
        self.assertEqual(self.no_files(), ['errors.json'])         # no zip, no .part
        self.click(self.dest)                                      # control: spent, the next save works
        self.assertIn('skill.zip', self.no_files())

    def test_a_failure_after_a_save_takes_the_confirmation_away(self):
        self.click(self.dest)
        self.assertTrue(self.button(OPEN_FOLDER).isVisible())      # control: it was there
        simulate.arm('export')
        self.click(self.dest)
        self.assertEqual(self.field.hint(), '')
        self.assertFalse(self.button(OPEN_FOLDER).isVisible())

    def test_a_valueerror_is_not_told_as_a_disk_or_folder_problem(self):
        """#126: SKILL.md without its front matter said 「檔案無法寫入」 and advised another
        folder or freeing disk space; the skill inside the installation is what failed."""
        with mock.patch.object(skill_export, 'write_zip',
                               side_effect=ValueError('SKILL.md has no front matter')):
            self.click(self.dest)
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['code'], entry['stage']),
                         ('export', 'skill-unreadable', 'skill'))
        self.assertEqual(entry['error_type'], 'ValueError')            # the log keeps the real one
        self.assertIn('no front matter', entry['message'])
        words = ' '.join((error_log.entry_title(entry), error_log.entry_summary(entry),
                          error_log.entry_advice(entry), error_log.entry_hint(entry)))
        self.assertIn('skill', words)
        self.assertIn('report', words.lower())
        for wrong in ('folder', 'disk', 'written'):
            self.assertNotIn(wrong, words)
        self.assertEqual(self.field.hint(), '')

    def test_the_simulated_unreadable_skill_goes_through_the_button(self):
        simulate.arm('skill')
        self.click(self.dest)
        (entry,) = self.log.entries()
        self.assertEqual(entry['code'], 'skill-unreadable')
        self.assertEqual(self.no_files(), ['errors.json'])

    def test_an_oserror_still_says_folder_and_disk(self):
        with mock.patch.object(skill_export, 'write_zip', side_effect=PermissionError(13, 'denied')):
            self.click(self.dest)
        (entry,) = self.log.entries()
        self.assertEqual((entry['code'], entry['stage']), ('export', 'export'))
        self.assertIn('folder', error_log.entry_advice(entry))

    def test_the_words_of_the_failure_are_the_save_ones(self):
        self.assertEqual(error_log.category_label('export'), 'Save failed')
        entry = self.log.report(OSError('x'), stage='export')
        self.assertEqual(error_log.entry_summary(entry), 'The file could not be written')


if __name__ == '__main__':
    unittest.main()
