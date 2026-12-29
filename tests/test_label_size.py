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

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QFontInfo, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whispernib import config_models  # noqa: E402
from whispernib.ui import label_scale as scale_module, rec_indicator, setting_actions  # noqa: E402
from whispernib.ui.label_editor import Start  # noqa: E402
from whispernib.ui.label_place import CUSTOM, DEFAULT_PLACE, Place  # noqa: E402
from whispernib.ui.label_scale import label_scale  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402
from whispernib.ui.rec_indicator import ROUND_NOTICE_FONT, RecIndicator  # noqa: E402
from whispernib.ui.small_label import measures  # noqa: E402
from whispernib.ui.widgets.slider import LabeledSlider  # noqa: E402
from test_capture_label import Case as CaptureCase  # noqa: E402
from test_label_editor import Case as EditorCase, flush  # noqa: E402
from test_label_scale import SCREENS, Screen  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402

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


class ALongMessage(Case):
    MESSAGE = 'deleted 120 chars but the paste failed; the corrected text is in the correction window'

    def show_message(self, percent):
        self.badge.updateStatus('idle')
        self.percent = percent
        self.badge.show_notice(self.MESSAGE, '#F2711C')
        return self.badge.width(), self.badge.scale()

    def test_a_larger_size_does_not_push_a_line_off_the_screen(self):
        self.screen = Screen(1920, 1080)
        room = self.screen.availableGeometry()
        usual_width, usual = self.show_message(100)
        self.assertLess(usual_width, room.width(), 'control: it fits at 100 %')
        self.assertGreater(2 * usual_width, room.width(), 'control: twice as large would not')
        width, scale = self.show_message(200)
        self.assertTrue(room.contains(self.badge.geometry()), self.badge.geometry())
        self.assertGreater(scale, usual)
        self.assertGreater(width, 0.9 * room.width())

    def test_a_line_too_wide_at_the_usual_size_is_not_made_smaller_than_that(self):
        self.screen = Screen(1080, 1920)
        usual_width, usual = self.show_message(100)
        self.assertGreater(usual_width, 1080, 'control: too wide as it is')
        self.assertEqual(self.show_message(200), (usual_width, usual))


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


class TheStyleIsAppliedAgain(Case):
    """Seen on Windows in the trial of 0.5.0-rc.3: the window at 200 %, its text and wave at the size the
    label was made with. Qt puts the font a polished widget had back when the style is applied again."""

    def setUp(self):
        apply_theme_fresh(APP, self.addCleanup)
        super().setUp()
        self.badge.ensurePolished()
        self.box.ensurePolished()

    def test_the_label_that_is_shown_keeps_its_font(self):
        for percent in SIZES:
            with self.subTest(percent=percent):
                self.show(percent)
                font, width = self.badge.font(), self.badge.width()
                self.assertEqual(self.badge.sizeHint().width(), width)      # the control
                apply_theme_fresh(APP, self.addCleanup)
                self.assertEqual(self.badge.font(), font)
                self.assertEqual(self.badge.sizeHint().width(), width)

    def test_the_text_box_keeps_its_font(self):
        self.show(200)
        self.badge.set_session_text('今天天氣很好')
        self.assertTrue(self.box.isVisible())
        font = self.box.font()
        self.assertAlmostEqual(font.pointSizeF(), self.badge.font().pointSizeF(), places=1)     # the control
        apply_theme_fresh(APP, self.addCleanup)
        self.assertEqual(self.box.font(), font)


class TheSmallLabelOfARecordedWindow(CaptureCase):
    percent = 200

    def setUp(self):
        patcher = mock.patch.object(RecIndicator, '_configured_size', side_effect=lambda: self.percent)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def test_it_takes_the_size_of_the_setting(self):
        self.recording.begin()
        self.assertAlmostEqual(self.label._line.font.pointSizeF(), 26 * 0.75 * 2 * 0.75, places=3)
        self.percent = 100
        self.recording.at(1.0)
        self.assertAlmostEqual(self.label._line.font.pointSizeF(), 26 * 0.75 * 0.75, places=3)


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


def mouse_event(kind):
    buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
    return QMouseEvent(kind, QPointF(20, 10), QPointF(20, 10), Qt.LeftButton, buttons, Qt.NoModifier)


class InTheView(EditorCase):
    def open_at(self, size, place=(.31, .2), style='bar'):
        self.editor.open(Start(Place(*place), 60, STYLES[style], 80, self.screen, size))
        self.label, self.box, self.bar = self.editor.windows()

    def slide(self, value):
        self.bar.size_slider.setValue(value)

    def test_the_slider_shows_the_size_and_the_samples_follow_it(self):
        self.open_at(150)
        self.assertEqual((self.bar.size_slider.value(), self.bar.size_slider.text()), (150, '150%'))
        self.assertEqual(self.bar.size_slider.slider.accessibleName(), '大小 150%')
        self.assertAlmostEqual(self.label.scale(), 0.75 * 1.5)
        wide = self.label.width()
        self.slide(200)
        self.assertAlmostEqual(self.label.scale(), 0.75 * 2)
        self.assertGreater(self.label.width(), wide)
        self.assertAlmostEqual(self.box.font().pointSizeF(), 26 * 1.5, places=3)
        self.assertEqual(self.label.geometry(), self.label.asked())

    def test_done_keeps_it_and_esc_does_not(self):
        heard = []
        self.editor.done.connect(lambda place, percent, size: heard.append(size))
        self.open_at(100)
        self.slide(130)
        self.key(Qt.Key_Escape)
        self.assertEqual((heard, self.heard), ([], ['ended']))
        self.open_at(100)
        self.slide(130)
        self.key(Qt.Key_Return)
        self.assertEqual(heard, [130])

    def test_restore_default_puts_a_hundred_percent_back(self):
        self.open_at(170, (.9, .9))
        self.bar.reset.click()
        self.assertEqual((self.editor.size(), self.bar.size_slider.value()), (100, 100))
        self.assertAlmostEqual(self.label.scale(), 0.75)
        self.assertEqual(self.label.geometry().topLeft(), self.corner_at(DEFAULT_PLACE))

    def test_tab_reaches_the_slider_and_its_arrows_change_the_size_only(self):
        self.open_at(100)
        slider = self.bar.size_slider.slider
        self.key(Qt.Key_Tab)
        self.assertIs(self.bar.focusWidget(), slider)
        at = self.editor.place()
        self.key(Qt.Key_Right, widget=slider)
        self.key(Qt.Key_Right, widget=slider)
        self.key(Qt.Key_Left, widget=slider)
        self.assertEqual((self.editor.size(), self.editor.place()), (101, at))
        self.key(Qt.Key_Backtab, Qt.ShiftModifier)
        self.assertIs(self.bar.focusWidget(), self.bar.done)
        self.key(Qt.Key_Escape, widget=slider)
        self.assertEqual(self.heard, ['ended'])

    def test_an_end_of_the_screen_stays_an_end(self):
        for place in ((0., 0.), (1., 1.), (.5, .5)):
            self.open_at(70, place)
            for size in (200, 70, 135):
                self.slide(size)
                self.assertEqual(self.label.geometry().topLeft(), self.corner_at(place), (place, size))
                self.assertTrue(self.screen.availableGeometry().contains(self.label.geometry()))
            self.editor.end(False)
            flush()

    def test_the_toolbar_waits_for_the_pointer_to_let_go(self):
        themed(self)
        self.open_at(70, (.5, .75))
        slider = self.bar.size_slider.slider
        first = self.bar.geometry()
        APP.sendEvent(slider, mouse_event(QEvent.MouseButtonPress))
        self.assertTrue(self.bar.holding)
        for size in range(70, 201, 5):
            self.slide(size)
            self.assertEqual(self.bar.geometry(), first, size)
        APP.sendEvent(slider, mouse_event(QEvent.MouseButtonRelease))
        self.assertFalse(self.bar.holding)
        for sample in (self.label, self.box):
            self.assertFalse(self.bar.geometry().intersects(sample.geometry()), self.bar.geometry())

    def test_the_toolbar_keeps_clear_at_every_size_and_screen(self):
        themed(self)
        for screen in ((1366, 768), (3840, 2160), (1080, 1920)):
            self.screen.full = QRect(QPoint(0, 0), QSize(*screen))
            for style in ('bar', 'ring'):
                for size in (70, 100, 200):
                    for place in ((.5, 0.), (.5, 1.), (0., .5), (.5, .5)):
                        self.open_at(size, place, style)
                        bar = self.bar.geometry()
                        where = (screen, style, size, place)
                        self.assertTrue(self.screen.availableGeometry().contains(bar), where)
                        for sample in (self.label, self.box):
                            self.assertFalse(bar.intersects(sample.geometry()), where)
                        self.editor.end(False)
                        flush()


if __name__ == '__main__':
    unittest.main()
