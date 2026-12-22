# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The transcription progress bar's source side (0.3.0): src/whisperwriter/transcribe_progress.py,
its use in transcription.transcribe_local, the whisper.cpp server's `-pp` lines, and the
ResultThread signal. The label that draws the value is tests/test_rec_indicator_progress.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcribe_progress

Synthetic only: no model, no network, fake clocks, the fake whisper-server of tests/.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import time
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import transcribe_progress as tp  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

SAMPLE_RATE = 16000


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def wait_for(predicate, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class WhenABarShows(unittest.TestCase):
    def test_a_take_of_one_window_or_less_shows_no_bar(self):
        for seconds in (0.1, 5, 29.99, 30, 30.0):
            self.assertFalse(tp.shows_progress(seconds), seconds)

    def test_a_longer_take_shows_one(self):
        for seconds in (30.01, 31, 60, 600):
            self.assertTrue(tp.shows_progress(seconds), seconds)

    def test_an_unknown_length_shows_none(self):
        for seconds in (None, '45', True, float('nan')):
            self.assertFalse(tp.shows_progress(seconds), seconds)

    def test_a_short_take_emits_nothing_and_starts_no_thread(self):
        emitted, before = [], threading.active_count()
        with tp.Progress(30.0, emitted.append) as progress:
            progress.start('ctranslate2')
            progress.report(0.5)
            progress.report_position(10)
            self.assertEqual(threading.active_count(), before)
        self.assertEqual(emitted, [])
        self.assertFalse(progress.active)


class Estimate(unittest.TestCase):
    def test_it_is_linear_up_to_the_cap_and_held_there(self):
        self.assertEqual(tp.estimate_fraction(0, 10), 0.0)
        self.assertAlmostEqual(tp.estimate_fraction(5, 10), tp.ESTIMATE_CAP / 2)
        self.assertEqual(tp.estimate_fraction(10, 10), tp.ESTIMATE_CAP)
        self.assertEqual(tp.estimate_fraction(10_000, 10), tp.ESTIMATE_CAP)
        self.assertEqual(tp.ESTIMATE_CAP, 0.95)

    def test_it_never_goes_backwards(self):
        values = [tp.estimate_fraction(t / 10, 7.3) for t in range(0, 200)]
        self.assertEqual(values, sorted(values))
        self.assertLessEqual(max(values), 0.95)

    def test_a_negative_elapsed_or_an_unknown_speed_is_safe(self):
        self.assertEqual(tp.estimate_fraction(-3, 10), 0.0)
        self.assertEqual(tp.estimate_fraction(3, 0), tp.ESTIMATE_CAP)

    def test_the_expected_time_is_the_window_time_scaled_by_the_length_in_windows(self):
        self.assertEqual(tp.expected_seconds(6.0, 60), 12.0)
        self.assertEqual(tp.expected_seconds(6.0, 45), 9.0)


class RememberedSpeed(unittest.TestCase):
    def test_an_engine_not_measured_yet_uses_the_default(self):
        store = tp.SpeedStore()
        self.assertEqual(store.window_seconds('api'), tp.DEFAULT_WINDOW_S)
        self.assertFalse(store.known('api'))

    def test_a_finished_transcription_is_remembered_per_window_per_engine(self):
        store = tp.SpeedStore()
        store.record('whispercpp', 12.0, 60.0)             # two windows: 6 s each
        store.record('ctranslate2', 2.0, 5.0)              # a 5 s clip still costs one window
        self.assertEqual(store.window_seconds('whispercpp'), 6.0)
        self.assertEqual(store.window_seconds('ctranslate2'), 2.0)
        self.assertEqual(store.window_seconds('api'), tp.DEFAULT_WINDOW_S)

    def test_a_new_measurement_is_blended_into_the_old_one(self):
        store = tp.SpeedStore()
        store.record('api', 4.0, 30.0)
        store.record('api', 8.0, 30.0)
        self.assertEqual(store.window_seconds('api'),
                         tp.SPEED_WEIGHT * 8.0 + (1 - tp.SPEED_WEIGHT) * 4.0)

    def test_nonsense_is_ignored(self):
        store = tp.SpeedStore()
        for args in (('api', -1, 30), ('api', 0, 30), ('api', 5, None), ('', 5, 30), (None, 5, 30)):
            store.record(*args)
        self.assertFalse(store.known('api'))
        self.assertEqual(store.window_seconds('api'), tp.DEFAULT_WINDOW_S)


class OneLongTranscription(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.speeds = tp.SpeedStore()
        self.speeds.record('api', 3.0, 30.0)               # 3 s a window
        self.emitted = []
        self.lock = threading.Lock()

    def emit(self, value):
        with self.lock:
            self.emitted.append(value)

    def progress(self, seconds=60.0):
        return tp.Progress(seconds, self.emit, clock=self.clock, speeds=self.speeds, tick_s=0.005)

    def numbers(self):
        with self.lock:
            return [v for v in self.emitted if v is not None]

    def test_the_estimate_walks_forward_and_stops_at_95_until_the_text_is_there(self):
        with self.progress() as progress:                  # 60 s = two windows = 6 s expected
            progress.start('api')
            self.assertEqual(progress.estimate(), 0.0)
            self.clock.now += 3.0
            self.assertAlmostEqual(progress.estimate(), 0.475)
            self.assertTrue(wait_for(lambda: any(abs(v - 0.475) < 1e-9 for v in self.numbers())))
            self.clock.now += 1000.0                       # slower than ever expected
            self.assertTrue(wait_for(lambda: tp.ESTIMATE_CAP in self.numbers()))
            time.sleep(0.05)
            self.assertEqual(max(self.numbers()), 0.95)    # held, never 100 % before it is done
            with self.lock:
                self.assertIsNot(self.emitted[-1], None, 'the bar stays until the work ends')
        self.assertIsNone(self.emitted[-1])                # and goes when it does

    def test_the_values_never_go_back(self):
        with self.progress() as progress:
            progress.start('api')
            for _ in range(6):
                self.clock.now += 0.7
                time.sleep(0.02)
        numbers = self.numbers()
        self.assertEqual(numbers, sorted(numbers))

    def test_a_real_report_takes_over_and_the_estimate_stops_driving(self):
        with self.progress() as progress:
            progress.start('api')
            progress.report(0.30)
            self.clock.now += 1000.0                       # the estimate would be at its cap
            time.sleep(0.05)
            self.assertEqual(max(self.numbers()), 0.30)
            progress.report(0.60)
            progress.report(0.45)                          # a lower one never moves the bar back
        self.assertEqual(self.numbers()[-1], 0.60)

    def test_a_position_is_a_share_of_the_recording(self):
        with self.progress(80.0) as progress:
            progress.start('api')
            progress.report_position(20.0)
            progress.report_position(40.0)
        self.assertEqual([v for v in self.numbers() if v][-2:], [0.25, 0.5])

    def test_a_real_value_over_1_or_below_0_is_clamped(self):
        with self.progress() as progress:
            progress.start('api')
            progress.report(1.7)
        self.assertEqual(max(self.numbers()), 1.0)

    def test_a_good_run_teaches_the_next_estimate_and_a_failed_one_does_not(self):
        with self.progress(60.0) as progress:
            progress.start('api')
            self.clock.now += 20.0                         # 20 s for two windows: 10 s each
        self.assertEqual(self.speeds.window_seconds('api'),
                         tp.SPEED_WEIGHT * 10.0 + (1 - tp.SPEED_WEIGHT) * 3.0)
        remembered = self.speeds.window_seconds('api')
        with self.assertRaises(RuntimeError):
            with self.progress(60.0) as progress:
                progress.start('api')
                self.clock.now += 500.0
                raise RuntimeError('engine failed')
        self.assertEqual(self.speeds.window_seconds('api'), remembered)
        self.assertIsNone(self.emitted[-1], 'the bar goes away on an error too')

    def test_no_ticker_thread_is_left_behind(self):
        before = threading.active_count()
        with self.progress() as progress:
            progress.start('api')
            self.assertGreater(threading.active_count(), before)
        self.assertEqual(threading.active_count(), before)

    def test_the_thread_that_transcribes_finds_it_and_others_do_not(self):
        seen = []
        with self.progress() as progress:
            self.assertIs(tp.current(), progress)
            worker = threading.Thread(target=lambda: seen.append(tp.current()))
            worker.start()
            worker.join()
        self.assertEqual(seen, [None])
        self.assertIsNone(tp.current())


class FakeSegment:
    def __init__(self, text, end):
        self.text, self.end = text, end


def fake_model(segments):
    class Model:
        def transcribe(self, **kwargs):
            return iter(segments), SimpleNamespace(language='zh')
    return Model()


class LocalFasterWhisper(unittest.TestCase):
    """transcribe_local reports each segment as it arrives instead of joining them at the end."""

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print', lambda m: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.audio = np.zeros(60 * SAMPLE_RATE, dtype=np.int16)      # a 60 s take
        self.emitted = []

    def test_every_segment_reports_its_end_as_a_share_of_the_take(self):
        segments = [FakeSegment(' 一', 12.0), FakeSegment('二', 30.0), FakeSegment('三', 45.0),
                    FakeSegment('四', 59.4)]
        with tp.Progress(60.0, self.emitted.append, speeds=tp.SpeedStore()) as progress:
            progress.start('ctranslate2')
            text = tr.transcribe_local(self.audio, fake_model(segments))
        self.assertEqual(text, ' 一二三四')                 # the text is what it always was
        shares = [v for v in self.emitted if v]
        self.assertEqual(shares[-4:], [0.2, 0.5, 0.75, 0.99])
        self.assertEqual(shares, sorted(shares), 'monotonic')

    def test_progress_arrives_while_the_decoder_is_still_running(self):
        """Each report happens when its segment is yielded, not after all of them."""
        timeline = []

        def decoder():
            for end in (10.0, 20.0, 40.0):
                timeline.append(('decoded', end))
                yield FakeSegment('x', end)
            timeline.append(('decoded', 'last'))

        class Model:
            def transcribe(self, **kwargs):
                return decoder(), None

        with tp.Progress(60.0, lambda v: timeline.append(('shown', v)),
                         speeds=tp.SpeedStore()) as progress:
            progress.start('ctranslate2')
            tr.transcribe_local(self.audio, Model())
        marks = [m for m in timeline if m[0] == 'decoded' or (m[0] == 'shown' and m[1])]
        first_shown = next(i for i, m in enumerate(marks) if m[0] == 'shown')
        self.assertEqual(marks[first_shown - 1], ('decoded', 10.0))
        self.assertLess(first_shown, marks.index(('decoded', 'last')))

    def test_a_short_take_does_not_touch_the_segments_ends(self):
        segments = [SimpleNamespace(text=' 你好')]               # no .end at all: never read
        audio = np.zeros(5 * SAMPLE_RATE, dtype=np.int16)
        with tp.Progress(5.0, self.emitted.append):
            self.assertEqual(tr.transcribe_local(audio, fake_model(segments)), ' 你好')
        self.assertEqual(self.emitted, [])

    def test_without_a_bound_progress_the_segments_are_just_joined(self):
        segments = [SimpleNamespace(text=' 你好'), SimpleNamespace(text='，世界')]
        self.assertEqual(tr.transcribe_local(self.audio, fake_model(segments)), ' 你好，世界')


class EngineKey(unittest.TestCase):
    def test_api_and_the_two_local_engines_are_told_apart(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        with mock.patch.object(ConfigManager, '_instance', cm):
            mo = cm.config['model_options']
            mo['use_api'] = True
            self.assertEqual(tr.engine_key(), 'api')
            mo['use_api'] = False
            mo['local']['backend'] = 'whispercpp'
            self.assertEqual(tr.engine_key(), 'whispercpp')
            mo['local']['backend'] = 'ctranslate2'
            self.assertEqual(tr.engine_key(), 'ctranslate2')


class WhisperServerLines(unittest.TestCase):
    """Measured with whisper-server v1.9.6 started with -pp on a 77 s recording: it prints
    `whisper_print_progress_callback: progress =  28%` once per decoding window."""

    def test_the_server_is_started_with_print_progress(self):
        opts = wcpp.parse_options({'whispercpp': {'server_path': '/s', 'model_path': '/m'},
                                   'local': {}, 'common': {'language': 'zh'}})
        self.assertIn('-pp', wcpp.build_server_command(opts, 1234))

    def test_the_line_format_the_real_server_prints_is_matched(self):
        for line, percent in (('whisper_print_progress_callback: progress =  28%', 28),
                              ('whisper_print_progress_callback: progress = 100%', 100),
                              ('whisper_print_progress_callback: progress =   5%', 5)):
            self.assertEqual(int(wcpp._PROGRESS_LINE.search(line).group(1)), percent)
        self.assertIsNone(wcpp._PROGRESS_LINE.search('whisper_model_load: ftype = 7'))
        self.assertIsNone(wcpp._PROGRESS_LINE.search('progress = 28%'))


class WhisperServerEndToEnd(unittest.TestCase):
    """Through the fake whisper-server process: its stderr lines reach the bar, per request."""

    @classmethod
    def setUpClass(cls):
        import test_whispercpp_backend as helpers
        cls.helpers = helpers

    def case(self):
        helpers = self.helpers

        class Case(helpers.FakeServerCase):
            def runTest(self):
                pass
        case = Case()
        case.setUp()
        self.addCleanup(case.tearDown)
        self.addCleanup(case.tmp.cleanup)
        return case

    def test_the_server_progress_lines_become_the_bars_values_for_that_request_only(self):
        case = self.case()
        backend = case.backend(progress=[28, 56, 71, 100], progress_gap_s=0.05)
        audio = np.zeros(60 * SAMPLE_RATE, dtype=np.int16)
        emitted = []
        with tp.Progress(60.0, emitted.append, speeds=tp.SpeedStore()) as progress:
            progress.start('whispercpp')
            backend.transcribe(audio)
        self.assertEqual([v for v in emitted if v][-4:], [0.28, 0.56, 0.71, 1.0])
        self.assertIsNone(backend.server.progress_hook, 'the hook is for one request')
        # a request with no bar bound reports nowhere, and the lines are not log material
        backend.transcribe(audio)
        self.assertNotIn('progress =', case.server_log_text())

    def test_a_short_take_does_not_listen(self):
        case = self.case()
        backend = case.backend(progress=[50, 100])
        emitted = []
        with tp.Progress(10.0, emitted.append):
            backend.transcribe(np.zeros(10 * SAMPLE_RATE, dtype=np.int16))
        self.assertEqual(emitted, [])


class ResultThreadSignal(unittest.TestCase):
    """The recorder's signal carries the bar's numbers, and nothing at all for a short take."""

    def run_take(self, seconds, fail=False):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from whisperwriter import result_thread
        # a QApplication, never a QCoreApplication: the process keeps whichever is made first,
        # and every widget test that runs later in the same shard needs the QApplication
        QApplication.instance() or QApplication([])
        thread = result_thread.ResultThread()
        seen = []
        thread.progressSignal.connect(seen.append, Qt.DirectConnection)

        def record_take():
            thread.audio_seconds = seconds
            return np.zeros(10, dtype=np.int16)

        def fake_transcribe(audio, model):
            progress = tp.current()
            if progress is not None:
                progress.start('ctranslate2')
                progress.report(0.5)
            if fail:
                raise RuntimeError('engine failed')
            return 'TEXT'

        with mock.patch.object(thread, '_record_take', record_take), \
                mock.patch.object(result_thread, 'transcribe', fake_transcribe), \
                mock.patch.object(ConfigManager, 'console_print', lambda m: None), \
                mock.patch('traceback.print_exc'):
            thread.run()
        return seen

    def test_the_application_it_leaves_in_the_process_can_make_widgets(self):
        """A QCoreApplication made here would be the process's only application: every later
        module of the same shard takes `QApplication.instance()` for a QApplication, and the
        first widget it makes aborts the shard (exit -6; the 0 repaints of test_rec_waveform)."""
        from PySide6.QtWidgets import QApplication
        self.run_take(45.0)
        self.assertIsInstance(QApplication.instance(), QApplication)

    def test_a_long_take_emits_numbers_then_none(self):
        self.assertEqual(self.run_take(45.0)[-2:], [0.5, None])

    def test_a_take_of_30_seconds_emits_nothing(self):
        self.assertEqual(self.run_take(30.0), [])

    def test_an_error_takes_the_bar_away(self):
        self.assertEqual(self.run_take(45.0, fail=True)[-1], None)


if __name__ == '__main__':
    unittest.main()
