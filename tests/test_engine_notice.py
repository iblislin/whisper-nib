# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#272: somebody whose configuration ran faster-whisper starts 0.5.0. The configuration goes over to
whisper.cpp by the step 8 to 9 (its own tests: test_config_upgrade.py), and one notification says so,
with one sentence for each thing that is still missing. Nobody else sees it, and nobody sees it twice.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_engine_notice
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication  # noqa: E402
from wait_support import assert_within  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import app_paths, engine_notice, main, models, shipped_files  # noqa: E402
from whispernib.ui import status_page  # noqa: E402
from whispernib.ui.status_page import StatusPage  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

CHANGED = '辨識引擎已改成 whisper.cpp。從 0.5.0 起不再提供 faster-whisper。'
SERVER = '找不到 whisper-server。請改用 AppImage，或執行一次 tools/build-whispercpp-fork.sh。'
MODEL = '請在模型設定下載模型。'
NEWEST_FILE = models.assets_of(models.NEWEST.key)[0].file
USED = f'現在使用的模型是 {NEWEST_FILE}。'


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.models = os.path.join(self.tmp, 'models')
        self.config = os.path.join(self.tmp, 'config.yaml')
        for target, name, value in (
                (app_paths, 'install_dir', self.tmp), (app_paths, 'user_config_path', self.config),
                (app_paths, 'ui_state_path', os.path.join(self.tmp, 'ui-state.json')),
                (models, 'model_dirs', [self.models])):
            patcher = mock.patch.object(target, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ, XDG_DATA_HOME=os.path.join(self.tmp, 'data'))
        patcher.start()
        self.addCleanup(patcher.stop)
        printing = mock.patch('builtins.print')
        printing.start()
        self.addCleanup(printing.stop)
        self.addCleanup(setattr, ConfigManager, '_instance', ConfigManager._instance)
        self.host = SimpleNamespace(notify=mock.Mock(), _shutting_down=False)

    def put(self, *relative):
        path = os.path.join(self.tmp, *relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(b'x')               # an empty file is no model
        os.chmod(path, 0o755)

    def start(self, local, version=8, failure=None, **options):
        """One start of the program with this file; the texts of its notifications."""
        with open(self.config, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'schema_version': version,
                            'model_options': dict(options, local=local)}, f)
        return self.start_again(failure)

    def start_again(self, failure=None):
        for store in (shipped_files._probes, shipped_files._answers, shipped_files._silent):
            store.clear()
        ConfigManager._instance = None
        ConfigManager.initialize()
        self.host.notify.reset_mock()
        if failure is not None:
            main._notify_engine_failure(self.host, failure)
        main._show_missing_files_notice(self.host)
        return [call.args[1] for call in self.host.notify.call_args_list]

    def everything_is_there(self):
        self.put('data', 'whispernib', 'whisper.cpp-fork', 'whisper.cpp', 'whisper-server')
        self.put('models', models.assets_of(models.NEWEST.key)[0].file)


OLD = {'backend': 'ctranslate2', 'model': 'small', 'device': 'cuda'}


class WhoSeesIt(Case):
    def test_once_and_never_again(self):
        self.everything_is_there()
        self.assertEqual(self.start(OLD), [CHANGED +USED])
        self.assertEqual(self.start_again(), [])            # the file is still the old one

    def test_it_names_the_model_that_is_used_now(self):
        """The old one is not taken over, so somebody with r4 gets another one without a choice of theirs."""
        self.everything_is_there()
        self.put('mine', 'ggml-mine.bin')
        for path in (None, os.path.join(self.tmp, 'mine', 'ggml-mine.bin')):
            with self.subTest(path=path):
                state = os.path.join(self.tmp, 'ui-state.json')
                if os.path.exists(state):
                    os.remove(state)
                told = self.start(dict(OLD, model_path='/models/ct2/whisper-turbo-zhtw-r4'),
                                  whispercpp={'model_path': path})
                name = 'ggml-mine.bin' if path else NEWEST_FILE
                self.assertEqual(told, [f'{CHANGED}現在使用的模型是 {name}。'])

    def test_a_file_that_names_no_engine(self):
        """config.zh-TW.yaml named none: faster-whisper was the default."""
        self.everything_is_there()
        self.assertEqual(self.start({'model': 'large-v3-turbo', 'device': 'cuda'}),
                         [CHANGED +USED])

    def test_nobody_else(self):
        self.everything_is_there()
        for what, told in (
                ('whisper.cpp', lambda: self.start({'backend': 'whispercpp', 'model': 'base'})),
                ('an API', lambda: self.start(OLD, use_api=True)),
                ('a file of this version', lambda: self.start({'backend': 'whispercpp'}, version=9)),
                ('a file that says nothing', lambda: self.start({'vad_filter': False}))):
            with self.subTest(what):
                self.assertEqual(told(), [])

    def test_a_new_installation(self):
        self.everything_is_there()
        self.assertEqual(self.start_again(), [])


class NoMessagesOnThisDesktop(Case):
    """Without a tray, or with one that shows no messages, the 「狀態」 page says it until it was read."""

    def setUp(self):
        super().setUp()
        self.host.notify.return_value = False
        self.page = StatusPage()
        self.addCleanup(self.page.deleteLater)
        self.host.settings_window = SimpleNamespace(set_engine_notice=self.page.set_engine_notice)
        self.everything_is_there()

    def said(self):
        message = self.page.engine_message
        return None if message.isHidden() else message.text()

    def test_the_line_stays_until_it_was_read(self):
        self.assertIsNone(self.said())
        for start in (lambda: self.start(OLD), self.start_again):
            self.assertEqual(start(), [CHANGED +USED])
            self.assertEqual(self.said(), CHANGED +USED)
        self.click()
        assert_within(self, lambda: self.said() is None, 'the message to be gone')
        self.assertEqual(self.start_again(), [])

    def click(self):
        """The mouse on the close icon."""
        message = self.page.engine_message
        QTest.mouseClick(message, Qt.MouseButton.LeftButton,
                         pos=message.part_rects()['close'].center().toPoint())

    def shown(self):
        """The message on the page in a window; its close icon for the keyboard."""
        self.start(OLD)
        self.page.resize(700, 900)
        self.page.show()
        self.page.activateWindow()
        APP.processEvents()
        return self.icon()

    def icon(self):
        icon, = self.page.engine_message.findChildren(QAbstractButton)
        return icon

    def test_it_was_read_although_the_program_ends_while_the_message_fades(self):
        """The program can end at any time after the click: what counts is the file, before one more event."""
        self.shown()
        state = os.path.join(self.tmp, 'ui-state.json')
        self.assertTrue(engine_notice.pending(), 'control')
        self.click()
        self.assertEqual(self.page.engine_message.phase(), 'out', 'control: it is still to be seen')
        with open(state, encoding='utf-8') as f:
            self.assertEqual(json.load(f)[engine_notice.STATE_KEY], [engine_notice.WHAT])
        self.assertEqual(self.start_again(), [])

    def test_tab_reaches_the_icon_and_enter_and_space_close(self):
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            with self.subTest(key=key):
                if os.path.exists(os.path.join(self.tmp, 'ui-state.json')):
                    os.remove(os.path.join(self.tmp, 'ui-state.json'))
                icon = self.shown()
                self.assertEqual(self.page.engine_message.phase(), 'visible', 'seen again after a fade')
                self.page.setFocus()
                for _ in range(30):
                    if icon.hasFocus():
                        break
                    QTest.keyClick(QApplication.focusWidget() or self.page, Qt.Key.Key_Tab)
                self.assertTrue(icon.hasFocus(), 'Tab reaches it')
                QTest.keyClick(icon, key)
                self.assertFalse(engine_notice.pending())
                assert_within(self, lambda: self.said() is None, 'the message to be gone')
                after = QApplication.focusWidget()
                self.assertIsNotNone(after, 'the keyboard is somewhere')
                self.assertTrue(after.isVisible() and self.page.isAncestorOf(after))
                self.assertFalse(self.page.engine_message.isAncestorOf(after))

    def test_a_screen_reader_says_what_the_icon_does(self):
        self.assertEqual(self.icon().accessibleName(), '關閉')
        with mock.patch.object(status_page, 'translate', lambda _context, text, *_rest: text):
            page = StatusPage()
        self.addCleanup(page.deleteLater)
        icon, = page.engine_message.findChildren(QAbstractButton)
        self.assertEqual(icon.accessibleName(), 'Close')

    def test_a_window_that_is_built_later_has_it(self):
        self.host.settings_window = None
        self.start(OLD)
        self.host.settings_window = SimpleNamespace(set_engine_notice=self.page.set_engine_notice)
        main._show_engine_notice_line(self.host)
        self.assertEqual(self.said(), CHANGED +USED)

    def test_control_a_message_that_was_shown_needs_no_line(self):
        self.host.notify.return_value = True
        self.start(OLD)
        self.assertIsNone(self.said())
        main._show_engine_notice_line(self.host)
        self.assertIsNone(self.said())

    def test_notify_says_whether_a_message_was_shown(self):
        app = main.WhisperWriterApp
        for tray, shown in ((None, False), (mock.Mock(**{'show_message.return_value': False}), False),
                            (mock.Mock(**{'show_message.return_value': True}), True)):
            self.assertIs(app.notify(SimpleNamespace(tray=tray), 'T', 'M'), shown)


class WhatIsMissing(Case):
    def test_a_model(self):
        self.put('data', 'whispernib', 'whisper.cpp-fork', 'whisper.cpp', 'whisper-server')
        self.assertEqual(self.start(OLD), [CHANGED +MODEL])

    def test_the_server_is_told_once_and_not_as_a_failure_too(self):
        self.put('models', models.assets_of(models.NEWEST.key)[0].file)
        self.assertEqual(self.start(OLD, failure=OSError('cannot start')),
                         [CHANGED + SERVER + USED])
        # the next start tells the failure as always
        self.assertEqual(len(self.start_again(failure=OSError('cannot start'))), 1)

    def test_both_one_step_in_a_sentence(self):
        self.assertEqual(self.start(OLD), [CHANGED + SERVER + MODEL])

    def test_a_blank_between_english_sentences_and_none_between_chinese_ones(self):
        self.addCleanup(use_language, 'zh_TW')
        for language, model in (('en', ' Download a model in the model settings.'), ('zh_TW', MODEL)):
            with self.subTest(language):
                use_language(language)
                told = engine_notice.text({})
                self.assertTrue(told.endswith(('.' if language == 'en' else '。') + model), told)
                self.assertNotIn('。 ', told)

    def test_a_click_opens_the_model_settings(self):
        window = mock.Mock()
        self.host._ensure_settings_window = lambda: window
        self.start(OLD)
        self.host.notify.call_args.args[2]()
        window.show_model_settings.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
