# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #63 (the browse part): where 「瀏覽」 of a path setting opens.

The setting declares its start folder in its metadata, `ui(browse_start=...)`, never by name in
the window: the model paths start in the models folder (models.models_dir(), created first when
missing), the VAD model in the install dir's `models`, whisper-server in the install dir's
`whisper.cpp`. The rules about the current value are ui.widgets.path_field.PathField.start_dir's
(tests/test_semantic_path_field.py); here: the declarations, their resolution, and that the
models folder is created at start-up (a failure is logged, not fatal).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_browse_start
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import models  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402

DECLARED = {
    ('model_options', 'local', 'model_path'): 'models_dir',
    ('model_options', 'whispercpp', 'model_path'): 'models_dir',
    ('model_options', 'whispercpp', 'vad_model_path'): 'install_models',
    ('model_options', 'whispercpp', 'server_path'): 'install_whispercpp',
}


class TempDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        environ = {'LOCALAPPDATA': os.path.join(self.tmp, 'local')}
        patcher = mock.patch.dict(os.environ, environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.models = os.path.join(self.tmp, 'local', 'WhisperNib', 'models')   # fresh machine (#44)


class Declarations(unittest.TestCase):
    def test_each_path_setting_declares_its_start(self):
        for keys, start in DECLARED.items():
            with self.subTest(keys=keys):
                self.assertEqual(config_models.field_meta(keys).get('browse_start'), start)

    def test_every_declared_start_is_one_the_window_knows(self):
        found = [keys for keys in config_models.setting_paths()
                 if config_models.field_meta(keys).get('browse_start')]
        self.assertGreaterEqual(len(found), len(DECLARED), 'control: the declarations are found')
        for keys in found:
            meta = config_models.field_meta(keys)
            self.assertIn(meta['browse_start'], sw.BROWSE_STARTS, keys)


class Resolution(TempDirs):
    def test_models_dir_is_created_and_returned(self):
        self.assertFalse(os.path.exists(self.models))
        start = sw.browse_start({'browse_start': 'models_dir'})
        self.assertEqual(start(), self.models)
        self.assertTrue(os.path.isdir(self.models))

    def test_install_folders(self):
        install = app_paths.install_dir()
        self.assertEqual(sw.browse_start({'browse_start': 'install_models'})(),
                         os.path.join(install, 'models'))
        self.assertEqual(sw.browse_start({'browse_start': 'install_whispercpp'})(),
                         os.path.join(install, 'whisper.cpp'))

    def test_no_declaration_no_start(self):
        self.assertIsNone(sw.browse_start({}))


class EnsureModelsDir(TempDirs):
    def test_creates_the_folder(self):
        self.assertEqual(models.ensure_models_dir(), self.models)
        self.assertTrue(os.path.isdir(self.models))

    def test_an_existing_folder_is_fine(self):
        os.makedirs(self.models)
        self.assertEqual(models.ensure_models_dir(), self.models)

    def test_a_failure_is_logged_not_raised(self):
        blocker = os.path.join(self.tmp, 'local')
        open(blocker, 'w').close()          # a file where the folder's parent should be
        with mock.patch('builtins.print') as printed:
            self.assertEqual(models.ensure_models_dir(), self.models)
        self.assertFalse(os.path.isdir(self.models))
        self.assertTrue(any('models' in str(call) for call in printed.call_args_list))

    def test_main_creates_it_at_start_up(self):
        import inspect
        from whisperwriter import main
        source = inspect.getsource(main.WhisperWriterApp.__init__)
        self.assertIn('models.ensure_models_dir()', source)


class InTheWindow(TempDirs):
    def test_the_model_path_picker_opens_in_the_models_folder(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        field = w.settings['model_options.whispercpp.model_path'].widget
        seen = []
        field._picker = lambda parent, mode, caption, start, file_filter: seen.append(start) or ''
        field.set_value(None, user=True)            # 「清除」
        field.browse_button.click()
        self.assertEqual(seen, [self.models])
        self.assertTrue(os.path.isdir(self.models))
        self.assertNotEqual(seen[0], os.getcwd())


if __name__ == '__main__':
    unittest.main()
