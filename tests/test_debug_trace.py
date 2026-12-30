# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.8 item 7: debug-only instrumentation for the continuous-mode hitch and the input overflows.

Pins, for src/whispernib/debug_trace.py and src/whispernib/replay_input.py:

- OFF unless `--debug-trace`, `--replay <wav>` or WHISPERWRITER_DEBUG_TRACE=1: no wrapped
  function, no time stamps (the log is byte for byte what it was), no stall file, no timer;
- ON: a time stamp on every log line, one `timing:` line per dictation with the documented keys
  and never the text, a stall record plus, once per stall, every thread's stack taken by a
  Python watchdog thread under the GIL (never faulthandler's C watchdog, #54) when the GUI
  thread is blocked; a 10 ms threshold with four busy threads does not crash;
- replay: the recorder is fed the WAV's samples in order, an overflow is flagged when the
  callback is held past the ring, results are counted and never typed, the recordings do not go
  into the user's folder.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -B -m unittest tests.test_debug_trace
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import re
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import app_paths  # noqa: E402
from whispernib import audio_stats  # noqa: E402
from whispernib import debug_trace  # noqa: E402
from whispernib import replay_input  # noqa: E402
from whispernib import result_thread  # noqa: E402
import stall_probe  # noqa: E402
from whispernib import transcription  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

STAMP = re.compile(r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} ')
SIMPLIFIED = '我们用软件通过网络发送这个文件'      # what the fake engine "hears"


def run_event_loop(done, timeout_s=30.0, tick_ms=20):
    """Run the Qt event loop until `done()` is true or the timeout passes; True when done."""
    loop = QEventLoop()
    deadline = time.monotonic() + timeout_s
    poller = QTimer()
    poller.setInterval(tick_ms)

    def check():
        if done() or time.monotonic() > deadline:
            loop.quit()
    poller.timeout.connect(check)
    poller.start()
    loop.exec()
    poller.stop()
    return done()


class FakeEngine:
    """A whisper.cpp backend's stand-in: every take "contains" the same Simplified-Chinese text."""
    opts = {'model_path': '/models/ggml-fake.bin'}      # what a running engine keeps

    def update_options(self, opts):
        self.opts = opts

    def transcribe(self, audio, rate):
        return ' ' + SIMPLIFIED + ' '


class Isolated(unittest.TestCase):
    """No debug flag in the environment, a private log folder, nothing left wrapped."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='debug-trace-')
        app_paths.configure(log_dir=self.folder)
        self.addCleanup(app_paths.configure)
        for patcher in (mock.patch.object(sys, 'argv', ['main.py']),
                        mock.patch.dict(os.environ, clear=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(debug_trace.ENV_VAR, None)
        self.addCleanup(debug_trace.uninstall_timing)
        self.addCleanup(debug_trace.remove_log_stamps)


class Flags(Isolated):
    def test_nothing_is_on_by_default(self):
        self.assertFalse(debug_trace.enabled())
        options = debug_trace.parse_options()
        self.assertFalse(options.trace)
        self.assertIsNone(options.replay)
        self.assertFalse(options.replay_exit)

    def test_the_flag_turns_it_on_wherever_it_stands(self):
        self.assertTrue(debug_trace.enabled(['config.yaml', '--debug-trace']))

    def test_the_environment_variable_turns_it_on_only_when_it_is_1(self):
        self.assertTrue(debug_trace.enabled([], {'WHISPERWRITER_DEBUG_TRACE': '1'}))
        for value in ('0', '', 'yes', 'true'):
            self.assertFalse(debug_trace.enabled([], {'WHISPERWRITER_DEBUG_TRACE': value}))

    def test_replay_alone_also_turns_the_trace_on(self):
        for argv in (['--replay', 'a.wav'], ['--replay=a.wav']):
            options = debug_trace.parse_options(argv, {})
            self.assertTrue(options.trace, argv)
            self.assertEqual(options.replay, 'a.wav')
            self.assertTrue(debug_trace.enabled(argv, {}))

    def test_the_numbers_and_the_exit_flag(self):
        options = debug_trace.parse_options(
            ['--debug-trace', '--debug-stall-ms', '350', '--replay', 'a.wav',
             '--replay-ring-ms=60', '--replay-exit'], {})
        self.assertEqual((options.stall_ms, options.replay_ring_ms, options.replay_exit),
                         (350, 60, True))
        defaults = debug_trace.parse_options(['--debug-trace'], {})
        self.assertEqual((defaults.stall_ms, defaults.replay_ring_ms), (200, None))

    def test_a_bad_number_falls_back_to_the_default(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            options = debug_trace.parse_options(['--debug-trace', '--debug-stall-ms', 'abc'], {})
        self.assertEqual(options.stall_ms, 200)
        self.assertIn('--debug-stall-ms', err.getvalue())


class OffMeansOff(Isolated):
    def test_the_log_streams_are_left_alone(self):
        before = (sys.stdout, sys.stderr)
        self.assertFalse(debug_trace.install_log_stamps())
        self.assertEqual((sys.stdout, sys.stderr), before)

    def test_the_log_is_byte_for_byte_what_it_was(self):
        def write_log(install):
            path = os.path.join(self.folder, 'log.txt')
            with open(path, 'wb') as raw:
                stream = io.TextIOWrapper(raw, encoding='utf-8', newline='\n', write_through=True)
                with mock.patch.object(sys, 'stdout', stream):
                    if install:
                        debug_trace.install_log_stamps()
                    print('First run: wrote the default configuration')
                    print('文件', '參數', sep=' | ', end='\n\n')
                    sys.stdout.write('partial')
                    sys.stdout.write(' line\n')
                    debug_trace.remove_log_stamps()
                stream.detach()
            with open(path, 'rb') as read:
                return read.read()
        self.assertEqual(write_log(install=True), write_log(install=False))
        self.assertNotRegex(write_log(install=True).decode('utf-8'), r'\d{4}-\d\d-\d\d \d\d:')

    def test_attach_does_nothing(self):
        original = result_thread.transcribe
        host = mock.MagicMock()
        with mock.patch.object(debug_trace, 'StallDetector') as detector, \
                mock.patch.object(debug_trace, 'install_timing') as install:
            self.assertIsNone(debug_trace.attach(host))
        detector.assert_not_called()
        install.assert_not_called()
        self.assertIs(result_thread.transcribe, original)
        self.assertEqual(host.mock_calls, [])
        self.assertEqual(os.listdir(self.folder), [])       # no stall file, no folder content

    def test_no_function_of_the_application_is_wrapped(self):
        for owner, name in ((result_thread, 'transcribe'), (transcription, 'convert_keeping'),
                            (transcription, 'apply_replacements'),
                            (transcription, 'post_process_transcription')):
            self.assertFalse(hasattr(getattr(owner, name), '_debug_trace_original'), name)

    def test_importing_the_module_started_nothing(self):
        import threading
        self.assertNotIn('stall-heartbeat', [t.name for t in threading.enumerate()])
        self.assertEqual(debug_trace.emitted_count(), debug_trace.emitted_count())


class Stamps(Isolated):
    def setUp(self):
        super().setUp()
        self.out, self.err = io.StringIO(), io.StringIO()
        for patcher in (mock.patch.object(sys, 'stdout', self.out),
                        mock.patch.object(sys, 'stderr', self.err)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(debug_trace.remove_log_stamps)

    def test_every_line_of_stdout_and_stderr_starts_with_a_time(self):
        self.assertTrue(debug_trace.install_log_stamps(['--debug-trace'], {}))
        print('first')
        print('a', 'b', 'c')                      # print writes the pieces separately
        sys.stdout.write('half ')
        sys.stdout.write('line\nnext\n')
        print('traceback line', file=sys.stderr)
        for stream in (self.out, self.err):
            lines = stream.getvalue().splitlines()
            self.assertTrue(lines)
            for line in lines:
                self.assertRegex(line, STAMP)
        self.assertEqual([STAMP.sub('', l) for l in self.out.getvalue().splitlines()],
                         ['first', 'a b c', 'half line', 'next'])

    def test_the_stamp_has_the_shape_of_audio_input_log(self):
        self.assertEqual(debug_trace.format_stamp(0.0)[:4].isdigit(), True)
        self.assertRegex(debug_trace.format_stamp(1_700_000_000.123456), STAMP.pattern[:-1] + '$')
        self.assertTrue(debug_trace.format_stamp(1_700_000_000.123456).endswith(',123'))

    def test_installing_twice_does_not_stamp_twice(self):
        debug_trace.install_log_stamps(['--debug-trace'], {})
        debug_trace.install_log_stamps(['--debug-trace'], {})
        print('once')
        self.assertEqual(len(re.findall(r'\d{4}-\d\d-\d\d ', self.out.getvalue())), 1)

    def test_the_environment_variable_installs_it_too(self):
        self.assertTrue(debug_trace.install_log_stamps([], {'WHISPERWRITER_DEBUG_TRACE': '1'}))


class TimingLines(Isolated):
    """The real post-processing pipeline and typing worker, with a fake engine."""

    def setUp(self):
        super().setUp()
        self.config = patched_config(self)
        self.config.config['post_processing'].update({
            'opencc_config': 's2tw', 'replacements': '', 'exclamation_to_period': True,
            'collapse_punctuation': True, 'cjk_latin_spacing': True})
        self.config.config['model_options']['whispercpp']['server_path'] = '/opt/whisper-server'
        self.config.config['misc'].update({'print_to_terminal': False, 'save_recordings': 0,
                                           'noise_on_completion': True})
        self.host = build_app(self)
        self.host.chime = mock.Mock()
        self.chime_play = self.host.chime.play
        self.addCleanup(self.host.typist.close)
        self.host.tray = mock.MagicMock()
        self.original_typewrite = self.host.input_simulator.typewrite

    def dictate(self, seconds=1.2, session=None, mark=lambda text: text):
        """What a recorder does with one take, minus the microphone; returns the stdout."""
        audio = np.zeros(int(seconds * 16000), dtype=np.int16)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            debug_trace.install_timing()
            debug_trace._wrap_typing_and_chime(self.host)
            text = result_thread.transcribe(audio, FakeEngine(), session=session)
            self.host.on_transcription_complete(mark(text))
            self.assertTrue(self.host.typist.drain(5))
            deadline = time.monotonic() + 5
            while not [l for l in out.getvalue().splitlines() if l.startswith('timing:')] \
                    and time.monotonic() < deadline:
                time.sleep(0.01)
        return text, out.getvalue()

    def timing_lines(self, output):
        return [line for line in output.splitlines() if line.startswith('timing:')]

    def test_one_line_per_dictation_with_the_documented_keys_in_order(self):
        text, output = self.dictate(session=transcription.SessionSegment('20261206-000000-000', 3))
        lines = self.timing_lines(output)
        self.assertEqual(len(lines), 1, output)
        pairs = [item.split('=', 1) for item in lines[0][len('timing: '):].split(' ')]
        self.assertEqual([k for k, _ in pairs], list(debug_trace.TIMING_KEYS))
        fields = dict(pairs)
        self.assertEqual(fields['segment'], '3')
        self.assertAlmostEqual(float(fields['audio_ms']), 1200.0, places=0)
        for key in ('engine_ms', 'opencc_ms', 'opencc_convert_ms', 'replacements_ms',
                    'exclamation_ms', 'collapse_ms', 'spacing_ms', 'postprocess_ms',
                    'transcribe_ms', 'paste_ms', 'chime_ms'):
            self.assertRegex(fields[key], r'^\d+\.\d$', key)
        for key in ('save_ms', 'request_ms', 'server_ms'):       # not run: no save, no whisper.cpp
            self.assertEqual(fields[key], '-', key)
        self.assertEqual(fields['typing'], 'real')
        self.assertGreaterEqual(float(fields['transcribe_ms']), float(fields['postprocess_ms']))

    def test_the_text_never_reaches_the_log(self):
        text, output = self.dictate()
        self.assertTrue(text.strip())
        for fragment in (SIMPLIFIED, text.strip(), '文件', '軟體'):
            self.assertNotIn(fragment, output)
        self.assertTrue(self.timing_lines(output))

    def test_the_result_is_typed_exactly_as_without_the_instrumentation(self):
        text, _ = self.dictate()
        self.original_typewrite.assert_called_once_with(text)
        self.chime_play.assert_called_once_with()

    def test_a_segment_held_for_the_sessions_paste_still_gets_its_line_marked_held(self):
        # #75: a continuous session types nothing per segment, so there is no typing job to hang
        # the line on; it is written when the segment joins the session, with no paste or chime
        from whispernib.continuous_session import SessionBuffer
        self.host._session = SessionBuffer('WINDOW')
        self.host.rec_indicator = None
        text, output = self.dictate()
        lines = self.timing_lines(output)
        self.assertEqual(len(lines), 1, output)
        self.assertIn('typing=held', lines[0])
        self.assertIn('paste_ms=-', lines[0])
        self.assertIn('chime_ms=-', lines[0])
        self.original_typewrite.assert_not_called()
        self.chime_play.assert_not_called()
        self.assertEqual(self.host._session.text(), text)
        self.assertNotIn(text.strip(), output)

    def test_also_when_the_recorder_names_the_session(self):
        # #287: that one may be over for `_session`, or not the newest
        from whispernib.continuous_session import OfSession, SessionBuffer
        self.host.rec_indicator, session = None, SessionBuffer('WINDOW')
        text, output = self.dictate(mark=lambda text: OfSession(session, text))
        self.assertIn('typing=held', self.timing_lines(output)[0])
        self.assertEqual(session.text(), text)
        self.assertNotIn(text.strip(), output)

    def test_without_the_completion_sound_the_line_still_comes_and_chime_is_a_dash(self):
        self.config.config['misc']['noise_on_completion'] = False
        text, output = self.dictate()
        line = self.timing_lines(output)[0]
        self.assertIn('chime_ms=-', line)
        self.assertRegex(line, r'paste_ms=\d+\.\d')
        self.chime_play.assert_not_called()

    def test_whispercpp_request_and_server_are_split(self):
        from whispernib import whispercpp_backend as backend

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'hello\n'

        def slow_urlopen(request, timeout=None):
            time.sleep(0.08)                       # the server working
            return Reply()

        server = backend.WhisperCppServer.__new__(backend.WhisperCppServer)
        server.port, server.request_timeout, server._urlopen = 1, 5, slow_urlopen
        timing = debug_trace.Timing(1000.0)
        debug_trace.install_timing()
        debug_trace._local.current = timing
        try:
            wav = backend.wav_bytes(np.zeros(16000, dtype=np.int16), 16000)
            fields = [('language', 'zh'), ('temperature', '0.0')]
            self.assertEqual(server.infer(fields, wav), 'hello\n')
        finally:
            debug_trace._local.current = None
        values = timing.fields()
        self.assertGreater(float(values['server_ms']), 75.0)
        self.assertLess(float(values['request_ms']), float(values['server_ms']))
        self.assertRegex(values['request_ms'], r'^\d+\.\d$')

    def test_an_error_result_without_a_timing_is_typed_without_a_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            debug_trace.install_timing()
            debug_trace._wrap_typing_and_chime(self.host)
            self.host.on_transcription_complete('')          # what a recorder emits after an error
            self.assertTrue(self.host.typist.drain(5))
        self.assertEqual(self.timing_lines(out.getvalue()), [])
        self.original_typewrite.assert_called_once_with('')


class SessionLifetime(Isolated):
    def test_the_session_outlives_the_caller_that_drops_it_and_its_heartbeat_keeps_beating(self):
        # main.py calls attach() and discards the result (first live run: the timers were
        # garbage collected and nothing ever fired)
        import gc
        import weakref
        session = debug_trace.attach(types.SimpleNamespace(),
                                     debug_trace.parse_options(['--debug-trace'], {}))
        ref = weakref.ref(session)
        detector = session.detector
        del session
        gc.collect()
        self.assertIsNotNone(ref())
        run_event_loop(lambda: detector.beats > 10, 5)
        self.assertGreater(detector.beats, 10)
        ref().stop()
        self.assertIsNone(debug_trace._active)


class StallDetection(Isolated):
    """The detector driven step by step: `open_log`, then `_beat(now, wall)` for a heartbeat of
    the GUI thread and `check(now, late_ms)` for one step of the watchdog, at times the test
    chooses. No timer and no watchdog thread run, so the only stalls are the ones a test makes:
    a real 16 ms heartbeat under load slips past a 50 ms threshold by itself (the full suite on
    main once counted 4 stalls where the test made 2). `RealStallThreads` runs the real ones."""

    T0 = 1000.0                    # the perf_counter of the first beat
    W0 = 1_765_000_000.2505        # the time.time of the first beat (mid-millisecond: the
    #                                stamp truncates, so W0 + 0.7 - 0.7 must not cross a ms)

    def make(self, threshold_s=0.2):
        detector = debug_trace.StallDetector(threshold_s=threshold_s)
        self.addCleanup(detector.stop)
        detector.open_log(self.T0, self.W0)
        return detector

    def beat(self, detector, t):
        detector._beat(self.T0 + t, self.W0 + t)

    def check(self, detector, t, late_ms=0.0):
        return detector.check(self.T0 + t, late_ms)

    def run_normally(self, detector, start, end, step=0.02):
        """Beats every `step` seconds from `start` to `end` (both beat), a watchdog step
        between beats; the watchdog steps' results."""
        dumped = []
        count = round((end - start) / step)
        for k in range(count + 1):
            t = start + k * step
            self.beat(detector, t)
            dumped.append(self.check(detector, t + step / 2))
        return dumped

    def read(self):
        with open(os.path.join(self.folder, 'stall-traces.log'), encoding='utf-8') as handle:
            return handle.read()

    def test_a_blocked_gui_thread_leaves_a_gap_record_and_every_threads_stack(self):
        detector = self.make(threshold_s=0.2)
        stop = threading.Event()
        self.addCleanup(stop.set)
        # two threads of the same name: names are not unique (the full suite leaves two
        # `test-typing` threads behind), every thread still gets its own section
        for _ in range(2):
            threading.Thread(target=waiting_helper, args=(stop,), name='busy-helper',
                             daemon=True).start()
        entered, released = threading.Event(), threading.Event()
        steps = []

        def watchdog_step():          # the watchdog's step, taken while the GUI thread blocks
            entered.wait(10)
            steps.append(self.check(detector, 0.5, late_ms=7))
            released.set()

        watchdog = threading.Thread(target=watchdog_step, name=debug_trace.WATCHDOG_THREAD,
                                    daemon=True)
        watchdog.start()
        blocked_in_the_gui_thread_until(entered, released)
        watchdog.join(10)
        self.beat(detector, 0.7)                         # the GUI thread is back
        detector.stop()
        self.assertEqual(steps, [True])
        text = self.read()
        gaps = re.findall(r'GUI gap: start=(\S+ \S+) length_ms=(\d+)', text)
        self.assertEqual(gaps, [(debug_trace.format_stamp(self.W0), '700')], text)
        self.assertEqual(len(detector.gaps), 1)
        dumps = parse_stall_dumps(text)
        self.assertEqual(len(dumps), 1, text)
        dump = dumps[0]
        self.assertTrue(dump['complete'], text)
        self.assertEqual((dump['threshold_ms'], dump['blocked_ms'], dump['watchdog_late_ms']),
                         (200, 500, 7))
        self.assertEqual(dump['start'], debug_trace.format_stamp(self.W0))
        # every thread, by name; the GUI thread is marked and stands in the blocking function
        self.assertEqual(dump['gui'], 'MainThread')
        self.assertIn('blocked_in_the_gui_thread_until', '\n'.join(dump['threads']['MainThread']))
        self.assertIn('waiting_helper', '\n'.join(dump['threads']['busy-helper']))
        self.assertIn('watchdog_step', '\n'.join(dump['threads'][debug_trace.WATCHDOG_THREAD]))
        self.assertGreaterEqual(dump['sections'], 4)
        # written while the GUI thread was still blocked: before the gap line it caused
        self.assertLess(text.index('GUI stall:'), text.index('GUI gap:'))
        for line in text.splitlines():
            if line.startswith('20'):
                self.assertRegex(line, STAMP)

    def test_one_dump_per_stall_however_long_it_lasts(self):
        detector = self.make(threshold_s=0.05)
        self.assertNotIn(True, self.run_normally(detector, 0.0, 0.1))
        # a 600 ms stall, looked at every 25 ms: one dump, at the first step past 50 ms
        steps = [self.check(detector, 0.1 + 0.025 * n) for n in range(1, 25)]
        self.assertEqual(steps.index(True), 2)                       # at +75 ms
        self.assertEqual(steps.count(True), 1)
        self.assertNotIn(True, self.run_normally(detector, 0.7, 1.0))
        # a second, 300 ms stall: a dump of its own
        steps = [self.check(detector, 1.0 + 0.025 * n) for n in range(1, 13)]
        self.assertEqual(steps.count(True), 1)
        self.beat(detector, 1.3)
        detector.stop()
        text = self.read()
        dumps = parse_stall_dumps(text)
        self.assertEqual(len(dumps), 2, text)
        self.assertEqual([dump['blocked_ms'] for dump in dumps], [75, 75])
        self.assertEqual(re.findall(r'GUI gap: \S+ \S+ length_ms=(\d+)', text), ['600', '300'])
        self.assertTrue(all(dump['complete'] for dump in dumps))

    def test_the_watchdogs_lateness_is_written_in_the_header(self):
        detector = self.make(threshold_s=0.05)
        self.check(detector, 0.4, late_ms=287.4)
        detector.stop()
        self.assertEqual([dump['watchdog_late_ms'] for dump in parse_stall_dumps(self.read())],
                         [287])

    def test_a_quiet_loop_records_no_gap_and_no_dump(self):
        detector = self.make(threshold_s=0.05)
        self.assertNotIn(True, self.run_normally(detector, 0.0, 2.0))
        detector.stop()
        text = self.read()
        self.assertIn('stall detector started', text)
        self.assertNotIn('GUI gap', text)
        self.assertNotIn('GUI stall', text)

    def test_a_block_shorter_than_the_threshold_is_a_gap_but_not_a_dump(self):
        detector = self.make(threshold_s=0.2)
        self.run_normally(detector, 0.0, 0.1)
        self.assertEqual([self.check(detector, 0.1 + 0.025 * n) for n in range(1, 6)],
                         [False] * 5)
        self.beat(detector, 0.23)
        detector.stop()
        text = self.read()
        self.assertEqual(re.findall(r'GUI gap: \S+ \S+ length_ms=(\d+)', text), ['130'])
        self.assertNotIn('GUI stall', text)

    def test_the_threshold_follows_the_option(self):
        detector = self.make(threshold_s=0.1)
        self.assertFalse(self.check(detector, 0.099))
        self.assertTrue(self.check(detector, 0.101))
        detector.stop()
        dumps = parse_stall_dumps(self.read())
        self.assertEqual([(dump['threshold_ms'], dump['blocked_ms']) for dump in dumps],
                         [(100, 101)])


class RealStallThreads(Isolated):
    """The real heartbeat timer and the real watchdog thread. Under load a normal heartbeat can
    slip past the threshold too, so these look for the stall the test made and tolerate
    others; the exact counts are pinned by `StallDetection`."""

    def setUp(self):
        super().setUp()
        self.detector = debug_trace.StallDetector(threshold_s=0.2)
        self.addCleanup(self.detector.stop)

    def read(self):
        with open(os.path.join(self.folder, 'stall-traces.log'), encoding='utf-8') as handle:
            return handle.read()

    def run_loop_with_block(self, ms, after_ms, block):
        loop = QEventLoop()
        QTimer.singleShot(after_ms, block)
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def dumps_in(self, function):
        return [dump for dump in parse_stall_dumps(self.read())
                if function in '\n'.join(dump['threads'].get('MainThread', []))]

    def test_the_watchdog_thread_dumps_a_blocked_gui_thread_before_its_gap_line(self):
        self.detector.start()
        self.run_loop_with_block(1400, 200, lambda: blocked_in_the_gui_thread(0.7))
        self.detector.stop()
        text = self.read()
        dumps = self.dumps_in('blocked_in_the_gui_thread')
        self.assertEqual(len(dumps), 1, text)
        self.assertTrue(dumps[0]['complete'], text)
        self.assertEqual(dumps[0]['gui'], 'MainThread')
        self.assertIn(debug_trace.WATCHDOG_THREAD, dumps[0]['threads'])
        long_gaps = [gap for gap in self.detector.gaps if gap[1] >= 600]
        self.assertEqual(len(long_gaps), 1, text)
        gap_line = f'GUI gap: start={debug_trace.format_stamp(long_gaps[0][0])}'
        self.assertLess(text.index(f'start={dumps[0]["start"]}'), text.index(gap_line))

    def test_no_faulthandler_watchdog_is_armed(self):
        # #54: faulthandler's C watchdog reads every thread's frames without the GIL and
        # crashed python312.dll (0xc0000005) on Windows
        with mock.patch('faulthandler.dump_traceback_later') as later, \
                mock.patch('faulthandler.dump_traceback') as now:
            self.detector.start()
            self.run_loop_with_block(700, 100, lambda: blocked_in_the_gui_thread(0.35))
            self.detector.stop()
        later.assert_not_called()
        now.assert_not_called()
        # the control: a stall was dumped. Two on a loaded machine (GitHub, 2026-12-28): StallDetection counts
        self.assertTrue(self.dumps_in('blocked_in_the_gui_thread'), self.read())

    def test_the_watchdogs_own_delay_shows_a_thread_holding_the_gil(self):
        # a GUI thread spinning in Python keeps the GIL for a whole switch interval each time
        # the watchdog asks for it; the watchdog's lateness is the evidence
        previous = sys.getswitchinterval()
        sys.setswitchinterval(0.3)
        self.addCleanup(sys.setswitchinterval, previous)
        self.detector.start()
        self.run_loop_with_block(1400, 100, lambda: spinning_in_the_gui_thread(0.9))
        self.detector.stop()
        dumps = self.dumps_in('spinning_in_the_gui_thread')
        self.assertEqual(len(dumps), 1, self.read())
        self.assertGreaterEqual(dumps[0]['watchdog_late_ms'], 150, dumps[0])

    def test_stopping_ends_the_watchdog_and_closes_the_file(self):
        self.detector.start()
        loop = QEventLoop()
        QTimer.singleShot(100, loop.quit)
        loop.exec()
        self.detector.stop()
        self.assertNotIn('stall-watchdog', [t.name for t in threading.enumerate()])
        size = os.path.getsize(os.path.join(self.folder, 'stall-traces.log'))
        time.sleep(0.5)                       # a watchdog left running would dump now
        self.assertEqual(os.path.getsize(os.path.join(self.folder, 'stall-traces.log')), size)
        self.detector.stop()                  # twice is harmless


STRESS_CHILD = r'''
import os, sys, threading, time
sys.path.insert(0, sys.argv[1])
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
from whispernib import debug_trace

stop = threading.Event()

def churn(depth):
    if depth:
        return churn(depth - 1) + 1
    total = 0
    for i in range(2000):
        total += i * i
    return total

def busy(stop):
    while not stop.is_set():
        churn(30)

workers = [threading.Thread(target=busy, args=(stop,), name=f'busy-{n}', daemon=True)
           for n in range(4)]
for worker in workers:
    worker.start()
detector = debug_trace.StallDetector(path=sys.argv[2], threshold_s=0.01)
detector.start()

def stall():
    end = time.perf_counter() + 0.03 + (time.perf_counter() * 1000 % 40) / 1000
    while time.perf_counter() < end:
        churn(10)

ticker = QTimer()
ticker.setInterval(70)
ticker.timeout.connect(stall)
ticker.start()
loop = QEventLoop()
started = time.perf_counter()

def enough():
    # at least 5 s, then until the watchdog has written 5 dumps, and never longer than 60 s.
    # With four busy threads the watchdog gets the GIL less often: on a loaded machine a fixed
    # 5 s may see fewer dumps, so the child waits for them (#262)
    elapsed = time.perf_counter() - started
    return elapsed >= 60 or (elapsed >= 5 and detector.dumps >= 5)

def poll():
    if enough():
        loop.quit()

checker = QTimer()
checker.setInterval(50)
checker.timeout.connect(poll)
checker.start()
loop.exec()
checker.stop()
ticker.stop()
detector.stop()
stop.set()
for worker in workers:
    worker.join(2)
print('stress done', detector.beats, detector.dumps, round(time.perf_counter() - started, 1))
'''


class StallStress(Isolated):
    def test_a_10_ms_threshold_with_four_busy_threads_does_not_crash(self):
        # #54: the faulthandler watchdog crashed the process at a low threshold with several
        # Python threads running; the Python watchdog must survive the same, and every dump it
        # writes must be complete. How many dumps a loaded machine lets it write in a fixed time
        # is not the point, so the child runs until it has written five, for 60 s at most (#262)
        import subprocess
        log = os.path.join(self.folder, 'stall-traces.log')
        result = subprocess.run(
            [sys.executable, '-c', STRESS_CHILD, os.path.join(REPO, 'src'), log],
            capture_output=True, text=True, timeout=120,
            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        self.assertIn('stress done', result.stdout)
        with open(log, encoding='utf-8') as handle:
            text = handle.read()
        dumps = parse_stall_dumps(text)
        self.assertGreaterEqual(len(dumps), 5, text[-3000:])
        for dump in dumps:
            self.assertTrue(dump['complete'], dump)
            self.assertEqual(dump['threshold_ms'], 10)
            self.assertEqual(dump['gui'], 'MainThread')
            for name in ('MainThread', 'busy-0', 'busy-1', 'busy-2', 'busy-3'):
                self.assertIn(name, dump['threads'])
                self.assertTrue(dump['threads'][name], (name, dump))
                stack = dump['threads'][name]
                self.assertTrue(stack[0].startswith('  File '), stack)
                # `  File …`, its source line, or `  [Previous line repeated N more times]`
                self.assertTrue(all(line.startswith('  ') for line in stack), stack)


STALL_HEADER = re.compile(
    r'^(?P<stamp>\S+ \S+) GUI stall: start=(?P<start>\S+ \S+) blocked_ms=(?P<blocked>\d+) '
    r'watchdog_late_ms=(?P<late>\d+) threshold_ms=(?P<threshold>\d+) threads=(?P<count>\d+)$')
THREAD_HEADER = re.compile(r"^Thread '(?P<name>.*)' ident=0x[0-9a-f]+(?P<gui> \(GUI thread\))?"
                           r" \(most recent call last\):$")


def parse_stall_dumps(text):
    """Every `GUI stall:` block of a stall-traces.log, as dicts; `complete` when its number of
    thread sections matches `threads=` and it ends with `end of stall stacks`. Thread names are
    not unique (the full suite leaves two `test-typing` threads behind), so the sections are
    counted, not the names; `threads` keeps the last stack of each name."""
    dumps = []
    current = None
    thread = None
    for line in text.splitlines():
        header = STALL_HEADER.match(line)
        if header:
            current = {'start': header['start'], 'blocked_ms': int(header['blocked']),
                       'watchdog_late_ms': int(header['late']),
                       'threshold_ms': int(header['threshold']), 'count': int(header['count']),
                       'threads': {}, 'sections': 0, 'gui': None, 'complete': False}
            dumps.append(current)
            thread = None
            continue
        if current is None or current['complete']:
            continue
        match = THREAD_HEADER.match(line)
        if match:
            thread = match['name']
            current['threads'][thread] = []
            current['sections'] += 1
            if match['gui']:
                current['gui'] = thread
        elif line.endswith(' end of stall stacks'):
            current['complete'] = current['sections'] == current['count']
            thread = None
        elif thread is not None:
            current['threads'][thread].append(line)
    return dumps


def blocked_in_the_gui_thread(seconds):
    time.sleep(seconds)


def spinning_in_the_gui_thread(seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        pass


def blocked_in_the_gui_thread_until(entered, released):
    entered.set()
    released.wait(10)


def waiting_helper(stop):
    stop.wait(30)


class ReplayFeed(unittest.TestCase):
    # A ring longer than any stall of the machine. The stall helper holds a process for 150 to
    # 400 ms and a loaded machine holds it longer, so a ring of a few tenths of a second drops
    # blocks in a test that is not about overflow (#262).
    LONG_RING_S = 5.0

    def signal(self, blocks):
        return (np.arange(blocks * replay_input.BLOCK) % 30011).astype(np.int16)

    def play(self, feed, callback):
        stream = replay_input.make_input_stream(feed)(
            samplerate=16000, channels=1, dtype='int16', blocksize=replay_input.BLOCK,
            callback=callback)
        with stream:
            self.assertTrue(feed.finished.wait(20))

    def test_the_callback_receives_the_samples_of_the_file_in_order(self):
        # checks order and content, not overflow: the ring outlasts any stall, so no block is
        # lost however the machine behaves (#262)
        signal = self.signal(12)
        got, flags = [], []

        def callback(indata, frames, time_info, status):
            got.append(np.array(indata[:, 0]))
            flags.append(bool(status))
        feed = replay_input.Feed(signal, ring_s=self.LONG_RING_S)
        self.play(feed, callback)
        self.assertEqual(len(got), 12)
        self.assertTrue(np.array_equal(np.concatenate(got), signal))
        self.assertEqual(feed.dropped, 0)
        self.assertEqual((feed.flags_sent, any(flags)), (0, False))

    def test_it_is_paced_in_real_time(self):
        feed = replay_input.Feed(self.signal(10))
        started = time.perf_counter()
        self.play(feed, lambda *args: None)
        self.assertGreater(time.perf_counter() - started, 10 * replay_input.PERIOD_S * 0.9)

    def test_a_callback_held_past_the_ring_loses_blocks_and_flags_an_overflow(self):
        import sounddevice as sd
        signal = self.signal(30)
        seen = []

        def callback(indata, frames, time_info, status):
            seen.append((int(indata[0, 0]), bool(status.input_overflow)))
            if len(seen) == 3:
                time.sleep(0.4)               # 13 blocks pass; the ring holds ~3 (100 ms)
        feed = replay_input.Feed(signal, ring_s=0.1)
        self.play(feed, callback)
        self.assertGreater(feed.dropped, 5)
        # a stall of the machine beside the held callback gives a further overflow (#262): every
        # overflow sent must reach the callback as a flag, and no block may go missing uncounted
        self.assertGreaterEqual(feed.flags_sent, 1)
        self.assertEqual(sum(1 for _, flag in seen if flag), feed.flags_sent)
        self.assertEqual(feed.delivered + feed.dropped, 30)
        # the block after the hole carries the flag, and the blocks that did arrive are in order
        firsts = [value for value, _ in seen]
        self.assertEqual(firsts, sorted(firsts))
        self.assertIsNotNone(sd)

    def test_a_callback_within_the_ring_loses_nothing(self):
        # the callback is quick, so it is within the ring; the ring outlasts any stall, so a stall
        # of the pacing thread cannot drop a block either (#90, #262)
        feed = replay_input.Feed(self.signal(20), ring_s=self.LONG_RING_S)
        self.play(feed, lambda *args: time.sleep(0.015))
        self.assertEqual((feed.dropped, feed.flags_sent), (0, 0))

    def test_a_wav_of_another_rate_is_converted_and_padded_to_whole_blocks(self):
        folder = tempfile.mkdtemp(prefix='replay-wav-')
        path = os.path.join(folder, 'a.wav')
        sf.write(path, (np.sin(np.arange(24100) / 20) * 8000).astype(np.int16), 24000)
        audio = replay_input.load_wav(path)
        self.assertEqual(audio.dtype, np.int16)
        self.assertEqual(audio.size % replay_input.BLOCK, 0)
        self.assertAlmostEqual(audio.size / 16000, 24100 / 24000, delta=0.04)

    def test_an_empty_wav_is_refused(self):
        folder = tempfile.mkdtemp(prefix='replay-wav-')
        path = os.path.join(folder, 'empty.wav')
        sf.write(path, np.zeros(0, dtype=np.int16), 16000)
        with self.assertRaises(ValueError):
            replay_input.load_wav(path)


class ReplayThroughTheApplication(Isolated):
    """The real ContinuousRecorder, post-processing and typing worker, fed from a WAV."""

    BURSTS = 2

    def setUp(self):
        super().setUp()
        self.config = patched_config(self)
        self.recordings = tempfile.mkdtemp(prefix='replay-user-recordings-')
        self.config.config['recording_options'].update({
            'recording_mode': 'continuous', 'silence_duration': 300, 'min_duration': 100,
            'use_previous_context': False})
        self.config.config['post_processing'].update({'opencc_config': 's2tw'})
        self.config.config['model_options']['whispercpp']['server_path'] = '/opt/whisper-server'
        self.config.config['misc'].update({
            'print_to_terminal': False, 'save_recordings': 3, 'noise_on_completion': True,
            'recordings_dir': self.recordings, 'status_indicator': False})
        app_paths.configure(recordings_dir=self.recordings, log_dir=self.folder)
        audio_stats.reset()
        self.addCleanup(audio_stats.reset)
        self.addCleanup(audio_stats.flush)
        os.environ.pop(app_paths.RECORDINGS_ENV, None)
        self.wav = os.path.join(self.folder, 'speech.wav')
        sf.write(self.wav, stall_probe.speech_signal(self.BURSTS, 0.8, 0.6), 16000)
        self.host = build_app(self)
        self.host.rec_indicator = None
        self.host.tray = mock.MagicMock()
        self.host.chime = mock.Mock()
        self.host.local_model = FakeEngine()
        self.addCleanup(self.host.typist.close)
        self.typewrite = self.host.input_simulator.typewrite
        self.paste_into = self.host.input_simulator.paste_into       # #75, before the replay swaps it
        self.key_listener = self.host.key_listener
        self.key_start = self.key_listener.start
        delay = mock.patch.object(debug_trace, 'REPLAY_START_DELAY_MS', 0)
        delay.start()
        self.addCleanup(delay.stop)

    def replay(self, *extra, ring_ms=600_000):
        """`ring_ms`: how long the device keeps sound that nobody fetched. Longer than the whole run here,
        because with the 100 ms of a real one a process that stands still loses a part of the speech, and
        rightly: one burst of the two was not there any more to be cut."""
        options = debug_trace.parse_options(
            ['--replay', self.wav, '--replay-ring-ms', str(ring_ms), *extra], {})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            session = debug_trace.attach(self.host, options)
            self.addCleanup(session.stop)
            self.assertTrue(run_event_loop(lambda: session.replay.done, 40), out.getvalue())
            # the typing worker's last timing line is written from its thread
            deadline = time.monotonic() + 5
            while out.getvalue().count('timing:') < self.BURSTS and time.monotonic() < deadline:
                time.sleep(0.01)
            session.stop()
        return session, out.getvalue()

    def test_the_wav_is_cut_and_transcribed_like_a_live_session_and_nothing_is_typed(self):
        session, output = self.replay()
        replay = session.replay
        self.assertEqual(self.host.result_thread.segments_cut, self.BURSTS)
        # #75: a continuous session types nothing until it ends, then pastes all of it once; that
        # one paste (paste_into) is what a replay must not make
        self.assertEqual(replay.suppressed, 1)
        self.typewrite.assert_not_called()                 # the real typing path never ran
        self.paste_into.assert_not_called()                # ... nor the session's paste
        self.assertEqual(output.count('replay: result '), 1)
        self.assertEqual(output.count('timing:'), self.BURSTS)
        self.assertEqual(output.count('typing=suppressed'), self.BURSTS)
        self.assertIn('replay: finished; 1 result(s) not typed', output)
        self.assertIn('typing and pasting are suppressed', output)

    def test_the_end_of_the_session_still_queued_when_the_recorder_ends_is_waited_for(self):
        # The recorder's last signals are queued for the GUI thread. Here the recorder ends while
        # that thread is inside the replay's own poll, so they cannot have been delivered yet (on
        # a loaded machine that happened by itself). Finishing there would put the real paste
        # back just before the session's paste is made.
        poll = debug_trace.Replay.poll

        def poll_once_the_recorder_has_ended(replay):
            poll(replay) if not replay._stop_sent else None
            if replay._stop_sent:
                self.assertTrue(self.host.result_thread.wait(20000))
                poll(replay)
        with mock.patch.object(debug_trace.Replay, 'poll', poll_once_the_recorder_has_ended):
            session, output = self.replay()
        self.assertEqual(session.replay.suppressed, 1)
        self.paste_into.assert_not_called()
        self.assertIn('replay: finished; 1 result(s) not typed', output)

    def test_the_text_of_the_results_is_not_logged(self):
        _, output = self.replay()
        for fragment in (SIMPLIFIED, '軟體', '文件'):
            self.assertNotIn(fragment, output)

    def test_the_hotkey_is_off_and_cannot_be_rearmed(self):
        self.replay()
        self.key_listener.stop.assert_called()
        # while it ran start() was a no-op; afterwards it is the real one again
        self.assertIs(self.key_listener.start, self.key_start)

    def test_recordings_go_to_a_folder_of_their_own_not_the_users(self):
        self.assertEqual(os.listdir(self.recordings), [])
        session, _ = self.replay()
        self.assertEqual(os.listdir(self.recordings), [])
        saved = os.path.join(app_paths.user_data_dir(), 'replay-recordings')
        self.assertTrue([n for n in os.listdir(saved) if n.endswith('.wav')])
        # nothing of it in the log folder, which people are asked to send (#540)
        self.assertEqual(sorted(os.listdir(self.folder)), ['speech.wav', 'stall-traces.log'])
        self.assertNotIn(app_paths.RECORDINGS_ENV, os.environ)       # put back

    def test_a_replay_with_the_exit_flag_quits_the_application_after_the_last_result(self):
        self.replay('--replay-exit')
        # #362: the log does not say that somebody chose Exit
        self.host.exit_app_mock.assert_called_once_with('the replay has finished')

    def test_without_the_exit_flag_the_application_stays_up(self):
        self.replay()
        self.host.exit_app_mock.assert_not_called()

    def test_a_slow_callback_shows_up_as_an_overflow_counted_by_the_recorder(self):
        original = audio_stats.note_callback
        calls = [0]

        def held(status):
            calls[0] += 1
            if calls[0] == 5:
                time.sleep(0.45)
            return original(status)
        with mock.patch.object(audio_stats, 'note_callback', held):
            session, output = self.replay(ring_ms=100)
        feed = session.replay.feed
        self.assertGreaterEqual(feed.flags_sent, 1)
        self.assertGreater(feed.dropped, 3)
        self.assertEqual(audio_stats.snapshot()['input_overflow'], feed.flags_sent)
        self.assertRegex(output, r'replay: finished;.*, [1-9]\d* dropped by the ring, [1-9]\d* overflow')

    def test_an_unreadable_file_is_reported_and_the_application_survives(self):
        self.wav = os.path.join(self.folder, 'missing.wav')
        options = debug_trace.parse_options(['--replay', self.wav], {})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            session = debug_trace.attach(self.host, options)
            self.addCleanup(session.stop)
            self.assertTrue(run_event_loop(lambda: session.replay.done, 10))
        self.assertIn('replay: cannot read', out.getvalue())
        self.assertIsNone(self.host.result_thread)
        self.typewrite.assert_not_called()
        self.paste_into.assert_not_called()

    def test_the_replay_waits_for_an_engine_that_is_still_loading(self):
        # #50: the engine is built off the GUI thread, so it may not exist one second after start.
        self.host._engine_loading = True
        self.host._engine_ready_callbacks = []
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            session = debug_trace.attach(
                self.host, debug_trace.parse_options(['--replay', self.wav], {}))
            self.addCleanup(session.stop)
            self.assertTrue(run_event_loop(lambda: self.host._engine_ready_callbacks, 5))
            self.assertFalse(session.replay.started)
            self.host._engine_loading = False
            for callback in self.host._engine_ready_callbacks:
                callback()
            self.assertTrue(session.replay.started)
            self.assertTrue(run_event_loop(lambda: session.replay.done, 40), out.getvalue())

    def test_the_users_recordings_variable_is_put_back_and_survives_an_unreadable_file(self):
        os.environ[app_paths.RECORDINGS_ENV] = '/users/own/folder'
        self.addCleanup(os.environ.pop, app_paths.RECORDINGS_ENV, None)
        self.replay()
        self.assertEqual(os.environ[app_paths.RECORDINGS_ENV], '/users/own/folder')
        self.wav = os.path.join(self.folder, 'missing.wav')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            session = debug_trace.attach(
                self.host, debug_trace.parse_options(['--replay', self.wav], {}))
            self.addCleanup(session.stop)
            self.assertTrue(run_event_loop(lambda: session.replay.done, 10))
        self.assertEqual(os.environ[app_paths.RECORDINGS_ENV], '/users/own/folder')

    def test_the_stall_log_is_written_during_a_replay(self):
        self.replay()
        path = os.path.join(self.folder, 'stall-traces.log')
        self.assertTrue(os.path.exists(path))
        with open(path, encoding='utf-8') as handle:
            self.assertIn('stall detector started', handle.read())


class MainWiring(unittest.TestCase):
    def test_main_installs_the_stamps_and_attaches_only_through_the_two_entry_points(self):
        import ast
        with open(os.path.join(REPO, 'src', 'whispernib', 'main.py'), encoding='utf-8') as handle:
            source = handle.read()
        calls = set(re.findall(r'debug_trace\.(\w+)\(', source))
        self.assertEqual(calls, {'install_log_stamps', 'attach'})
        ast.parse(source)


if __name__ == '__main__':
    unittest.main(verbosity=2)
