# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 stage 1: the live Whisper preview while recording (whisper_stream.py).

Pinned here, all with a fake engine (torch is never imported):
  - a step reads exactly the sound it may read: step k gets need(k) s and runs only once that much
    has arrived; the closing step of a long piece gets the sound up to the cut, which is the
    quietest 100 ms between CUT_AFTER and need(k) and never looks at later sound;
  - the preview is (final, provisional), emitted when it changes; a reset starts over;
  - a failing load, a failing step and SLOW_STEPS slow steps in a row end the preview for the take;
    close() never waits and stops a running step at its next token;
  - start_for_take() starts nothing (no take id, no thread, no import) while the setting is off or
    the capability is missing;
  - the recorder: with a preview whose step hangs or whose load fails, the take's audio, its text
    and the moment transcribe() starts are what they are without a preview.

Run:  QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_whisper_stream -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QFontMetricsF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import streaming_partials as sp  # noqa: E402
from whisperwriter import whisper_stream as ws  # noqa: E402
from whisperwriter.result_thread import ResultThread  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
from rewrite_specs.test_result_thread_spec import AudioScript  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402

FRAME = 480
SR = ws.SAMPLE_RATE


def samples(seconds):
    return int(round(seconds * SR))


class FakePiece:
    def __init__(self, engine):
        self.engine = engine

    def step(self, x, k, last, cancelled):
        self.engine.calls.append((self, k, len(x), last))
        self.engine.hook(cancelled)
        if self.engine.fail:
            raise RuntimeError('boom')
        if last:
            return 'F', ''
        return 'a' * (k - 1), 'b'


class FakeEngine:
    """Records every step; `hook(cancelled)` runs inside each step (to block or to be slow)."""

    def __init__(self, fail=False, hook=None):
        self.calls = []
        self.fail = fail
        self.hook = hook or (lambda cancelled: None)

    def new_piece(self):
        return FakePiece(self)


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.items = []

    def __call__(self, final, provisional):
        with self.lock:
            self.items.append((final, provisional))

    def all(self):
        with self.lock:
            return list(self.items)


def feed_seconds(worker, seconds, value=1000):
    """Whole frames of a constant value covering `seconds`."""
    for _ in range(-(-samples(seconds) // FRAME)):
        worker.feed(np.full(FRAME, value, dtype=np.int16))


class Base(unittest.TestCase):
    def make(self, engine, **kw):
        emitted = Recorder()
        worker = ws.PreviewWorker(lambda: engine, emitted, **kw)
        self.addCleanup(worker.close, 5.0)
        return worker, emitted

    def wait(self, condition, what):
        assert_within(self, condition, what, pump=sleep_pump)


class Schedule(unittest.TestCase):
    def test_need_and_closes_follow_the_prototype(self):
        self.assertAlmostEqual(ws.need(1), 4.03)
        self.assertAlmostEqual(ws.need(11), 24.03)
        self.assertEqual([k for k in range(1, 20) if ws.closes(k)][0], 12)    # 26.03 s

    def test_the_cut_is_the_quietest_spot_it_may_read_and_never_later_sound(self):
        x = np.full(samples(31), 0.5, np.float32)
        x[samples(25.0):samples(25.1)] = 0.1        # quiet, inside what step 12 reads
        x[samples(26.5):samples(26.6)] = 0.0        # quieter, but after need(12) = 26.03 s
        cut = ws.quiet_cut(x, 12)
        self.assertEqual(cut, samples(25.05))
        x[samples(26.5):samples(26.6)] = 0.5
        self.assertEqual(ws.quiet_cut(x, 12), cut)      # later sound changes nothing

    def test_the_last_window_before_need_counts(self):
        x = np.full(samples(27), 0.5, np.float32)
        lo = samples(25.9)
        x[lo:lo + SR // 10] = 0.0                    # the last whole 100 ms before 26.03 s
        self.assertEqual(ws.quiet_cut(x, 12), lo + SR // 20)


class Worker(Base):
    def test_a_step_runs_only_once_its_sound_is_there_and_reads_exactly_that(self):
        engine = FakeEngine()
        worker, emitted = self.make(engine)
        feed_seconds(worker, ws.need(2) - 0.05)
        self.wait(lambda: len(engine.calls) == 1, 'step 1')
        feed_seconds(worker, 0.06)
        self.wait(lambda: len(engine.calls) == 2, 'step 2')
        self.assertEqual([(k, n, last) for _, k, n, last in engine.calls],
                         [(1, samples(ws.need(1)), False), (2, samples(ws.need(2)), False)])

    def test_the_preview_is_final_and_provisional_and_sent_when_it_changes(self):
        engine = FakeEngine()
        worker, emitted = self.make(engine)
        feed_seconds(worker, ws.need(3))
        self.wait(lambda: len(emitted.all()) == 3, 'three previews')
        self.assertEqual(emitted.all(), [('', 'b'), ('a', 'b'), ('aa', 'b')])

    def test_a_long_take_is_cut_and_the_next_piece_carries_on(self):
        engine = FakeEngine()
        worker, emitted = self.make(engine)
        feed_seconds(worker, ws.need(12) + ws.need(1))
        self.wait(lambda: len(engine.calls) == 13, 'the closing step and one more')
        closing = engine.calls[11]
        self.assertEqual((closing[1], closing[3]), (12, True))
        self.assertGreaterEqual(closing[2], samples(ws.CUT_AFTER))
        self.assertLessEqual(closing[2], samples(ws.need(12)))
        nxt = engine.calls[12]
        self.assertIsNot(nxt[0], closing[0])
        self.assertEqual((nxt[1], nxt[3]), (1, False))
        self.assertEqual(emitted.all()[-2:], [('F', ''), ('F', 'b')])

    def test_a_reset_starts_over_and_clears_the_preview(self):
        engine = FakeEngine()
        worker, emitted = self.make(engine)
        feed_seconds(worker, ws.need(1))
        self.wait(lambda: emitted.all() == [('', 'b')], 'the first preview')
        worker.reset()
        feed_seconds(worker, ws.need(1))
        self.wait(lambda: len(engine.calls) == 2, 'step 1 of the new utterance')
        self.assertEqual(engine.calls[1][1], 1)
        self.assertIsNot(engine.calls[1][0], engine.calls[0][0])
        self.assertEqual(emitted.all(), [('', 'b'), ('', ''), ('', 'b')])

    def test_a_load_that_fails_ends_the_preview_quietly(self):
        emitted = Recorder()

        def source():
            raise RuntimeError('no CUDA')
        with self.assertLogs('whisper_stream', 'ERROR'):
            worker = ws.PreviewWorker(source, emitted)
            self.addCleanup(worker.close, 5.0)
            self.wait(lambda: not worker.is_alive(), 'the worker to end')
        feed_seconds(worker, ws.need(2))
        worker.close()
        self.assertTrue(worker.failed)
        self.assertEqual(emitted.all(), [])

    def test_a_step_that_fails_ends_the_preview_for_the_take(self):
        engine = FakeEngine(fail=True)
        with self.assertLogs('whisper_stream', 'ERROR'):
            worker, emitted = self.make(engine)
            feed_seconds(worker, ws.need(1))
            self.wait(lambda: worker.failed, 'the failure')
        feed_seconds(worker, ws.need(3))
        worker.close(5.0)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(emitted.all(), [])

    def slow_run(self, slow):
        """Steps whose fake time is 2.5 s (slow) or 0.1 s, in that order, then 0.1 s."""
        now = [0.0]
        times = list(slow)

        def hook(cancelled):
            now[0] += 2.5 if (times and times.pop(0)) else 0.1
        engine = FakeEngine(hook=hook)
        worker, emitted = self.make(engine, clock=lambda: now[0])
        feed_seconds(worker, ws.need(5))
        return engine, worker, emitted

    def test_slow_steps_in_a_row_end_the_preview_and_clear_it(self):
        with self.assertLogs('whisper_stream', 'WARNING'):
            engine, worker, emitted = self.slow_run([True] * 5)
            self.wait(lambda: worker.failed, 'the preview to give up')
        feed_seconds(worker, ws.need(2))
        worker.close(5.0)
        self.assertEqual(len(engine.calls), ws.SLOW_STEPS)
        self.assertEqual(emitted.all()[-1], ('', ''))

    def test_slow_steps_with_a_fast_one_between_go_on(self):
        # the positive control of the test above: the same run with one fast step goes on
        engine, worker, emitted = self.slow_run([True, True, False, True, True])
        self.wait(lambda: len(engine.calls) == 5, 'all five steps')
        self.assertFalse(worker.failed)

    def test_close_does_not_wait_and_stops_a_running_step(self):
        running, stopped = threading.Event(), threading.Event()

        def hook(cancelled):
            running.set()
            while not cancelled():
                time.sleep(0.005)
            stopped.set()
            raise ws.Cancelled()
        engine = FakeEngine(hook=hook)
        worker, emitted = self.make(engine)
        feed_seconds(worker, ws.need(1))
        self.wait(running.is_set, 'the step to start')
        started = time.monotonic()
        worker.close()
        self.assertLess(time.monotonic() - started, 0.5)
        self.wait(lambda: not worker.is_alive(), 'the worker to end')
        self.assertTrue(stopped.is_set())
        self.assertEqual(emitted.all(), [])


class ConfigBase(unittest.TestCase):
    recording = {'recording_mode': 'press_to_toggle', 'silence_duration': 100,
                 'min_duration': 100}

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['recording_options'].update(self.recording)
        self.cm = cm
        self.transcribed = []
        for p in (mock.patch.object(ConfigManager, '_instance', cm),
                  mock.patch.object(ConfigManager, 'console_print', lambda m: None),
                  mock.patch.object(rt_mod, 'transcribe', self.fake_transcribe),
                  mock.patch.object(rt_mod, 'resolve_input_device', lambda value: None)):
            p.start()
            self.addCleanup(p.stop)

    def fake_transcribe(self, audio, model, context=None, **kwargs):
        self.transcribed.append(np.array(audio))
        return 'FINAL'


class ModelFolder(unittest.TestCase):
    def folder(self, encoder=True, config=True, rule=None):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(d, ignore_errors=True))
        if encoder:
            open(os.path.join(d, ws.ENCODER_FILE), 'wb').close()
        os.makedirs(os.path.join(d, ws.BASE_FOLDER))
        if config:
            open(os.path.join(d, ws.BASE_FOLDER, 'config.json'), 'w').close()
        if rule is not None:
            with open(os.path.join(d, ws.RULE_FILE), 'w', encoding='utf-8') as f:
                f.write(rule)
        return d

    def test_a_complete_folder_with_the_default_rule(self):
        got = ws.find_model(self.folder())
        self.assertEqual(got['rule'], ws.RULE_DEFAULTS)

    def test_the_rule_file_overrides_known_keys_only(self):
        got = ws.find_model(self.folder(rule='{"pad": 2.0, "other": 1}'))
        self.assertEqual(got['rule']['pad'], 2.0)
        self.assertNotIn('other', got['rule'])

    def test_a_missing_part_or_a_broken_rule_is_no_model(self):
        self.assertIsNone(ws.find_model(self.folder(encoder=False)))
        self.assertIsNone(ws.find_model(self.folder(config=False)))
        with self.assertLogs('whisper_stream', 'WARNING'):
            self.assertIsNone(ws.find_model(self.folder(rule='{')))
        self.assertIsNone(ws.find_model(None))


class StartForTake(ConfigBase):
    def test_the_default_is_off_and_starts_nothing_not_even_a_take(self):
        self.assertFalse(self.cm.config['misc']['whisper_stream_preview'])
        before = sp.current_take()
        with mock.patch.object(ws, 'PreviewWorker') as worker:
            self.assertIsNone(ws.start_for_take(lambda *a: None))
        worker.assert_not_called()
        self.assertEqual(sp.current_take(), before)

    def test_on_without_the_capability_starts_nothing(self):
        self.cm.config['misc']['whisper_stream_preview'] = True
        for model, capable in ((None, True), ({'rule': ws.RULE_DEFAULTS}, False)):
            with mock.patch.object(ws, 'PreviewWorker') as worker, \
                    mock.patch.object(ws, 'find_model', return_value=model), \
                    mock.patch.object(ws, 'available', return_value=capable):
                self.assertIsNone(ws.start_for_take(lambda *a: None))
            worker.assert_not_called()

    def test_each_take_reads_the_setting_again(self):
        # misc.whisper_stream_preview is `live`: the next take sees a change
        paths = {'encoder': 'e', 'base': 'b', 'rule': dict(ws.RULE_DEFAULTS)}
        with mock.patch.object(ws, 'PreviewWorker') as worker, \
                mock.patch.object(ws, 'find_model', return_value=paths), \
                mock.patch.object(ws, 'available', return_value=True):
            self.assertIsNone(ws.start_for_take(lambda *a: None))
            self.cm.config['misc']['whisper_stream_preview'] = True
            self.assertIs(ws.start_for_take(lambda *a: None), worker.return_value)
            self.cm.config['misc']['whisper_stream_preview'] = False
            self.assertIsNone(ws.start_for_take(lambda *a: None))
        worker.assert_called_once()

    def test_on_with_everything_starts_a_worker_with_a_new_take_and_no_torch(self):
        self.cm.config['misc']['whisper_stream_preview'] = True
        paths = {'encoder': 'e', 'base': 'b', 'rule': dict(ws.RULE_DEFAULTS)}
        seen = []
        before = set(sys.modules)
        with mock.patch.object(ws, 'PreviewWorker') as worker, \
                mock.patch.object(ws, 'find_model', return_value=paths), \
                mock.patch.object(ws, 'available', return_value=True):
            ws.start_for_take(lambda *a: seen.append(a))
            take = sp.current_take()
            worker.call_args.args[1]('x', 'y')
        self.assertEqual(seen, [(take, 'x', 'y')])
        # what the call imported, not what the process holds: another module of the same shard
        # may have imported torch already (faster_whisper does where torch is installed, #166)
        imported = [name for name in set(sys.modules) - before
                    if name.split('.')[0] == 'torch' or name.endswith('whisper_stream_engine')]
        self.assertEqual(imported, [])

    def test_the_recorder_prefers_the_whisper_preview_and_falls_back_to_the_partials(self):
        recorder = mock.Mock()
        with mock.patch.object(rt_mod.whisper_stream, 'start_for_take', return_value='W'), \
                mock.patch.object(rt_mod.streaming_partials, 'start_for_take') as partials:
            self.assertEqual(rt_mod.start_preview(recorder), 'W')
        partials.assert_not_called()
        with mock.patch.object(rt_mod.whisper_stream, 'start_for_take', return_value=None), \
                mock.patch.object(rt_mod.streaming_partials, 'start_for_take', return_value='P'):
            self.assertEqual(rt_mod.start_preview(recorder), 'P')


class SharedEngine(unittest.TestCase):
    def test_a_failed_load_is_not_tried_again(self):
        paths = {'encoder': 'e-fail', 'base': 'b', 'rule': dict(ws.RULE_DEFAULTS)}
        self.addCleanup(ws._engine.clear)
        fake = mock.Mock()
        fake.load.side_effect = RuntimeError('GPU full')
        with mock.patch.dict(sys.modules, {'whisperwriter.whisper_stream_engine': fake}):
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    ws.shared_engine(paths)
        self.assertEqual(fake.load.call_count, 1)

    def test_the_loaded_model_is_left_out_of_later_collections(self):
        """A full collection walks every tracked object while holding the GIL: with the model in
        memory (about 370 000 objects) one took 0.13 s, the recorder's thread waited for it and
        three blocks of the take were lost. The load runs with the collector off and ends by
        moving what exists to the permanent generation, which no collection walks."""
        paths = {'encoder': 'e-freeze', 'base': 'b', 'rule': dict(ws.RULE_DEFAULTS)}
        self.addCleanup(ws._engine.clear)
        self.addCleanup(gc.unfreeze)
        self.assertTrue(gc.isenabled())
        during = []

        def load(paths, gpu_gb):
            during.append(gc.isenabled())
            return [{'layer': i} for i in range(20000)]
        fake = mock.Mock()
        fake.load.side_effect = load
        before = gc.get_freeze_count()
        with mock.patch.dict(sys.modules, {'whisperwriter.whisper_stream_engine': fake}):
            engine = ws.shared_engine(paths)
        self.assertEqual(during, [False])
        self.assertTrue(gc.isenabled())
        self.assertGreaterEqual(gc.get_freeze_count() - before, len(engine))

    def test_a_failed_load_turns_the_collector_back_on_and_freezes_nothing(self):
        paths = {'encoder': 'e-fail-gc', 'base': 'b', 'rule': dict(ws.RULE_DEFAULTS)}
        self.addCleanup(ws._engine.clear)
        self.addCleanup(gc.unfreeze)
        self.assertTrue(gc.isenabled())
        fake = mock.Mock()
        fake.load.side_effect = RuntimeError('GPU full')
        before = gc.get_freeze_count()
        with mock.patch.dict(sys.modules, {'whisperwriter.whisper_stream_engine': fake}):
            with self.assertRaises(RuntimeError):
                ws.shared_engine(paths)
        self.assertTrue(gc.isenabled())
        self.assertEqual(gc.get_freeze_count(), before)

    def test_a_loaded_engine_is_shared(self):
        paths = {'encoder': 'e-ok', 'base': 'b', 'rule': dict(ws.RULE_DEFAULTS)}
        self.addCleanup(ws._engine.clear)
        fake = mock.Mock()
        with mock.patch.dict(sys.modules, {'whisperwriter.whisper_stream_engine': fake}):
            first, second = ws.shared_engine(paths), ws.shared_engine(paths)
        self.assertIs(first, second)
        self.assertEqual(fake.load.call_count, 1)


class TheTakeIsUnchanged(ConfigBase):
    """A preview that hangs or fails leaves the take as it is without one: the same audio goes to
    transcribe(), the same text comes out, and transcribe() does not wait for the preview."""
    SECONDS = 5.0

    def record(self, start, before_stop=None):
        """One take of SECONDS s through ResultThread.run() with `start` as the preview starter;
        `before_stop()` runs after the last block, before the key is released."""
        self.transcribed = []
        rng = np.random.default_rng(7)
        values = rng.integers(-3000, 3000, size=(samples(self.SECONDS) // FRAME, FRAME))
        blocks = [v.astype(np.int16)[:, None] for v in values]
        recorder = ResultThread('MODEL')
        texts = []
        recorder.resultSignal.connect(texts.append)
        script = AudioScript(blocks + ([before_stop] if before_stop else []),
                             on_exhausted=recorder.stop_recording)
        with mock.patch.object(rt_mod, 'start_preview', start), \
                mock.patch.object(rt_mod, 'sd', script), \
                mock.patch.object(rt_mod, 'Event', script.event_factory()):
            recorder.run()
        APP.processEvents()
        return self.transcribed, texts

    def test_a_hanging_preview(self):
        base_audio, base_text = self.record(lambda recorder: None)
        running, release = threading.Event(), threading.Event()
        state = {}

        def hook(cancelled):
            running.set()
            release.wait(30)                # a GPU step that does not even look at the cancel
        workers = []

        def start(recorder):
            w = ws.PreviewWorker(lambda: FakeEngine(hook=hook), lambda f, p: None)
            workers.append(w)
            self.addCleanup(w.close, 5.0)
            self.addCleanup(release.set)
            return w

        original = self.fake_transcribe

        def stop_after_the_step_started():
            running.wait(10)
            state['stopped'] = time.monotonic()

        def transcribe(audio, model, **kw):
            state['waited'] = time.monotonic() - state['stopped']
            state['step still running'] = not release.is_set() and workers[0].is_alive()
            return original(audio, model, **kw)
        with mock.patch.object(rt_mod, 'transcribe', transcribe):
            # the take ends while the preview's step runs (it started on the take's first 4 s)
            audio, text = self.record(start, before_stop=stop_after_the_step_started)
        self.assertTrue(state['step still running'])
        # one-sided: a stall only makes it longer; the 30 s step would make it 30 s
        self.assertLess(state['waited'], 1.0)
        self.assertEqual(len(audio), 1)
        np.testing.assert_array_equal(audio[0], base_audio[0])
        self.assertEqual(text, base_text)

    def test_a_preview_whose_load_fails(self):
        base_audio, base_text = self.record(lambda recorder: None)

        def source():
            raise RuntimeError('out of GPU memory')

        def start(recorder):
            w = ws.PreviewWorker(source, lambda f, p: None)
            self.addCleanup(w.close, 5.0)
            return w
        with self.assertLogs('whisper_stream', 'ERROR'):
            audio, text = self.record(start)
        np.testing.assert_array_equal(audio[0], base_audio[0])
        self.assertEqual(text, base_text)


class PreviewInTheBox(unittest.TestCase):
    """The preview in the transcript box beside REC: final text in the box's colour, the
    provisional text after it in grey; only while recording and only for the newest take."""

    def setUp(self):
        from test_transcript_box import FakeScreen
        from whisperwriter.ui.rec_indicator import RecIndicator
        self.screen = QRect(0, 0, 1600, 900)
        self.badge = RecIndicator(compositor_probe=lambda: False, position_source=lambda: 'top',
                                  playful_source=lambda: False,
                                  transcript_font_source=lambda: 'label',
                                  transcript_typing_source=lambda: 0,
                                  opacity_source=lambda: 100)
        self.badge._screen_for_label = lambda: FakeScreen(self.screen)
        self.box = self.badge.transcript_box()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.box.hide)
        self.take = sp.begin_take()

    def test_final_then_provisional_in_the_box(self):
        self.badge.updateStatus('recording')
        self.badge.set_preview(self.take, '今天天氣', '很好')
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.text(), '今天天氣很好')
        self.assertEqual(self.box.provisional(), '很好')
        self.assertEqual(self.box.line_runs(0), [('今天天氣', False), ('很好', True)])
        self.assertLess(self.box.provisional_color().alphaF(), self.box.text_color().alphaF())

    def test_the_provisional_part_is_drawn_lighter_than_the_final_part(self):
        self.badge.updateStatus('recording')
        self.badge.set_preview(self.take, '國國國國', '國國國國')
        image = self.box.grab().toImage()
        dpr = image.devicePixelRatio()
        metrics = QFontMetricsF(self.box.font())
        x0 = self.box.line_x(0)
        middle = x0 + metrics.horizontalAdvance('國國國國')
        end = middle + metrics.horizontalAdvance('國國國國')

        def darkest(left, right):
            return min(image.pixelColor(x, y).lightness()
                       for x in range(int(left * dpr) + 2, int(right * dpr) - 2)
                       for y in range(image.height()))
        final, provisional = darkest(x0, middle), darkest(middle, end)
        background = image.pixelColor(1, image.height() // 2).lightness()
        self.assertLess(final, provisional - 20, (final, provisional, background))
        self.assertLess(provisional, background - 20, (final, provisional, background))

    def test_an_older_take_and_a_label_that_is_not_recording_are_ignored(self):
        self.badge.set_preview(self.take, 'x', 'y')
        self.assertEqual(self.badge.preview(), ('', ''))
        self.badge.updateStatus('recording')
        newer = sp.begin_take()
        self.badge.set_preview(self.take, 'late', '')
        self.assertEqual(self.badge.preview(), ('', ''))
        self.badge.set_preview(newer, '好', '')
        self.assertEqual(self.badge.preview(), ('好', ''))

    def test_the_end_of_a_take_keeps_the_preview_until_its_result(self):
        # #234 round 3: Transcribing holds the preview (with the spinner) for the result
        self.badge.updateStatus('recording')
        self.badge.set_preview(self.take, '好', '的')
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.preview(), ('', ''))
        self.assertEqual(self.badge.held_previews(), [('好', '的')])
        self.assertTrue(self.box.isVisible())
        self.assertTrue(self.box.recognising())
        self.badge.updateStatus('idle')
        self.assertTrue(self.box.isVisible())
        self.badge.take_result('好的。')
        self.assertFalse(self.box.isVisible())      # no typing here: nothing to animate, closed

    def test_an_error_after_the_take_drops_the_preview_and_closes_the_box(self):
        self.badge.updateStatus('recording')
        self.badge.set_preview(self.take, '好', '的')
        self.badge.updateStatus('transcribing')
        self.badge.updateStatus('error')
        self.assertEqual(self.badge.held_previews(), [])
        self.assertFalse(self.box.isVisible())

    def test_hiding_the_label_drops_the_preview_and_closes_the_box(self):
        self.badge.updateStatus('recording')
        self.badge.set_preview(self.take, '好', '的')
        self.badge.updateStatus('idle')
        self.assertEqual(self.badge.preview(), ('', ''))
        self.assertFalse(self.box.isVisible())

    def test_a_continuous_session_shows_its_text_then_the_preview(self):
        self.badge.updateStatus('recording')
        self.badge.set_session_text('第一句。')
        self.badge.set_preview(self.take, '第二', '句')
        self.assertEqual(self.box.text(), '第一句。第二句')
        self.assertEqual(self.box.provisional(), '句')
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.box.text(), '第一句。第二句')     # held for its text (#234 round 3)
        self.assertEqual(self.box.provisional(), '句')
        self.badge.set_session_text('第一句。第二句。')
        self.assertEqual(self.box.text(), '第一句。第二句。')
        self.assertEqual(self.box.provisional(), '')

    def test_whitespace_is_collapsed_and_the_space_between_kept(self):
        self.badge.updateStatus('recording')
        self.badge.set_preview(self.take, 'hello  big ', 'world\n')
        self.assertEqual(self.badge.preview(), ('hello big', ' world'))


class SettingVisibility(unittest.TestCase):
    KEYS = ('misc', 'whisper_stream_preview')

    def verdict(self, capabilities, platform='linux'):
        env = config_models.Environment(platform, frozenset(capabilities))
        values = {'misc': {'status_indicator': True, 'whisper_stream_preview': False}}
        return config_models.applicability(self.KEYS, values, env)

    def test_hidden_without_the_capability(self):
        v = self.verdict(())
        self.assertFalse(v.applies)
        self.assertTrue(v.hidden)

    def test_offered_with_the_capability_on_linux_and_windows(self):
        # Windows since #208: whisper-server's preview (test_whispercpp_preview.py)
        for platform in ('linux', 'win32'):
            self.assertTrue(self.verdict({'whisper_stream'}, platform).applies)
            self.assertFalse(self.verdict({'whisper_stream'}, platform).hidden)
        self.assertTrue(self.verdict({'whisper_stream'}, 'darwin').hidden)

    def test_off_by_default_and_live(self):
        field = config_models.Misc.model_fields['whisper_stream_preview']
        self.assertIs(field.default, False)
        self.assertEqual(field.json_schema_extra['apply'], 'live')


class Capability(unittest.TestCase):
    def test_every_part_is_needed(self):
        parts = {'torch_importable': True, 'nvidia_gpu_present': True}
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ws.MODEL_FOLDER, ws.BASE_FOLDER))
            open(os.path.join(d, ws.MODEL_FOLDER, ws.ENCODER_FILE), 'wb').close()
            open(os.path.join(d, ws.MODEL_FOLDER, ws.BASE_FOLDER, 'config.json'), 'w').close()
            with mock.patch.object(ws, 'model_dir', return_value=os.path.join(d, ws.MODEL_FOLDER)), \
                    mock.patch.object(ws.sys, 'platform', 'linux'):
                for missing in (None, *parts):
                    with mock.patch.multiple(ws, **{k: mock.Mock(return_value=k != missing)
                                                    for k in parts}):
                        self.assertEqual(ws.available(), missing is None, missing)
                with mock.patch.multiple(ws, **{k: mock.Mock(return_value=True) for k in parts}), \
                        mock.patch.object(ws.sys, 'platform', 'win32'):
                    self.assertFalse(ws.available())


if __name__ == '__main__':
    unittest.main()
