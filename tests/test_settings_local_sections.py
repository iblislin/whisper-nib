# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#53 (maintainer, 2026-12-10): the two local-backend segments of the Model tab (ctranslate2 and
whispercpp) use ONE structure, four sections in this order, headers declared in the models
(`ui(section=...)`, never named by the window):

    Model     CT2 model, model path                | whisper.cpp model path
    Run       device, compute type                 | device, flash attention, threads
    Decoding  previous text as context, VAD filter, without timestamps | suppress NST
    Advanced                                       | extra args

A setting one backend lacks is skipped; the same function sits at the same position in both
(device first in Run, the two shared settings first in Decoding). The hidden settings
(server_path, vad_model_path) stay hidden.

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
BACKEND = f'{MO}.local.backend'
MODEL, RUN, DECODING, ADVANCED = config_models.LOCAL_SECTIONS


def local(key):
    return f'{MO}.local.{key}'


def wcpp(key):
    return f'{MO}.whispercpp.{key}'


# What each backend shows, in order, per section.
EXPECTED = {
    'ctranslate2': [
        (MODEL, [local('model_path')]),      # the model list (#54) replaced the size dropdown
        (RUN, [local('device'), local('compute_type')]),
        (DECODING, [local('condition_on_previous_text'), local('vad_filter'),
                    local('without_timestamps')]),
    ],
    'whispercpp': [
        (MODEL, [wcpp('model_path')]),
        # the preview's precision shows while the live preview is on, which is the default (#235)
        (RUN, [wcpp('device'), wcpp('flash_attn'), wcpp('threads'), wcpp('stream_precision')]),
        (DECODING, [local('condition_on_previous_text'), local('vad_filter'),
                    wcpp('suppress_nst')]),
        (ADVANCED, [wcpp('extra_args')]),
    ],
}
HIDDEN = [wcpp('server_path'), wcpp('vad_model_path')]


def shown_structure(window):
    """[(section title as shown, [setting path, ...])] of the backend segment, top to bottom:
    the visible dividing headers and the visible settings, ordered by their position."""
    segment = window.mode_segments[BACKEND]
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

    def test_every_shown_setting_of_both_segments_is_in_one_of_them(self):
        schema = config_models.ui_schema()[MO]
        for key, meta in list(schema['local'].items()) + list(schema['whispercpp'].items()):
            if key == 'backend':
                continue                 # the switch itself belongs to the outer segment
            with self.subTest(key=key):
                if meta.get('hidden') or meta.get('in_window') is False:
                    self.assertNotIn('section', meta)       # not shown: nothing to place
                else:
                    self.assertIn(meta.get('section'), config_models.LOCAL_SECTIONS)

    def test_the_hidden_settings_stay_hidden_and_the_vad_filter_has_no_placement_hack(self):
        for path in HIDDEN:
            self.assertTrue(config_models.field_meta(path.split('.')).get('hidden'), path)
        self.assertNotIn('display_after',
                         config_models.field_meta(local('vad_filter').split('.')))

    def test_the_shared_settings_use_the_same_section_in_both_backends(self):
        for key in ('condition_on_previous_text', 'vad_filter'):
            meta = config_models.field_meta(local(key).split('.'))
            self.assertEqual(meta['section'], DECODING, key)
        for first, second in ((local('device'), wcpp('device')),
                              (local('model_path'), wcpp('model_path'))):
            self.assertEqual(config_models.field_meta(first.split('.'))['section'],
                             config_models.field_meta(second.split('.'))['section'])


class TheWindow(unittest.TestCase):
    def structure(self, backend, language=None):
        themed(self)
        if language == 'zh_TW':
            use_language('zh_TW')
            self.addCleanup(back_to_source)
        w = env_window(self, LINUX, **{USE_API: False, BACKEND: backend})
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index(MO))
        APP.processEvents()
        return shown_structure(w)

    def test_both_segments_show_their_sections_in_the_agreed_order(self):
        for backend, expected in EXPECTED.items():
            with self.subTest(backend=backend):
                got = self.structure(backend)
                self.assertEqual(got, [(sw.section_title(title), paths)
                                       for title, paths in expected])

    def test_the_same_function_is_at_the_same_place_in_both_segments(self):
        ct2, cpp = (dict(self.structure(b)) for b in ('ctranslate2', 'whispercpp'))
        title = sw.section_title
        self.assertEqual(ct2[title(RUN)][0].rsplit('.', 1)[1], cpp[title(RUN)][0].rsplit('.', 1)[1])
        self.assertEqual(ct2[title(DECODING)][:2], cpp[title(DECODING)][:2])
        self.assertEqual(ct2[title(MODEL)][-1].rsplit('.', 1)[1], cpp[title(MODEL)][-1].rsplit('.', 1)[1])

    def test_a_section_with_no_setting_for_the_backend_has_no_header(self):
        ct2 = [title for title, _paths in self.structure('ctranslate2')]
        self.assertNotIn(sw.section_title(ADVANCED), ct2)

    def test_the_section_titles_are_translated_in_both_languages(self):
        english = [title for title, _paths in self.structure('whispercpp')]
        self.assertEqual(english, ['Model', 'Run', 'Decoding', 'Advanced'])
        chinese = [title for title, _paths in self.structure('whispercpp', 'zh_TW')]
        self.assertEqual(chinese, ['模型', '運算', '解碼', '進階'])


if __name__ == '__main__':
    unittest.main()
