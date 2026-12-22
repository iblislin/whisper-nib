# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The faster-whisper (CTranslate2) model path is a model FOLDER, not a file.

The settings window used to check it with the file check and showed 「找不到這個檔案」 under a
model that existed, because a CTranslate2 model is a directory (config.json, model.bin,
tokenizer.json, vocabulary.json, ...). The setting now declares `path='model_dir'`: the picker
chooses a folder, and the check says what is wrong with it (no such folder / not a folder /
no model.bin in it) in the interface language. The whisper.cpp model path stays a file.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ct2_model_path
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

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import prompt_budget  # noqa: E402
from i18n_support import zh_tw_module  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402

zh_tw_module(globals())

CT2 = ('model_options', 'local', 'model_path')
CPP = ('model_options', 'whispercpp', 'model_path')


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def model_folder(self, name='ct2', files=('model.bin', 'config.json')):
        folder = os.path.join(self.tmp, name)
        os.makedirs(folder)
        for file in files:
            open(os.path.join(folder, file), 'wb').close()
        return folder


class Check(Folders):
    def test_a_folder_with_model_bin_has_no_problem(self):
        self.assertIsNone(app_paths.model_dir_problem(self.model_folder()))

    def test_an_unset_path_has_no_problem(self):
        self.assertIsNone(app_paths.model_dir_problem(None))
        self.assertIsNone(app_paths.model_dir_problem(''))

    def test_a_missing_folder_says_so(self):
        self.assertEqual(app_paths.model_dir_problem(os.path.join(self.tmp, 'nope')),
                         '找不到這個資料夾')

    def test_a_folder_without_model_bin_says_so(self):
        folder = self.model_folder(files=('config.json', 'tokenizer.json'))
        self.assertEqual(app_paths.model_dir_problem(folder), '這個資料夾裡沒有 model.bin')

    def test_a_file_is_not_a_folder(self):
        file = os.path.join(self.tmp, 'model.bin')
        open(file, 'wb').close()
        self.assertEqual(app_paths.model_dir_problem(file), '這不是資料夾')

    def test_a_read_only_model_folder_is_fine_and_is_never_created(self):
        folder = self.model_folder()
        os.chmod(folder, 0o555)
        self.addCleanup(os.chmod, folder, 0o755)
        self.assertIsNone(app_paths.model_dir_problem(folder))
        missing = os.path.join(self.tmp, 'later')
        app_paths.model_dir_problem(missing)
        self.assertFalse(os.path.exists(missing))


class Declaration(unittest.TestCase):
    def test_the_ctranslate2_model_path_is_a_model_folder(self):
        self.assertEqual(config_models.field_meta(CT2)['path'], 'model_dir')

    def test_the_whispercpp_model_path_is_still_a_file(self):
        self.assertEqual(config_models.field_meta(CPP)['path'], 'file')


class InTheWindow(Folders):
    def field(self, keys):
        window = env_window(self, ENVIRONMENTS['linux (all tools)'])
        return window.settings['.'.join(keys)].widget

    def test_the_ctranslate2_picker_chooses_a_folder(self):
        self.assertEqual(self.field(CT2).mode, 'directory')

    def test_the_whispercpp_picker_chooses_a_file(self):
        self.assertEqual(self.field(CPP).mode, 'file')

    def test_an_existing_model_folder_shows_no_problem(self):
        field = self.field(CT2)
        field.set_value(self.model_folder())
        self.assertEqual(field.problem(), '')

    def test_a_missing_folder_and_a_folder_without_model_bin_show_their_own_message(self):
        field = self.field(CT2)
        field.set_value(os.path.join(self.tmp, 'nope'))
        self.assertEqual(field.problem(), '找不到這個資料夾')
        field.set_value(self.model_folder('bare', files=('config.json',)))
        self.assertEqual(field.problem(), '這個資料夾裡沒有 model.bin')

    def test_the_whispercpp_path_still_uses_the_file_check(self):
        field = self.field(CPP)
        field.set_value(self.model_folder())          # a folder is not a model FILE
        self.assertEqual(field.problem(), '找不到這個檔案')


class TokenizerFolder(Folders):
    """The tokenizer sits in the model folder itself; the folder one level up was looked at."""

    def test_a_model_folder_is_where_its_tokenizer_is_looked_for(self):
        folder = self.model_folder()
        self.assertEqual(prompt_budget.ctranslate2_model_dir(folder), folder)

    def test_a_stale_file_path_keeps_meaning_its_folder(self):
        folder = self.model_folder()
        self.assertEqual(prompt_budget.ctranslate2_model_dir(os.path.join(folder, 'model.bin')),
                         folder)

    def test_no_path_no_folder(self):
        self.assertIsNone(prompt_budget.ctranslate2_model_dir(None))
        self.assertIsNone(prompt_budget.ctranslate2_model_dir(''))


if __name__ == '__main__':
    unittest.main()
