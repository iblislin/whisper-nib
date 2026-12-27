# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #59 (user 2026-12-08): whisper-server and the VAD model left the settings window
(`ui(hidden=True)`), so:

- the Diagnostics page's Paths section lists both: the path as the backend resolves it, whether
  it exists, and where it comes from (bundled: inside the install dir; else the configuration
  file); 「未設定」 when unset;
- the Status page shows ONE hint line, only when something is wrong: whisper-server missing
  with the whispercpp backend, or VAD filter on while the VAD model is missing; nothing when
  all is fine or the backend is not in use.

Temporary folders only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispercpp_files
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import diagnostics as dg  # noqa: E402
from whispernib.config_models import Environment  # noqa: E402


class Install(unittest.TestCase):
    """A frozen install dir with whisper.cpp/whisper-server.exe and models/ggml-silero.bin."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.install = os.path.join(self.tmp, 'Programs', 'WW')
        os.makedirs(os.path.join(self.install, 'whisper.cpp'))
        os.makedirs(os.path.join(self.install, 'models'))
        self.exe = os.path.join(self.install, 'WhisperWriter.exe')
        self.server = os.path.join(self.install, 'whisper.cpp', 'whisper-server.exe')
        self.vad = os.path.join(self.install, 'models', 'ggml-silero.bin')
        for path in (self.exe, self.server, self.vad):
            open(path, 'wb').close()

    def config(self, server='whisper.cpp/whisper-server.exe', vad='models/ggml-silero.bin',
               vad_filter=True, backend='whispercpp', use_api=False):
        return {'model_options': {'use_api': use_api,
                                  'local': {'backend': backend, 'vad_filter': vad_filter},
                                  'whispercpp': {'server_path': server, 'vad_model_path': vad,
                                                 'extra_args': []}},
                'misc': {'recordings_dir': None, 'log_dir': None}}

    def file(self, config, key):
        return dg.whispercpp_file(config, key, frozen=True, executable=self.exe)

    def problems(self, config):
        return dg.whispercpp_problems(config, frozen=True, executable=self.exe)


class Resolution(Install):
    def test_the_bundled_files(self):
        self.assertEqual(self.file(self.config(), 'server_path'), (self.server, True, 'bundled'))
        self.assertEqual(self.file(self.config(), 'vad_model_path'), (self.vad, True, 'bundled'))

    def test_a_path_of_ones_own_is_from_the_configuration_file(self):
        mine = os.path.join(self.tmp, 'build', 'whisper-server')
        self.assertEqual(self.file(self.config(server=mine), 'server_path'),
                         (mine, False, 'config'))
        os.makedirs(os.path.dirname(mine))
        open(mine, 'wb').close()
        self.assertEqual(self.file(self.config(server=mine), 'server_path')[1], True)

    def test_unset(self):
        self.assertEqual(self.file(self.config(vad=None), 'vad_model_path'), (None, False, None))


class DiagnosticsRows(Install):
    def rows(self, config):
        return dict(dg.whispercpp_file_rows(config, frozen=True, executable=self.exe))

    def test_both_files_are_listed_with_path_existence_and_source(self):
        rows = self.rows(self.config())
        self.assertEqual(rows['whisper-server'], f'{self.server}（存在：是；來源：內附）')
        self.assertEqual(rows['VAD 模型'], f'{self.vad}（存在：是；來源：內附）')

    def test_a_missing_file_of_ones_own_and_an_unset_one(self):
        mine = os.path.join(self.tmp, 'gone', 'whisper-server')
        os.remove(self.server)      # #252: with the shipped one there, the row names that instead
        rows = self.rows(self.config(server=mine, vad=None))
        self.assertEqual(rows['whisper-server'], f'{mine}（存在：否；來源：設定檔）')
        self.assertEqual(rows['VAD 模型'], '未設定')

    def test_they_are_in_the_paths_section_of_the_page_and_the_copied_text(self):
        sections = dg.collect(self.config(), {}, Environment('linux', frozenset()), {},
                              frozen=False)
        paths = dict(next(rows for title, rows in sections if title == dg.PATHS_SECTION))
        self.assertIn('設定檔', paths)                       # control: the section was read
        self.assertIn('whisper-server', paths)
        self.assertIn('VAD 模型', paths)
        self.assertIn('whisper-server', dg.as_text(sections))


class StatusHint(Install):
    def test_nothing_when_all_is_fine(self):
        self.assertEqual(self.problems(self.config()), [])

    def test_the_server_is_missing(self):
        os.remove(self.server)
        self.assertEqual(self.problems(self.config()), ['找不到 whisper-server；詳見「診斷」。'])

    def test_vad_filter_on_and_the_model_missing(self):
        os.remove(self.vad)
        self.assertEqual(self.problems(self.config()),
                         ['找不到 VAD 模型，VAD 過濾已停用；詳見「診斷」。'])
        self.assertEqual(self.problems(self.config(vad=None)),
                         ['找不到 VAD 模型，VAD 過濾已停用；詳見「診斷」。'])

    def test_the_hint_and_the_backend_agree(self):
        # 0.2.1 #59: the backend runs without VAD exactly when the hint says it is off
        from whispernib import whispercpp_backend as wcpp
        from unittest import mock
        os.remove(self.vad)
        config = self.config()
        options = dict(config['model_options'], common={})
        options['whispercpp'] = dict(options['whispercpp'], model_path='m.bin')
        with mock.patch.object(wcpp.app_paths, 'install_dir', return_value=self.install), \
                mock.patch('builtins.print'):
            self.assertFalse(wcpp.parse_options(options)['vad'])
        self.assertEqual(len(self.problems(config)), 1)

    def test_a_missing_vad_model_does_not_matter_while_vad_filter_is_off(self):
        os.remove(self.vad)
        self.assertEqual(self.problems(self.config(vad_filter=False)), [])

    def test_nothing_when_whispercpp_is_not_in_use(self):
        os.remove(self.server)
        os.remove(self.vad)
        self.assertEqual(self.problems(self.config(use_api=True)), [])


class StatusPageLine(unittest.TestCase):
    def page(self, problems):
        from test_status_page import FACTS, build
        page = build(self, dict(FACTS, path_problems=problems))
        page.refresh_facts()
        return page

    def test_one_line_only_when_something_is_wrong(self):
        page = self.page([])
        self.assertTrue(page.path_message.isHidden())
        page = self.page(['找不到 whisper-server；詳見「診斷」。',
                          '找不到 VAD 模型，VAD 過濾已停用；詳見「診斷」。'])
        self.assertFalse(page.path_message.isHidden())
        text = page.path_message.text()
        self.assertNotIn('\n', text)                         # one line
        self.assertNotIn('。 ', text)                        # no blank between Chinese sentences
        self.assertIn('whisper-server', text)
        self.assertIn('VAD', text)

    def test_it_goes_away_when_fixed(self):
        from test_status_page import FACTS
        page = self.page(['找不到 whisper-server；詳見「診斷」。'])
        page.set_facts_provider(lambda: dict(FACTS, path_problems=[]))
        page.refresh_facts()
        self.assertTrue(page.path_message.isHidden())

    def test_main_passes_the_problems_to_the_page(self):
        import inspect
        from whispernib import main
        self.assertIn("'path_problems': diagnostics.whispercpp_problems(",
                      inspect.getsource(main.WhisperWriterApp.status_facts))


if __name__ == '__main__':
    unittest.main()
