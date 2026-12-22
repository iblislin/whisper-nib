# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live preview on whisper-server against the transcription of the take (#208): which request comes
first, what runs at the same time, that the take is what it is without a preview, and what happens
when the server dies.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whisper_stream_order

Real recorders with a scripted microphone, the real backend, and tests/fake_whisper_server.py as the
server process.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import types
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import test_continuous_recording as tcr  # noqa: E402
import test_whisper_stream_wcpp as tws  # noqa: E402
import test_whispercpp_backend as twb  # noqa: E402
import test_whispercpp_preview as twp  # noqa: E402
from rewrite_specs.test_result_thread_spec import AudioScript  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import streaming_partials, transcription, whisper_stream  # noqa: E402
from whisperwriter import whisper_stream_wcpp as wsw  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter import whispercpp_preview as wp  # noqa: E402

TEXT = ' 第一段 第二段'
DIRECT = Qt.ConnectionType.DirectConnection     # the recorders run on threads without an event loop


class Recorded(tws.Case):
    def setUp(self):
        super().setUp()
        self.taken = []
        for patch in (mock.patch.object(rt_mod, 'resolve_input_device', lambda value: None),
                      mock.patch.object(rt_mod, 'transcribe', self.transcribe)):
            patch.start()
            self.addCleanup(patch.stop)

    def transcribe(self, audio, engine, context=None, session=None):
        """transcription.transcribe() without what it saves."""
        self.taken.append(np.array(audio))
        return transcription.transcribe_local(audio, engine)

    def push_to_talk(self, engine, seconds=5.0, before_stop=None):
        """One take through ResultThread on a thread of its own, as in the app; its text."""
        self.cm.config['recording_options']['recording_mode'] = 'press_to_toggle'
        rng = np.random.default_rng(7)
        blocks = [rng.integers(-3000, 3000, size=(tws.FRAME, 1)).astype(np.int16)
                  for _ in range(int(seconds * 16000 / tws.FRAME))]
        recorder = rt_mod.ResultThread(engine)
        texts = []
        recorder.resultSignal.connect(texts.append, DIRECT)
        script = AudioScript(blocks + ([before_stop] if before_stop else []),
                             on_exhausted=recorder.stop_recording)
        with mock.patch.object(rt_mod, 'sd', script), \
                mock.patch.object(rt_mod, 'Event', script.event_factory()):
            thread = threading.Thread(target=recorder.run)
            thread.start()
            self.addCleanup(thread.join, 30)
            self.addCleanup(self.set_hang, False)
            self.wait(lambda: not thread.is_alive(), 'the take to end')
        return texts


class PushToTalk(Recorded):
    def test_the_stream_is_cancelled_before_the_take_is_sent(self):
        # a cancel answered half a second late: without the wait the take would be sent long before
        engine = self.engine(stream_run={'feed_s': 60, 'cancel_s': 0.5})
        with mock.patch.object(wcpp, 'STREAM_CANCEL_WAIT_S', 30.0):
            texts = self.push_to_talk(
                engine, before_stop=lambda: self.wait(lambda: self.posts('feed'), 'the feed'))
        self.assertEqual(texts, [TEXT])
        [cancel], [final] = self.answers('cancel'), self.requests()
        self.assertEqual(cancel['status'], 200)
        self.assertLessEqual(cancel['end'], final['at'])
        self.wait(lambda: self.answers('feed'), 'the feed to stop')
        self.assertEqual(self.answers('feed')[0]['status'], 409)

    def test_the_request_is_the_same_byte_for_byte_with_and_without_the_preview(self):
        bodies, takes = [], []
        with mock.patch.object(wcpp.uuid, 'uuid4', return_value=types.SimpleNamespace(hex='b')):
            for preview in (True, False):
                self.record = os.path.join(self.tmp.name, f'record-{preview}.jsonl')
                engine = self.engine(preview=preview)
                wait = (lambda: self.wait(lambda: self.answers('feed'), 'a step')) if preview else None
                self.assertEqual(self.push_to_talk(engine, before_stop=wait), [TEXT])
                self.assertEqual(bool(self.posts('feed')), preview)
                bodies.append(self.requests()[-1]['body_sha256'])
                takes.append(self.taken[-1])
        self.assertEqual(bodies[0], bodies[1])
        np.testing.assert_array_equal(takes[0], takes[1])

    def test_a_server_whose_stream_hangs_holds_up_neither_the_frames_nor_the_text(self):
        engine = self.engine(stream_run={'hang_while': self.hang})
        self.set_hang(True)
        with mock.patch.multiple(wsw, FEED_TIMEOUT_S=600.0, CONTROL_TIMEOUT_S=600.0,
                                 CANCEL_TIMEOUT_S=600.0):
            texts = self.push_to_talk(
                engine, seconds=12.0,
                before_stop=lambda: self.wait(lambda: self.posts('begin'), 'the begin'))
            self.assertEqual(texts, [TEXT])
            self.assertTrue(os.path.exists(self.hang), 'the server still hangs')
            self.assertEqual(self.answers('begin'), [])
            self.assertEqual(self.taken[0].size, 400 * tws.FRAME)
            self.set_hang(False)
            self.wait(lambda: self.answers('cancel'), 'the worker to end the take')

    def test_the_request_waits_for_a_cancel_for_a_moment_only(self):
        engine = self.engine()
        engine.stream_ending = threading.Event()        # never answered
        with mock.patch.object(wcpp, 'STREAM_CANCEL_WAIT_S', 0.05):
            self.assertDictates(engine)
        self.assertIsNone(engine.stream_ending)

    def test_the_time_to_the_text_is_logged_without_the_text(self):
        engine = self.engine()
        with self.assertLogs('result_thread', 'INFO') as logs:
            self.push_to_talk(engine)
        self.assertRegex(logs.output[0], r'release to text: \d+ ms \(5\.0 s of sound\)$')
        self.assertEqual(len(logs.output), 1)


class Continuous(Recorded):
    def test_the_next_segments_preview_runs_beside_this_segments_transcription(self):
        busy = os.path.join(self.tmp.name, 'busy')
        open(busy, 'w').close()
        self.addCleanup(lambda: os.path.exists(busy) and os.remove(busy))
        engine = self.engine(infer_while=busy)
        self.cm.config['recording_options'].update(recording_mode='continuous', silence_duration=100)
        script = tcr.Stream()

        def second_preview():
            self.wait(lambda: [e for e in self.answers('feed') if e['take'] == 2], 'the second preview')
            os.remove(busy)
        audio = tcr.FakeAudio([
            *script.speech(140), lambda: self.wait(lambda: self.answers('feed'), 'the first preview'),
            *script.silence(4), lambda: self.wait(lambda: self.requests(), 'the first request'),
            *script.speech(140), second_preview, *script.silence(4)])
        recorder = rt_mod.ContinuousRecorder(engine)
        texts, previews = [], []
        recorder.resultSignal.connect(texts.append, DIRECT)
        recorder.previewSignal.connect(lambda *a: previews.append(a), DIRECT)
        with mock.patch.object(rt_mod, 'sd', audio), \
                mock.patch.object(rt_mod, 'webrtcvad', tcr.FakeVadModule()):
            thread = threading.Thread(target=recorder.run)
            thread.start()
            self.addCleanup(thread.join, 30)
            self.addCleanup(recorder.stop_recording)
            self.wait(lambda: len(texts) == 2, 'both texts')
            recorder.stop_recording()
            self.wait(lambda: not thread.is_alive(), 'the session to end')
        self.assertEqual(texts, [TEXT, TEXT])
        first, _second = self.requests()
        done = min(e['inference_done'] for e in self.events() if 'inference_done' in e)
        [feed] = [e for e in self.answers('feed') if e['take'] == 2]
        self.assertLess(first['at'], feed['at'])
        self.assertLess(feed['end'], done)
        take = streaming_partials.current_take()
        self.assertEqual(previews[:3], [(take, tws.C, tws.P), (take, '', ''), (take, tws.C, tws.P)])


class ServerDies(tws.Case):
    """First without the preview on the GPU, then on the CPU, then an error; never a loop."""

    def notices(self, engine):
        seen = []
        engine.set_notifier(lambda title, message: seen.append(title))
        return seen

    def gpu(self):
        return ['-ng' not in argv for argv in self.argvs()]

    def test_the_first_death_costs_only_the_preview(self):
        b = self.engine(die_times=1)
        seen = self.notices(b)
        self.assertDictates(b)
        self.assertEqual(self.started(), [(twp.Q8, twp.ADAPTER), (twp.Q8, None)])
        self.assertEqual(self.gpu(), [True, True])
        self.assertFalse(b.cpu_fallback)
        self.assertEqual(len(self.requests()), 2, 'the take is sent again, once')
        self.assertEqual(b.preview, wp.State(False, wp.DIED_IN_USE, precision='q8_0'))
        self.assertIn('without it', wp.text(b.preview))
        self.assertEqual(seen, [])
        self.assertOneAtATime()
        self.assertDictates(b)
        self.assertEqual(len(self.started()), 2)

    def test_the_second_death_moves_to_the_cpu(self):
        b = self.engine(die_times=2)
        seen = self.notices(b)
        self.assertDictates(b)
        self.assertEqual(self.gpu(), [True, True, False])
        self.assertTrue(b.cpu_fallback)
        self.assertEqual(b.preview.reason, wp.DIED_IN_USE)
        self.assertEqual(seen, [wcpp.NOTICE_TITLE])
        self.assertOneAtATime()

    def test_the_second_death_may_come_in_a_later_take(self):
        b = self.engine(die_times=1)
        self.assertDictates(b)
        b.server.proc.kill()
        b.server.proc.wait()
        self.assertDictates(b)
        self.assertEqual(self.gpu(), [True, True, False])
        self.assertTrue(b.cpu_fallback)

    def test_the_third_death_is_the_error(self):
        b = self.engine(die_times=9)
        seen = self.notices(b)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'failed again after a restart on the CPU'):
            b.transcribe(twb.SILENCE)
        self.assertEqual(self.gpu(), [True, True, False])
        self.assertEqual(b.restarts, 2)
        self.assertEqual(seen, [wcpp.NOTICE_TITLE, wcpp.failed_title()])

    def test_a_restart_without_the_preview_that_fails_counts_as_the_second_death(self):
        b = self.engine(die_times=1, exit_plain_gpu=True)
        self.assertDictates(b)
        self.assertEqual(self.gpu(), [True, True, False])
        self.assertTrue(b.cpu_fallback)
        self.assertEqual(b.preview.reason, wp.DIED_IN_USE)

    def test_a_death_during_a_preview_is_found_by_the_take(self):
        b = self.engine(stream_run={'die_feed': 1})
        worker, _emitted = self.worker(b)
        with self.assertLogs('whisper_stream', 'WARNING'):
            self.say(worker, 4.05)
            self.wait(lambda: not worker.is_alive(), "the worker's end")
        self.assertDictates(b)
        self.assertEqual(self.gpu(), [True, True])
        self.assertEqual(self.started()[1], (twp.Q8, None))

    def test_the_preview_stays_off_for_the_session(self):
        b = self.engine(die_times=1)
        self.assertDictates(b)
        b.update_options(dict(b.opts, threads=2))
        b.update_options(dict(b.opts, stream_fallback=b.opts['model_path']))    # other stream files
        b.update_options(dict(b.opts, threads=3))
        self.assertEqual([adapter for _model, adapter in self.started()], [twp.ADAPTER, None, None, None])
        self.assertEqual(b.preview.reason, wp.DIED_IN_USE)
        recorder = mock.Mock(local_model=b)
        with mock.patch.object(whisper_stream, 'start_for_take') as torch, \
                mock.patch.object(streaming_partials, 'start_for_take', return_value='PARTIALS'):
            self.assertEqual(rt_mod.start_preview(recorder), 'PARTIALS')
        torch.assert_not_called()       # it would load a model on the GPU that just ran out

    def test_without_the_preview_the_first_death_moves_to_the_cpu_as_before(self):
        for control in ({'preview': False}, {'stream': {'*': {'fail': [-4, 'stream']}}}):
            with self.subTest(**control):
                self.record = os.path.join(self.tmp.name, f'record-{len(control)}-{id(control)}.jsonl')
                b = self.engine(die_times=1, state=self.record + '.state', **control)
                self.assertDictates(b)
                self.assertEqual(self.gpu(), [True, False])
                self.assertTrue(b.cpu_fallback)


if __name__ == '__main__':
    unittest.main()
