# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#68: the 修正 page offers the personal model training skill with the same button group as the
server setup skill on Settings > API (ui/training_skill_row.py over ui/setting_actions.py and
ui/skill_buttons.py; the folder logic is tests/test_training_skill.py).

What is pinned, in zh-TW: the row is 「浮動視窗」 first, then 「下載訓練 skill」, then the group
(「安裝到 Claude Code」 and the red trash button, there only while the skill is installed), all in one
wrapping line; the group reads the TRAINING skill's folder (never the server one) on a worker thread
when the page is shown; install writes `skills/whisper-personal-training` and leaves the server skill
alone; the download writes a zip whose top folder is the training skill and shows the confirmation
and 「開啟資料夾」 under the row; the remove question names this skill and says the user's recordings,
corrections and models are not touched, with no sentence about a server; nothing touches the real
~/.claude.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_correction_training_skill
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from test_app_window import build  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import error_log, skill_export, skill_install  # noqa: E402
from whispernib.ui.widgets.modal import Modal  # noqa: E402
from whispernib.ui import setting_actions  # noqa: E402

TOP = 'whisper-personal-training'


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.config = os.path.join(tmp.name, 'claude-config')
        env = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.config})
        env.start()
        self.addCleanup(env.stop)
        version = mock.patch.object(skill_export, 'app_version', return_value='0.3.5')
        version.start()
        self.addCleanup(version.stop)
        log = mock.patch.object(error_log, 'default',
                                return_value=error_log.ErrorLog(os.path.join(tmp.name, 'e.json')))
        log.start()
        self.addCleanup(log.stop)
        self.w = build(self)
        self.page = self.w.correction_page
        self.row = self.page.actions
        self.group = self.row.group
        self.w.tabs.setCurrentIndex(self.w.correction_index)
        self.w.show()
        self.addCleanup(self.w.hide)
        self.settle()

    def settle(self):
        APP.processEvents()
        assert_within(self, lambda: not self.group.busy(), 'the group to read the skill folder')
        APP.processEvents()

    def target(self):
        return os.path.join(self.config, 'skills', TOP)

    def button(self, name):
        return self.page.findChild(Button, name)

    def click(self, button, confirm=True):
        with mock.patch.object(Modal, 'confirm', return_value=confirm) as asked, \
                mock.patch.object(Modal, 'message') as told, \
                contextlib.redirect_stdout(io.StringIO()):
            button.click()
            APP.processEvents()
        self.settle()
        return asked, told


class TheRow(Case):
    def test_the_floating_window_button_comes_first_then_the_training_buttons(self):
        line = self.row.row
        order = [line.layout().itemAt(i).widget() for i in range(line.layout().count())]
        self.assertIs(order[0], self.page.popup_button)
        self.assertIs(order[1], self.button('download_training_skill_button'))
        self.assertIs(order[2], self.group)
        self.assertEqual(self.page.popup_button.text(), '浮動視窗')
        self.assertEqual(self.button('download_training_skill_button').text(), '下載訓練 skill')
        self.assertIsNotNone(self.button('download_training_skill_button').icon_rect())

    def test_nothing_installed_shows_install_and_no_trash(self):
        main = self.button('install_training_skill_button')
        self.assertEqual(main.text(), '安裝到 Claude Code')
        self.assertIn('個人模型訓練 skill', main.toolTip())
        self.assertTrue(self.button('remove_training_skill_button').isHidden())

    def test_the_group_reads_the_training_skill_not_the_server_one(self):
        skill_install.install('0.3.5', os.path.join(self.config, 'skills', 'whisper-server-setup'))
        self.group.refresh()
        self.settle()
        self.assertEqual(self.group.state(), skill_install.NOT_INSTALLED)     # the server one is there
        skill_install.install('0.3.5', self.target(), skill=skill_export.TRAINING)
        self.group.refresh()
        self.settle()
        self.assertEqual(self.group.state(), skill_install.CURRENT)
        self.assertFalse(self.button('remove_training_skill_button').isHidden())


class Install(Case):
    def test_install_writes_the_training_skill_beside_and_not_over_the_server_one(self):
        server = os.path.join(self.config, 'skills', 'whisper-server-setup')
        skill_install.install('0.3.5', server)
        _asked, told = self.click(self.button('install_training_skill_button'))
        self.assertTrue(os.path.isfile(os.path.join(self.target(), 'scripts', 'check_data.py')))
        self.assertTrue(os.path.isfile(os.path.join(server, 'SKILL.md')))
        text = told.call_args.args[2]
        self.assertIn('用我的修正訓練個人模型', text)
        self.assertNotIn('伺服器', text)
        self.assertEqual(self.group.state(), skill_install.CURRENT)

    def test_remove_names_this_skill_and_what_stays(self):
        skill_install.install('0.3.5', self.target(), skill=skill_export.TRAINING)
        self.group.refresh()
        self.settle()
        asked, _told = self.click(self.button('remove_training_skill_button'))
        question = asked.call_args.args[2]
        self.assertIn('個人模型訓練 skill', question)
        self.assertIn('你的錄音、修正與訓練好的模型都不受影響', question)
        self.assertNotIn('伺服器', question)
        self.assertFalse(os.path.exists(self.target()))

    def test_an_update_question_has_no_server_sentence(self):
        skill_install.install('0.3.4', self.target(), skill=skill_export.TRAINING)
        now = skill_install.inspect('0.3.5', self.target(), skill=skill_export.TRAINING)
        _title, text, _yes = setting_actions._update_question(now, setting_actions.TRAINING_KIT)
        self.assertNotIn('伺服器', text)
        _title, server_text, _yes = setting_actions._update_question(now)     # control
        self.assertIn('伺服器', server_text)


class Download(Case):
    def test_the_zip_is_the_training_skill_and_the_row_confirms_it(self):
        dest = os.path.join(self.tmp, 'out', 'training')
        os.makedirs(os.path.dirname(dest))
        with mock.patch.object(setting_actions.QFileDialog, 'getSaveFileName',
                               return_value=(dest, '')) as dialog, \
                contextlib.redirect_stdout(io.StringIO()):
            self.button('download_training_skill_button').click()
        self.assertEqual(os.path.basename(dialog.call_args.args[2]), f'{TOP}-0.3.5.zip')
        with zipfile.ZipFile(dest + '.zip') as z:
            names = z.namelist()
        self.assertTrue(names and all(n.startswith(f'{TOP}/') for n in names), names)
        self.assertIn('whisper-personal-training', self.row.hint())
        self.assertFalse(self.row.hint_label.isHidden())
        opener = self.page.findChild(Button, 'download_training_skill_open_folder_button')
        self.assertIsNotNone(opener)
        self.assertFalse(opener.isHidden())


if __name__ == '__main__':
    unittest.main()
