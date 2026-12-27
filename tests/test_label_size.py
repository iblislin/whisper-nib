# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#487: `misc.status_size`, how large the status window is, as a percent of its usual size.

- the setting: an int, 70 to 200, default 100, live, portable, greyed while the status window is off,
  a slider beside the opacity with a 「預覽」 of its own; it needs no place a window can be put at;
- the factor: the screen's (#253) times the user's, in ui/label_scale.py alone; the screen's lower limit
  never cancels a small size, and the smallest text is still 9 pt;
- everything follows: the font, the margin, the round styles, the preview box (its text, not its width),
  the messages and the small label of a window's recording;
- at every position the label stays on the screen.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_size
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whispernib import config_models  # noqa: E402
from whispernib.ui import label_scale as scale_module, rec_indicator, setting_actions  # noqa: E402
from whispernib.ui.label_place import CUSTOM, MIN_PERCENT  # noqa: E402
from whispernib.ui.label_scale import label_scale  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402
from whispernib.ui.rec_indicator import ROUND_NOTICE_FONT, RecIndicator  # noqa: E402
from whispernib.ui.small_label import measures  # noqa: E402
from whispernib.ui.widgets.slider import LabeledSlider  # noqa: E402
from test_label_scale import SCREENS, Screen  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402

PATH = 'misc.status_size'
SIZES = (70, 100, 200)
TEXT = '今天天氣很好我們一起去公園散步順便買一些水果回家做沙拉。' * 20


def schema_meta(path):
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return node


class TheSetting(unittest.TestCase):
    def test_seventy_to_two_hundred_default_a_hundred(self):
        meta = schema_meta(PATH)
        self.assertEqual((meta['min'], meta['max'], meta['value']), (70, 200, 100))
        self.assertEqual((scale_module.SIZE_MIN, scale_module.SIZE_MAX, scale_module.SIZE_DEFAULT),
                         (70, 200, 100))
        for bad in (69, 201, 0):
            with self.assertRaises(Exception, msg=bad):
                config_models.Config(misc={'status_size': bad})
        for good in (70, 100, 200):
            self.assertEqual(config_models.Config(misc={'status_size': good}).misc.status_size, good)

    def test_it_has_the_form_and_the_conditions_of_the_opacity(self):
        meta, opacity = schema_meta(PATH), schema_meta('misc.status_opacity')
        for key in ('apply', 'portability', 'tab', 'section', 'slider', 'step', 'suffix', 'type',
                    'applies_when'):
            self.assertEqual(meta.get(key), opacity.get(key), key)
        self.assertEqual(meta['title'] if 'title' in meta else 'Size', 'Size')

    def test_it_needs_no_window_that_can_be_placed(self):
        # Wayland: 「調整位置」 is not there, the setting on the page works all the same
        self.assertNotIn('requires', schema_meta(PATH))
        self.assertIn('requires', schema_meta('misc.status_place'))     # the control


class TheFactor(unittest.TestCase):
    def test_the_screens_factor_times_the_users(self):
        for (width, height), factor in SCREENS.items():
            for percent in SIZES:
                self.assertAlmostEqual(label_scale(QRect(0, 0, width, height), percent),
                                       factor * percent / 100, msg=(width, height, percent))

    def test_the_screens_limit_does_not_cancel_a_small_size(self):
        self.assertAlmostEqual(label_scale(QRect(0, 0, 1280, 720), 70), 0.35)
        self.assertAlmostEqual(label_scale(QRect(0, 0, 640, 360), 70), 0.35)

    def test_the_smallest_text_can_still_be_read(self):
        smallest = label_scale(QRect(0, 0, 640, 360), scale_module.SIZE_MIN)
        for font in (rec_indicator.plain_label_font(smallest),
                     rec_indicator.transcript_font('interface', rec_indicator.BASE_FONT_PT * 2 * smallest)):
            self.assertGreaterEqual(font.pointSizeF(), 9)

    def test_a_value_that_is_no_size_is_the_usual_one(self):
        screen = QRect(0, 0, 2560, 1440)
        for bad in (None, '150', True, 69, 201, 0, -100, float('nan'), float('inf'), [150]):
            self.assertEqual(label_scale(screen, bad), 1.0, bad)
        self.assertEqual(label_scale(screen), 1.0)
        self.assertEqual(label_scale(screen, 125.0), 1.25)


class Case(unittest.TestCase):
    style, position, custom, masked = 'bar', 'top', None, False

    def setUp(self):
        self.percent = 100
        self.screen = Screen(1920, 1080)
        self.badge = RecIndicator(position_source=lambda: self.position,
                                  place_source=lambda: self.custom,
                                  style_source=lambda: STYLES[self.style],
                                  playful_source=lambda: False, opacity_source=lambda: 80,
                                  cursor_source=lambda: QPoint(-9, -9), clock=lambda: 0.0,
                                  transcript_font_source=lambda: 'label',
                                  transcript_typing_source=lambda: 0,
                                  size_source=lambda: self.percent)
        self.badge._screen_for_label = lambda: self.screen
        self.box = self.badge.transcript_box()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.box.hide)
        self.addCleanup(self.badge.hide)

    def show(self, percent, status='recording'):
        self.badge.end_session_text()
        self.badge.updateStatus('idle')
        self.percent = percent
        self.badge.updateStatus(status)


class TheLabel(Case):
    def test_the_next_label_takes_the_new_size(self):
        for percent in SIZES:
            self.show(percent)
            factor = 0.75 * percent / 100
            self.assertAlmostEqual(self.badge.scale(), factor)
            self.assertAlmostEqual(self.badge.font().pointSizeF(), 26 * factor, places=3)
            margin = round(12 / 14 * QFontInfo(APP.font()).pixelSize() * factor)
            self.assertEqual(self.badge.geometry().top(), margin)

    def test_the_box_grows_with_its_text_and_keeps_its_own_width(self):
        heights = []
        for percent in SIZES:
            self.show(percent)
            self.badge.set_session_text(TEXT)
            self.assertAlmostEqual(self.box.font().pointSizeF(), 26 * 0.75 * percent / 100, places=3)
            margin = self.box.screen_margin()
            self.assertEqual(self.box.width(), 1920 - 2 * margin, percent)
            heights.append(self.box.height())
        self.assertTrue(heights[0] < heights[1] < heights[2], heights)

    def test_the_default_reads_the_setting(self):
        with mock.patch('whispernib.utils.ConfigManager.get_config_value',
                        side_effect=lambda section, key: 150 if key == 'status_size' else None):
            self.assertEqual(RecIndicator._configured_size(), 150)
            badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: False,
                                 style_source=lambda: STYLES['bar'], opacity_source=lambda: 80,
                                 transcript_font_source=lambda: 'label',
                                 transcript_typing_source=lambda: 0)
            self.addCleanup(badge.deleteLater)
            self.addCleanup(badge.transcript_box().hide)
            self.addCleanup(badge.hide)
            badge._screen_for_label = lambda: self.screen
            badge.updateStatus('recording')
            self.assertAlmostEqual(badge.scale(), 0.75 * 1.5)

    def test_resize_label_takes_the_size_on_the_label_that_is_shown(self):
        for style in STYLES:
            self.style = style
            self.show(200)
            expected = self.badge.geometry(), self.badge.font().pointSizeF()
            self.show(100)
            self.badge.set_session_text(TEXT)
            self.percent = 200
            self.badge.resize_label()
            self.assertEqual((self.badge.geometry(), self.badge.font().pointSizeF()), expected, style)
            self.assertAlmostEqual(self.box.font().pointSizeF(), 26 * 1.5, places=3)

    def test_one_step_lays_the_box_out_once(self):
        for style in STYLES:
            self.style = style
            self.show(100)
            self.badge.set_session_text(TEXT)
            with mock.patch.object(self.box, 'place', wraps=self.box.place) as place:
                self.percent = 101
                self.badge.resize_label()
            self.assertEqual(place.call_count, 1, style)


class EveryStyle(Case):
    def test_the_disc_and_the_words_of_a_notice(self):
        for style in ('ring', 'round', 'wavy'):
            self.style = style
            radii = []
            for percent in SIZES:
                self.show(percent)
                radii.append(self.badge._disc_radius())
            self.assertAlmostEqual(radii[0], 0.7 * radii[1], delta=1e-6, msg=style)
            self.assertAlmostEqual(radii[2], 2 * radii[1], delta=1e-6, msg=style)
            for percent in SIZES:
                self.badge.updateStatus('idle')
                self.percent = percent
                self.badge.show_notice(TEXT[:12], '#21BA45')
                self.assertAlmostEqual(self.badge.font().pointSizeF(),
                                       26 * 0.75 * percent / 100 * ROUND_NOTICE_FONT, places=3)

    def test_the_words_of_a_notice_never_go_under_nine_points(self):
        self.screen = Screen(1280, 720)
        self.style = 'ring'
        self.percent = 70
        self.badge.show_notice(TEXT[:12], '#21BA45')
        self.assertGreaterEqual(self.badge.font().pointSizeF(), 9)


class BesideTheLabel(Case):
    def test_a_message_is_three_quarters_of_the_label(self):
        for percent in (100, 200):
            self.show(percent)
            self.badge.show_notice('已複製', '#21BA45')
            line = self.badge.message_label()
            self.assertAlmostEqual(line._scale, self.badge.scale() * 0.75)

    def test_the_small_label_is_never_larger_than_the_status_label(self):
        area = QRect(0, 0, 1280, 672)
        for width, height in SCREENS:
            for percent in SIZES:
                full = label_scale(QRect(0, 0, width, height), percent)
                small = measures(area, full, False).scale
                self.assertLessEqual(small, full, (width, height, percent))
                self.assertGreaterEqual(small, min(0.5, full), (width, height, percent))


class AtEveryPlace(Case):
    PLACES = ((None, 'top'), (None, 'bottom'), (None, 'left'), (None, 'right')) + tuple(
        ({'x': x, 'y': y}, CUSTOM) for x in (0., .02, .5, .98, 1.) for y in (0., .02, .5, .98, 1.))

    def test_the_label_grows_inwards_and_stays_on_the_screen(self):
        for size in ((1366, 768), (3840, 2160), (1080, 1920)):
            self.screen = Screen(*size)
            area = self.screen.availableGeometry()
            for style in STYLES:
                self.style = style
                for self.custom, self.position in self.PLACES:
                    for percent in SIZES:
                        self.show(percent)
                        self.badge.set_session_text(TEXT)
                        where = (size, style, self.position, self.custom, percent)
                        taken = self.badge.geometry()
                        if style != 'bar':      # its disc: the ripples may pass the edge
                            taken = self.badge.label_region().boundingRect().translated(taken.topLeft())
                        self.assertTrue(area.contains(taken), (where, taken))
                        self.assertTrue(area.contains(self.box.geometry()), (where, self.box.geometry()))


class OnThePage(unittest.TestCase):
    def setUp(self):
        self.window = env_window(self, ENVIRONMENTS['linux (all tools)'])
        self.setting = self.window.settings[PATH]
        setting_actions._status_preview = None
        self.addCleanup(self.dispose_preview)

    @staticmethod
    def dispose_preview():
        preview = setting_actions._status_preview
        if preview is not None:
            preview.hide()
            preview.indicator.deleteLater()
        setting_actions._status_preview = None

    def test_a_slider_right_after_the_opacity(self):
        self.assertIsInstance(self.setting.widget, LabeledSlider)
        self.assertEqual((self.setting.widget.minimum(), self.setting.widget.maximum()), (70, 200))
        self.assertEqual(self.setting.widget.text(), '100%')
        self.assertEqual(self.setting.field.label_text(), '大小')
        fields = [path for kind, path in tab_order(self.window, 'recording_options') if kind == 'field']
        self.assertEqual(fields[fields.index('misc.status_opacity') + 1], PATH)

    def test_every_preview_shows_the_size_of_the_slider(self):
        self.setting.widget.setValue(150)
        for path in (PATH, 'misc.status_opacity', 'misc.status_position', 'misc.transcript_box_width'):
            self.dispose_preview()
            self.window.settings[path].field.action_buttons[0].click()
            self.assertEqual(setting_actions._status_preview.indicator.size_percent(), 150, path)


if __name__ == '__main__':
    unittest.main()
