# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #60: the longest recording, `recording_options.max_duration`.

- the setting: an int in ms like min_duration (same number input), default 300 s, 0 = no limit
  (the window's 「不限」 toggle, `ui(unlimited=0)`), portable, applied live; a file without the
  key loads as before and gets the default;
- reaching it: press_to_toggle and hold_to_record (and the other single-take mode,
  voice_activity_detection) end the take there and transcribe it; continuous cuts the segment
  there (transcribed like any other) and keeps recording;
- the form: Silence duration alone in its row, Min and Max side by side (`ui(row=...)`); a set
  maximum must be longer than the minimum, otherwise both fields are in error and Apply / OK
  are disabled (config_models.conflicts, the loader's rule too).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_max_duration
"""
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import config_models  # noqa: E402
from rewrite_specs.test_result_thread_spec import (  # noqa: E402
    FRAME, SILENT, SPEECH, Base as TakeBase, frames,
)
import test_continuous_recording as cont  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']

RO = 'recording_options'
SILENCE, MIN, MAX = (f'{RO}.silence_duration', f'{RO}.min_duration', f'{RO}.max_duration')


class TheSetting(unittest.TestCase):
    def meta(self):
        return config_models.field_meta((RO, 'max_duration'))

    def test_an_int_in_ms_like_the_minimum(self):
        info = config_models.RecordingOptions.model_fields['max_duration']
        self.assertIs(info.annotation, int)
        self.assertEqual(info.default, 300000)
        entry = config_models.field_entry(info)
        self.assertEqual(entry['min'], 0)
        self.assertEqual(self.meta()['suffix'], config_models.field_meta((RO, 'min_duration'))['suffix'])

    def test_zero_is_no_limit_portable_and_live(self):
        meta = self.meta()
        self.assertEqual(meta['min_text'], 'No limit')
        self.assertNotIn('unlimited', meta)     # the same narrow input as Min duration
        self.assertEqual(meta['portability'], config_models.PORTABLE)
        self.assertEqual(meta['apply'], 'live')

    def test_an_old_file_without_the_key_loads_unchanged_and_gets_the_default(self):
        old = {RO: {'min_duration': 100, 'silence_duration': 900}}
        self.assertEqual(config_models.problems(old), [])
        section = config_models.RecordingOptions.model_validate(old[RO])
        self.assertEqual(section.max_duration, 300000)
        self.assertEqual(section.min_duration, 100)

    def test_zero_is_valid_and_no_conflict(self):
        config = {RO: {'min_duration': 5000, 'max_duration': 0}}
        self.assertEqual(config_models.problems(config), [])

    def test_a_maximum_not_longer_than_the_minimum_is_an_error_on_both(self):
        for maximum in (100, 50):
            config = {RO: {'min_duration': 100, 'max_duration': maximum}}
            paths = sorted(path for path, _message in config_models.problems(config))
            self.assertEqual(paths, [MAX, MIN], maximum)
        self.assertEqual(config_models.problems({RO: {'min_duration': 100, 'max_duration': 101}}),
                         [])


class SingleTake(TakeBase):
    """The single-take modes: the take ends at the maximum and is transcribed."""

    def run_mode(self, mode, script, max_ms):
        self.cm.config[RO]['recording_mode'] = mode
        self.cm.config[RO]['max_duration'] = max_ms
        t = self.make()
        # nothing else ends the take: running out of script means the cap never did
        self.run_with(t, script, on_exhausted=lambda: self.fail(f'{mode}: no cap'))
        return t

    def test_toggle_and_hold_end_at_the_maximum_and_transcribe(self):
        for mode in ('press_to_toggle', 'hold_to_record'):
            with self.subTest(mode=mode):
                self.transcribe_calls.clear()
                self.statuses = []
                t = self.run_mode(mode, frames(SPEECH, 40), max_ms=300)     # 10 frames
                self.assertEqual(self.recorded().size, 10 * FRAME)
                self.assertEqual(self.results, ['TEXT'])
                self.assertEqual(self.statuses, ['recording', 'transcribing', 'idle'])
                self.assertIn('Maximum duration reached.', self.console)
                self.assertFalse(t.is_recording)

    def test_auto_stop_ends_at_the_maximum_when_nobody_pauses(self):
        self.run_mode('voice_activity_detection', frames(SPEECH, 40), max_ms=600)
        self.assertEqual(self.recorded().size, 20 * FRAME)

    def test_zero_is_no_limit(self):
        self.cm.config[RO]['recording_mode'] = 'press_to_toggle'
        self.cm.config[RO]['max_duration'] = 0
        t = self.make()
        self.run_with(t, frames(SPEECH, 50))           # ends when the script runs out (the key)
        self.assertEqual(self.recorded().size, 50 * FRAME)
        self.assertNotIn('Maximum duration reached.', self.console)

    def test_the_default_does_not_cut_a_short_take(self):
        self.cm.config[RO]['recording_mode'] = 'press_to_toggle'
        t = self.make()
        self.run_with(t, frames(SPEECH, 50))
        self.assertEqual(self.recorded().size, 50 * FRAME)


class Continuous(cont.Base):
    """Continuous: the maximum cuts the segment, recording goes on."""

    def test_a_long_segment_is_cut_at_the_maximum_and_recording_goes_on(self):
        self.cm.config[RO]['max_duration'] = 300          # 10 frames
        s = cont.Stream()
        first = s.speech(10)                              # cut here: nobody paused
        second = s.speech(4) + s.silence(cont.SILENCE_FRAMES + 1)    # ends at a pause
        recorder = self.start(first + second)
        cont.wait_until(lambda: recorder.segments_cut == 2, 'two segments')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.results, [f'T{cont.key(first)}', f'T{cont.key(second)}'])
        audio = [call[0] for call in self.transcriber.calls]
        self.assertEqual(audio[0].size, 10 * cont.FRAME)
        self.assertEqual(int(audio[1][0]), cont.key(second))    # nothing lost between them

    def test_a_silent_stretch_reaching_the_maximum_is_dropped_not_transcribed(self):
        self.cm.config[RO]['max_duration'] = 300
        s = cont.Stream()
        quiet = s.silence(10)
        then = s.segment()
        recorder = self.start(quiet + then)
        cont.wait_until(lambda: recorder.segments_cut == 1, 'one segment')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.results, [f'T{cont.key(then)}'])

    def test_zero_never_cuts(self):
        self.cm.config[RO]['max_duration'] = 0
        s = cont.Stream()
        long_one = s.segment(speech=60)
        recorder = self.start(long_one)
        cont.wait_until(lambda: recorder.segments_cut == 1, 'one segment')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.transcriber.calls[0][0].size, len(long_one) * cont.FRAME)


class TheForm(unittest.TestCase):
    def shown(self, **overrides):
        themed(self)
        w = env_window(self, LINUX, **overrides)
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index(RO))
        APP.processEvents()
        return w

    def test_silence_alone_min_and_max_side_by_side(self):
        w = self.shown()
        silence, low, high = (w.settings[p].field for p in (SILENCE, MIN, MAX))
        self.assertIs(low.parentWidget(), high.parentWidget())
        self.assertIsNot(silence.parentWidget(), low.parentWidget())
        self.assertEqual([row.fields for row in w.rows], [[low, high]])
        y = lambda f: f.mapTo(w, f.rect().topLeft()).y()   # noqa: E731
        x = lambda f: f.mapTo(w, f.rect().topLeft()).x()   # noqa: E731
        self.assertEqual(y(low), y(high))
        self.assertLess(x(low), x(high))
        self.assertLess(y(silence), y(low))
        names = [name for kind, name in tab_order(w, RO) if kind == 'field']
        self.assertEqual(names[names.index(SILENCE):names.index(SILENCE) + 3], [SILENCE, MIN, MAX])

    def test_the_maximum_is_the_same_input_as_the_minimum_and_reads_no_limit_at_zero(self):
        w = self.shown(**{'recording_options.max_duration': 0})
        setting, low = w.settings[MAX], w.settings[MIN]
        self.assertIs(type(setting.widget), type(low.widget))
        self.assertIsNone(setting.unlimited_toggle)
        self.assertEqual(setting.spin.minimum(), 0)
        self.assertEqual(setting.value(), 0)
        from ui import settings_window as sw
        self.assertEqual(setting.spin.text(), sw.setting_text(MAX, 'No limit'))
        self.assertIsNone(setting.validate())
        setting.spin.setValue(30000)
        self.assertEqual(setting.value(), 30000)
        self.assertIn('30000', setting.spin.text())

    def test_at_the_minimum_window_width_min_and_max_stay_side_by_side(self):
        w = self.shown()
        w.resize(w.minimumSize())
        APP.processEvents()
        low, high = w.settings[MIN].field, w.settings[MAX].field
        self.assertTrue(low.parentWidget().side_by_side())
        self.assertEqual(low.mapTo(w, low.rect().topLeft()).y(),
                         high.mapTo(w, high.rect().topLeft()).y())

    def test_a_maximum_not_above_the_minimum_marks_both_and_blocks_saving(self):
        w = self.shown()
        low, high = w.settings[MIN], w.settings[MAX]
        low.spin.setValue(5000)
        high.spin.setValue(5000)
        APP.processEvents()
        self.assertTrue(low.field.error())
        self.assertTrue(high.field.error())
        self.assertFalse(w.ok_button.isEnabled())
        # the messages are short enough that the pair stays side by side (no jump)
        self.assertTrue(low.field.parentWidget().side_by_side())
        self.assertFalse(w.apply_button.isEnabled())
        high.spin.setValue(6000)
        APP.processEvents()
        self.assertEqual((low.field.error(), high.field.error()), ('', ''))
        self.assertTrue(w.ok_button.isEnabled())

    def test_no_limit_lifts_the_rule(self):
        w = self.shown()
        low, high = w.settings[MIN], w.settings[MAX]
        low.spin.setValue(9000)
        high.spin.setValue(1000)
        APP.processEvents()
        self.assertTrue(high.field.error())
        high.spin.setValue(0)
        APP.processEvents()
        self.assertEqual((low.field.error(), high.field.error()), ('', ''))


if __name__ == '__main__':
    unittest.main()
