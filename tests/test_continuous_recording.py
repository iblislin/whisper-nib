# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 12: continuous recording without gaps.

`ContinuousRecorder` (src/whisperwriter/result_thread.py) keeps ONE input stream open for the whole session,
cuts it into segments at pauses in speech, and hands every segment to a transcription worker
while the next one is already being recorded. Faked: sounddevice (a feeder thread pushing
scripted blocks through the stream callback), webrtcvad, transcribe() and the device resolver.

What is proved here:
  (a) recording of segment N+1 goes on while segment N is still being transcribed;
  (b) the samples are contiguous across segment boundaries (no frame dropped), also when the
      audio arrives in blocks that do not line up with the 30 ms frames;
  (c) results are emitted in recording order even when transcriptions finish out of order;
  (d) stopping finishes the current segment and drains the queue; nothing is dropped;
  (e) the previous segment's text reaches the next transcription only when
      recording_options.use_previous_context is on (default on since 2026-12-06,
      continuous mode only).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_continuous_recording
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QThread  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import api_timing, record_delete  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter import transcription_timing  # noqa: E402
from whisperwriter.result_thread import ContinuousRecorder  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

FRAME = 480            # 30 ms at 16 kHz
SILENCE_FRAMES = 3     # silence_duration 100 ms: the 4th silent frame ends a segment
WAIT = 5.0             # seconds; every blocking wait in this file has a bound


class Stream:
    """Builds a scripted signal whose every frame carries its own position.

    Speech frames hold 1000 + position, silent frames hold 1 + position, so a frame is told
    apart from every other one and the fake detector can classify it by value alone.
    """

    def __init__(self):
        self.position = 0

    def _frames(self, base, count):
        out = []
        for _ in range(count):
            out.append(np.full((FRAME, 1), base + self.position, dtype=np.int16))
            self.position += 1
        return out

    def speech(self, count):
        return self._frames(1000, count)

    def silence(self, count):
        return self._frames(1, count)

    def segment(self, speech=6, silence=SILENCE_FRAMES + 1):
        """Speech then the pause that ends a segment (the 4th silent frame closes it)."""
        return self.speech(speech) + self.silence(silence)


def key(frames):
    """The value of the first sample of a list of blocks; names a segment."""
    return int(frames[0][0, 0])


def flat(frames):
    return np.concatenate([f[:, 0] for f in frames])


class FakeVadModule:
    def Vad(self, mode):
        class Vad:
            def is_speech(self, data, rate):
                return int(np.frombuffer(data, dtype=np.int16)[0]) >= 1000
        return Vad()


class FakeAudio:
    """Fake `sounddevice`: a feeder thread runs the script, one item per step.

    An item is a numpy block (delivered through the stream callback) or a callable (run on the
    feeder thread, may block). When the script is over the device simply goes quiet.
    """

    def __init__(self, script):
        self.script = list(script)
        self.callback = None
        self.opened = 0
        self.closed = 0
        self.exhausted = threading.Event()
        self.feeder = self                  # `feeder.is_alive()`: the script is still playing

    def is_alive(self):
        return not self.exhausted.is_set()

    def InputStream(self, **kwargs):
        self.callback = kwargs['callback']
        return self

    def __enter__(self):
        self.opened += 1
        threading.Thread(target=self._feed, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return False

    def _feed(self):
        for item in self.script:
            if callable(item):
                item()
            else:
                self.callback(item, len(item), None, None)
        self.exhausted.set()


class FakeTranscriber:
    """Fake `transcribe`: names every segment by the first sample of its audio.

    The text of a segment is 'T<first sample>'. `gate(first)` makes that segment's
    transcription block until `release(first)`.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []              # (audio, model, context) in arrival order
        self.contexts = {}           # first sample -> context it received
        self.sessions = {}           # first sample -> the SessionSegment it received (rc.5 item 26)
        self.started = {}            # first sample -> Event
        self.finished = []           # first samples, in completion order
        self.gates = {}

    def event(self, first):
        with self.lock:
            return self.started.setdefault(first, threading.Event())

    def gate(self, frames):
        self.gates[key(frames)] = threading.Event()

    def release(self, frames):
        self.gates[key(frames)].set()

    def has_finished(self, frames):
        with self.lock:
            return key(frames) in self.finished

    def __call__(self, audio, model, context=None, session=None):
        first = int(audio[0])
        with self.lock:
            self.calls.append((audio, model, context))
            self.contexts[first] = context
            self.sessions[first] = session
        self.event(first).set()
        gate = self.gates.get(first)
        if gate is not None:
            assert gate.wait(WAIT), 'a gated transcription was never released'
        with self.lock:
            self.finished.append(first)
        return f'T{first}'


def wait_until(condition, what):
    deadline = threading.Event()
    for _ in range(int(WAIT / 0.005)):
        if condition():
            return
        deadline.wait(0.005)
    raise AssertionError(f'timed out waiting for {what}')


class Base(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['recording_options'].update({
            'recording_mode': 'continuous', 'silence_duration': 100, 'min_duration': 100})
        self.cm = cm
        self.transcriber = FakeTranscriber()
        self.recorders = []
        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print', lambda m: None),
            mock.patch.object(rt_mod, 'transcribe', self.transcriber),
            mock.patch.object(rt_mod, 'resolve_input_device', lambda value: None),
            mock.patch.object(rt_mod, 'webrtcvad', FakeVadModule()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._release_everything)

    def _release_everything(self):
        for gate in self.transcriber.gates.values():
            gate.set()
        for recorder in self.recorders:
            recorder.stop()

    def start(self, script, **kwargs):
        """Start a recorder on the script; signals are collected in lists."""
        self.audio = FakeAudio(script)
        recorder = ContinuousRecorder('MODEL', **kwargs)
        self.recorders.append(recorder)
        self.statuses, self.results = [], []
        self.ended, self.order = [], []         # #75: the session's end, and results + end in arrival order
        self.counts = []                        # #108: how many segments were in flight, each time it changed
        recorder.recognisingSignal.connect(self.counts.append)
        self.flight_order = []                  # ... and the counts with the results, in arrival order
        recorder.recognisingSignal.connect(lambda n: self.flight_order.append(('in flight', n)))
        recorder.resultSignal.connect(lambda text: self.flight_order.append(('result', text)))
        recorder.statusSignal.connect(self.statuses.append)
        recorder.resultSignal.connect(self.results.append)
        recorder.sessionEndedSignal.connect(self.ended.append)
        recorder.resultSignal.connect(lambda text: self.order.append(('result', text)))
        recorder.sessionEndedSignal.connect(lambda failed: self.order.append(('ended', failed)))
        patcher = mock.patch.object(rt_mod, 'sd', self.audio)
        patcher.start()
        self.addCleanup(patcher.stop)
        recorder.start()
        return recorder

    def finish(self, recorder):
        self.assertTrue(recorder.wait(int(WAIT * 1000)), 'the recorder thread did not finish')
        APP.processEvents()


class A_Recording_goes_on_while_the_previous_segment_is_transcribed(Base):
    def test_the_next_segment_is_recorded_before_the_previous_one_is_transcribed(self):
        s = Stream()
        seg1, seg2 = s.segment(), s.segment()
        self.transcriber.gate(seg1)
        seen = {}

        def seg2_recorded_while_seg1_is_still_transcribing():
            wait_until(lambda: self.transcriber.event(key(seg1)).is_set(), 'segment 1 to start')
            wait_until(lambda: self.recorders[-1].segments_cut == 2, 'segment 2 to be recorded')
            seen['seg1_done'] = self.transcriber.has_finished(seg1)
            self.transcriber.release(seg1)

        recorder = self.start(seg1 + seg2 + [seg2_recorded_while_seg1_is_still_transcribing])
        # seg2 is only fed after seg1 was handed over, so nothing waits on the gate here
        wait_until(lambda: 'seg1_done' in seen, 'the feeder to reach the check')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(seen, {'seg1_done': False})
        self.assertEqual(self.results, [f'T{key(seg1)}', f'T{key(seg2)}'])

    def test_the_input_stream_is_opened_once_for_the_whole_session(self):
        s = Stream()
        recorder = self.start(s.segment() + s.segment() + s.segment())
        wait_until(lambda: recorder.segments_cut == 3, 'three segments')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual((self.audio.opened, self.audio.closed), (1, 1))


class B_Samples_are_contiguous_across_segments(Base):
    def received(self):
        return [call[0] for call in self.transcriber.calls]

    def test_every_frame_arrives_once_and_in_order(self):
        s = Stream()
        fed = s.segment() + s.segment() + s.segment() + s.speech(4)   # the last one is cut short
        recorder = self.start(fed)
        wait_until(lambda: recorder.segments_cut == 3, 'three segments')
        wait_until(lambda: self.audio.feeder is not None and not self.audio.feeder.is_alive(),
                   'the feeder to finish')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(len(self.received()), 4)
        self.assertTrue((np.concatenate(self.received()) == flat(fed)).all())

    def test_blocks_that_do_not_line_up_with_frames_lose_no_sample(self):
        s = Stream()
        fed = s.segment() + s.segment() + s.speech(4)
        samples = np.concatenate([flat(fed), np.full(100, 1500, dtype=np.int16)])  # a partial frame
        # 1000-sample blocks do not divide 480-sample frames; the last block is a partial one
        blocks = [samples[i:i + 1000].reshape(-1, 1) for i in range(0, samples.size, 1000)]
        self.assertNotEqual(blocks[-1].shape[0], 1000)
        recorder = self.start(blocks)
        wait_until(lambda: recorder.segments_cut == 2, 'two segments')
        wait_until(lambda: not self.audio.feeder.is_alive(), 'the feeder to finish')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(len(self.received()), 3)
        self.assertTrue((np.concatenate(self.received()) == samples).all())

    def test_a_segment_ends_on_the_frame_that_completes_the_pause_like_a_single_take(self):
        s = Stream()
        seg1 = s.segment()
        recorder = self.start(seg1 + s.speech(2))
        wait_until(lambda: recorder.segments_cut == 1, 'one segment')
        wait_until(lambda: not self.audio.feeder.is_alive(), 'the feeder to finish')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.received()[0].size, len(seg1) * FRAME)


class C_Results_are_emitted_in_recording_order(Base):
    def test_out_of_order_completion_is_emitted_in_order(self):
        # Several workers only run with the context chain off (it forces one worker).
        self.cm.config['recording_options']['use_previous_context'] = False
        s = Stream()
        seg1, seg2, seg3 = s.segment(), s.segment(), s.segment()
        # All three are gated so the order in which 2 and 3 finish is the test's, not the thread
        # scheduler's: with only segment 1 gated, workers running 2 and 3 at once finished in
        # either order (consistently 3 before 2 on CPython 3.14, 2 before 3 on 3.12).
        for frames in (seg1, seg2, seg3):
            self.transcriber.gate(frames)
        seen = {}

        def later_ones_finish_first():
            wait_until(lambda: self.recorders[-1].segments_cut == 3, 'three segments')
            for frames in (seg1, seg2, seg3):
                wait_until(lambda f=frames: self.transcriber.event(key(f)).is_set(), 'a worker to start it')
            self.transcriber.release(seg2)
            wait_until(lambda: self.transcriber.has_finished(seg2), 'segment 2 to finish')
            self.transcriber.release(seg3)
            wait_until(lambda: self.transcriber.has_finished(seg3), 'segment 3 to finish')
            APP.processEvents()
            seen['emitted_before_release'] = list(self.results)
            seen['completion_order'] = list(self.transcriber.finished)
            self.transcriber.release(seg1)

        recorder = self.start(seg1 + seg2 + seg3 + [later_ones_finish_first], workers=3)
        wait_until(lambda: 'completion_order' in seen, 'the check')
        recorder.stop_recording()
        self.finish(recorder)
        # the control: 2 and 3 really did complete before 1, and nothing was emitted yet
        self.assertEqual(seen['completion_order'], [key(seg2), key(seg3)])
        self.assertEqual(seen['emitted_before_release'], [])
        self.assertEqual(self.results, [f'T{key(seg1)}', f'T{key(seg2)}', f'T{key(seg3)}'])

    def test_one_worker_is_the_default_and_also_keeps_the_order(self):
        s = Stream()
        seg1, seg2 = s.segment(), s.segment()
        self.transcriber.gate(seg1)
        recorder = self.start(seg1 + seg2)
        wait_until(lambda: recorder.segments_cut == 2, 'two segments')
        self.transcriber.release(seg1)
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.results, [f'T{key(seg1)}', f'T{key(seg2)}'])


class D_Stopping_drains_the_queue(Base):
    def test_stop_recording_finishes_the_current_segment_and_transcribes_everything(self):
        s = Stream()
        seg1, seg2, tail = s.segment(), s.segment(), s.speech(4)   # the tail was still being said
        self.transcriber.gate(seg1)
        recorder = self.start(seg1 + seg2 + tail)
        wait_until(lambda: recorder.segments_cut == 2, 'two segments')
        wait_until(lambda: not self.audio.feeder.is_alive(), 'the feeder to finish')
        recorder.stop_recording()
        # still working: segment 1 is blocked, so the thread must not have finished
        self.assertFalse(recorder.wait(300))
        APP.processEvents()
        self.assertEqual(self.results, [])
        self.transcriber.release(seg1)
        self.finish(recorder)
        self.assertEqual(self.results,
                         [f'T{key(seg1)}', f'T{key(seg2)}', f'T{key(tail)}'])
        self.assertEqual(self.statuses[0], 'recording')
        self.assertEqual(self.statuses[-1], 'idle')
        self.assertIn('transcribing', self.statuses)

    def test_a_tail_without_speech_is_not_transcribed(self):
        s = Stream()
        seg1 = s.segment()
        recorder = self.start(seg1 + s.silence(2))
        wait_until(lambda: recorder.segments_cut == 1, 'one segment')
        wait_until(lambda: not self.audio.feeder.is_alive(), 'the feeder to finish')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.results, [f'T{key(seg1)}'])

    def test_stop_recording_before_any_speech_ends_quietly(self):
        recorder = self.start([])
        wait_until(lambda: recorder.isRunning(), 'the thread to start')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.results, [])
        self.assertEqual(self.statuses[-1], 'idle')
        self.assertEqual(self.transcriber.calls, [])

    def test_a_tail_shorter_than_min_duration_is_dropped_like_a_short_take(self):
        s = Stream()
        recorder = self.start(s.speech(2))            # 60 ms
        wait_until(lambda: not self.audio.feeder.is_alive(), 'the feeder to finish')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.transcriber.calls, [])

    def test_stop_cancels_at_once_and_drops_what_is_queued(self):
        s = Stream()
        seg1, seg2 = s.segment(), s.segment()
        self.transcriber.gate(seg1)
        recorder = self.start(seg1 + seg2)
        wait_until(lambda: recorder.segments_cut == 2, 'two segments')
        wait_until(lambda: self.transcriber.event(key(seg1)).is_set(), 'segment 1 to start')
        threading.Timer(0.2, lambda: self.transcriber.release(seg1)).start()
        recorder.stop()
        APP.processEvents()
        self.assertFalse(recorder.isRunning())
        self.assertEqual(self.results, [])
        # (stop() emits from the GUI thread, the thread's own 'recording' arrives queued)
        self.assertIn('idle', self.statuses)
        self.assertNotIn(key(seg2), self.transcriber.finished)

    def test_a_failing_transcription_is_reported_and_the_session_goes_on(self):
        s = Stream()
        seg1, seg2 = s.segment(), s.segment()
        real = self.transcriber

        def flaky(audio, model, context=None, session=None):
            if int(audio[0]) == key(seg1):
                raise RuntimeError('boom')
            return real(audio, model, context, session)

        with mock.patch.object(rt_mod, 'transcribe', flaky), \
                mock.patch.object(rt_mod.traceback, 'print_exc'):
            recorder = self.start(seg1 + seg2)
            wait_until(lambda: recorder.segments_cut == 2, 'two segments')
            recorder.stop_recording()
            self.finish(recorder)
        self.assertEqual(self.results, [f'T{key(seg2)}'])
        self.assertIn('error', self.statuses)

    def test_after_a_segment_error_the_label_goes_back_to_recording(self):
        # The floating label shows Transcribing only once the user ends the session; a failed
        # segment in the middle shows the error, then the label must say REC again (it is
        # still recording), not stay hidden after the error label times out.
        s = Stream()
        seg1 = s.segment()
        failed = threading.Event()

        def failing(audio, model, context=None, session=None):
            failed.set()
            raise RuntimeError('boom')

        with mock.patch.object(rt_mod, 'transcribe', failing), \
                mock.patch.object(rt_mod.traceback, 'print_exc'):
            recorder = self.start(seg1)
            wait_until(failed.is_set, 'the failing transcription')

            def after_error():
                APP.processEvents()
                return 'error' in self.statuses and len(self.statuses) > \
                    self.statuses.index('error') + 1
            try:
                wait_until(after_error, 'a status after the error')
            except AssertionError:
                pass                                   # asserted below with the full list
            during = list(self.statuses)
            recorder.stop_recording()
            self.finish(recorder)
        self.assertEqual(during[during.index('error'):], ['error', 'recording'])
        self.assertNotIn('transcribing', during)

    def test_a_stream_that_cannot_be_opened_reports_an_error(self):
        audio = FakeAudio([])

        def refuse(**kwargs):
            raise OSError('no microphone')

        audio.InputStream = refuse
        recorder = ContinuousRecorder('MODEL')
        self.recorders.append(recorder)
        statuses = []
        recorder.statusSignal.connect(statuses.append)
        with mock.patch.object(rt_mod, 'sd', audio), \
                mock.patch.object(rt_mod.traceback, 'print_exc'):
            recorder.start()
            self.finish(recorder)
        self.assertEqual(statuses, ['recording', 'error'])


class L_The_end_of_the_session_is_announced(Base):
    """#75: main.py pastes the whole session once, so the recorder says when it is over: after
    the last result, never before; not at all when the session was cancelled."""

    def test_it_comes_once_after_the_last_result(self):
        s = Stream()
        seg1, seg2 = s.segment(), s.segment()
        self.transcriber.gate(seg1)
        recorder = self.start(seg1 + seg2)
        wait_until(lambda: recorder.segments_cut == 2, 'two segments')
        recorder.stop_recording()
        self.assertFalse(recorder.wait(300))        # segment 1 still blocks the thread ...
        APP.processEvents()
        self.assertEqual(self.ended, [])            # ... so the session has not ended
        self.transcriber.release(seg1)
        self.finish(recorder)
        self.assertEqual(self.order, [('result', f'T{key(seg1)}'), ('result', f'T{key(seg2)}'),
                                      ('ended', False)])

    def test_a_session_that_heard_nothing_still_ends(self):
        recorder = self.start([])
        wait_until(lambda: recorder.isRunning(), 'the thread to start')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.ended, [False])

    def test_a_cancelled_session_does_not_announce_an_end(self):
        s = Stream()
        recorder = self.start(s.segment())
        wait_until(lambda: recorder.segments_cut == 1, 'one segment')
        recorder.stop()
        APP.processEvents()
        self.assertEqual(self.ended, [])

    def test_a_session_ended_by_a_microphone_error_says_it_failed(self):
        audio = FakeAudio([])

        def refuse(**kwargs):
            raise OSError('no microphone')

        audio.InputStream = refuse
        recorder = ContinuousRecorder('MODEL')
        self.recorders.append(recorder)
        ended = []
        recorder.sessionEndedSignal.connect(ended.append)
        with mock.patch.object(rt_mod, 'sd', audio), \
                mock.patch.object(rt_mod.traceback, 'print_exc'):
            recorder.start()
            self.finish(recorder)
        self.assertEqual(ended, [True])


class M_Segments_in_flight_are_counted(Base):
    """#108: the transcript box shows a spinner while a segment is being recognised, so the recorder,
    where segments are dispatched, says how many are in flight every time that changes: one more when
    a segment is cut and handed to the workers, one fewer when its result (or its failure) is in."""

    def until_counts(self, expected, what):
        """Wait for the counts to be `expected`; the signal reaches the list on this thread, through
        the event loop."""
        def arrived():
            APP.processEvents()
            return self.counts == expected
        wait_until(arrived, what)

    def test_one_segment_is_in_flight_from_its_cut_until_its_result(self):
        s = Stream()
        seg1 = s.segment()
        self.transcriber.gate(seg1)
        recorder = self.start(seg1)
        self.until_counts([1], 'the segment to be in flight')
        self.assertEqual(self.results, [])                  # in flight: no result yet
        self.transcriber.release(seg1)
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.counts, [1, 0])
        # the result is in before the spinner is told to go
        self.assertEqual(self.flight_order, [('in flight', 1), ('result', f'T{key(seg1)}'),
                                             ('in flight', 0)])

    def test_two_overlapping_segments_are_two_in_flight_and_none_only_after_both(self):
        self.cm.config['recording_options']['use_previous_context'] = False
        s = Stream()
        seg1, seg2 = s.segment(), s.segment()
        self.transcriber.gate(seg1)
        self.transcriber.gate(seg2)
        recorder = self.start(seg1 + seg2, workers=2)
        self.until_counts([1, 2], 'both segments in flight')
        self.transcriber.release(seg2)          # the later one finishes first ...
        wait_until(lambda: self.transcriber.has_finished(seg2), 'segment 2 to finish')
        APP.processEvents()
        self.assertEqual(self.counts, [1, 2])   # ... but segment 1 is still in flight, nothing changes
        self.transcriber.release(seg1)
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.counts, [1, 2, 1, 0])
        self.assertEqual(self.counts[-1], 0)

    def test_a_failed_segment_leaves_the_count_too(self):
        s = Stream()
        seg1 = s.segment()

        def failing(audio, model, context=None, session=None):
            raise RuntimeError('boom')

        with mock.patch.object(rt_mod, 'transcribe', failing), \
                mock.patch.object(rt_mod.traceback, 'print_exc'):
            recorder = self.start(seg1)
            wait_until(lambda: recorder.segments_cut == 1, 'one segment')
            recorder.stop_recording()
            self.finish(recorder)
        self.assertEqual(self.results, [])
        self.assertEqual(self.counts, [1, 0])

    def test_a_segment_too_short_to_be_speech_is_never_in_flight(self):
        s = Stream()
        recorder = self.start(s.speech(1) + s.silence(SILENCE_FRAMES + 1))     # 30 ms of speech: dropped
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.counts, [])

    def test_a_session_that_heard_nothing_counts_nothing(self):
        recorder = self.start([])
        wait_until(lambda: recorder.isRunning(), 'the thread to start')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.counts, [])

    def test_the_count_arrives_before_the_session_end(self):
        s = Stream()
        seg1 = s.segment()
        recorder = self.start(seg1)
        wait_until(lambda: recorder.segments_cut == 1, 'one segment')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(self.counts[-1], 0)
        self.assertEqual(self.ended, [False])

    def test_the_recorder_has_the_signal(self):
        self.assertTrue(hasattr(ContinuousRecorder('M'), 'recognisingSignal'))


class E_Context_only_when_the_setting_is_on(Base):
    def feed_three(self, **kwargs):
        s = Stream()
        self.segs = [s.segment(), s.segment(), s.segment()]
        recorder = self.start(self.segs[0] + self.segs[1] + self.segs[2], **kwargs)
        wait_until(lambda: recorder.segments_cut == 3, 'three segments')
        recorder.stop_recording()
        self.finish(recorder)

    def contexts(self):
        return [self.transcriber.contexts[key(seg)] for seg in self.segs]

    def test_with_the_setting_off_no_context_is_passed(self):
        # rc.5 (user, 2026-12-06): the setting defaults to ON; off must still mean no context.
        self.cm.config['recording_options']['use_previous_context'] = False
        self.feed_three()
        self.assertEqual(self.contexts(), [None, None, None])

    def test_with_the_setting_on_each_segment_gets_the_text_before_it(self):
        self.cm.config['recording_options']['use_previous_context'] = True
        self.feed_three()
        a, b, _c = (f'T{key(seg)}' for seg in self.segs)
        self.assertEqual(self.contexts(), [None, a, b])

    def test_with_the_setting_on_the_segments_are_transcribed_one_at_a_time(self):
        self.cm.config['recording_options']['use_previous_context'] = True
        self.feed_three(workers=3)       # the context chain forces a single worker
        a, b, _c = (f'T{key(seg)}' for seg in self.segs)
        self.assertEqual(self.contexts(), [None, a, b])
        self.assertEqual(self.results, [f'T{key(seg)}' for seg in self.segs])

    def test_the_text_of_a_deleted_segment_is_not_sent_with_the_next(self):         # #354
        """The first is deleted while the second is on its way: it had the text already. The third gets
        the second's. Then the third is deleted before the fourth starts, which gets none."""
        self.cm.config['recording_options']['use_previous_context'] = True
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(record_delete._deleted_segments.clear)
        s = Stream()
        segs = [s.segment() for _ in range(4)]
        real, seen = self.transcriber, {}

        def transcribes(audio, model, context=None, session=None):
            seen[session.number] = context
            text = real(audio, model, context, session)
            name = f'20261201-100000-00{session.number}.wav'
            tr.log_session_segment(name, session.session_id, session.number, context)
            tr.log_recording(name, 1.0, text)
            if session.number in (2, 3):
                record_delete.delete_record(tmp.name, f'20261201-100000-00{(1, 3)[session.number - 2]}.wav')
            return text
        with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': tmp.name}), \
                mock.patch.object(rt_mod, 'transcribe', transcribes):
            recorder = self.start(sum(segs, []))
            wait_until(lambda: recorder.segments_cut == 4, 'four segments')
            recorder.stop_recording()
            self.finish(recorder)
        first, second = (f'T{key(seg)}' for seg in segs[:2])
        self.assertEqual(seen, {1: None, 2: first, 3: second, 4: None})

    def test_an_empty_result_does_not_wipe_the_context(self):
        self.cm.config['recording_options']['use_previous_context'] = True
        s = Stream()
        seg1, seg2, seg3 = s.segment(), s.segment(), s.segment()
        real = self.transcriber

        def second_is_empty(audio, model, context=None, session=None):
            text = real(audio, model, context, session)
            return '' if int(audio[0]) == key(seg2) else text

        with mock.patch.object(rt_mod, 'transcribe', second_is_empty):
            recorder = self.start(seg1 + seg2 + seg3)
            wait_until(lambda: recorder.segments_cut == 3, 'three segments')
            recorder.stop_recording()
            self.finish(recorder)
        self.assertEqual(real.contexts[key(seg3)], f'T{key(seg1)}')

    def test_a_piece_without_words_does_not_replace_the_context(self):             # #424
        """Words, a piece without words, words: the third piece gets the first one's text."""
        self.cm.config['recording_options']['use_previous_context'] = True
        for without_words in (' ', '\n ', '。 ', '... '):
            with self.subTest(without_words=without_words):
                s = Stream()
                seg1, seg2, seg3 = s.segment(), s.segment(), s.segment()
                real = self.transcriber

                def second_has_no_words(audio, model, context=None, session=None):
                    text = real(audio, model, context, session)
                    return without_words if int(audio[0]) == key(seg2) else text

                with mock.patch.object(rt_mod, 'transcribe', second_has_no_words):
                    recorder = self.start(seg1 + seg2 + seg3)
                    wait_until(lambda: recorder.segments_cut == 3, 'three segments')
                    recorder.stop_recording()
                    self.finish(recorder)
                self.assertEqual(real.contexts[key(seg3)], f'T{key(seg1)}')

    def test_a_deleted_text_is_not_sent_past_a_piece_without_words(self):          # #424, #354
        self.cm.config['recording_options']['use_previous_context'] = True
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(record_delete._deleted_segments.clear)
        s = Stream()
        segs = [s.segment() for _ in range(3)]
        real, seen = self.transcriber, {}

        def transcribes(audio, model, context=None, session=None):
            seen[session.number] = context
            text = real(audio, model, context, session)
            if session.number == 2:     # silence; the first is deleted while it is on its way
                record_delete.delete_record(tmp.name, '20261201-100000-001.wav')
                return ' '
            name = f'20261201-100000-00{session.number}.wav'
            tr.log_session_segment(name, session.session_id, session.number, context)
            tr.log_recording(name, 1.0, text)
            return text
        with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': tmp.name}), \
                mock.patch.object(rt_mod, 'transcribe', transcribes):
            recorder = self.start(sum(segs, []))
            wait_until(lambda: recorder.segments_cut == 3, 'three segments')
            recorder.stop_recording()
            self.finish(recorder)
        self.assertEqual(seen, {1: None, 2: f'T{key(segs[0])}', 3: None})


class F_The_recorder_is_a_drop_in_for_ResultThread(Base):
    def test_same_signals_and_control_methods(self):
        recorder = ContinuousRecorder('M')
        self.assertIsInstance(recorder, QThread)
        for name in ('statusSignal', 'resultSignal', 'stop_recording', 'stop', 'isRunning'):
            self.assertTrue(hasattr(recorder, name), name)
        self.assertEqual(recorder.local_model, 'M')
        self.assertTrue(recorder.is_running)


# --------------------------------------------------------------------------------------------
# The setting
# --------------------------------------------------------------------------------------------

class G_The_setting(unittest.TestCase):
    PATH = ('recording_options', 'use_previous_context')

    def test_it_is_a_bool_that_defaults_to_on(self):
        # rc.5 (user, 2026-12-06): on by default, so continuous mode reads like one take
        # recorded with press_to_toggle / hold_to_record.
        from whisperwriter import config_models
        info = config_models.RecordingOptions.model_fields['use_previous_context']
        self.assertIs(info.annotation, bool)
        self.assertIs(info.default, True)
        self.assertEqual(info.title, 'Use previous text as context (previous segment)')
        self.assertIn('repeat', info.description)

    def test_it_applies_only_in_continuous_mode(self):
        from whisperwriter import config_models
        defaults = {'recording_options': {'recording_mode': 'continuous'}}
        self.assertTrue(config_models.applicability(self.PATH, defaults).applies)
        for mode in ('voice_activity_detection', 'press_to_toggle', 'hold_to_record'):
            verdict = config_models.applicability(
                self.PATH, {'recording_options': {'recording_mode': mode}})
            self.assertFalse(verdict.applies, mode)
            self.assertFalse(verdict.hidden, mode)       # greyed, not hidden (ui-design.md)
            self.assertIn('continuous', verdict.reason)

    def test_zh_tw_translation_exists_for_title_and_tooltip(self):
        import xml.etree.ElementTree as ET
        tree = ET.parse(os.path.join(REPO, 'translations', 'whisperwriter_zh_TW.ts'))
        context = next(c for c in tree.getroot().iter('context')
                       if c.findtext('name') == 'config:recording_options.use_previous_context')
        by_source = {m.findtext('source'): m.find('translation') for m in context.iter('message')}
        title = by_source['Use previous text as context (previous segment)']
        self.assertEqual(title.text, '以前文作為上下文（連續模式的前一段）')
        for source, translation in by_source.items():
            self.assertTrue(translation.text, source)
            self.assertIsNone(translation.get('type'), source)       # not "unfinished"


# --------------------------------------------------------------------------------------------
# transcription.py: the context reaches the engines
# --------------------------------------------------------------------------------------------

from whisperwriter import transcription as tr  # noqa: E402


class H_Context_in_the_prompt(unittest.TestCase):
    def test_no_context_leaves_the_prompt_exactly_as_it_was(self):
        self.assertIsNone(tr.prompt_with_context(None, None))
        self.assertEqual(tr.prompt_with_context('提示', None), '提示')
        self.assertEqual(tr.prompt_with_context('提示', ''), '提示')

    def test_the_context_follows_the_configured_prompt(self):
        self.assertEqual(tr.prompt_with_context('提示', '上一句'), '提示 上一句')
        self.assertEqual(tr.prompt_with_context(None, '上一句'), '上一句')
        self.assertEqual(tr.prompt_with_context('', '上一句'), '上一句')

    def test_only_the_end_of_a_long_context_is_kept(self):
        context = 'x' * 50 + 'y' * tr.CONTEXT_MAX_CHARS
        self.assertEqual(tr.prompt_with_context(None, context), 'y' * tr.CONTEXT_MAX_CHARS)


class EngineCase(unittest.TestCase):
    AUDIO = np.zeros(1600, dtype=np.int16)

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['print_to_terminal'] = False
        cm.config['misc']['save_recordings'] = 0
        cm.config['model_options']['common'].update(
            language='zh', initial_prompt='提示', hotwords='Kafka')
        self.cm = cm
        patcher = mock.patch.object(ConfigManager, '_instance', cm)
        patcher.start()
        self.addCleanup(patcher.stop)


class I_Context_per_engine(EngineCase):

    def test_the_api_gets_it_in_prompt(self):
        record = {}

        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.audio = mock.Mock()
                self.audio.transcriptions.create = self.create

            def create(self, **kwargs):
                record.update(kwargs)
                return mock.Mock(text='x')

        with mock.patch.object(tr, 'OpenAI', FakeOpenAI), \
                mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test'}):     # OpenAI needs one (#129)
            tr.transcribe_api(self.AUDIO, context='上一句')
            self.assertEqual(record['prompt'], '提示 上一句')
            tr.transcribe_api(self.AUDIO)
            self.assertEqual(record['prompt'], '提示')

    def test_whispercpp_gets_it_after_the_hotwords_and_the_options_return_afterwards(self):
        from whisperwriter import whispercpp_backend as wcpp
        mo = self.cm.config['model_options']
        mo['local']['backend'] = 'whispercpp'
        mo['whispercpp'].update(server_path='/opt/whisper-server', model_path='/m/q8.bin')
        base = wcpp.parse_options(ConfigManager.get_config_section('model_options'))
        model = mock.Mock()
        model.opts = base
        model.transcribe.return_value = ' x'
        tr.transcribe_local(self.AUDIO, model, context='上一句')
        self.assertEqual(model.update_options.call_args.args[0]['hotwords'], 'Kafka 上一句')
        model.update_options.reset_mock()
        model.opts = base
        tr.transcribe_local(self.AUDIO, model)                 # no context: nothing to adopt
        model.update_options.assert_not_called()

    def test_transcribe_passes_the_context_on_only_when_there_is_one(self):
        with mock.patch.object(tr, 'transcribe_local', return_value='x') as local:
            tr.transcribe(self.AUDIO, 'M')
            self.assertEqual(local.call_args.args, (self.AUDIO, 'M'))
            self.assertEqual(local.call_args.kwargs, {})
            tr.transcribe(self.AUDIO, 'M', context='上一句')
            self.assertEqual(local.call_args.kwargs, {'context': '上一句'})
        self.cm.config['model_options']['use_api'] = True
        with mock.patch.object(tr, 'transcribe_api', return_value='x') as api:
            tr.transcribe(self.AUDIO, 'M', context='上一句')
            self.assertEqual(api.call_args.kwargs, {'context': '上一句'})


# --------------------------------------------------------------------------------------------
# main.py: which thread class, and what the key does
# --------------------------------------------------------------------------------------------

from whisperwriter import main  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402


class K_Every_segment_reports_its_own_timing(Base):
    """#26 regression: the default recording mode had no recording length at all
    (main.py read `audio_seconds`, which only ResultThread sets), so the status page fell back
    to bare absolute seconds. Every segment now reports its own length and processing time."""

    def test_each_segment_reports_its_length_and_time(self):
        s = Stream()
        seg1, seg2 = s.segment(), s.segment(speech=20)
        timings = []
        with mock.patch.object(transcription_timing, 'output_tokens', return_value=3):
            recorder = self.start(seg1 + seg2)
            recorder.timingSignal.connect(timings.append)
            wait_until(lambda: recorder.segments_cut == 2, 'two segments')
            recorder.stop_recording()
            self.finish(recorder)
            transcription_timing.wait()
        APP.processEvents()
        lengths = [audio.size / 16000 for audio, _model, _context in self.transcriber.calls]
        self.assertEqual(len(lengths), 2)
        self.assertNotEqual(lengths[0], lengths[1])      # the control: two different lengths
        self.assertEqual([t['audio_s'] for t in timings], lengths)
        self.assertEqual([t['tokens'] for t in timings], [3, 3])
        for timing in timings:
            self.assertIsInstance(timing['seconds'], float)
            self.assertGreaterEqual(timing['seconds'], 0.0)

    def test_a_segment_reports_the_api_timing_its_own_transcription_noted(self):
        # #47: the note is per thread; the worker that transcribed is the one that takes it
        s = Stream()
        seg1 = s.segment()
        timings = []

        def noting(audio, model, context=None, session=None):
            api_timing.note(api_timing.split(1.0, {'queue': 0.1, 'decode': 0.4}, 'cd' * 16))
            return self.transcriber(audio, model, context=context, session=session)
        with mock.patch.object(rt_mod, 'transcribe', noting), \
                mock.patch.object(transcription_timing, 'output_tokens', return_value=None):
            recorder = self.start(seg1)
            recorder.timingSignal.connect(timings.append)
            wait_until(lambda: recorder.segments_cut == 1, 'one segment')
            recorder.stop_recording()
            self.finish(recorder)
            transcription_timing.wait()
        APP.processEvents()
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0]['api']['trace_id'], 'cd' * 16)
        self.assertAlmostEqual(timings[0]['api']['network_s'], 0.5)

    def test_a_segment_that_fails_reports_nothing(self):
        s = Stream()
        seg1 = s.segment()
        timings = []

        def boom(*args, **kwargs):
            raise RuntimeError('engine')
        with mock.patch.object(rt_mod, 'transcribe', boom), \
                mock.patch('traceback.print_exc'):
            recorder = self.start(seg1)
            recorder.timingSignal.connect(timings.append)
            wait_until(lambda: recorder.segments_cut == 1, 'one segment')
            recorder.stop_recording()
            self.finish(recorder)
            transcription_timing.wait()
        APP.processEvents()
        self.assertEqual(timings, [])


class FakeThread:
    """Stands in for either thread class; remembers how it was driven."""
    instances = []

    def __init__(self, model=None):
        self.model = model
        self.calls = []
        self.running = False
        self.statusSignal = mock.MagicMock()
        self.resultSignal = mock.MagicMock()
        self.timingSignal = mock.MagicMock()
        self.sessionEndedSignal = mock.MagicMock()      # #75
        self.recognisingSignal = mock.MagicMock()       # #108 (the continuous recorder's only)
        self.levelSignal = mock.MagicMock()             # (wired when there is a REC label)
        self.bandsSignal = mock.MagicMock()             # #255
        self.partialSignal = mock.MagicMock()
        self.previewSignal = mock.MagicMock()           # #71
        self.is_running = True
        self.finished = mock.MagicMock()
        FakeThread.instances.append(self)

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def stop_recording(self):
        self.calls.append('stop_recording')

    def stop(self):
        self.calls.append('stop')


class Host:
    """Just the state main.py's recording flow touches."""
    on_activation = main.WhisperWriterApp.on_activation
    start_result_thread = main.WhisperWriterApp.start_result_thread
    on_transcription_complete = main.WhisperWriterApp.on_transcription_complete
    on_session_ended = main.WhisperWriterApp.on_session_ended
    on_recognising = main.WhisperWriterApp.on_recognising
    stop_result_thread = main.WhisperWriterApp.stop_result_thread

    def __init__(self):
        self._last_activation = float('-inf')
        self.result_thread = None
        self.input_simulator = mock.Mock()
        self.typist = OrderedWorker('test-typing')
        self.local_model = 'MODEL'
        self.rec_indicator = None
        self.correction_popup = mock.Mock()
        self.key_listener = mock.Mock()
        self.update_tray_status = mock.Mock()
        self.note_status = mock.Mock()
        self.note_transcription_timing = mock.Mock()
        self.reload_backend_if_pending = mock.Mock()


class J_The_app_wiring(unittest.TestCase):
    def setUp(self):
        FakeThread.instances = []
        self.mode = 'continuous'
        self.now = 100.0
        patches = [
            mock.patch.object(main, 'ResultThread', type('FakeResultThread', (FakeThread,), {})),
            mock.patch.object(main, 'ContinuousRecorder',
                              type('FakeContinuousRecorder', (FakeThread,), {})),
            mock.patch.object(main.time, 'monotonic', lambda: self.now),
            mock.patch.object(ConfigManager, 'console_print', lambda m: None),
            mock.patch.object(ConfigManager, 'get_config_value',
                              lambda *keys: {'recording_mode': self.mode}.get(keys[-1])),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.host = Host()

    def test_continuous_mode_records_with_the_continuous_recorder(self):
        self.host.start_result_thread()
        self.assertEqual(type(self.host.result_thread).__name__, 'FakeContinuousRecorder')

    def test_every_other_mode_keeps_the_one_take_thread(self):
        for mode in ('voice_activity_detection', 'press_to_toggle', 'hold_to_record'):
            self.mode = mode
            self.host.result_thread = None
            self.host.start_result_thread()
            self.assertEqual(type(self.host.result_thread).__name__, 'FakeResultThread', mode)

    def test_the_key_again_finishes_the_session_instead_of_cancelling_it(self):
        self.host.start_result_thread()
        self.now += 5
        self.host.on_activation()
        self.assertEqual(self.host.result_thread.calls, ['stop_recording'])

    def test_a_result_does_not_start_a_new_recording_in_continuous_mode(self):
        self.host.start_result_thread()
        self.host.on_transcription_complete('text')
        self.assertTrue(self.host.typist.drain(WAIT))
        # #75: nothing is typed while the session runs (tests/test_session_paste.py has the rest)
        self.host.input_simulator.typewrite.assert_not_called()
        self.assertEqual(len(FakeThread.instances), 1)          # only the one made above
        self.host.key_listener.start.assert_not_called()

    def test_the_recorders_count_reaches_the_label_as_a_spinner_that_is_on_while_any_is_in_flight(self):
        self.host.rec_indicator = mock.Mock()
        self.host.start_result_thread()
        thread = self.host.result_thread
        thread.recognisingSignal.connect.assert_called_once_with(self.host.on_recognising)
        for count, expected in ((1, True), (2, True), (1, True), (0, False)):
            self.host.on_recognising(count)
            self.host.rec_indicator.set_recognising.assert_called_with(expected)

    def test_a_cancelled_session_ignores_the_counts_it_queued_before(self):
        self.host.rec_indicator = mock.Mock()
        self.host.start_result_thread()
        self.host.result_thread.is_running = False              # stop() ran
        self.host.on_recognising(2)
        self.host.rec_indicator.set_recognising.assert_not_called()

    def test_without_the_status_window_nothing_is_wired(self):
        self.host.rec_indicator = None
        self.host.start_result_thread()
        self.host.result_thread.recognisingSignal.connect.assert_not_called()
        self.host.on_recognising(1)             # and a stray count is harmless

    def test_outside_continuous_mode_nothing_is_wired(self):
        self.mode = 'press_to_toggle'
        self.host.rec_indicator = mock.Mock()
        self.host.start_result_thread()
        self.host.result_thread.recognisingSignal.connect.assert_not_called()

    def test_a_result_with_no_session_is_still_typed_by_the_worker(self):
        # (item 17) the typing worker, in arrival order, never on the calling thread
        self.host.result_thread = FakeThread()
        self.host.on_transcription_complete('text')
        self.assertTrue(self.host.typist.drain(WAIT))
        self.host.input_simulator.typewrite.assert_called_once_with('text')

    def test_a_result_outside_continuous_mode_re_arms_the_key_listener(self):
        self.mode = 'press_to_toggle'
        self.host.on_transcription_complete('text')
        self.host.key_listener.start.assert_called_once_with()


if __name__ == '__main__':
    unittest.main(verbosity=2)
