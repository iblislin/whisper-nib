# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254 step 1: `misc.transcript_box_width`, how wide the preview box beside the status label may get,
in percent of the screen's width (20 to 100). 100, the default, is the box as it was before.

- the limit: that share of the available area's width, less the margins; a short text stays as wide
  as the text;
- the box of a bar is never narrower than REC (the text wraps at that width too), and its lines do
  not break anew while REC shrinks into Transcribing; a round label sets no least width;
- the setting: live, read from memory when the box is placed; a bad value is 100;
- 「預覽」 beside the slider shows the label and the box, with the slider's value.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_box_width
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
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from test_label_scale import SCREENS, TASKBAR, Screen  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import setting_actions  # noqa: E402
from whisperwriter.ui.label_scale import label_scale  # noqa: E402
from whisperwriter.ui.transcript_box import wrap_lines  # noqa: E402
from whisperwriter.ui.label_style import BAR, STYLES  # noqa: E402
from whisperwriter.ui.rec_indicator import (  # noqa: E402
    BASE_FONT_PT, FONT_SCALE, RecIndicator, transcript_font,
)
from whisperwriter.ui.transcript_box import TranscriptBox  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']
SHORT = '今天天氣很好'
HAN = '今天天氣很好我們一起去公園散步順便買一些水果回家做沙拉。' * 20
TWO = HAN[:45]                      # one line on a wide screen, two or more on a narrow one


def area_of(size):
    return QRect(0, 0, size[0], size[1] - TASKBAR)


class Box(unittest.TestCase):
    """The box alone, placed as the label places it."""

    def setUp(self):
        self.box = TranscriptBox(False, lambda: 0.8)
        self.addCleanup(self.box.deleteLater)
        self.addCleanup(self.box.hide)

    def place(self, text, size, label=None, above=False, **more):
        screen = area_of(size)
        scale = label_scale(QRect(0, 0, *size))
        label = label or QRect(screen.center().x() - 60, 10, 120, 40)
        self.box.place('', None, label, above, screen)
        self.box.place(text, transcript_font('label', BASE_FONT_PT * FONT_SCALE * scale), label,
                       above, screen, typing_ms=0, scale=scale, **more)
        return self.box.geometry(), self.box.lines()


class TheDefault(Box):
    def test_a_hundred_percent_is_todays_box(self):
        for size in SCREENS:
            for text in (SHORT, TWO, HAN):
                for above in (False, True):
                    with self.subTest(size=size, length=len(text), above=above):
                        before = self.place(text, size, above=above)
                        self.assertEqual(self.place(text, size, above=above, width_percent=100, least=0),
                                         before)
                        self.assertEqual(self.place(text, size, above=above, width_percent=100, least=120),
                                         before)
            with self.subTest(size=size):
                geometry, _lines = self.place(HAN, size, width_percent=100)
                margin = self.box.screen_margin()
                self.assertEqual((geometry.left(), geometry.width()), (margin, size[0] - 2 * margin))


class TheLimit(Box):
    def test_a_long_text_takes_the_share_of_the_screen_less_the_margins(self):
        for size in SCREENS:
            for percent in (20, 40, 73):
                with self.subTest(size=size, percent=percent):
                    geometry, lines = self.place(HAN, size, width_percent=percent)
                    margin = self.box.screen_margin()
                    self.assertEqual(geometry.width(), round(size[0] * percent / 100) - 2 * margin)
                    metrics = QFontMetrics(self.box.font())
                    for line in lines:          # the text wraps at it, it is not only cut off
                        self.assertLessEqual(metrics.horizontalAdvance(line), self.box.wrap_width())
                    self.assertLess(self.box.wrap_width(), geometry.width())

    def test_a_short_text_is_as_wide_as_the_text_at_any_setting(self):
        for percent in (20, 40, 73, 100):
            with self.subTest(percent=percent):
                geometry, lines = self.place(SHORT, (2560, 1440), width_percent=percent)
                self.assertEqual(lines, [SHORT])
                text = QFontMetrics(self.box.font()).horizontalAdvance(SHORT)
                self.assertGreater(geometry.width(), text)
                self.assertLess(geometry.width() - text, 3 * QFontMetrics(self.box.font()).height())


# the screens where 20 % of the width is narrower than REC: a small one and an upright one
NARROW = ((1093, 614), (1080, 1920))


class Label(unittest.TestCase):
    """The indicator with its box, on a fake screen."""

    position = 'top'
    style = BAR

    def setUp(self):
        self.screen = Screen(1280, 720)
        self.percent = 100
        self.badge = RecIndicator(position_source=lambda: self.position, playful_source=lambda: False,
                                  opacity_source=lambda: 80, cursor_source=lambda: QPoint(-9, -9),
                                  clock=lambda: 0.0, transcript_font_source=lambda: 'label',
                                  transcript_typing_source=lambda: 0, style_source=lambda: self.style,
                                  box_width_source=lambda: self.percent)
        self.badge._screen_for_label = lambda: self.screen
        self.box = self.badge.transcript_box()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.box.hide)
        self.addCleanup(self.badge.hide)

    def recording(self, size, text=HAN):
        self.badge.end_session_text()
        self.badge.updateStatus('idle')
        self.badge.hide()
        self.screen = Screen(*size)
        self.badge.updateStatus('recording')
        self.badge.set_session_text('')
        self.badge.set_session_text(text)

    def limit(self, size, percent):
        return round(size[0] * percent / 100) - 2 * self.box.screen_margin()


class TheLeastWidth(Label):
    def test_the_box_of_a_bar_is_never_narrower_than_rec_and_wraps_at_that_width(self):
        self.percent = 20
        for size in NARROW:
            with self.subTest(size=size):
                self.recording(size)
                rec = self.badge.width()
                self.assertLess(self.limit(size, 20), rec)     # the case is the one meant
                self.assertEqual(self.box.width(), rec)
                pad_h = self.box._padding()[1]
                self.assertEqual(self.box.wrap_width(), rec - 2 * pad_h)
                self.assertGreater(len(self.box.lines()), 1)

    def test_the_lines_do_not_break_anew_while_rec_shrinks(self):
        self.percent = 20
        for size in NARROW:
            with self.subTest(size=size):
                self.recording(size)
                rec, lines = self.badge.width(), self.box.lines()
                self.badge.updateStatus('transcribing')
                self.badge.morph.stop()                 # its frames are taken by hand
                widths = []
                for progress in (0.0, 0.5, 1.0):
                    self.badge._morph_frame(progress)
                    widths.append(self.badge.width())
                    self.assertEqual(self.box.lines(), lines, progress)
                    self.assertEqual(self.box.width(), rec, progress)
                self.assertEqual(widths[0], rec)        # REC did shrink: the case is the one meant
                self.assertLess(widths[2], widths[0])

    def test_a_round_label_has_no_least_width(self):
        self.percent = 20
        for name in ('ring', 'round', 'wavy'):
            for size in NARROW + ((500, 900),):     # the last one: narrower than a disc's window
                with self.subTest(style=name, size=size):
                    self.style = BAR
                    self.recording(size)                # a bar first: its width must not stay
                    self.style = STYLES[name]
                    self.recording(size)
                    self.assertEqual(self.box.width(), self.limit(size, 20))

    def test_it_holds_at_all_four_positions_and_stays_on_the_screen(self):
        self.percent = 20
        for self.position in ('top', 'bottom', 'left', 'right'):
            for size in NARROW + ((2560, 1440),):
                with self.subTest(position=self.position, size=size):
                    self.recording(size)
                    self.assertEqual(self.box.width(), max(self.limit(size, 20), self.badge.width()))
                    self.assertTrue(self.screen.availableGeometry().contains(self.box.geometry()))


PATH = 'misc.transcript_box_width'


class TheSetting(unittest.TestCase):
    def test_20_to_100_percent_and_100_by_default(self):
        self.assertEqual(config_models.Config().misc.transcript_box_width, 100)
        for value in (19, 101):
            with self.assertRaises(Exception):
                config_models.Config(misc={'transcript_box_width': value})

    def test_it_is_a_slider_between_the_opacity_and_the_box_font(self):
        w = env_window(self, LINUX)
        self.assertEqual(w.settings[PATH].kind, 'slider')
        fields = [path for kind, path in tab_order(w, 'recording_options') if kind == 'field']
        at = fields.index(PATH)
        self.assertEqual(fields[at - 1:at + 2],
                         ['misc.status_opacity', PATH, 'misc.transcript_font'])


class ThePreview(unittest.TestCase):
    """「預覽」 beside the slider: the label and the box, with the value the slider has now."""

    def setUp(self):
        setting_actions._status_preview = None
        self.addCleanup(self.dispose)
        self.window = env_window(self, LINUX)
        self.field = self.window.settings[PATH].field
        self.button = self.field.action_buttons[0]

    @staticmethod
    def dispose():
        preview = setting_actions._status_preview
        if preview is not None:
            preview.hide()
            preview.indicator.deleteLater()
        setting_actions._status_preview = None

    def test_the_preview_shows_the_box_with_the_sliders_value_before_apply(self):
        preview = setting_actions.status_preview()
        preview.duration_ms = 200
        self.assertEqual(self.button.text(), '預覽')
        self.field.control.setValue(40)
        self.button.click()
        badge, box = preview.indicator, preview.indicator.transcript_box()
        self.assertTrue(badge.isVisible())
        self.assertTrue(box.isVisible())
        self.assertEqual(box._width_percent, 40)
        self.assertFalse(box.typing_pending())                  # no typing: the text is there
        self.assertGreaterEqual(len(box.lines()), 1)
        assert_within(self, lambda: not badge.isVisible() and not box.isVisible(),
                      'the preview to close')

    def test_the_sample_is_more_than_one_line_at_a_hundred_percent_on_every_screen(self):
        preview = setting_actions.status_preview()
        self.field.control.setValue(100)
        for size in SCREENS:
            with self.subTest(size=size):
                preview.hide()
                preview.indicator._screen_for_label = lambda: Screen(*size)
                self.button.click()
                box = preview.indicator.transcript_box()
                self.assertGreaterEqual(len(box.lines()), 2)
                source = wrap_lines(setting_actions.SAMPLE_TEXT, box.font(), box.wrap_width())
                self.assertGreaterEqual(len(source), 2)         # ... in English too

    def test_the_other_previews_show_no_box(self):
        self.button.click()
        preview = setting_actions.status_preview()
        self.assertTrue(preview.indicator.transcript_box().isVisible())
        self.window.settings['misc.status_opacity'].field.action_buttons[0].click()
        self.assertTrue(preview.indicator.isVisible())
        self.assertFalse(preview.indicator.transcript_box().isVisible())


class TheSettingIsRead(Label):
    SIZE = (2560, 1440)

    def test_a_bad_value_is_the_default(self):
        self.recording(self.SIZE)
        default = self.box.width()
        self.assertEqual(default, self.limit(self.SIZE, 100))
        for value in (None, '40', True, False, 19, 101, 0, -5, float('nan'), float('inf'), [40]):
            with self.subTest(value=value):
                self.percent = value
                self.recording(self.SIZE)
                self.assertEqual(self.box.width(), default)
        for value in (20, 40.5, 100):           # the control: these are taken as they are
            with self.subTest(value=value):
                self.percent = value
                self.recording(self.SIZE)
                self.assertEqual(self.box.width(), self.limit(self.SIZE, value))

    def test_the_default_reads_the_setting(self):
        with mock.patch('whisperwriter.utils.ConfigManager.get_config_value',
                        side_effect=lambda section, key: 30 if key == 'transcript_box_width' else None):
            self.assertEqual(RecIndicator._configured_box_width(), 30)
            badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: False,
                                 style_source=lambda: BAR, opacity_source=lambda: 80,
                                 transcript_font_source=lambda: 'label',
                                 transcript_typing_source=lambda: 0)
            self.addCleanup(badge.deleteLater)
            self.addCleanup(badge.transcript_box().hide)
            self.addCleanup(badge.hide)
            badge._screen_for_label = lambda: Screen(*self.SIZE)
            badge.updateStatus('recording')
            badge.set_session_text(HAN)
            box = badge.transcript_box()
            self.assertEqual(box.width(), round(self.SIZE[0] * 0.3) - 2 * box.screen_margin())

    def test_the_next_text_uses_a_changed_setting(self):
        self.percent = 40
        self.recording(self.SIZE)
        self.assertEqual(self.box.width(), self.limit(self.SIZE, 40))
        self.percent = 60
        self.badge.set_session_text(HAN + SHORT)
        self.assertEqual(self.box.width(), self.limit(self.SIZE, 60))


if __name__ == '__main__':
    unittest.main()
