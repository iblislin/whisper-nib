# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#252: a whisper.cpp path (server_path, vad_model_path: hidden settings) that points nowhere gives
way to the shipped file, which is written back once; with no shipped file either, the user is
told once; Diagnostics says which and offers 「改用內附的檔案」.

Temporary install and configuration folders only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_shipped_files
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import inspect
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths, config_models, config_upgrade  # noqa: E402
from whisperwriter import diagnostics as dg  # noqa: E402
from whisperwriter import shipped_files  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

WINDOWS_SERVER = 'whisper.cpp/whisper-server.exe'
LINUX_SERVER = 'whisper.cpp/whisper-server'
VAD = 'models/ggml-silero-v6.2.0.bin'


class Case(unittest.TestCase):
    """An install folder holding `SHIPS`, a configuration file, and no ConfigManager yet."""
    SHIPS = (WINDOWS_SERVER, VAD)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.install = os.path.join(self.tmp, 'WhisperNib')
        os.makedirs(self.install)
        for relative in self.SHIPS:
            self.touch(os.path.join(self.install, relative))
        # where the program was installed before it was renamed: nothing is there now
        self.old = os.path.join(self.tmp, 'WhisperWriter')
        self.config_path = os.path.join(self.tmp, 'config.yaml')
        for target, value in (('install_dir', self.install), ('user_config_path', self.config_path),
                              ('ui_state_path', os.path.join(self.tmp, 'ui-state.json'))):
            patcher = mock.patch.object(app_paths, target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        printing = mock.patch('builtins.print')
        self.printed = printing.start()
        self.addCleanup(printing.stop)
        self.addCleanup(setattr, ConfigManager, '_instance', ConfigManager._instance)
        self.addCleanup(shipped_files.repaired.clear)
        shipped_files.repaired.clear()

    def touch(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, 'wb').close()

    def start(self, server=None, vad=None, vad_filter=True, **extra):
        """Write the configuration file and initialise ConfigManager from it."""
        section = dict(server_path=server or os.path.join(self.old, WINDOWS_SERVER),
                       vad_model_path=vad or os.path.join(self.old, VAD),
                       model_path='/m/q8.bin', threads=7, **extra)
        data = {config_upgrade.VERSION_KEY: config_models.SCHEMA_VERSION,
                'model_options': {'use_api': False, 'whispercpp': section,
                                  'local': {'backend': 'whispercpp', 'vad_filter': vad_filter}},
                'misc': {'print_to_terminal': False}}
        with open(self.config_path, 'w', encoding='utf-8') as handle:
            yaml.safe_dump(data, handle)
        ConfigManager._instance = None
        ConfigManager.initialize()

    def saved(self):
        with open(self.config_path, encoding='utf-8') as handle:
            return yaml.safe_load(handle)

    def raw(self):
        with open(self.config_path, 'rb') as handle:
            return handle.read()

    def value(self, key):
        return ConfigManager.get_config_value('model_options', 'whispercpp', key)

    def lines(self):
        return [str(c.args[0]) for c in self.printed.call_args_list
                if 'using the shipped file' in str(c.args[0])]

    def options(self):
        return ConfigManager.get_config_section('model_options')


class OldInstallFolder(Case):
    def test_the_defaults_are_written_back_once_and_the_rest_is_kept(self):
        self.start()
        shipped_files.repair()
        section = self.saved()['model_options']['whispercpp']
        self.assertEqual((section['server_path'], section['vad_model_path']), (WINDOWS_SERVER, VAD))
        self.assertEqual((section['model_path'], section['threads']), ('/m/q8.bin', 7))
        self.assertEqual(len(self.lines()), 2)
        self.assertNotIn(self.old, ''.join(self.lines()))       # the file's name, not its folder
        with mock.patch.object(ConfigManager, 'save_config') as save:
            shipped_files.repair()
        save.assert_not_called()
        self.assertEqual(len(self.lines()), 2)

    def test_the_backend_uses_the_shipped_files_even_without_the_write_back(self):
        self.start()
        opts = wcpp.parse_options(self.options())
        self.assertEqual(opts['vad_model_path'], os.path.join(self.install, VAD))
        self.assertEqual(opts['server_path'], os.path.join(self.install, WINDOWS_SERVER))
        self.assertTrue(opts['vad'])

    def test_a_file_that_cannot_be_written(self):
        self.start()
        before = self.raw()
        with mock.patch.object(ConfigManager, 'save_config', side_effect=PermissionError):
            shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), VAD)
        self.assertEqual(wcpp.parse_options(self.options())['vad_model_path'],
                         os.path.join(self.install, VAD))

    def test_no_configuration_file_is_created(self):
        self.start()
        os.remove(self.config_path)
        shipped_files.repair()
        self.assertFalse(os.path.exists(self.config_path))
        self.assertEqual(self.value('vad_model_path'), VAD)

    def test_upgrade_questions_are_not_answered_by_the_write_back(self):
        self.start()
        ConfigManager._require().pending_questions = ['a question']
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), VAD)

    def test_a_profiles_value_is_not_written_to_the_file(self):
        self.start()
        ConfigManager._require()._profile_undo = {
            ('model_options', 'whispercpp', key): None for key in shipped_files.SHIPPED}
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)

    def test_nothing_to_say_and_diagnostics_names_what_happened(self):
        self.start()
        config = ConfigManager.get_config_section()
        rows = dict(dg.whispercpp_file_rows(config))
        self.assertIn('改用內附的檔案：' + os.path.join(self.install, VAD), rows['VAD 模型'])
        self.assertEqual(dg.whispercpp_problems(config), [])
        shipped_files.repair()
        rows = dict(dg.whispercpp_file_rows(ConfigManager.get_config_section()))
        self.assertIn('已改用內附的檔案', rows['VAD 模型'])
        self.assertIn('已改用內附的檔案', rows['whisper-server'])
        self.assertEqual(shipped_files.notice_due(self.options()), [])


class OwnPaths(Case):
    def test_a_path_that_exists_is_never_changed(self):
        server, vad = os.path.join(self.tmp, 'mine', 'ws'), os.path.join(self.tmp, 'mine', 'v.bin')
        self.touch(server)
        self.touch(vad)
        self.start(server=server, vad=vad)
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        opts = wcpp.parse_options(self.options())
        self.assertEqual((opts['server_path'], opts['vad_model_path']), (server, vad))
        self.assertEqual(self.lines(), [])

    def test_an_unset_vad_model_stays_unset(self):
        self.start()
        ConfigManager.set_config_value(None, 'model_options', 'whispercpp', 'vad_model_path')
        shipped_files.repair()
        self.assertIsNone(self.value('vad_model_path'))


class NoShippedFile(Case):
    """A development checkout, or a system whisper-server: nothing is shipped."""
    SHIPS = ()

    def test_nothing_is_written(self):
        self.start()
        before = self.raw()
        shipped_files.repair()
        self.assertEqual(self.raw(), before)
        self.assertEqual(self.value('vad_model_path'), os.path.join(self.old, VAD))
        self.assertIsNone(wcpp.parse_options(self.options())['vad_model_path'])

    def test_said_once_and_in_diagnostics(self):
        self.start()
        self.assertEqual(shipped_files.notice_due(self.options()),
                         ['server_path', 'vad_model_path'])
        self.assertEqual(shipped_files.notice_due(self.options()), [])
        config = ConfigManager.get_config_section()
        self.assertIn('VAD 已停用', dict(dg.whispercpp_file_rows(config))['VAD 模型'])
        self.assertEqual(len(dg.whispercpp_problems(config)), 2)
        self.assertEqual(dg.shipped_offers(config), [])

    def test_another_missing_path_is_said_again(self):
        self.start()
        shipped_files.notice_due(self.options())
        self.start(vad=os.path.join(self.tmp, 'elsewhere.bin'))
        self.assertEqual(shipped_files.notice_due(self.options()), ['vad_model_path'])

    def test_a_vad_model_nothing_needs_is_not_announced(self):
        self.start(vad_filter=False)
        self.assertEqual(shipped_files.notice_due(self.options()), ['server_path'])

    def test_main_notifies_once_with_the_reasons(self):
        from whisperwriter import main
        self.start()
        host = SimpleNamespace(notify=mock.Mock(), _shutting_down=False)
        main._show_missing_files_notice(host)
        main._show_missing_files_notice(host)
        host.notify.assert_called_once()
        message = host.notify.call_args.args[1]
        self.assertIn('找不到 whisper-server', message)
        self.assertIn('找不到 VAD 模型', message)


class AppImage(Case):
    SHIPS = (LINUX_SERVER, VAD)

    def test_a_path_into_an_earlier_mount(self):
        mount = os.path.join(self.tmp, '.mount_WhisXyz', 'usr', 'bin')
        self.start(server=os.path.join(mount, LINUX_SERVER), vad=os.path.join(mount, VAD))
        shipped_files.repair()
        section = self.saved()['model_options']['whispercpp']
        self.assertEqual((section['server_path'], section['vad_model_path']), (LINUX_SERVER, VAD))


class Button(Case):
    def page(self):
        from whisperwriter.ui import app_window
        page = app_window.DiagnosticsPage(
            error_log_source=lambda: mock.MagicMock(entries=lambda: []), dev_mode=False,
            cursor_tracer=mock.MagicMock(active=False))
        self.addCleanup(page.deleteLater)
        return page

    def test_shown_only_when_it_has_something_to_do(self):
        self.start(server=WINDOWS_SERVER, vad=VAD)
        page = self.page()
        page.refresh()
        self.assertEqual([b.isHidden() for b in page.shipped_buttons.values()], [True, True])

    def test_it_sets_the_shipped_file_saves_and_says_so(self):
        mine = os.path.join(self.tmp, 'mine.bin')
        self.touch(mine)
        self.start(server=WINDOWS_SERVER, vad=mine)
        page = self.page()
        page.refresh()
        button = page.shipped_buttons['vad_model_path']
        self.assertTrue(page.shipped_buttons['server_path'].isHidden())
        self.assertFalse(button.isHidden())
        self.assertEqual(button.text(), '改用內附的 VAD 模型')
        told = []
        page.shippedFileChosen.connect(lambda: told.append(True))
        button.click()
        self.assertEqual(self.saved()['model_options']['whispercpp']['vad_model_path'], VAD)
        self.assertEqual(told, [True])
        self.assertTrue(button.isHidden())

    def test_the_window_forwards_the_pages_signal(self):
        from whisperwriter.ui import app_window
        self.start()
        window = app_window.AppWindow()
        self.addCleanup(window.deleteLater)
        told = []
        window.shippedFileChosen.connect(lambda: told.append(True))
        window.diagnostics_page.shippedFileChosen.emit()
        self.assertEqual(told, [True])


class Wiring(unittest.TestCase):
    def test_main_repairs_before_the_engine_and_rebuilds_after_the_button(self):
        from whisperwriter import main
        from whisperwriter.ui import app_window
        init = inspect.getsource(main.WhisperWriterApp.__init__)
        self.assertLess(init.index('shipped_files.repair'), init.index('initialize_components'))
        self.assertIn('_show_missing_files_notice(self)',
                      inspect.getsource(main.WhisperWriterApp))
        self.assertIn('shipped_file.connect(self.reload_backend)',
                      inspect.getsource(main.WhisperWriterApp.connect_window))
        self.assertIn('shippedFileChosen.connect(self.shippedFileChosen)',
                      inspect.getsource(app_window))


if __name__ == '__main__':
    unittest.main()
