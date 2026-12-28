# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #59 (user 2026-12-07, option A): the Model tab's mode switches.

- A setting declared `ui(mode_switch=True)` is a Fomantic `top attached` button group with a
  `bottom attached segment` right under it; the segment holds the settings of the selected mode
  only, both options always in view. Which settings go into a switch's segment is data: the
  setting's mode conditions (`when(..., hide=True)`) on that switch, the innermost switch when
  there are two. The window never names a setting.
- `use_api` is a two-button group 「本機模型｜API」 (bool options False / True), the only switch
  since there is one engine (#272).
- The 「本機模型｜API」 switch and its segment are the first item of the Model tab (declaration
  order).
- Settings of another platform stay hidden (unchanged); `ui(hidden=True)` keeps a setting out
  of the window (whispercpp.server_path and vad_model_path: the Diagnostics page lists them),
  its value still loaded and saved.
- Keyboard: Tab focuses the group, Left / Right change the mode (ButtonGroup); switching never
  moves the switch itself on the page.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_mode_segments
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import config_models, model_details, server_details  # noqa: E402
from whispernib.ui.widgets.attached_segment import AttachedSegment  # noqa: E402
from whispernib.ui.widgets.buttons import ButtonGroup  # noqa: E402
from whispernib.ui import tokens  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']
WIN = ENVIRONMENTS['win32']
MO = 'model_options'
USE_API = f'{MO}.use_api'
BACKEND = f'{MO}.local.backend'
VAD_FILTER = f'{MO}.local.vad_filter'
VAD_PATH = f'{MO}.whispercpp.vad_model_path'
SERVER = f'{MO}.whispercpp.server_path'
CONDITION = f'{MO}.local.condition_on_previous_text'
LOCAL = [f'{MO}.whispercpp.{k}' for k in ('model_path', 'device', 'flash_attn', 'threads',
                                          'suppress_nst', 'extra_args')] + [CONDITION, VAD_FILTER]
SERVER_URL = 'https://speech.example/v1'
API = [f'{MO}.api.{k}' for k in ('model', 'base_url', 'api_key')]


# -- the attached pieces --------------------------------------------------------------

class Segment(unittest.TestCase):
    def test_a_bottom_attached_segment_is_fomantic_qts_flush_segment(self):
        from fomantic_qt.segment import Segment as FomanticSegment
        segment = AttachedSegment()
        self.addCleanup(segment.deleteLater)
        self.assertIsInstance(segment, FomanticSegment)
        self.assertEqual((segment.attached, segment.follows_attached), ('bottom', True))
        base = max(1, segment.fontInfo().pixelSize())
        m = segment.content_layout.contentsMargins()
        # its border and the segment padding (1em) are in the margins, and no paint outset
        self.assertGreaterEqual(m.left(), tokens.px(tokens.SEGMENT_PADDING_EM, base))
        self.assertLess(m.left(), 2 * tokens.px(tokens.SEGMENT_PADDING_EM, base))

    def test_it_sits_flush_under_the_button_group_as_wide_as_it(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        box = QVBoxLayout(host)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        group = ButtonGroup([(False, 'Local'), (True, 'API')], False, attached='top')
        segment = AttachedSegment()
        segment.content_layout.addWidget(QLabel('inside'))
        box.addWidget(group)
        box.addWidget(segment)
        host.resize(400, 300)
        host.show()
        QApplication.processEvents()
        self.assertEqual((segment.x(), segment.width()), (group.x(), group.width()))
        self.assertEqual(segment.y(), group.y() + group.height())
        rect = segment.box_rect()
        self.assertEqual((rect.left(), rect.top(), rect.width()), (0.0, 0.0, float(segment.width())))

    def test_a_tall_segment_looks_as_fomantic_qt_paints_it(self):
        # #328: its shadow is made from a short box; the pixels stay the same
        from fomantic_qt.segment import Segment as FomanticSegment
        pictures = {}
        for scale in (1.0, 1.25, 1.5, 1.75, 2.0):
            for height in (60, 137, 300, 701):
                for kind in (FomanticSegment, AttachedSegment):
                    host = QWidget()
                    self.addCleanup(host.deleteLater)
                    segment = AttachedSegment(host) if kind is AttachedSegment else FomanticSegment(
                        width=None, attached='bottom', follows_attached=True, flush=True,
                        parent=host)
                    segment.setGeometry(13, 11, 400, height)
                    host.resize(440, height + 30)
                    image = QImage(round(440 * scale), round((height + 30) * scale),
                                   QImage.Format_ARGB32_Premultiplied)
                    image.setDevicePixelRatio(scale)
                    image.fill(QColor('#eeeeee'))
                    host.render(image)
                    pictures[kind] = image
                with self.subTest(scale=scale, height=height):
                    self.assertEqual(pictures[AttachedSegment], pictures[FomanticSegment])
                    colours = {image.pixel(image.width() // 2, y) for y in range(image.height())}
                    self.assertGreater(len(colours), 3, 'ground, box, border and shadow')

    def test_a_top_attached_button_group_spans_the_width_with_only_its_top_corners_round(self):
        group = ButtonGroup([(False, 'Local'), (True, 'API')], False, attached='top')
        self.addCleanup(group.deleteLater)
        self.assertEqual(group.sizePolicy().horizontalPolicy(), QSizePolicy.Expanding)
        first, last = group.buttons
        self.assertEqual([first.corner_radius(i) > 0 for i in range(4)], [True, False, False, False])
        self.assertEqual([last.corner_radius(i) > 0 for i in range(4)], [False, True, False, False])

    def test_a_plain_group_is_unchanged(self):
        group = ButtonGroup(['a', 'b'])
        self.addCleanup(group.deleteLater)
        self.assertEqual(group.sizePolicy().horizontalPolicy(), QSizePolicy.Maximum)


# -- the models' declarations ------------------------------------------------------------------

class Declarations(unittest.TestCase):
    def test_use_api_is_the_only_mode_switch(self):
        found = ['.'.join(k) for k in config_models.setting_paths()
                 if config_models.field_meta(k).get('mode_switch')]
        self.assertEqual(found, [USE_API])

    def test_use_api_reads_local_model_or_api(self):
        meta = config_models.field_meta(USE_API.split('.'))
        self.assertEqual(list(meta['option_labels']), [False, True])
        self.assertEqual(sw.option_label(USE_API, meta, False, 'en'), 'Local model')
        self.assertEqual(sw.option_label(USE_API, meta, True, 'en'), 'API')
        self.assertEqual(sw.option_label(USE_API, meta, False, 'zh_TW'), '本機模型')
        self.assertEqual(sw.option_label(USE_API, meta, True, 'zh_TW'), 'API')

    def test_where_each_setting_goes(self):
        where = {'.'.join(k): sw.mode_container(k, {USE_API}) for k in config_models.setting_paths()
                 if k[0] == MO}
        for path in API + LOCAL + [SERVER, VAD_PATH]:
            self.assertEqual(where[path], USE_API, path)
        for path in (USE_API, f'{MO}.common.language', f'{MO}.common.hotwords'):
            self.assertIsNone(where[path], path)

    def test_server_and_vad_paths_are_hidden_from_the_window_by_metadata(self):
        hidden = ['.'.join(k) for k in config_models.setting_paths()
                  if config_models.field_meta(k).get('hidden')]
        # the last four are on the page 「詞庫」 (#439)
        self.assertEqual(hidden, [SERVER, VAD_PATH, 'misc.input_method_words', 'misc.bopomofo_words',
                                  'misc.bopomofo_export', 'misc.bopomofo_direct'])
        self.assertIsNone(sw.widget_kind({'type': 'str', 'path': 'file', 'hidden': True}))
        for path in hidden:     # export rules unchanged
            self.assertEqual(config_models.field_meta(path.split('.'))['portability'],
                             config_models.MACHINE)
        self.assertNotIn('hidden', config_models.field_meta(VAD_FILTER.split('.')))

    def test_the_window_names_no_setting(self):
        with open(os.path.join(REPO, 'src', 'whispernib', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            source = f.read()
        for name in ('use_api', 'backend', 'vad_filter', 'server_path', 'whispercpp'):
            self.assertNotIn(f"'{name}'", source, name)


# -- the window --------------------------------------------------------------------------------

class TheWindow(unittest.TestCase):
    def shown(self, environment=LINUX, **overrides):
        themed(self)
        w = env_window(self, environment, **overrides)
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index(MO))
        APP.processEvents()
        return w

    def visible(self, w, paths):
        return [p for p in paths if p in w.settings and w.settings[p].field.isVisibleTo(w)]

    def in_segment_of(self, w, switch, path):
        segment = w.mode_segments[switch]
        return segment.isAncestorOf(w.settings[path].field)

    def test_use_api_is_a_two_button_group_with_a_segment_under_it(self):
        w = self.shown()
        setting = w.settings[USE_API]
        self.assertIsInstance(setting.widget, ButtonGroup)
        self.assertEqual(setting.widget.options(), [False, True])
        self.assertEqual([b.text() for b in setting.widget.buttons], ['Local model', 'API'])
        self.assertTrue(all(b.isVisibleTo(w) for b in setting.widget.buttons))
        segment = w.mode_segments[USE_API]
        self.assertIsInstance(segment, AttachedSegment)
        group = setting.widget
        bottom = group.mapTo(w, group.rect().bottomLeft()).y()
        top = segment.mapTo(w, segment.rect().topLeft()).y()
        self.assertEqual(top, bottom + 1)                         # attached: no gap
        self.assertEqual(group.width(), segment.width())          # as wide as the segment
        self.assertEqual(group.mapTo(w, group.rect().topLeft()).x(),
                         segment.mapTo(w, segment.rect().topLeft()).x())

    def test_the_segment_holds_the_modes_settings(self):
        w = self.shown()
        self.assertEqual(list(w.mode_segments), [USE_API])
        self.assertNotIn(BACKEND, w.settings)
        for path in API + LOCAL:
            self.assertTrue(self.in_segment_of(w, USE_API, path), path)
        self.assertFalse(w.mode_segments[USE_API].isAncestorOf(
            w.settings[f'{MO}.common.language'].field))

    def test_the_local_model_shows_its_settings_only(self):
        w = self.shown(**{USE_API: False})
        self.assertEqual(self.visible(w, API + LOCAL), LOCAL)

    def test_the_api_switch_is_the_first_item_of_the_model_tab(self):
        w = self.shown()
        layout = w.tab_pages[MO].widget().layout()
        first = next(layout.itemAt(i).widget() for i in range(layout.count())
                     if layout.itemAt(i).widget() is not None)
        self.assertIs(first, w.mode_blocks[USE_API])
        language = w.settings[f'{MO}.common.language'].field
        block = w.mode_blocks[USE_API]
        self.assertLess(block.mapTo(w, block.rect().topLeft()).y(),
                        language.mapTo(w, language.rect().topLeft()).y())

    def test_api_shows_only_the_api_settings(self):
        w = self.shown(**{USE_API: True})
        self.assertEqual(self.visible(w, LOCAL + API), API)

    # -- what the server says it uses (#383) ----------------------------------------------------
    def server(self, *fields, url=SERVER_URL, model='some-model'):
        """The answer that is kept for one address and one model: `fields` are the ones that it uses."""
        def details(base_url, name):
            named = frozenset(fields) if (base_url, name) == (url, model) else None
            return model_details.unknown(name)._replace(request_fields=named)
        patch = mock.patch.object(server_details, 'details', details)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_server_that_names_a_setting_gets_it_shown(self):
        ours = {USE_API: True, f'{MO}.api.base_url': SERVER_URL, f'{MO}.api.model': 'some-model'}
        for named, shown in ((('vad_filter', 'condition_on_previous_text', 'temperature'), [CONDITION, VAD_FILTER]),
                             (('vad_filter',), [VAD_FILTER]), (('temperature',), []), ((), [])):
            with self.subTest(named=named):
                self.server(*named)
                w = self.shown(**ours)
                self.assertEqual(self.visible(w, API + LOCAL), API + shown)
                for path in shown:
                    self.assertTrue(w.settings[path].control.isEnabled(), path)
                    self.assertTrue(self.in_segment_of(w, USE_API, path), path)
                headers = [h.text() for h, _ in w.sections if h.isVisibleTo(w.mode_segments[USE_API])
                           and w.mode_segments[USE_API].isAncestorOf(h)]
                self.assertEqual(headers, ['Decoding'] if shown else [])

    def test_a_server_that_says_nothing_and_openai_leave_them_hidden(self):
        for url in (SERVER_URL, None, 'https://api.openai.com/v1'):
            with self.subTest(url):
                w = self.shown(**{USE_API: True, f'{MO}.api.base_url': url})
                self.assertEqual(self.visible(w, API + LOCAL), API)

    def test_they_follow_the_address_the_model_and_an_answer_that_comes_later(self):
        w = self.shown(**{USE_API: True, f'{MO}.api.base_url': SERVER_URL, f'{MO}.api.model': 'some-model'})
        self.assertEqual(self.visible(w, LOCAL), [], 'the control: nothing is known yet')
        self.server('vad_filter')
        self.assertIn(w.token_budget._relay, set(server_details._told))
        w.token_budget._relay.send('serverAnswered')
        assert_within(self, lambda: self.visible(w, LOCAL) == [VAD_FILTER], 'the setting that the server names')
        w.settings[f'{MO}.api.model'].set_value('another')
        self.assertEqual(self.visible(w, LOCAL), [])
        w.settings[f'{MO}.api.model'].set_value('some-model')
        self.assertEqual(self.visible(w, LOCAL), [VAD_FILTER])
        w.settings[f'{MO}.api.base_url'].set_value('https://other.example/v1')
        self.assertEqual(self.visible(w, LOCAL), [])

    def test_with_the_local_model_no_server_counts(self):
        self.server()
        w = self.shown(**{USE_API: False, f'{MO}.api.base_url': SERVER_URL, f'{MO}.api.model': 'some-model'})
        self.assertEqual(self.visible(w, API + LOCAL), LOCAL)

    def test_only_a_field_that_a_server_can_name_is_declared(self):
        declared = {'.'.join(k): config_models.field_meta(k)['request_field'] for k in config_models.setting_paths()
                    if config_models.field_meta(k).get('request_field')}
        self.assertEqual(declared, {CONDITION: 'condition_on_previous_text', VAD_FILTER: 'vad_filter'})
        self.assertLessEqual(set(declared.values()), set(model_details.REQUEST_FIELDS))

    def test_switching_updates_the_segment_live_and_keeps_the_switch_in_place(self):
        w = self.shown(**{USE_API: False})
        group = w.settings[USE_API].widget
        y = group.mapTo(w, group.rect().topLeft()).y()
        scroll = w.tab_pages[MO].verticalScrollBar().value()
        group.setFocus()
        QTest.keyClick(group, Qt.Key_Right)
        APP.processEvents()
        self.assertIs(w.settings[USE_API].value(), True)
        self.assertEqual(self.visible(w, API + LOCAL), API)
        self.assertEqual(group.mapTo(w, group.rect().topLeft()).y(), y)
        self.assertEqual(w.tab_pages[MO].verticalScrollBar().value(), scroll)
        QTest.keyClick(group, Qt.Key_Left)
        APP.processEvents()
        self.assertIs(w.settings[USE_API].value(), False)
        self.assertEqual(self.visible(w, API + LOCAL), LOCAL)

    def test_use_api_is_still_saved_as_a_bool(self):
        w = self.shown(**{USE_API: False})
        w.settings[USE_API].widget.set_value(True)
        self.assertEqual(w.changed_paths(), [USE_API])
        self.assertIs(w.settings[USE_API].value(), True)
        w.settings[USE_API].set_value(False)
        self.assertIs(w.settings[USE_API].widget.value(), False)
        self.assertFalse(w.has_unsaved_changes())

    def test_server_and_vad_paths_are_not_in_the_window_but_still_loaded(self):
        w = self.shown(**{SERVER: '/opt/whisper/whisper-server',
                          VAD_PATH: '/opt/whisper/ggml-silero.bin',
                          VAD_FILTER: True})
        names = [child.objectName() for child in w.findChildren(object)]
        self.assertIn('model_options_whispercpp_model_path_field', names)      # control
        for path, value in ((SERVER, '/opt/whisper/whisper-server'),
                            (VAD_PATH, '/opt/whisper/ggml-silero.bin')):
            self.assertNotIn(path, w.settings)
            self.assertNotIn(path.replace('.', '_') + '_field', names)
            self.assertEqual(ConfigManager.get_config_value(*path.split('.')), value)
        self.assertIn(VAD_FILTER, self.visible(w, [VAD_FILTER]))
        # nothing hidden is lost when the window applies
        w.settings[f'{MO}.whispercpp.threads'].spin.setValue(6)
        self.assertEqual(w.apply_settings.__name__, 'apply_settings')
        config = w.widget_config()
        self.assertEqual(config_models.lookup(config, VAD_PATH.split('.')),
                         '/opt/whisper/ggml-silero.bin')

    def test_at_the_minimum_width_every_group_in_a_segment_still_fits(self):
        # the 4-option rule measures the page's control width; a segment is narrower by its
        # padding, so check that what it holds still fits there (nothing cut off)
        from i18n_support import back_to_source, use_language
        for language in ('en', 'zh_TW'):
            if language == 'zh_TW':
                use_language('zh_TW')
                self.addCleanup(back_to_source)
            w = self.shown(WIN, **{USE_API: False})
            w.resize(w.minimumSize())
            APP.processEvents()
            seen = 0
            for path, setting in w.settings.items():
                group = setting.widget
                if not isinstance(group, ButtonGroup) or not group.isVisibleTo(w):
                    continue
                segment = w.mode_segments[USE_API]
                if not segment.isAncestorOf(group):
                    continue
                seen += 1
                with self.subTest(language=language, path=path):
                    self.assertGreaterEqual(group.width(), group.sizeHint().width())
                    right = group.mapTo(segment, group.rect().topRight()).x()
                    self.assertLess(right, segment.width())
            self.assertGreaterEqual(seen, 2)        # control: device, flash attention

    def test_another_platforms_setting_stays_hidden(self):
        w = self.shown(WIN)
        self.assertTrue(w.settings['recording_options.input_backend'].field.isHidden())


if __name__ == '__main__':
    unittest.main()
