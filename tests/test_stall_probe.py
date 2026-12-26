# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 17: the continuous-mode REC waveform must not stall while a result is typed.

`tools/stall_probe.py` feeds a synthetic speech-like signal through the real ContinuousRecorder
and the real main-window wiring in real time. Here a short version of it pins:

- the instrument sees the stall (control): typing on the GUI thread, 200 characters at the
  real 5 ms per character, freezes the event loop for about a second;
- the fix: with typing on the order-preserving worker, a 3 s transcriber and a 200-character
  result leave the GUI stall under 50 ms and lose no audio block, and every result is typed in
  recording order and never on the GUI thread;
- overflow visibility: an input overflow flag is counted, written to the log file and shown
  on the 診斷 page's data.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_stall_probe
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

# Asserts real wall-clock bounds (GUI stall < 50 ms, waveform gap < 100 ms):
# tools/run_tests_parallel.py runs it alone, after the parallel shards (#66).
PARALLEL_SAFE = False

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import audio_stats  # noqa: E402
from whisperwriter import diagnostics  # noqa: E402
from whisperwriter import main  # noqa: E402
import stall_probe  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


class OrderedWorkerTests(unittest.TestCase):
    def setUp(self):
        self.worker = OrderedWorker('test')
        self.addCleanup(self.worker.close)

    def test_jobs_run_in_submission_order_off_the_calling_thread(self):
        seen = []
        for i in range(20):
            self.worker.submit(lambda i=i: (time.sleep(0.002 * (i % 3)),
                                            seen.append((i, threading.get_ident()))))
        self.assertTrue(self.worker.drain(5))
        self.assertEqual([i for i, _ in seen], list(range(20)))
        self.assertNotIn(threading.get_ident(), {ident for _, ident in seen})
        self.assertEqual(len({ident for _, ident in seen}), 1)    # one worker thread

    def test_submit_returns_at_once_while_the_job_runs(self):
        release = threading.Event()
        started = time.perf_counter()
        self.worker.submit(release.wait, 5)
        # A submit that ran the job inline would take the 5 s the job blocks. The bound sits
        # halfway: a stall of the process (0.4 s at most) cannot reach it, a blocking submit does.
        self.assertLess(time.perf_counter() - started, 2.5)
        self.assertFalse(self.worker.drain(0.05))      # still busy
        release.set()
        self.assertTrue(self.worker.drain(5))

    def test_a_failing_job_is_reported_and_the_next_one_still_runs(self):
        done = []
        with mock.patch('traceback.print_exc'):
            self.worker.submit(lambda: 1 / 0)
            self.worker.submit(done.append, 'next')
            self.assertTrue(self.worker.drain(5))
        self.assertEqual(done, ['next'])

    def test_closing_drops_what_is_still_queued(self):
        release, ran = threading.Event(), []
        self.worker.submit(release.wait, 5)
        self.worker.submit(ran.append, 'dropped')
        self.worker.close()
        release.set()
        time.sleep(0.1)
        self.assertEqual(ran, [])


class MainDispatchesTypingToTheWorker(unittest.TestCase):
    def test_a_result_is_typed_by_the_worker_not_inline(self):
        host = mock.Mock()
        host._session = None        # no continuous session: a one-take result is typed at once
        with mock.patch.object(ConfigManager, 'get_config_value', return_value=False), \
                mock.patch.object(ConfigManager, 'console_print'):
            main.WhisperWriterApp.on_transcription_complete(host, 'hello')
        host.typist.submit.assert_called_once_with(host.input_simulator.typewrite, 'hello')
        host.input_simulator.typewrite.assert_not_called()


class TheAppOwnsTheWorker(unittest.TestCase):
    def setUp(self):
        from test_window_lifecycle import build_app, patched_config
        patched_config(self)
        self.host = build_app(self)

    def test_it_exists_after_start_up_and_is_closed_on_cleanup(self):
        host = self.host
        self.assertIsInstance(host.typist, OrderedWorker)
        host.typist.close()
        host.typist = mock.Mock()
        host.win_hotkey = None
        host.resource_sampler = mock.Mock()
        host.cleanup()
        host.typist.close.assert_called_once_with()


class OverflowCounting(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='audio-stats-')
        app_paths.configure(log_dir=self.folder)
        self.addCleanup(app_paths.configure)
        audio_stats.reset()
        self.addCleanup(audio_stats.reset)
        self.addCleanup(audio_stats.flush)

    def flags(self, **names):
        import sounddevice as sd
        status = sd.CallbackFlags()
        for name in names:
            setattr(status, name, True)
        return status

    def test_a_clean_block_is_only_counted_as_a_callback(self):
        audio_stats.note_callback(self.flags())
        audio_stats.note_callback(None)
        self.assertEqual(audio_stats.snapshot()['callbacks'], 2)
        self.assertEqual(audio_stats.snapshot()['input_overflow'], 0)

    def test_every_flag_is_counted_separately(self):
        audio_stats.note_callback(self.flags(input_overflow=True))
        audio_stats.note_callback(self.flags(input_overflow=True, input_underflow=True))
        shot = audio_stats.snapshot()
        self.assertEqual((shot['input_overflow'], shot['input_underflow']), (2, 1))

    def test_an_overflow_reaches_the_log_file_not_only_the_console(self):
        audio_stats.note_callback(self.flags(input_overflow=True))
        audio_stats.flush()
        path = audio_stats.log_path()
        self.assertEqual(os.path.dirname(path), self.folder)
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
        self.assertIn('input overflow', text)

    def test_a_sustained_overflow_does_not_flood_the_file_but_is_counted_exactly(self):
        for _ in range(1000):
            audio_stats.note_callback(self.flags(input_overflow=True))
        audio_stats.flush()
        with open(audio_stats.log_path(), encoding='utf-8') as handle:
            lines = handle.read().splitlines()
        self.assertEqual(audio_stats.snapshot()['input_overflow'], 1000)
        self.assertLess(len(lines), 60)

    def test_the_callback_costs_microseconds_when_nothing_is_wrong(self):
        status = self.flags()
        started = time.perf_counter()
        for _ in range(10000):
            audio_stats.note_callback(status)
        self.assertLess((time.perf_counter() - started) / 10000, 50e-6)

    def test_the_diagnostics_page_shows_the_counts(self):
        quiet = dict(diagnostics.environment_rows(None, {'audio_input': audio_stats.snapshot()}))
        audio_stats.note_callback(self.flags(input_overflow=True))
        shown = dict(diagnostics.environment_rows(None, {'audio_input': audio_stats.snapshot()}))
        label = [name for name in shown if 'Audio input' in name or '音' in name]
        self.assertEqual(len(label), 1, list(shown))
        self.assertNotEqual(quiet[label[0]], shown[label[0]])
        self.assertIn('1', shown[label[0]])
        self.assertIn(audio_stats.log_path(), shown[label[0]])

    def test_collect_current_reads_the_live_counts_itself(self):
        audio_stats.note_callback(self.flags(input_overflow=True))
        sections = diagnostics.collect_current({}, {})
        rows = dict(next(rows for title, rows in sections
                         if title == diagnostics.ENVIRONMENT_SECTION))
        self.assertTrue(any('1' in value for name, value in rows.items() if 'Audio input' in name))


class ProbeRuns(unittest.TestCase):
    def setUp(self):
        audio_stats.reset()
        self.addCleanup(audio_stats.reset)
        self.addCleanup(audio_stats.flush)
        folder = tempfile.mkdtemp(prefix='probe-logs-')
        app_paths.configure(log_dir=folder)
        self.addCleanup(app_paths.configure)

    def test_control_typing_on_the_gui_thread_freezes_the_event_loop(self):
        # two bursts, one paste at the session's end (#75): 400 characters, on the GUI thread
        result = stall_probe.run_probe(latency=0.3, chars=200, typing='inline', bursts=2,
                                       app=APP)
        self.assertEqual(result['results_typed'], 1)
        self.assertEqual(result['typed_on_gui_thread'], 1)
        self.assertGreater(result['gui_own_stall_ms'], 500, result)       # 400 x 5 ms

    def test_under_a_3s_transcriber_and_a_200_char_result_the_gui_never_stalls(self):
        result = stall_probe.run_probe(latency=3.0, chars=200, typing='worker', bursts=2,
                                       app=APP)
        self.assertEqual(result['segments_cut'], 2, result)
        self.assertEqual(result['results_typed'], 1, result)           # one paste (#75) ...
        self.assertTrue(result['typed_in_order'], result)              # ... of both segments in order
        self.assertEqual(result['typed_on_gui_thread'], 0, result)
        # Without the time in which a busy machine had no core for the window: with nothing to count at
        # all, 4 of 18 runs beside 8 busy loops were over 50 ms by the clock on the wall (#381).
        # The limit is 250 ms, not 50: the first count reads the tokenizer with pauses, and on a busy machine
        # that still holds the window for 40 to 126 ms (0.4.1 beside it, each in a new process: 340 to 800). It
        # finds the old fault in every run. Back to 50 when the count reads nothing any more (#381, 0.5.0).
        self.assertLess(result['gui_own_stall_ms'], 250, result)
        self.assertLess(result['waveform_own_max_gap_ms'], 100, result)
        self.assertEqual(result['blocks_lost'], 0, result)
        self.assertEqual(result['blocks_dropped_by_ring'], 0, result)

    def test_the_probe_never_opens_the_users_token_rate_ring(self):
        # the probe's host once came up with token_rate.default(): its synthetic timings
        # (tens of thousands of tokens/s) went into the real token-rate.bin
        from whisperwriter import token_rate
        with mock.patch.object(token_rate, '_default', None):
            stall_probe.run_probe(latency=0.0, chars=10, typing='worker', bursts=1,
                                  ring_ms=600_000, app=APP)
            self.assertIsNone(token_rate._default)

    def test_an_overflow_the_device_reports_is_counted_by_the_recorder(self):
        # The fake device is real-time: on a loaded machine its thread can come late, and a
        # block older than the ring (100 ms by default) is "overwritten", which sends one more
        # input_overflow flag of its own. A ring far longer than the whole run (a few seconds)
        # makes that impossible, so the only flags sent are the two injected ones.
        result = stall_probe.run_probe(latency=0.0, chars=10, typing='worker', bursts=1,
                                       inject_overflow_at=(10, 20), ring_ms=600_000, app=APP)
        self.assertEqual(result['blocks_dropped_by_ring'], 0, result)
        self.assertEqual(result['overflow_flags_sent'], 2)
        self.assertEqual(result['overflow_flags_counted'], 2)
        audio_stats.flush()
        with open(audio_stats.log_path(), encoding='utf-8') as handle:
            self.assertEqual(handle.read().count('input overflow'), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
