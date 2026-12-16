# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#66 option B, milestone M0: grey partial text in the floating label while recording.

Pinned here, all with a fake recognizer (sherpa_onnx is never imported):
  - PartialsWorker feeds the frames to the recognizer in order, emits only when the text changes,
    starts over on reset(), and survives a recognizer that raises (it just stops for the take);
  - start_for_take() returns None (no thread, no import) while the setting is off or the model or
    sherpa_onnx is missing;
  - both recorders hand the worker every frame they keep, and the audio given to transcribe() is
    identical with the setting on and off (the final text path is unchanged);
  - the setting is hidden while the capability is missing and offered when it is present;
  - RecIndicator draws the partial after the waveform only while recording, wider never taller.

Run:  QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_streaming_partials -v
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

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import streaming_partials as sp  # noqa: E402
from whisperwriter.result_thread import ContinuousRecorder, ResultThread  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.theme import PARTIAL_MAX_CHARS  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
from rewrite_specs.test_result_thread_spec import AudioScript  # noqa: E402

FRAME = 480
WAIT = 5.0


class FakeStream:
    def __init__(self):
        self.samples = []

    def accept_waveform(self, rate, samples):
        assert rate == 16000
        assert samples.dtype == np.float32
        self.samples.append(samples.copy())


class FakeRecognizer:
    """sherpa-onnx's OnlineRecognizer surface. The 'text' is one letter per frame fed so far:
    'a' for a frame whose first sample is positive, 'b' otherwise; so the text changes only
    when audio arrives, and order is visible."""

    def __init__(self, fail_after=None):
        self.streams = []
        self.fail_after = fail_after
        self.decodes = 0

    def create_stream(self):
        s = FakeStream()
        self.streams.append(s)
        return s

    def is_ready(self, stream):
        return False

    def decode_stream(self, stream):
        pass

    def get_result(self, stream):
        self.decodes += 1
        if self.fail_after is not None and self.decodes > self.fail_after:
            raise RuntimeError('boom')
        audio = np.concatenate(stream.samples) if stream.samples else np.zeros(0, np.float32)
        frames = [audio[i:i + FRAME] for i in range(0, audio.size, FRAME)]
        return ''.join('a' if f[0] > 0 else 'b' for f in frames)


def frame(value):
    return np.full(FRAME, value, dtype=np.int16)


def fed_frames(rec):
    """How many frames the fake recognizer's streams have accepted so far."""
    return sum(s.size for st in list(rec.streams) for s in list(st.samples)) // FRAME


def wait_for(predicate, timeout=WAIT):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class Worker(unittest.TestCase):
    def make(self, recognizer):
        emitted = []
        lock = threading.Lock()

        def emit(text):
            with lock:
                emitted.append(text)
        worker = sp.PartialsWorker(lambda: recognizer, emit)
        self.addCleanup(worker.close, 1.0)
        return worker, emitted

    def test_frames_reach_the_recognizer_in_order_as_float(self):
        rec = FakeRecognizer()
        worker, emitted = self.make(rec)
        for v in (100, -100, 100):
            worker.feed(frame(v))
        self.assertTrue(wait_for(lambda: fed_frames(rec) == 3))     # close() would cancel the rest
        worker.close(WAIT)
        self.assertFalse(worker.is_alive())
        audio = np.concatenate(rec.streams[0].samples)
        self.assertEqual(audio.size, 3 * FRAME)
        self.assertAlmostEqual(float(audio[0]), 100 / 32768)
        self.assertAlmostEqual(float(audio[FRAME]), -100 / 32768)
        self.assertEqual(emitted[-1], 'aba')

    def test_unchanged_text_is_not_emitted_again(self):
        rec = FakeRecognizer()
        results = []

        def same(stream):
            results.append(1)
            return 'same'
        rec.get_result = same
        worker, emitted = self.make(rec)
        for n in range(1, 6):
            worker.feed(frame(1))
            self.assertTrue(wait_for(lambda: len(results) == n))     # one decode per frame
        worker.close(WAIT)
        self.assertEqual(emitted, ['same'])

    def test_reset_starts_a_new_utterance_and_clears_the_text(self):
        rec = FakeRecognizer()
        worker, emitted = self.make(rec)
        worker.feed(frame(1))
        self.assertTrue(wait_for(lambda: emitted and emitted[-1] == 'a'))
        worker.reset()
        worker.feed(frame(-1))
        self.assertTrue(wait_for(lambda: emitted == ['a', '', 'b']), emitted)
        worker.close(WAIT)
        self.assertEqual(len(rec.streams), 2)

    def test_frames_queued_behind_a_reset_stay_behind_it(self):
        # a batch drained from the queue must not swallow frames that came after a reset
        rec = FakeRecognizer()
        gate = threading.Event()
        emitted = []
        original = rec.create_stream
        calls = {'n': 0}

        def slow_first():
            calls['n'] += 1
            if calls['n'] == 1:
                gate.wait(WAIT)          # hold the worker so everything below queues up
            return original()
        rec.create_stream = slow_first
        worker2 = sp.PartialsWorker(lambda: rec, emitted.append)
        worker2.feed(frame(1))
        worker2.feed(frame(1))
        worker2.reset()
        worker2.feed(frame(-1))
        gate.set()
        self.assertTrue(wait_for(lambda: emitted == ['aa', '', 'b']), emitted)
        worker2.close(WAIT)
        self.assertEqual(len(rec.streams), 2)
        self.assertEqual(np.concatenate(rec.streams[0].samples).size, 2 * FRAME)
        self.assertEqual(np.concatenate(rec.streams[1].samples).size, FRAME)
        self.assertEqual(emitted, ['aa', '', 'b'])

    def test_a_recognizer_that_raises_ends_the_partials_quietly(self):
        rec = FakeRecognizer(fail_after=1)
        worker, emitted = self.make(rec)
        with self.assertLogs('streaming_partials', 'ERROR'):
            worker.feed(frame(1))
            self.assertTrue(wait_for(lambda: emitted == ['a']))
            worker.feed(frame(1))
            self.assertTrue(wait_for(lambda: worker.failed))
        worker.feed(frame(1))       # still accepted, ignored
        worker.close(WAIT)
        self.assertFalse(worker.is_alive())
        self.assertEqual(emitted, ['a'])

    def test_a_factory_that_raises_ends_the_partials_quietly(self):
        def broken():
            raise OSError('no model')
        with self.assertLogs('streaming_partials', 'ERROR'):
            worker = sp.PartialsWorker(broken, lambda text: None)
            worker.feed(frame(1))
            worker.close(WAIT)
        self.assertTrue(worker.failed)
        self.assertFalse(worker.is_alive())

    def test_close_does_not_wait_by_default(self):
        rec = FakeRecognizer()
        block = threading.Event()
        rec.create_stream = lambda: (block.wait(WAIT), FakeStream())[1]
        worker = sp.PartialsWorker(lambda: rec, lambda t: None)
        started = time.monotonic()
        worker.close()
        # A close that waited would take as long as the blocked create_stream (up to WAIT = 5 s):
        # the bound sits halfway, out of reach of a stall of the process (0.4 s at most).
        self.assertLess(time.monotonic() - started, WAIT / 2)
        block.set()
        worker.close(WAIT)

    def test_close_drops_the_backlog_and_nothing_is_emitted_after_it(self):
        # the worker is busy with the first frame while 100 more queue up behind it; closing
        # must not make it catch up with them (it would compete with the final transcription)
        rec = FakeRecognizer()
        gate = threading.Event()
        entered = threading.Event()
        original = rec.get_result

        def slow(stream):
            entered.set()
            gate.wait(WAIT)
            return original(stream)
        rec.get_result = slow
        emitted = []
        worker = sp.PartialsWorker(lambda: rec, emitted.append)
        self.addCleanup(gate.set)
        worker.feed(frame(1))
        self.assertTrue(entered.wait(WAIT))
        for _ in range(100):
            worker.feed(frame(1))
        worker.close()
        gate.set()
        self.assertTrue(wait_for(lambda: not worker.is_alive()))
        self.assertEqual(fed_frames(rec), 1)        # not 101
        self.assertEqual(emitted, [])               # the text it was computing is not emitted

    def test_close_stops_a_decode_between_chunks(self):
        # one batch can hold many chunks; a cancel is seen before the next chunk, not after all
        rec = FakeRecognizer()
        gate = threading.Event()
        entered = threading.Event()
        decoded = []
        pending = {'n': 20}

        def is_ready(stream):
            return pending['n'] > 0

        def decode(stream):
            decoded.append(1)
            pending['n'] -= 1
            entered.set()
            gate.wait(WAIT)
        rec.is_ready = is_ready
        rec.decode_stream = decode
        worker = sp.PartialsWorker(lambda: rec, lambda text: None)
        self.addCleanup(gate.set)
        worker.feed(frame(1))
        self.assertTrue(entered.wait(WAIT))
        worker.close()
        gate.set()
        self.assertTrue(wait_for(lambda: not worker.is_alive()))
        self.assertEqual(len(decoded), 1)           # not 20


class ModelFolder(unittest.TestCase):
    def folder(self, names):
        d = tempfile.mkdtemp(prefix='partials-model-')
        self.addCleanup(lambda: [os.remove(os.path.join(d, n)) for n in os.listdir(d)]
                        or os.rmdir(d))
        for n in names:
            open(os.path.join(d, n), 'w').close()
        return d

    def test_a_complete_folder_prefers_int8(self):
        d = self.folder(['tokens.txt', 'encoder-e30.onnx', 'encoder-e30.int8.onnx',
                         'decoder-e30.onnx', 'joiner-e30.onnx'])
        paths = sp.find_model(d)
        self.assertEqual(os.path.basename(paths['encoder']), 'encoder-e30.int8.onnx')
        self.assertEqual(os.path.basename(paths['decoder']), 'decoder-e30.onnx')

    def test_a_missing_part_is_no_model(self):
        self.assertIsNone(sp.find_model(self.folder(['tokens.txt', 'encoder-x.onnx',
                                                     'decoder-x.onnx'])))
        self.assertIsNone(sp.find_model(self.folder(['encoder-x.onnx', 'decoder-x.onnx',
                                                     'joiner-x.onnx'])))
        self.assertIsNone(sp.find_model(None))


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


class StartForTake(ConfigBase):
    def test_the_default_is_off_and_starts_nothing(self):
        self.assertFalse(self.cm.config['misc']['streaming_partials'])
        with mock.patch.object(sp, 'PartialsWorker') as worker:
            self.assertIsNone(sp.start_for_take(lambda t: None))
        worker.assert_not_called()

    def test_every_take_has_a_newer_id_and_the_emit_carries_its_own(self):
        # a late emit of take 1's worker keeps take 1's id, which the label then drops; the id
        # changes with every take, the setting on or off
        self.cm.config['misc']['streaming_partials'] = True
        seen = []
        with mock.patch.object(sp, 'PartialsWorker') as worker, \
                mock.patch.object(sp, 'find_model', return_value={'tokens': 't'}), \
                mock.patch.object(sp, 'sherpa_importable', return_value=True):
            sp.start_for_take(lambda take, text: seen.append((take, text)))
            first = sp.current_take()
            first_emit = worker.call_args.args[1]
            self.cm.config['misc']['streaming_partials'] = False
            self.assertIsNone(sp.start_for_take(lambda take, text: None))
            second = sp.current_take()
            first_emit('late')
        self.assertGreater(second, first)
        self.assertEqual(seen, [(first, 'late')])

    def test_each_take_reads_the_setting_again(self):
        # misc.streaming_partials is `live`: a change is seen by the next take, nothing rebuilt
        with mock.patch.object(sp, 'PartialsWorker') as worker, \
                mock.patch.object(sp, 'find_model', return_value={'tokens': 't'}), \
                mock.patch.object(sp, 'sherpa_importable', return_value=True):
            self.assertIsNone(sp.start_for_take(lambda t: None))
            self.cm.config['misc']['streaming_partials'] = True
            self.assertIs(sp.start_for_take(lambda t: None), worker.return_value)
            self.cm.config['misc']['streaming_partials'] = False
            self.assertIsNone(sp.start_for_take(lambda t: None))
        worker.assert_called_once()

    def test_on_without_a_model_or_without_sherpa_starts_nothing(self):
        self.cm.config['misc']['streaming_partials'] = True
        with mock.patch.object(sp, 'PartialsWorker') as worker, \
                mock.patch.object(sp, 'find_model', return_value=None), \
                mock.patch.object(sp, 'sherpa_importable', return_value=True):
            self.assertIsNone(sp.start_for_take(lambda t: None))
        with mock.patch.object(sp, 'PartialsWorker') as worker2, \
                mock.patch.object(sp, 'find_model', return_value={'tokens': 't'}), \
                mock.patch.object(sp, 'sherpa_importable', return_value=False):
            self.assertIsNone(sp.start_for_take(lambda t: None))
        worker.assert_not_called()
        worker2.assert_not_called()

    def test_on_with_everything_present_starts_a_worker_without_importing_sherpa(self):
        self.cm.config['misc']['streaming_partials'] = True
        with mock.patch.object(sp, 'PartialsWorker') as worker, \
                mock.patch.object(sp, 'find_model', return_value={'tokens': 't'}), \
                mock.patch.object(sp, 'sherpa_importable', return_value=True):
            self.assertIs(sp.start_for_take(lambda t: None), worker.return_value)
        self.assertNotIn('sherpa_onnx', sys.modules)


class FakeAudio:
    """sounddevice stand-in: delivers `blocks` from a thread, then calls `then()`."""

    def __init__(self, blocks, then, wake_after=True):
        self.blocks = blocks
        self.then = then
        self.wake_after = wake_after

    def InputStream(self, **kwargs):
        self.callback = kwargs['callback']
        return self

    def __enter__(self):
        def feed():
            for b in self.blocks:
                self.callback(b, len(b), None, None)
            self.then()
            if self.wake_after:
                b = np.full((FRAME, 1), 7, dtype=np.int16)    # wakes the loop to see the stop
                self.callback(b, len(b), None, None)
        threading.Thread(target=feed, daemon=True).start()
        return self

    def __exit__(self, *exc):
        return False


def blocks(values):
    return [np.full((FRAME, 1), v, dtype=np.int16) for v in values]


class RecorderTap(ConfigBase):
    VALUES = [100, -100, 100, 100, -100, 100, 100, 100]

    def record(self, on, cls=ResultThread):
        self.cm.config['misc']['streaming_partials'] = on
        self.transcribed = []
        rec = FakeRecognizer()
        recorder = cls('MODEL')
        partials = []
        recorder.partialSignal.connect(lambda take, text: partials.append((take, text)))
        workers = []

        class HoldClose:
            """The recorder's close() cancels; the test lets the worker catch up first."""
            def __init__(self, worker):
                self.worker = worker

            def feed(self, frame_):
                self.worker.feed(frame_)

            def reset(self):
                self.worker.reset()

            def close(self):
                pass

        def start(emit):
            take = sp.begin_take()
            if not on:
                return None
            w = sp.PartialsWorker(lambda: rec, lambda text: emit(take, text))
            workers.append(w)
            return HoldClose(w)
        with mock.patch.object(rt_mod.streaming_partials, 'start_for_take', start):
            if cls is ResultThread:
                # lock-step: one block per wake-up of the recording loop, so none is dropped
                # (the spec test's fake), run synchronously on this thread
                script = AudioScript(blocks(self.VALUES), on_exhausted=recorder.stop_recording)
                with mock.patch.object(rt_mod, 'sd', script), \
                        mock.patch.object(rt_mod, 'Event', script.event_factory()):
                    recorder.run()
            else:
                audio = FakeAudio(blocks(self.VALUES), recorder.stop_recording, wake_after=False)
                with mock.patch.object(rt_mod, 'sd', audio):
                    recorder.start()
                    self.assertTrue(recorder.wait(int(WAIT * 1000)))
        if on:      # let the worker catch up with every frame, and its last text arrive, then end it
            self.assertTrue(wait_for(lambda: fed_frames(rec) == len(self.VALUES)), fed_frames(rec))

            def delivered():
                APP.processEvents()
                if cls is ResultThread:
                    return bool(partials) and len(partials[-1][1]) == len(self.VALUES)
                return any(text for _, text in partials)
            self.assertTrue(wait_for(delivered), partials)
        for w in workers:
            w.close(WAIT)
        APP.processEvents()
        return rec, partials

    def test_result_thread_feeds_every_kept_frame_and_the_final_audio_is_unchanged(self):
        rec, partials = self.record(True)
        audio_on = self.transcribed
        fed = np.concatenate(rec.streams[0].samples)
        self.assertEqual(len(audio_on), 1)
        self.assertEqual(fed.size, audio_on[0].size)
        np.testing.assert_allclose(fed, audio_on[0].astype(np.float32) / 32768)
        self.assertTrue(partials and partials[-1][1].startswith('abaab'), partials)
        self.assertEqual({take for take, _ in partials}, {sp.current_take()})
        _, partials_off = self.record(False)
        self.assertEqual(len(self.transcribed), 1)
        np.testing.assert_array_equal(self.transcribed[0], audio_on[0])
        self.assertEqual(partials_off, [])

    def test_continuous_recorder_feeds_the_frames_too(self):
        self.recording = dict(self.recording, recording_mode='continuous')
        self.cm.config['recording_options'].update(self.recording)
        with mock.patch.object(rt_mod, 'webrtcvad', mock.Mock()):
            rt_mod.webrtcvad.Vad.return_value.is_speech.return_value = True
            rec, partials = self.record(True, cls=ContinuousRecorder)
        fed = sum(s.size for st in rec.streams for s in st.samples)
        self.assertEqual(fed, len(self.VALUES) * FRAME)
        self.assertTrue(partials, 'no partial text was emitted')


class SettingVisibility(unittest.TestCase):
    KEYS = ('misc', 'streaming_partials')

    def verdict(self, capabilities):
        env = config_models.Environment('linux', frozenset(capabilities))
        values = {'misc': {'status_indicator': True, 'streaming_partials': False}}
        return config_models.applicability(self.KEYS, values, env)

    def test_hidden_without_the_capability(self):
        v = self.verdict(())
        self.assertFalse(v.applies)
        self.assertTrue(v.hidden)

    def test_offered_with_the_capability(self):
        v = self.verdict({'streaming_partials'})
        self.assertTrue(v.applies)
        self.assertFalse(v.hidden)

    def test_other_missing_capabilities_still_only_grey(self):
        env = config_models.Environment('win32', frozenset())
        values = {'updates': {}}
        v = config_models.applicability(('updates', 'auto_check'), values, env)
        self.assertFalse(v.hidden)

    def test_off_by_default_and_live(self):
        field = config_models.Misc.model_fields['streaming_partials']
        self.assertIs(field.default, False)
        self.assertEqual(field.json_schema_extra['apply'], 'live')


class Indicator(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator(playful_source=lambda: False)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.take = sp.begin_take()         # the take whose partials the label shows

    def test_a_partial_of_an_older_take_is_ignored(self):
        # a late emit of the previous take's worker, queued before the next take began
        self.badge.updateStatus('recording')
        self.badge.set_partial(self.take, 'old')
        self.assertEqual(self.badge.partial_text(), 'old')
        newer = sp.begin_take()
        self.badge.updateStatus('recording')
        self.badge.set_partial(self.take, 'late')
        self.assertEqual(self.badge.partial_text(), '')
        self.badge.set_partial(newer, 'new')
        self.assertEqual(self.badge.partial_text(), 'new')

    def test_partial_text_widens_the_recording_label_never_taller(self):
        self.badge.updateStatus('recording')
        width, height = self.badge.width(), self.badge.height()
        self.badge.set_partial(self.take, '今天天氣')
        self.assertEqual(self.badge.partial_text(), '今天天氣')
        self.assertGreater(self.badge.width(), width)
        self.assertEqual(self.badge.height(), height)
        self.badge.grab()       # paints without error

    def test_only_the_newest_characters_show(self):
        self.badge.updateStatus('recording')
        text = ''.join(chr(0x4E00 + i) for i in range(PARTIAL_MAX_CHARS + 5))
        self.badge.set_partial(self.take, text)
        self.assertEqual(self.badge.partial_text(), text[-PARTIAL_MAX_CHARS:])

    def test_ignored_unless_recording_and_cleared_by_any_new_status(self):
        self.badge.set_partial(self.take, 'x')
        self.assertEqual(self.badge.partial_text(), '')
        self.badge.updateStatus('recording')
        self.badge.set_partial(self.take, '好')
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.partial_text(), '')
        self.badge.set_partial(self.take, '好')
        self.assertEqual(self.badge.partial_text(), '')
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.partial_text(), '')

    def test_an_empty_partial_gives_the_plain_recording_width_back(self):
        self.badge.updateStatus('recording')
        width = self.badge.width()
        self.badge.set_partial(self.take, '好')
        self.badge.set_partial(self.take, '')
        self.assertEqual(self.badge.width(), width)


if __name__ == '__main__':
    unittest.main()
