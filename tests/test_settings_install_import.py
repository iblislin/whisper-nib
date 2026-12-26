# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#112: Settings > API has 「安裝到 Claude Code」 (copies the server setup skill into Claude Code's
skills folder) and 「匯入連線設定」 (reads a `whispernib-connection.json` and fills the Base URL);
both are `ui(action=[...])` on the Base URL next to 「下載伺服器架設 skill」
(ui/setting_actions.py; the logic is tests/test_skill_install.py and tests/test_connection_file.py).

What is pinned: both buttons are on the page in both languages and the page never asks for more
than its viewport at the minimum width; the install target follows CLAUDE_CONFIG_DIR (the tests
point it into a throwaway folder: nothing here touches the real ~/.claude); a fresh install shows
the themed result message with the path; an existing folder asks through the themed Modal
(「更新」 primary, 「取消」; #128 has the states, tests/test_settings_skill_manage.py), cancelling
changes nothing and confirming replaces it; a failure
keeps the old folder, goes through error_log.report and says the reason under the setting; the
import fills the Base URL in the FORM only (the stored config is not touched), says whether
sign-in is available, warns for plain http, and a refused file (version, address, a `token` key)
changes nothing and shows the reason in a themed message.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_settings_install_import
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.buttons import Button  # noqa: E402

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from whisperwriter import error_log, simulate, skill_export, skill_install  # noqa: E402
from whisperwriter.ui.widgets.modal import Modal  # noqa: E402
from whisperwriter.ui import setting_actions  # noqa: E402

WIN = ENVIRONMENTS['win32']
BASE_URL = 'model_options.api.base_url'
API = {'model_options.use_api': True}
INSTALL = 'install_server_skill_button'
IMPORT = 'import_connection_button'
DOWNLOAD = 'download_server_skill_button'


def connection(**changes):
    data = {'format': 'whispernib-connection', 'version': 1,
            'server_url': 'https://whisper.example.com/v1', 'sign_in': True,
            'created': '2026-12-14T10:00:00Z'}
    data.update(changes)
    return data


class Case(unittest.TestCase):
    language = None

    def setUp(self):
        themed(self)
        if self.language:
            use_language(self.language)
            self.addCleanup(back_to_source)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = os.path.join(self.tmp.name, 'claude-config')      # CLAUDE_CONFIG_DIR
        env = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.config})
        env.start()
        self.addCleanup(env.stop)
        self.target = os.path.join(self.config, 'skills', 'whisper-server-setup')
        version = mock.patch.object(skill_export, 'app_version', return_value='0.3.0-rc.12')
        version.start()
        self.addCleanup(version.stop)
        self.log = error_log.ErrorLog(os.path.join(self.tmp.name, 'errors.json'))
        log = mock.patch.object(error_log, 'default', return_value=self.log)
        log.start()
        self.addCleanup(log.stop)
        self.addCleanup(simulate.disarm)
        self.window = env_window(self, WIN, **API)
        self.window.show()
        self.addCleanup(self.window.hide)
        APP.processEvents()
        self.setting = self.window.settings[BASE_URL]
        self.field = self.setting.field

    def button(self, name):
        return self.field.findChild(Button, name)

    def base_url_text(self):
        return self.setting.widget.text()


class OnTheApiPage(Case):
    def test_both_buttons_are_there_beside_the_download_in_english(self):
        self.assertEqual(self.button(INSTALL).text(), 'Install for Claude Code')
        self.assertEqual(self.button(IMPORT).text(), 'Import connection')
        self.assertEqual(self.button(DOWNLOAD).text(), 'Download the server setup skill')
        for name in (INSTALL, IMPORT, DOWNLOAD):
            self.assertTrue(self.button(name).isVisible(), name)

    def test_the_window_names_none_of_the_actions(self):
        self.assertEqual(self.setting.meta.get('action'),
                         ['download_server_skill', 'install_server_skill', 'import_connection'])
        source = open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'settings_window.py'),
                      encoding='utf-8').read()
        for word in ('install_server_skill', 'import_connection'):
            self.assertNotIn(word, source)

    def test_the_page_does_not_ask_for_more_than_its_viewport_at_the_minimum_width(self):
        self.window.resize(self.window.minimumSize())
        APP.processEvents()
        self.window.tabs.setCurrentIndex(self.window.tab_categories.index('model_options'))
        APP.processEvents()
        page = self.window.tab_pages['model_options']
        for name in (INSTALL, IMPORT, DOWNLOAD):
            self.assertTrue(self.button(name).isVisible(), name)       # control: laid out
        self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                             page.viewport().width())


class OnTheApiPageInChinese(Case):
    language = 'zh_TW'

    def test_the_buttons_read_the_issues_words(self):
        self.assertEqual(self.button(INSTALL).text(), '安裝到 Claude Code')
        self.assertEqual(self.button(IMPORT).text(), '匯入連線設定')

    def test_the_page_does_not_ask_for_more_than_its_viewport_at_the_minimum_width(self):
        self.window.resize(self.window.minimumSize())
        APP.processEvents()
        self.window.tabs.setCurrentIndex(self.window.tab_categories.index('model_options'))
        APP.processEvents()
        page = self.window.tab_pages['model_options']
        self.assertTrue(self.button(IMPORT).isVisible())
        self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                             page.viewport().width())

    def test_the_overwrite_question_and_its_buttons_are_the_issues_words(self):
        os.makedirs(self.target)
        with mock.patch.object(Modal, 'exec', return_value=QDialog.Rejected) as shown:
            made = []
            real_init = Modal.__init__

            def spy(modal, *args, **kwargs):
                real_init(modal, *args, **kwargs)
                made.append(modal)
            with mock.patch.object(Modal, '__init__', spy):
                self.button(INSTALL).click()
        self.assertTrue(shown.called)
        (modal,) = made
        # a folder nobody recorded (made by hand, or by 0.3.1-rc.1 / rc.2): the one question of
        # #128 says so, names the folder and where the old one is kept
        self.assertIn('沒有紀錄這份 skill 是哪個版本', modal.text())
        self.assertIn(self.target, modal.text())
        self.assertEqual([b.text() for b in modal.actions()], ['取消', '更新'])
        self.assertEqual(modal.primary_button().text(), '更新')


class Installing(Case):
    def click_install(self, confirm=None):
        """Click 「安裝」; `confirm` is what the overwrite question answers (None: not expected)."""
        out = io.StringIO()
        with mock.patch.object(Modal, 'confirm', return_value=bool(confirm)) as asked, \
                mock.patch.object(Modal, 'message') as told, contextlib.redirect_stdout(out):
            self.button(INSTALL).click()
            APP.processEvents()
        return asked, told, out.getvalue()

    def test_a_fresh_install_goes_to_claude_config_dir_and_says_where(self):
        asked, told, out = self.click_install()
        asked.assert_not_called()                       # nothing to overwrite: no question
        self.assertEqual(sorted(os.listdir(os.path.join(self.config, 'skills'))), ['whisper-server-setup'])
        self.assertEqual(sorted(os.listdir(self.target)),
                         [skill_install.MANIFEST_NAME, 'SKILL.md', 'assets', 'references', 'scripts'])
        with open(os.path.join(self.target, 'SKILL.md'), encoding='utf-8') as f:
            self.assertIn('whispernib-version: "0.3.0-rc.12"', f.read())
        told.assert_called_once()
        (parent, title, text), _ = told.call_args
        self.assertIs(parent, self.window)
        self.assertEqual(title, 'Skill installed')
        self.assertIn(self.target, text)
        self.assertIn('new Claude Code session', text)
        self.assertIn('installed to', out)

    def test_the_result_message_is_a_themed_modal_not_a_native_box(self):
        with mock.patch.object(Modal, 'exec', return_value=QDialog.Accepted) as shown:
            self.button(INSTALL).click()
            APP.processEvents()
        shown.assert_called_once()                      # the themed Modal, run by its own exec

    def test_an_existing_skill_asks_first_and_cancel_changes_nothing(self):
        os.makedirs(os.path.join(self.target, 'scripts'))
        marker = os.path.join(self.target, 'my-notes.txt')
        with open(marker, 'w', encoding='utf-8') as f:
            f.write('mine')
        asked, told, out = self.click_install(confirm=False)
        asked.assert_called_once()
        (parent, title, text), kwargs = asked.call_args
        self.assertIn(self.target, text)
        self.assertEqual(kwargs, {'yes': 'Update', 'no': 'Cancel'})
        told.assert_not_called()
        self.assertEqual(sorted(os.listdir(self.target)), ['my-notes.txt', 'scripts'])
        self.assertTrue(os.path.exists(marker))                 # nothing replaced
        self.assertFalse(os.path.exists(os.path.join(self.target, 'SKILL.md')))
        self.assertIn('cancelled', out)

    def test_overwrite_replaces_the_folder_and_says_so(self):
        os.makedirs(self.target)
        marker = os.path.join(self.target, 'my-notes.txt')
        with open(marker, 'w', encoding='utf-8') as f:
            f.write('mine')
        asked, told, _ = self.click_install(confirm=True)
        asked.assert_called_once()
        self.assertFalse(os.path.exists(marker))
        self.assertTrue(os.path.isfile(os.path.join(self.target, 'SKILL.md')))
        self.assertEqual(os.listdir(os.path.join(self.config, 'skills')), ['whisper-server-setup'])
        told.assert_called_once()

    def test_the_install_never_writes_into_the_real_dot_claude(self):
        real = os.path.join(os.path.expanduser('~'), '.claude')
        self.click_install()
        self.assertFalse(os.path.exists(real))                  # ~ is the sandbox; nothing went there

    def test_a_failure_keeps_the_old_folder_says_why_and_is_logged(self):
        os.makedirs(self.target)
        marker = os.path.join(self.target, 'my-notes.txt')
        with open(marker, 'w', encoding='utf-8') as f:
            f.write('mine')
        simulate.arm('export')                                  # the full disk of #69
        asked, told, out = self.click_install(confirm=True)
        told.assert_not_called()                                # no success message
        self.assertTrue(os.path.exists(marker))
        self.assertFalse(os.path.exists(os.path.join(self.target, 'SKILL.md')))
        self.assertIn('Not installed: No space left on device', self.field.hint())
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['stage']), ('export', 'export'))
        self.assertIn('failed', out)

    def test_a_permission_error_is_said_plainly(self):
        error = PermissionError(13, 'Permission denied', self.target)
        with mock.patch.object(skill_install, 'install', side_effect=error):
            self.click_install()
        hint = self.field.hint()
        self.assertIn('Not installed: Permission denied: ' + self.target, hint)
        self.assertIn('not allowed to write to the skills folder', hint)
        (entry,) = self.log.entries()
        self.assertEqual(entry['error_type'], 'PermissionError')

    def test_a_valueerror_says_the_skill_could_not_be_prepared_not_a_disk_problem(self):
        """#126: the install shares skill_contents with the zip, so it failed the same way."""
        with mock.patch.object(skill_install, 'install',
                               side_effect=ValueError('SKILL.md has no front matter')):
            self.click_install()
        hint = self.field.hint()
        self.assertIn('Not installed: ', hint)
        self.assertIn('skill', hint)
        self.assertIn('report', hint.lower())
        self.assertNotIn('front matter', hint)         # the log has it; the user gets plain words
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('export', 'skill-unreadable'))
        self.assertEqual(entry['error_type'], 'ValueError')

    def test_a_success_after_a_failure_takes_the_reason_away(self):
        simulate.arm('export')
        self.click_install()
        self.assertTrue(self.field.hint())                      # control: the reason is shown
        self.click_install(confirm=True)
        self.assertEqual(self.field.hint(), '')

    def test_a_leftover_backup_is_told_in_the_message(self):
        leftover = self.target + '.bak'
        result = skill_install.Installed(self.target, True, leftover)
        with mock.patch.object(skill_install, 'install', return_value=result):
            _, told, _ = self.click_install()
        self.assertIn(leftover, told.call_args.args[2])


class ImportHelpers:
    def click_import(self, path):
        out = io.StringIO()
        with mock.patch.object(setting_actions.QFileDialog, 'getOpenFileName',
                               return_value=(path, '')) as dialog, \
                mock.patch.object(Modal, 'message') as told, contextlib.redirect_stdout(out):
            self.button(IMPORT).click()
            APP.processEvents()
        return dialog, told, out.getvalue()

    def write(self, data, name='whispernib-connection.json'):
        path = os.path.join(self.tmp.name, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        return path


class Importing(ImportHelpers, Case):
    def test_the_native_open_dialog_filters_json(self):
        dialog, _, _ = self.click_import('')
        self.assertEqual(dialog.call_args.args[3], 'Connection file (*.json)')

    def test_a_valid_file_fills_the_base_url_and_says_sign_in_is_available(self):
        _, told, out = self.click_import(self.write(connection()))
        self.assertEqual(self.base_url_text(), 'https://whisper.example.com/v1')
        told.assert_not_called()
        hint = self.field.hint()
        self.assertIn('Imported whispernib-connection.json', hint)
        self.assertIn('https://whisper.example.com/v1', hint)
        self.assertIn('This server has sign-in', hint)
        self.assertNotIn('plain http', hint)
        self.assertIn('imported', out)

    def test_a_key_in_the_query_of_the_address_is_not_printed_to_the_log(self):
        # #355: the address goes into the form as it is; the log gets it without query and fragment
        url = 'https://whisper.example.com/v1?api_key=sk-SENTINEL#sk-SENTINEL-too'
        _, _, out = self.click_import(self.write(connection(server_url=url)))
        self.assertEqual(self.base_url_text(), url)
        self.assertIn('https://whisper.example.com/v1,', out)
        self.assertNotIn('SENTINEL', out)

    def test_a_server_without_sign_in_says_to_enter_a_key_if_it_asks_for_one(self):
        self.click_import(self.write(connection(sign_in=False)))
        hint = self.field.hint()
        self.assertIn('no sign-in: enter an API key', hint)
        # #129: and that a server of one's own without authentication needs none
        self.assertIn('if it asks for one', hint)
        self.assertIn('without authentication needs none, so leave it empty', hint)

    def test_it_only_edits_the_form_and_the_edit_counts_as_unapplied(self):
        key = (self.setting.category, self.setting.sub_category, self.setting.key)
        self.assertIsNotNone(self.window.saved_values)          # control: Apply's baseline exists
        self.assertNotIn(self.setting, self.window.unapplied_settings())
        saved = self.window.saved_values[key]
        self.click_import(self.write(connection()))
        self.assertIn(self.setting, self.window.unapplied_settings())   # an edit, waiting for Apply
        self.assertEqual(self.window.saved_values[key], saved)          # nothing was written

    def test_plain_http_to_the_lan_is_accepted_with_a_warning(self):
        self.click_import(self.write(connection(server_url='http://192.168.1.20:18180/v1', sign_in=False)))
        self.assertEqual(self.base_url_text(), 'http://192.168.1.20:18180/v1')
        self.assertIn('Warning: this address uses plain http', self.field.hint())

    def test_unknown_keys_are_ignored(self):
        self.click_import(self.write(connection(note='hello', skill={'name': 'x', 'steps': [1]})))
        self.assertEqual(self.base_url_text(), 'https://whisper.example.com/v1')

    def test_cancel_changes_nothing(self):
        self.setting.set_value('https://typed.example.com/v1')
        _, told, out = self.click_import('')
        self.assertEqual(self.base_url_text(), 'https://typed.example.com/v1')
        told.assert_not_called()
        self.assertEqual(self.field.hint(), '')
        self.assertIn('cancelled', out)

    def refused(self, data, expected):
        self.setting.set_value('https://typed.example.com/v1')
        _, told, _ = self.click_import(self.write(data))
        self.assertEqual(self.base_url_text(), 'https://typed.example.com/v1')   # nothing imported
        told.assert_called_once()
        (parent, title, text), _ = told.call_args
        self.assertIs(parent, self.window)
        self.assertEqual(title, 'This file was not imported')
        self.assertIn(expected, text)
        self.assertEqual(self.field.hint(), '')
        return text

    def test_a_version_mismatch_is_refused_with_the_version_in_the_message(self):
        self.refused(connection(version=2), 'has version 2, and this program reads version 1')

    def test_a_bad_address_is_refused(self):
        self.refused(connection(server_url='ftp://x/v1'), 'is not a web address')

    def test_plain_http_to_a_public_host_is_refused(self):
        self.refused(connection(server_url='http://whisper.example.com/v1'), 'Only https is accepted')

    def test_an_address_with_a_password_is_refused(self):
        self.refused(connection(server_url='https://bob:pw@whisper.example.com/v1'),
                     'holds a user name or password')

    def test_a_token_key_is_refused_and_its_value_is_never_shown(self):
        text = self.refused(connection(token='sk-do-not-show'), 'an entry named "token"')
        self.assertNotIn('sk-do-not-show', text)
        self.assertIn('never carry a key', text)

    def test_another_kind_of_json_and_not_json(self):
        self.refused({'hello': 'world'}, 'its "format" is not "whispernib-connection"')
        self.refused('this is not json', 'not a JSON file')

    def test_a_missing_file_is_a_plain_message(self):
        self.setting.set_value('https://typed.example.com/v1')
        _, told, _ = self.click_import(os.path.join(self.tmp.name, 'gone.json'))
        told.assert_called_once()
        self.assertIn('The file could not be read', told.call_args.args[2])
        self.assertEqual(self.base_url_text(), 'https://typed.example.com/v1')


class ImportingInChinese(ImportHelpers, Case):
    language = 'zh_TW'

    def test_the_dialog_and_the_hint_are_in_chinese(self):
        dialog, _, _ = self.click_import(self.write(connection(sign_in=False)))
        self.assertEqual(dialog.call_args.args[1], '匯入連線設定')
        self.assertEqual(dialog.call_args.args[3], '連線檔 (*.json)')
        self.assertIn('已匯入 whispernib-connection.json', self.field.hint())
        self.assertIn('沒有登入功能', self.field.hint())

    def test_a_refusal_is_in_chinese(self):
        _, told, _ = self.click_import(self.write(connection(token='x')))
        (_parent, title, text), _ = told.call_args
        self.assertEqual(title, '沒有匯入這個檔案')
        self.assertIn('「token」', text)


if __name__ == '__main__':
    unittest.main()
