# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #10: `misc.status_opacity`, the opacity of the floating label's BACKGROUND.

- the setting: an int, 1 to 100 (0 is impossible), default 80 (the look the label always had), live,
  portable, greyed while the status window is off; an old configuration without the key loads 80;
- the widget: a Fomantic slider with a live read-out (「80%」) and the same 「預覽」 button as the
  position row, in the Feedback section right after the position;
- the label: the fill's alpha follows the setting, read at every paint; text, icon and waveform
  stay opaque;
- the preview: shows the label with the value the slider has NOW, applied or not, and never reads
  the saved one.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_status_opacity.py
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.widgets.slider import LabeledSlider  # noqa: E402
from whisperwriter.ui import rec_indicator, setting_actions  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402

PATH = 'misc.status_opacity'
LINUX = ENVIRONMENTS['linux (all tools)']


def schema_meta(path):
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return node


def background_alpha(badge):
    """The alpha (0..255) of the label's fill, sampled just inside its left edge where only the
    fill is."""
    image = badge.grab().toImage()
    return image.pixelColor(3, image.height() // 2).alpha()


def opaque_pixels(badge):
    """How many pixels of the label are fully opaque: the text, the icon and the wave."""
    image = badge.grab().toImage()
    return sum(1 for x in range(image.width()) for y in range(image.height())
               if image.pixelColor(x, y).alpha() == 255)


class TheSetting(unittest.TestCase):
    def test_one_to_one_hundred_default_eighty(self):
        meta = schema_meta(PATH)
        self.assertEqual((meta['min'], meta['max'], meta['value']), (1, 100, 80))
        self.assertEqual(config_models.Config().misc.status_opacity, 80)
        self.assertEqual(tokens.BADGE_BACKGROUND_OPACITY_DEFAULT_PCT, 80)

    def test_zero_and_the_far_side_of_the_range_are_problems_not_values(self):
        for bad in (0, -1, 101, 1000):
            with self.assertRaises(Exception, msg=bad):
                config_models.Config(misc={'status_opacity': bad})
        for good in (1, 25, 80, 100):
            self.assertEqual(config_models.Config(misc={'status_opacity': good}).misc.status_opacity, good)

    def test_live_portable_on_the_recording_tab_in_the_feedback_section(self):
        meta = schema_meta(PATH)
        self.assertEqual((meta['apply'], meta['portability']), ('live', 'portable'))
        self.assertEqual((meta['tab'], meta['section']), ('recording_options', 'Feedback'))
        self.assertEqual(meta['display_after'], 'misc.status_position')
        self.assertEqual(meta['action'], 'preview_status_opacity')
        self.assertTrue(meta['slider'])

    def test_an_old_configuration_without_the_key_loads_eighty(self):
        # a new key with a default needs no schema step (like status_position and #70's key)
        from whisperwriter import config_upgrade
        config = {'schema_version': 5, 'misc': {'status_position': 'left'}}
        config_upgrade.upgrade(config)
        self.assertNotIn('status_opacity', config['misc'])
        self.assertEqual(config_models.Config(**config).misc.status_opacity, 80)

    def test_the_value_survives_a_round_trip(self):
        first = config_models.Config(misc={'status_opacity': 35})
        again = config_models.Config(**first.model_dump())
        self.assertEqual(again.misc.status_opacity, 35)


class TheRow(unittest.TestCase):
    def setUp(self):
        self.window = env_window(self, LINUX)
        self.setting = self.window.settings[PATH]

    def test_a_slider_with_a_read_out_and_the_labels_of_the_issue(self):
        self.assertEqual(self.setting.kind, 'slider')
        self.assertIsInstance(self.setting.widget, LabeledSlider)
        self.assertEqual((self.setting.widget.minimum(), self.setting.widget.maximum()), (1, 100))
        self.assertEqual(self.setting.widget.text(), '80%')
        self.assertEqual(self.setting.field.label_text(), '不透明度')
        self.assertIn('不透明', self.setting.field.control.toolTip())

    def test_the_row_follows_the_position_and_the_preview_button_follows_the_slider(self):
        fields = [p for kind, p in tab_order(self.window, 'recording_options') if kind == 'field']
        # (#255: after the style, which stands beside the position, and the style's parts)
        between = fields[fields.index('misc.status_position') + 1:fields.index(PATH)]
        self.assertEqual(between, ['misc.status_style', 'misc.playful_status_text',
                                   'misc.status_style_custom',
                                   'misc.status_waveform', 'misc.status_ripples',
                                   'misc.status_ripple_waves', 'misc.status_ripples_follow_voice'])
        button = self.setting.field.action_buttons[0]
        self.assertTrue(self.setting.field.isAncestorOf(button))      # in the field's row (#56)
        self.assertEqual(button.text(), '預覽')
        self.assertIsNotNone(button.icon_rect())

    def test_the_read_out_is_live_and_the_value_is_what_the_slider_shows(self):
        self.setting.widget.setValue(35)
        self.assertEqual((self.setting.widget.text(), self.setting.value()), ('35%', 35))
        self.assertIs(type(self.setting.value()), int)

    def test_the_slider_cannot_reach_zero(self):
        self.setting.widget.setValue(0)
        self.assertEqual(self.setting.value(), 1)
        self.setting.set_value(0)
        self.assertEqual(self.setting.value(), 1)

    def test_the_stored_value_is_shown(self):
        w = env_window(self, LINUX, **{PATH: 42})
        self.assertEqual((w.settings[PATH].value(), w.settings[PATH].widget.text()), (42, '42%'))

    def test_it_is_greyed_with_the_status_window_and_keeps_its_value(self):
        w = env_window(self, LINUX, **{PATH: 42})
        opacity, switch = w.settings[PATH], w.settings['misc.status_indicator']
        self.assertTrue(opacity.field.control.isEnabled())
        switch.set_value(False)
        self.assertFalse(opacity.field.control.isEnabled())
        self.assertFalse(opacity.field.action_buttons[0].isEnabled())
        self.assertEqual(opacity.value(), 42)

    def test_a_change_marks_the_window_edited(self):
        seen = []
        for signal in self.setting.changed_signals():
            signal.connect(lambda *_a: seen.append(1))
        self.setting.widget.setValue(60)
        self.assertTrue(seen)


class TheLabel(unittest.TestCase):
    def setUp(self):
        self.percent = 80
        self.badge = RecIndicator(opacity_source=lambda: self.percent)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_the_fill_alpha_is_the_setting(self):
        self.badge.updateStatus('recording')
        for percent in (100, 80, 30, 1):
            self.percent = percent
            self.assertAlmostEqual(background_alpha(self.badge), 255 * percent / 100, delta=2, msg=percent)

    def test_the_default_is_the_look_the_label_always_had(self):
        self.percent = tokens.BADGE_BACKGROUND_OPACITY_DEFAULT_PCT
        self.assertAlmostEqual(self.badge.background_opacity(), 0.8)

    def test_it_applies_to_the_label_already_on_screen(self):
        self.badge.updateStatus('recording')
        before = background_alpha(self.badge)
        self.percent = 30
        self.assertLess(background_alpha(self.badge), before)         # no new label, no re-show

    def test_text_icon_and_waveform_stay_opaque(self):
        self.badge.updateStatus('recording')
        self.percent = 100
        solid = opaque_pixels(self.badge)
        self.percent = 10
        low = opaque_pixels(self.badge)
        self.assertGreater(low, 0, 'control: something is still fully opaque')
        # the fill is gone from the opaque count; what is left is the text + icon + wave
        self.assertLess(low, solid / 2)
        image = self.badge.grab().toImage()
        self.assertTrue(any(image.pixelColor(x, y).alpha() == 255 and image.pixelColor(x, y).red() > 240
                            and image.pixelColor(x, y).green() > 240
                            for x in range(image.width()) for y in range(image.height())),
                        'the white REC text is fully opaque over a 10 % fill')

    def test_every_status_follows_it(self):
        self.percent = 40
        for status in ('recording', 'transcribing', 'error'):
            self.badge.updateStatus(status)
            self.assertAlmostEqual(background_alpha(self.badge), 255 * 0.4, delta=2, msg=status)

    def test_a_value_that_is_not_one_to_one_hundred_never_makes_it_invisible(self):
        self.badge.updateStatus('recording')
        for bad in (0, -5, 101, None, 'x', True, 0.5 - 1):
            self.percent = bad
            self.assertAlmostEqual(self.badge.background_opacity(), 0.8, msg=repr(bad))

    def test_without_a_compositor_the_fill_stays_opaque(self):
        badge = RecIndicator(platform_name='xcb', compositor_probe=lambda: False,
                             opacity_source=lambda: 10)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        self.assertTrue(badge.masked)
        self.assertEqual(background_alpha(badge), 255)

    def test_the_default_reads_the_setting(self):
        from test_settings_widgets import patched_config
        from whisperwriter.utils import ConfigManager
        patched_config(self, **{PATH: 55})
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        self.assertAlmostEqual(badge.background_opacity(), 0.55)
        ConfigManager.set_config_value(30, 'misc', 'status_opacity')
        self.assertAlmostEqual(badge.background_opacity(), 0.30)

    def test_without_a_loaded_configuration_it_is_eighty(self):
        from whisperwriter.utils import ConfigManager
        with mock.patch.object(ConfigManager, '_instance', None):
            self.assertAlmostEqual(RecIndicator().background_opacity(), 0.8)

    def test_the_old_constant_is_gone(self):
        self.assertFalse(hasattr(tokens, 'BADGE_BACKGROUND_OPACITY'))
        self.assertFalse(hasattr(rec_indicator, 'BADGE_BACKGROUND_OPACITY'))


def on_screen(widget):
    """The window's own picture: only what the paints asked for so far put there. (`grab` paints
    everything anew and cannot see a part that was left as it was.)"""
    APP.processEvents()
    return QImage(widget.backingStore().paintDevice()).copy()


class AChangeWhileTheLabelIsUp(unittest.TestCase):
    """#356: the window holds what was painted last, so the whole of it is compared."""

    def setUp(self):
        self.percent = 80
        self.badge = RecIndicator(opacity_source=lambda: self.percent,
                                  cursor_source=lambda: QPoint(-9, -9))
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.transcript_box().hide)
        self.addCleanup(self.badge.hide)

    def show_still(self, status):
        self.badge.updateStatus(status)
        self.badge._level_timer.stop()          # the tests move it by hand
        self.badge.pulse.pause()

    def assert_painted_as_new(self, widget, before):
        after = on_screen(widget)
        widget.update()
        whole = on_screen(widget)
        self.assertNotEqual(whole, before, 'control: the new opacity looks different')
        self.assertEqual(after, whole)

    def test_a_label_at_rest_is_painted_anew(self):
        self.show_still('error')
        before = on_screen(self.badge)
        self.percent = 30
        self.badge._repaint_levels()
        self.assert_painted_as_new(self.badge, before)

    def test_so_is_all_of_one_whose_icon_breathes(self):
        self.show_still('recording')
        before = on_screen(self.badge)
        self.percent = 30
        self.badge.pulse.setCurrentTime(self.badge.pulse.duration() // 4)    # asks for the icon
        self.badge._repaint_levels()
        self.assert_painted_as_new(self.badge, before)

    def test_and_its_transcript_box(self):
        self.show_still('recording')
        self.badge.set_session_text('今天下午三點開會')
        box = self.badge.transcript_box()
        while box.advance_typing():     # by hand too: a character typed between two pictures is a difference
            pass
        self.assertEqual(box.shown_text(), '今天下午三點開會')
        before = on_screen(box)
        self.percent = 30
        self.badge._repaint_levels()
        self.assert_painted_as_new(box, before)

    def test_an_unchanged_setting_asks_for_no_paint(self):
        self.show_still('error')
        on_screen(self.badge)
        with mock.patch.object(self.badge, 'update') as asked:
            for _ in range(5):
                self.badge._repaint_levels()
        asked.assert_not_called()


class Preview(unittest.TestCase):
    def setUp(self):
        setting_actions._status_preview = None
        self.addCleanup(self.dispose_preview)
        self.window = env_window(self, LINUX, **{PATH: 80, 'misc.status_position': 'top'})
        self.setting = self.window.settings[PATH]
        self.button = self.setting.field.action_buttons[0]

    @staticmethod
    def dispose_preview():
        preview = setting_actions._status_preview
        if preview is not None:
            preview.hide()
            preview.indicator.deleteLater()
        setting_actions._status_preview = None

    def preview(self):
        return setting_actions._status_preview

    def test_the_model_declares_the_action_and_the_window_never_names_the_setting(self):
        self.assertEqual(config_models.Misc.model_fields['status_opacity'].json_schema_extra['action'],
                         'preview_status_opacity')
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            self.assertNotIn('status_opacity', f.read())

    def test_dragging_the_slider_shows_nothing(self):
        for value in (50, 20, 90):
            self.setting.widget.setValue(value)
            APP.processEvents()
        self.assertIsNone(self.preview())

    def test_the_click_shows_the_label_with_the_slider_value_not_the_saved_one(self):
        self.setting.widget.setValue(30)               # saved is 80, this is not applied
        self.button.click()
        badge = self.preview().indicator
        self.assertTrue(badge.isVisible())
        self.assertEqual(badge.text(), 'REC')
        self.assertAlmostEqual(badge.background_opacity(), 0.30)
        self.assertAlmostEqual(background_alpha(badge), 255 * 0.3, delta=2)

    def test_it_never_reads_the_saved_opacity(self):
        with mock.patch.object(RecIndicator, '_configured_opacity', side_effect=AssertionError):
            self.setting.widget.setValue(45)
            self.button.click()
            self.assertAlmostEqual(self.preview().indicator.background_opacity(), 0.45)

    def test_the_stored_value_is_not_touched(self):
        from whisperwriter.utils import ConfigManager
        self.setting.widget.setValue(10)
        self.button.click()
        self.assertEqual(ConfigManager.get_config_value('misc', 'status_opacity'), 80)
        self.assertEqual(self.setting.value(), 10)

    def test_it_sits_at_the_position_selected_now(self):
        self.window.settings['misc.status_position'].widget.set_value('bottom')
        self.button.click()
        self.assertEqual(self.preview().indicator.position(), 'bottom')

    def test_a_second_click_restarts_the_time_and_keeps_the_one_label_with_the_new_value(self):
        self.setting.widget.setValue(60)
        self.button.click()
        preview = self.preview()
        indicator = preview.indicator
        preview.timer.start(300)
        self.setting.widget.setValue(20)
        self.button.click()
        self.assertIs(self.preview(), preview)
        self.assertIs(preview.indicator, indicator)
        self.assertGreater(preview.timer.remainingTime(), 2500)
        self.assertAlmostEqual(indicator.background_opacity(), 0.20)

    def test_the_position_preview_shows_the_slider_value_too(self):
        self.setting.widget.setValue(35)
        self.window.settings['misc.status_position'].field.action_buttons[0].click()
        self.assertAlmostEqual(self.preview().indicator.background_opacity(), 0.35)

    def test_the_label_is_inert_like_the_real_one(self):
        from PySide6.QtCore import Qt
        self.button.click()
        flags = self.preview().indicator.windowFlags()
        self.assertTrue(flags & Qt.WindowTransparentForInput)
        self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus)

    def test_the_button_reads_preview_and_its_action_has_a_translated_tooltip(self):
        self.assertEqual(self.button.text(), '預覽')
        action = setting_actions.ACTIONS['preview_status_opacity']
        self.assertEqual(setting_actions.translate(action['context'], action['tooltip']),
                         '用目前選的不透明度顯示狀態視窗 3 秒')


if __name__ == '__main__':
    unittest.main()
