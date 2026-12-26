# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#53 (maintainer, 2026-12-10): the local model's segment of the Model tab has four sections in this
order, headers declared in the models (`ui(section=...)`, never named by the window):

    Model     model path
    Run       device, flash attention, threads, the live preview's precision
    Decoding  previous text as context, VAD filter, suppress NST
    Advanced  extra args

(The segment of faster-whisper, which had the same sections, went with that engine, #272.) The hidden
settings (server_path, vad_model_path) stay hidden.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_local_sections
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']
MO = 'model_options'
USE_API = f'{MO}.use_api'
MODEL, RUN, DECODING, ADVANCED = config_models.LOCAL_SECTIONS


def local(key):
    return f'{MO}.local.{key}'


def wcpp(key):
    return f'{MO}.whispercpp.{key}'


# What the segment shows, in order, per section.
EXPECTED = [
    (MODEL, [wcpp('model_path')]),
    # the preview's precision shows while the live preview is on, which is the default (#235)
    (RUN, [wcpp('device'), wcpp('flash_attn'), wcpp('threads'), wcpp('stream_precision')]),
    (DECODING, [local('condition_on_previous_text'), local('vad_filter'), wcpp('suppress_nst')]),
    (ADVANCED, [wcpp('extra_args')]),
]
HIDDEN = [wcpp('server_path'), wcpp('vad_model_path')]


def shown_structure(window):
    """[(section title as shown, [setting path, ...])] of the segment, top to bottom: the visible
    dividing headers and the visible settings, ordered by their position."""
    segment = window.mode_segments[USE_API]
    items = []
    for header, members in window.sections:
        if segment.isAncestorOf(header) and header.isVisibleTo(window):
            items.append((header.mapTo(window, header.rect().topLeft()).y(), 'header', header.text()))
    for path, setting in window.settings.items():
        if segment.isAncestorOf(setting.field) and setting.field.isVisibleTo(window):
            items.append((setting.field.mapTo(window, setting.field.rect().topLeft()).y(),
                          'setting', path))
    items.sort(key=lambda item: item[0])
    structure = []
    for _y, kind, value in items:
        if kind == 'header':
            structure.append((value, []))
        else:
            structure[-1][1].append(value)
    return structure


class Declarations(unittest.TestCase):
    def test_the_four_sections_are_declared_in_the_models_in_this_order(self):
        self.assertEqual(config_models.LOCAL_SECTIONS,
                         (config_models.LOCAL_MODEL, config_models.LOCAL_RUN,
                          config_models.LOCAL_DECODING, config_models.LOCAL_ADVANCED))
        self.assertEqual(list(config_models.LOCAL_SECTIONS), ['Model', 'Run', 'Decoding', 'Advanced'])

    def test_every_shown_setting_of_the_local_model_is_in_one_of_them(self):
        schema = config_models.ui_schema()[MO]
        for key, meta in list(schema['local'].items()) + list(schema['whispercpp'].items()):
            with self.subTest(key=key):
                if meta.get('hidden') or meta.get('in_window') is False:
                    self.assertNotIn('section', meta)       # not shown: nothing to place
                else:
                    self.assertIn(meta.get('section'), config_models.LOCAL_SECTIONS)

    def test_the_hidden_settings_stay_hidden(self):
        for path in HIDDEN:
            self.assertTrue(config_models.field_meta(path.split('.')).get('hidden'), path)


class TheWindow(unittest.TestCase):
    def structure(self, language=None):
        themed(self)
        if language == 'zh_TW':
            use_language('zh_TW')
            self.addCleanup(back_to_source)
        w = env_window(self, LINUX, **{USE_API: False})
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index(MO))
        APP.processEvents()
        return shown_structure(w)

    def test_the_segment_shows_its_sections_in_the_agreed_order(self):
        self.assertEqual(self.structure(), [(sw.section_title(title), paths) for title, paths in EXPECTED])

    def test_the_section_titles_are_translated_in_both_languages(self):
        self.assertEqual([title for title, _paths in self.structure()],
                         ['Model', 'Run', 'Decoding', 'Advanced'])
        self.assertEqual([title for title, _paths in self.structure('zh_TW')],
                         ['模型', '運算', '解碼', '進階'])


if __name__ == '__main__':
    unittest.main()
