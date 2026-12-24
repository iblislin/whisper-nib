# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#272: the faster-whisper (ctranslate2) engine will be removed in 0.5.0. Until then it works as before.
Whoever has it selected sees one line at the engine setting, nobody else does, and the log says
it once in a run of the program.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ct2_removal_notice
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from whisperwriter import transcription  # noqa: E402

USE_API = 'model_options.use_api'
BACKEND = 'model_options.local.backend'
LINUX = ENVIRONMENTS['linux (all tools)']
LINE = ('Will be removed in 0.5.0; whispercpp takes its place. There is no need to change now. '
        'How to change earlier: docs/whispercpp-backend.md.')
LINE_ZH = '將在 0.5.0 移除，之後改用 whispercpp。現在不必更換；想先換，做法見 docs/whispercpp-backend.md。'


class TheLine(unittest.TestCase):
    def window(self, backend='ctranslate2', use_api=False, environment=LINUX):
        themed(self)
        window = env_window(self, environment, **{USE_API: use_api, BACKEND: backend})
        window.show()
        self.addCleanup(window.hide)
        window.tabs.setCurrentIndex(window.tab_categories.index('model_options'))
        QApplication.processEvents()
        return window

    def label(self, window):
        return window.settings[BACKEND].field.hint_label

    def test_who_has_the_engine_selected_sees_it(self):
        window = self.window()
        self.assertEqual(self.label(window).text(), LINE)
        self.assertTrue(self.label(window).isVisible())

    def test_who_has_whispercpp_sees_nothing_in_any_environment(self):
        for name, environment in ENVIRONMENTS.items():
            with self.subTest(name):
                window = self.window('whispercpp', environment=environment)
                self.assertEqual(self.label(window).text(), '')
                self.assertFalse(self.label(window).isVisible())

    def test_who_uses_the_api_sees_nothing(self):
        self.assertFalse(self.label(self.window(use_api=True)).isVisible())

    def test_it_follows_the_choice(self):
        window = self.window()
        engine = window.settings[BACKEND].widget
        engine.set_value('whispercpp')
        QApplication.processEvents()
        self.assertFalse(self.label(window).isVisible())
        engine.set_value('ctranslate2')
        QApplication.processEvents()
        self.assertTrue(self.label(window).isVisible())

    def test_it_opens_the_segment_and_leaves_the_buttons_attached_to_it(self):
        window = self.window()
        segment, label = window.mode_segments[BACKEND], self.label(window)
        self.assertTrue(segment.isAncestorOf(label))
        self.assertIs(segment.content_layout.itemAt(0).widget(), label)
        buttons, block = window.settings[BACKEND].widget, window.mode_blocks[BACKEND]
        bottom = buttons.mapTo(block, buttons.rect().bottomLeft()).y()
        top = segment.mapTo(block, segment.rect().topLeft()).y()
        self.assertLessEqual(top - bottom, 1)

    def test_in_chinese(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        self.assertEqual(self.label(self.window()).text(), LINE_ZH)

    def test_the_tooltip_has_it_once(self):
        tip = self.window().settings[BACKEND].field.control.toolTip()
        self.assertEqual(tip.count('• '), 1)
        self.assertIn(f'• ctranslate2: {LINE}', tip)


class TheLog(unittest.TestCase):
    def setUp(self):
        self.said = []
        for name, value in (('_removal_said', False), ('_say', self.said.append)):
            patcher = mock.patch.object(transcription, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def load(self, backend):
        """create_local_model() with the engine `backend`, both engines being stand-ins."""
        options = {'use_api': False, 'whispercpp': {}, 'common': {},
                   'local': {'backend': backend, 'model': 'tiny', 'device': 'cpu',
                             'compute_type': 'int8', 'model_path': None}}

        def value(*keys):
            node = options
            for key in keys[1:]:
                node = node[key]
            return node

        faster = types.SimpleNamespace(WhisperModel=lambda *args, **kwargs: object())
        server = types.SimpleNamespace(parse_options=lambda section: {},
                                       WhisperCppBackend=lambda opts, log=None: object())
        import whisperwriter
        with mock.patch.dict(sys.modules, {'faster_whisper': faster,
                                           'whisperwriter.whispercpp_backend': server}), \
                mock.patch.object(whisperwriter, 'whispercpp_backend', server, create=True), \
                mock.patch.object(transcription.ConfigManager, 'get_config_section', value), \
                mock.patch.object(transcription.ConfigManager, 'get_config_value', value):
            transcription.create_local_model()

    def lines(self):
        return [line for line in self.said if '0.5.0' in line]

    def test_once_in_a_run_however_often_the_engine_is_loaded(self):
        self.load('ctranslate2')
        self.load('ctranslate2')
        self.assertEqual(self.said.count('Creating local model...'), 2)      # control: loaded twice
        self.assertEqual(len(self.lines()), 1)
        self.assertTrue(self.lines()[0].startswith('Warning: '))

    def test_not_for_whispercpp(self):
        self.load('whispercpp')
        self.assertIn('Starting whisper.cpp server...', self.said)           # control: it did load
        self.assertEqual(self.lines(), [])


if __name__ == '__main__':
    unittest.main()
