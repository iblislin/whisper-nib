# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#63 (the download dialog): what follows a model download -- the full path, 「開啟資料夾」 and
「使用這個模型」 (shown as in use when the model already is) -- and what 「使用這個模型」 does
(main.py use_model: set model_options.whispercpp.model_path, save, rebuild the engine once).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest \
          tests.test_model_download_dialog

Temp directories only; the GitHub side is test_models.FakeModelsRelease on 127.0.0.1.
"""
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import main  # noqa: E402
import models  # noqa: E402
import update_ui  # noqa: E402
from test_model_failure import Scene, pump  # noqa: E402
from test_models import Q8  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402


class DownloadedDialog(Scene):
    """#63: after a download, the full path, 「開啟資料夾」 and 「使用這個模型」."""

    def setUp(self):
        super().setUp()
        self.notes, self.installed, self.used, self.revealed = [], [], [], []
        self.current = [None]
        self.ctl = update_ui.ModelController(
            lambda: (self.client, 'enabled'), lambda t, m: self.notes.append(m),
            self.installed.append, models_dir=lambda: self.dir)
        self.ctl.bind_model_actions(use_model=self.used.append,
                                    model_in_use=lambda: self.current[0],
                                    reveal=lambda p: self.revealed.append(p) or True)
        self.addCleanup(self.ctl._close_progress)
        self.addCleanup(self.ctl._close_list)
        self.addCleanup(self.ctl._close_downloaded)

    def download(self):
        path = os.path.join(self.dir, Q8)
        self.ctl.client, self.ctl.listing = self.client, models.fetch_listing(self.client)
        self.ctl.start_download(self.ctl.listing.models[0])
        self.assertTrue(pump(lambda: self.ctl.downloaded_modal is not None))
        return path, self.ctl.downloaded_modal

    def button(self, modal, text):
        return next(b for b in modal.findChildren(QPushButton) if b.text() == text)

    def test_it_shows_the_full_path(self):
        path, modal = self.download()
        self.assertIn(path, modal.path_text())
        self.assertIn(Q8, modal.text_label.text())

    def test_use_this_model_hands_the_path_over_and_closes(self):
        path, modal = self.download()
        self.button(modal, '使用這個模型').click()
        self.assertEqual(self.used, [path])

    def test_the_dialog_does_not_use_the_model_by_itself(self):
        self.download()
        self.assertEqual(self.used, [])

    def test_a_model_already_in_use_says_so_and_offers_no_switch(self):
        self.current[0] = os.path.join(self.dir, Q8)
        _path, modal = self.download()
        self.assertNotIn('使用這個模型', [b.text() for b in modal.findChildren(QPushButton)])
        texts = ' '.join(label.text() for label in modal.findChildren(update_ui.QLabel))
        self.assertIn('正在使用', texts)

    def test_another_model_in_use_still_offers_the_switch(self):
        self.current[0] = os.path.join(self.dir, 'ggml-other.bin')
        _path, modal = self.download()
        self.assertIn('使用這個模型', [b.text() for b in modal.findChildren(QPushButton)])

    def test_open_folder_reveals_the_file_and_keeps_the_dialog(self):
        path, modal = self.download()
        self.button(modal, '開啟資料夾').click()
        self.assertEqual(self.revealed, [path])
        self.assertIs(self.ctl.downloaded_modal, modal)
        self.assertTrue(modal.isVisible())

    def test_closing_it_changes_nothing(self):
        _path, modal = self.download()
        self.button(modal, '關閉').click()
        self.assertEqual(self.used, [])

    def test_the_engine_is_still_rebuilt_by_the_download_as_before(self):
        path, _modal = self.download()
        self.assertEqual(self.installed, [path])


class RevealInFolder(unittest.TestCase):
    def test_windows_selects_the_file_in_explorer(self):
        calls = []
        ok = update_ui.reveal_in_folder(
            r'C:\Users\u\AppData\Local\WhisperWriter\models\ggml-x.bin', platform='win32',
            start_detached=lambda program, args: calls.append((program, args)) or True)
        self.assertTrue(ok)
        self.assertEqual(calls[0][0], 'explorer.exe')
        self.assertEqual(calls[0][1][0], '/select,')
        self.assertTrue(calls[0][1][1].endswith('ggml-x.bin'))

    def test_elsewhere_the_folder_is_opened(self):
        urls = []
        ok = update_ui.reveal_in_folder('/home/u/models/ggml-x.bin', platform='linux',
                                        open_url=lambda url: urls.append(url.toLocalFile()) or True)
        self.assertTrue(ok)
        self.assertEqual(urls, ['/home/u/models'])


class UseThisModel(Scene):
    """main.py use_model: the one place the configuration is written (#63)."""

    def setUp(self):
        super().setUp()
        self.cm = patched_config(self)
        self.options = self.cm.config['model_options']
        self.options['use_api'] = False
        self.options['local']['backend'] = 'whispercpp'
        self.host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(self.host)
        self.notes = []
        self.host.notify = lambda title, text: self.notes.append(text)
        self.host.settings_window = mock.MagicMock()
        self.host.reload_backend = mock.Mock()
        self.path = self.write(Q8, b'm')
        save = mock.patch.object(main.ConfigManager, 'save_config')
        self.save = save.start()
        self.addCleanup(save.stop)

    def test_it_sets_the_model_path_saves_and_rebuilds_once(self):
        self.host.use_model(self.path)
        self.assertEqual(self.options['whispercpp']['model_path'], self.path)
        self.save.assert_called_once_with()
        self.host.reload_backend.assert_called_once_with()

    def test_the_settings_form_shows_the_new_path(self):
        self.host.use_model(self.path)
        self.host.settings_window.show_config_value.assert_called_once_with(
            'model_options', 'whispercpp', 'model_path')

    def test_a_read_only_configuration_is_left_alone_and_says_why(self):
        self.cm.read_only = True
        self.cm.file_version = 99
        before = self.options['whispercpp']['model_path']
        self.host.use_model(self.path)
        self.assertEqual(self.options['whispercpp']['model_path'], before)
        self.save.assert_not_called()
        self.host.reload_backend.assert_not_called()
        self.assertTrue(self.notes)

    def test_api_mode_writes_the_path_but_does_not_rebuild(self):
        self.options['use_api'] = True
        self.host.use_model(self.path)
        self.assertEqual(self.options['whispercpp']['model_path'], self.path)
        self.host.reload_backend.assert_not_called()

    def test_the_model_in_use_is_what_the_resolver_picks(self):
        self.options['whispercpp']['model_path'] = self.path
        self.assertEqual(self.host.model_in_use(), self.path)

    def test_the_controller_is_wired_to_these_actions(self):
        host = build_app(self)
        self.assertEqual(host.model_controller.use_model, host.use_model)
        self.assertEqual(host.model_controller.model_in_use, host.model_in_use)


class ShowConfigValue(unittest.TestCase):
    """AppWindow.show_config_value: a value the program wrote shows in the form, as saved."""

    def setUp(self):
        from test_app_window import build
        self.window = build(self)

    def test_the_form_field_follows_the_configuration(self):
        keys = ('model_options', 'whispercpp', 'model_path')
        main.ConfigManager.set_config_value('/m/ggml-new.bin', *keys)
        self.window.show_config_value(*keys)
        setting = next(s for s in self.window.settings.values() if tuple(s.keys) == keys)
        self.assertEqual(setting.value(), '/m/ggml-new.bin')
        self.assertFalse(self.window.has_unsaved_changes())


if __name__ == '__main__':
    unittest.main()
