# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #34: a 「預覽」 button after the status window position's button group. Pressing it shows the
floating label in its recording look at the position selected NOW (applied or not) for 3 s and
then hides it. Changing the selection never shows it, and the stored value is never touched.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_status_preview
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
from wait_support import wait_for  # noqa: E402

_TODAY = []


def setUpModule():  # noqa: N802
    """The preview asserts the normal `record` icon: pin the date outside the Dec 20-30
    Christmas icons (#82), and the label's size to the reference one (#253)."""
    import datetime
    from label_scale_support import reference_label_size
    reference_label_size()
    from whisperwriter import seasonal
    patcher = mock.patch.object(seasonal, 'today', lambda: datetime.date(2026, 6, 15))
    patcher.start()
    _TODAY.append(patcher)


def tearDownModule():  # noqa: N802
    while _TODAY:
        _TODAY.pop().stop()


zh_tw_module(globals())

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from whisperwriter.ui import preview_wave, rec_indicator, setting_actions  # noqa: E402
from whisperwriter.ui.preview_wave import speech_like_levels  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import top_level_widgets  # noqa: E402

PATH = 'misc.status_position'
LINUX = ENVIRONMENTS['linux (all tools)']


def within(field, widget):
    """The widget's rectangle in the field's own coordinates."""
    return QRect(widget.mapTo(field, QPoint(0, 0)), widget.size())


def wait_until(condition):
    """True when `condition` came true within wait_support.LIMIT_S (the shared wait; it had a
    2 s limit, and a stall of the process counts against such a limit)."""
    return wait_for(condition, step_ms=5)


class Preview(unittest.TestCase):
    def setUp(self):
        setting_actions._status_preview = None
        self.addCleanup(self.dispose_preview)
        self.window = env_window(self, LINUX, **{PATH: 'top'})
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

    # the button ----------------------------------------------------------------------------
    def test_the_model_declares_the_action_and_the_window_never_names_the_setting(self):
        meta = config_models.Misc.model_fields['status_position'].json_schema_extra
        self.assertEqual(meta['action'], 'preview_status_position')
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            self.assertNotIn('status_position', f.read())

    def test_one_preview_button_follows_the_dropdown(self):
        self.assertEqual(self.setting.kind, 'dropdown')              # #254: five options
        self.assertEqual(len(self.setting.field.action_buttons), 1)
        self.assertEqual(self.button.text(), '預覽')                 # not 「試聽」
        self.assertIsNotNone(self.button.icon_rect())                # Phosphor `eye`
        self.assertTrue(self.setting.field.isAncestorOf(self.button))     # in the field's row

    def test_the_sound_preview_keeps_its_own_word(self):
        sound = self.window.settings['misc.noise_on_completion'].field.action_buttons[0]
        self.assertEqual(sound.text(), '試聽')
        self.assertEqual(setting_actions.translate('setting_actions', 'Preview'), '試聽')

    def test_it_is_greyed_with_the_setting_while_the_status_window_is_off(self):
        w = env_window(self, LINUX, **{'misc.status_indicator': False})
        field = w.settings[PATH].field
        self.assertFalse(field.action_buttons[0].isEnabled())

    def test_the_button_follows_the_dropdown_in_a_wide_window(self):
        from test_settings_conformance import themed
        themed(self)
        w = env_window(self, LINUX)
        w.resize(w.width() + 400, w.height())
        w.show()
        self.addCleanup(w.hide)
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        APP.processEvents()
        setting = w.settings[PATH]
        group, button = within(setting.field, setting.widget), within(
            setting.field, setting.field.action_buttons[0])
        self.assertLess(group.right(), button.left())                  # right of the group ...
        self.assertLess(button.top(), group.bottom())                  # ... in the same row

    def test_at_the_minimum_width_the_button_wraps_under_the_group_when_it_does_not_fit(self):
        # #56: the control and the buttons beside it share one row while they fit; otherwise the
        # buttons go on a line of their own under it, left-aligned, and are never clipped. At the
        # minimum width, with the dropdown and #254's 「調整位置」: both languages wrap since the
        # button is a labeled icon one, about 20 px wider (#450; before it only English did). The
        # same row in a wider window: test_the_button_follows_the_dropdown_in_a_wide_window.
        from i18n_support import use_language
        from test_settings_conformance import minimum_control_width, themed
        themed(self)
        self.addCleanup(use_language, 'zh_TW')      # this module runs under zh_TW (zh_tw_module)
        wrapped = {}
        for language in ('en', 'zh_TW'):
            use_language(language)
            w = env_window(self, LINUX)
            minimum_control_width(self, w)
            w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
            APP.processEvents()
            setting = w.settings[PATH]
            self.assertEqual(setting.kind, 'dropdown', language)
            field = setting.field
            group, button = within(field, setting.widget), within(field, field.action_buttons[0])
            self.assertGreaterEqual(group.width(), setting.widget.sizeHint().width(), language)
            self.assertGreaterEqual(button.width(), field.action_buttons[0].sizeHint().width(),
                                    language)
            self.assertGreaterEqual(button.left(), 0, language)
            self.assertLessEqual(button.right(), field.width(), language)    # never clipped
            wrapped[language] = button.top() >= group.bottom()
            if wrapped[language]:
                self.assertEqual(button.left(), group.left(), language)      # left-aligned under it
            else:
                self.assertLess(group.right(), button.left(), language)
        self.assertEqual(wrapped, {'en': True, 'zh_TW': True})

    # nothing happens without a click -------------------------------------------------------
    def test_changing_the_selection_alone_shows_nothing(self):
        for position in ('bottom', 'left', 'right', 'top'):
            self.setting.widget.set_value(position)
            APP.processEvents()
        self.assertIsNone(self.preview(), 'no label was even made')

    # the click -----------------------------------------------------------------------------
    def test_the_click_shows_the_recording_label_at_the_selected_unapplied_position(self):
        self.setting.widget.set_value('left')           # saved is 'top', this is not applied
        self.button.click()
        indicator = self.preview().indicator
        self.assertTrue(indicator.isVisible())
        self.assertEqual(indicator.icon_name(), 'record')
        self.assertEqual(indicator.text(), 'REC')
        self.assertEqual(indicator.position(), 'left')
        screen = APP.primaryScreen().availableGeometry()
        self.assertEqual(indicator.geometry().left(), screen.left() + round(
            rec_indicator.BADGE_MARGIN_EM * rec_indicator.QFontInfo(APP.font()).pixelSize()))

    def test_the_stored_value_is_not_touched(self):
        from whisperwriter.utils import ConfigManager
        self.setting.widget.set_value('bottom')
        self.button.click()
        self.assertEqual(ConfigManager.get_config_value('misc', 'status_position'), 'top')
        self.assertEqual(self.setting.value(), 'bottom')      # the selection stays as it was

    def test_it_hides_by_itself_and_the_duration_is_three_seconds(self):
        self.assertEqual(setting_actions.STATUS_PREVIEW_MS, 3000)
        self.button.click()
        preview = self.preview()
        self.assertEqual(preview.duration_ms, 3000)
        self.assertTrue(preview.timer.isActive())
        self.assertEqual(preview.timer.interval(), 3000)
        self.assertGreater(preview.timer.remainingTime(), 2500)
        preview.duration_ms = 40            # the real wait is not worth 3 s of a test run
        self.button.click()
        self.assertTrue(preview.indicator.isVisible())
        self.assertTrue(wait_until(lambda: not preview.indicator.isVisible()))

    def test_a_second_click_restarts_the_time_and_moves_the_one_label(self):
        self.setting.widget.set_value('top')
        self.button.click()
        preview = self.preview()
        indicator = preview.indicator
        first = indicator.geometry()
        preview.timer.start(300)                       # most of the time is gone
        self.setting.widget.set_value('bottom')
        self.button.click()
        self.assertIs(self.preview(), preview)
        self.assertIs(preview.indicator, indicator)    # no second indicator
        self.assertGreater(preview.timer.remainingTime(), 2500)       # restarted, not resumed
        self.assertNotEqual(indicator.geometry().y(), first.y())      # at the new position
        self.assertEqual([w for w in top_level_widgets(APP) if isinstance(w, RecIndicator)
                          and w.isVisible()], [indicator])

    def test_it_never_reads_the_saved_position(self):
        with mock.patch.object(RecIndicator, '_configured_position', side_effect=AssertionError):
            self.setting.widget.set_value('right')
            self.button.click()
            self.assertEqual(self.preview().indicator.position(), 'right')

    def test_the_preview_label_is_inert_like_the_real_one(self):
        from PySide6.QtCore import Qt
        self.button.click()
        indicator = self.preview().indicator
        self.assertTrue(indicator.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(indicator.windowFlags() & Qt.WindowDoesNotAcceptFocus)

    # the simulated speech while it shows (#45) ----------------------------------------------
    def test_the_click_fills_the_whole_buffer_with_the_simulated_speech(self):
        self.button.click()          # no event loop: the fill happens inside the click
        expected = speech_like_levels(rec_indicator.WAVE_PEAKS, setting_actions.PREVIEW_WAVE_SEED,
                                      rec_indicator.WAVE_PEAK_MS / 1000)
        self.assertEqual(self.preview().indicator.levels(), expected)
        self.assertGreater(max(expected), 0.3, 'control: the buffer is not silent')

    def test_one_level_per_block_moves_the_wave_on_in_order(self):
        block = rec_indicator.WAVE_PEAK_MS / 1000
        full = speech_like_levels(rec_indicator.WAVE_PEAKS + 400, setting_actions.PREVIEW_WAVE_SEED, block)
        self.button.click()
        preview = self.preview()
        self.assertTrue(preview.wave_timer.isActive())
        self.assertEqual(preview.wave_timer.interval(), rec_indicator.WAVE_PEAK_MS)
        self.assertTrue(wait_until(
            lambda: preview.indicator.levels() != full[:rec_indicator.WAVE_PEAKS]))
        shown = preview.indicator.levels()
        starts = [k for k in range(1, 401) if full[k:k + rec_indicator.WAVE_PEAKS] == shown]
        self.assertEqual(len(starts), 1, 'the buffer is one window of the simulated wave')

    def test_a_second_click_starts_the_wave_again_from_its_first_level(self):
        expected = speech_like_levels(rec_indicator.WAVE_PEAKS, setting_actions.PREVIEW_WAVE_SEED,
                                      rec_indicator.WAVE_PEAK_MS / 1000)
        self.button.click()
        preview = self.preview()
        self.assertTrue(wait_until(lambda: preview.indicator.levels() != expected))
        self.button.click()
        self.assertIs(self.preview(), preview)
        self.assertEqual(preview.indicator.levels(), expected)
        self.assertTrue(preview.wave_timer.isActive())

    def test_the_wave_stops_with_the_preview(self):
        from PySide6.QtTest import QTest
        self.button.click()
        preview = self.preview()
        self.assertTrue(preview.wave_timer.isActive())
        # The positive control of the absence asserted below: the wave DOES move while it runs.
        running = preview.indicator.levels()
        self.assertTrue(wait_until(lambda: preview.indicator.levels() != running),
                        'control: the wave moves while the preview runs')
        preview.duration_ms = 40                    # the end of the preview, not 3 s from now
        self.button.click()
        self.assertTrue(wait_until(lambda: not preview.indicator.isVisible()))
        self.assertFalse(preview.timer.isActive())
        self.assertFalse(preview.wave_timer.isActive())
        frozen = preview.indicator.levels()
        QTest.qWait(150)            # five ticks of the 30 ms wave timer: an absence, see the control above
        self.assertEqual(preview.indicator.levels(), frozen)


class SpeechWave(unittest.TestCase):
    """The simulated waveform on its own (ui/preview_wave.py, #45)."""

    def test_levels_stay_between_zero_and_one(self):
        for seed in (0, 1, 2, 12345):
            levels = speech_like_levels(3000, seed=seed)
            self.assertTrue(all(0.0 <= v <= 1.0 for v in levels), seed)

    def test_each_three_seconds_hold_speech_and_a_pause(self):
        # the label shows 3 s = WAVE_PEAKS blocks of 30 ms
        for seed in (0, 1, 2):
            levels = speech_like_levels(rec_indicator.WAVE_PEAKS, seed=seed)
            self.assertGreater(max(levels), 0.3, seed)          # control: it is not silence
            longest = run = 0
            for v in levels:
                run = run + 1 if v < 0.1 else 0
                longest = max(longest, run)
            self.assertGreaterEqual(longest, 8, seed)

    def test_the_same_seed_gives_the_same_wave_and_another_seed_another(self):
        self.assertEqual(speech_like_levels(300, seed=7), speech_like_levels(300, seed=7))
        self.assertNotEqual(speech_like_levels(300, seed=7), speech_like_levels(300, seed=8))

    def test_the_block_is_the_recorders_30_ms(self):
        self.assertAlmostEqual(rec_indicator.WAVE_PEAK_MS / 1000, preview_wave.DEFAULT_BLOCK_S)
        self.assertEqual(len(speech_like_levels(42)), 42)


class RealPathIsUntouched(unittest.TestCase):
    """The simulated wave is the preview's alone: the recorder's real path never refers to it."""

    def test_only_the_generator_and_the_preview_refer_to_it(self):
        src = os.path.join(REPO, 'src', 'whisperwriter')
        referring = []
        for root, _dirs, files in os.walk(src):
            for name in files:
                if not name.endswith('.py'):
                    continue
                full = os.path.join(root, name)
                with open(full, encoding='utf-8') as f:
                    text = f.read()
                if 'preview_wave' in text or 'speech_like' in text:
                    referring.append(os.path.relpath(full, src))
        self.assertEqual(sorted(referring), [os.path.join('ui', 'label_sample.py'),      # (#254)
                                             os.path.join('ui', 'preview_wave.py'),
                                             os.path.join('ui', 'setting_actions.py'),
                                             os.path.join('ui', 'style_cards.py')])     # (#255)

    def test_main_and_the_recorder_keep_their_real_path(self):
        src = os.path.join(REPO, 'src', 'whisperwriter')
        with open(os.path.join(src, 'main.py'), encoding='utf-8') as f:
            main = f.read()
        with open(os.path.join(src, 'result_thread.py'), encoding='utf-8') as f:
            recorder = f.read()
        for text in (main, recorder):
            self.assertNotIn('preview_wave', text)
            self.assertNotIn('speech_like', text)
        self.assertIn('push_level', main, 'control: the real peaks still reach the label')
        self.assertIn('levelSignal', recorder, 'control: the recorder still emits its peaks')


if __name__ == '__main__':
    unittest.main()
