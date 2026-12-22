# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whisperwriter/result_thread.py (clean-room rewrite, issue #2).

They pin the behaviour described in docs/rewrite-specs/result_thread.md through the public
interface of ResultThread: the constructor, run(), stop_recording(), stop(), the attributes
is_recording / is_running / sample_rate / local_model, and the two signals.

run() is called directly on the test thread, so everything is synchronous and deterministic.
Faked: sounddevice (the input stream), webrtcvad (the voice detector), the transcribe()
function, the input-device resolver, the clock, and the configuration.

Test seam: the recording loop sleeps on a threading.Event that the audio callback sets. The
fake below replaces the module's `Event` name with a lock-step event whose wait() delivers the
next scripted audio block through the stream callback, so that no block can be lost to
scheduling. A rewrite that wakes its loop differently must keep an equivalent seam (or adapt
`AudioScript`), and keep the module-level names `sd`, `webrtcvad`, `transcribe`,
`resolve_input_device` and `time` patchable.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_result_thread_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QThread  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import api_timing  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import transcription_timing  # noqa: E402
from whisperwriter.result_thread import ResultThread  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

FRAME = 480          # 30 ms at 16 kHz
SPEECH = 1000        # sample value the fake VAD calls speech
SILENT = 0           # sample value the fake VAD calls silence


def block(value, n=FRAME, channels=1):
    """One audio callback block: n frames, `channels` columns, every sample = value."""
    return np.full((n, channels), value, dtype=np.int16)


def frames(value, count):
    return [block(value) for _ in range(count)]


# --------------------------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------------------------

class AudioScript:
    """Fake sounddevice module plus a lock-step Event.

    `script` is a list of items consumed one per wait() of the recording loop:
      - a numpy block                -> delivered through the stream callback (status None)
      - ('status', block, status)    -> delivered with a non-empty callback status
      - a callable                   -> called instead of delivering audio (e.g. thread.stop)
    When the script is exhausted, `on_exhausted` is called (default: stop_recording, i.e. the
    user releases / presses the key again).
    """

    def __init__(self, script, on_exhausted=None, open_error=None):
        self.script = list(script)
        self.on_exhausted = on_exhausted
        self.open_error = open_error
        self.callback = None
        self.stream_kwargs = None
        self.entered = 0
        self.exited = 0
        self.waits = 0
        self.timeouts = []          # the timeout of each wait() (#76: never None)

    # -- sounddevice ------------------------------------------------------------------------
    def InputStream(self, **kwargs):
        if self.open_error:
            raise self.open_error
        self.stream_kwargs = kwargs
        self.callback = kwargs['callback']
        return self

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *exc):
        self.exited += 1
        return False

    # -- threading.Event replacement --------------------------------------------------------
    def event_factory(self):
        script = self

        class LockstepEvent:
            def set(self):
                pass

            def clear(self):
                pass

            def wait(self, timeout=None):
                script.waits += 1
                script.timeouts.append(timeout)
                if script.waits > 100000:
                    raise AssertionError('recording loop did not terminate')
                if script.script:
                    item = script.script.pop(0)
                    if callable(item):
                        item()
                    elif isinstance(item, tuple) and item[0] == 'status':
                        script.callback(item[1], len(item[1]), None, item[2])
                    else:
                        script.callback(item, len(item), None, None)
                elif script.on_exhausted:
                    script.on_exhausted()
                return True

        return LockstepEvent


class FakeVadModule:
    """Stand-in for `webrtcvad`: a frame is speech if any sample is non-zero."""

    def __init__(self):
        self.created = []
        self.calls = []

    def Vad(self, mode):
        self.created.append(mode)
        module = self

        class Vad:
            def is_speech(self, data, rate):
                module.calls.append((len(data), rate))
                return any(np.frombuffer(data, dtype=np.int16))

        return Vad()


class Base(unittest.TestCase):
    """Default config, captured console, fake transcribe/clock/device resolver."""

    recording = {}

    def setUp(self):
        # A callback status goes to audio_stats' log file in the log folder: a temporary one,
        # never the developer's real ~/.config/WhisperWriter/logs (found with an audit hook on
        # os.mkdir); the listener is flushed and the folder setting restored afterwards.
        import shutil
        import tempfile
        from whisperwriter import app_paths
        from whisperwriter import audio_stats
        logs = tempfile.mkdtemp(prefix='result-thread-logs-')
        audio_stats.flush()        # a listener left by another test would keep its old folder
        app_paths.configure(log_dir=logs)
        self.addCleanup(shutil.rmtree, logs, True)
        self.addCleanup(app_paths.configure)
        self.addCleanup(audio_stats.reset)
        self.addCleanup(audio_stats.flush)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['recording_options'].update(self.recording)
        self.cm = cm
        self.console = []
        self.transcribe_calls = []
        self.transcribe_result = 'TEXT'
        self.transcribe_side_effect = None
        self.resolved = []
        self.vad = FakeVadModule()
        self.clock = iter([100.0, 101.25] * 10)

        def fake_transcribe(audio, model):
            self.transcribe_calls.append((audio, model))
            if self.transcribe_side_effect:
                return self.transcribe_side_effect()
            return self.transcribe_result

        def fake_resolve(value):
            self.resolved.append(value)
            return 7

        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print',
                              lambda m: self.console.append(m)),
            mock.patch.object(rt_mod, 'transcribe', fake_transcribe),
            mock.patch.object(rt_mod, 'resolve_input_device', fake_resolve),
            mock.patch.object(rt_mod, 'webrtcvad', self.vad),
            mock.patch.object(rt_mod, 'time', SimpleNamespace(time=lambda: next(self.clock))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def make(self, model='MODEL'):
        t = ResultThread(model)
        self.statuses = []
        self.results = []
        t.statusSignal.connect(self.statuses.append)
        t.resultSignal.connect(self.results.append)
        return t

    def run_with(self, thread, script, on_exhausted='stop_recording', open_error=None):
        if on_exhausted == 'stop_recording':
            on_exhausted = thread.stop_recording
        audio = AudioScript(script, on_exhausted=on_exhausted, open_error=open_error)
        self.audio = audio
        stderr = io.StringIO()
        with mock.patch.object(rt_mod, 'sd', audio), \
                mock.patch.object(rt_mod, 'Event', audio.event_factory()), \
                contextlib.redirect_stderr(stderr):
            thread.run()
        self.stderr = stderr.getvalue()
        return audio

    def recorded(self):
        self.assertEqual(len(self.transcribe_calls), 1, 'transcribe was not called exactly once')
        return self.transcribe_calls[0][0]


# --------------------------------------------------------------------------------------------
# Construction and simple controls
# --------------------------------------------------------------------------------------------

class ConstructionSpec(Base):
    def test_initial_state(self):
        t = ResultThread('M')
        self.assertIsInstance(t, QThread)
        self.assertEqual(t.local_model, 'M')
        self.assertFalse(t.is_recording)
        self.assertTrue(t.is_running)
        self.assertIsNone(t.sample_rate)
        self.assertIsNone(t.audio_seconds)

    def test_default_local_model_is_none(self):
        self.assertIsNone(ResultThread().local_model)

    def test_signals_carry_one_string(self):
        t = self.make()
        t.statusSignal.emit('x')
        t.resultSignal.emit('y')
        self.assertEqual((self.statuses, self.results), (['x'], ['y']))

    def test_stop_recording_clears_the_flag_only(self):
        t = self.make()
        t.is_recording = True
        t.stop_recording()
        self.assertFalse(t.is_recording)
        self.assertTrue(t.is_running)
        self.assertEqual(self.statuses, [])

    def test_stop_clears_running_and_emits_idle(self):
        t = self.make()
        t.stop()      # never started: wait() returns at once
        self.assertFalse(t.is_running)
        self.assertEqual(self.statuses, ['idle'])
        self.assertEqual(self.results, [])


# --------------------------------------------------------------------------------------------
# The input stream
# --------------------------------------------------------------------------------------------

class StreamSpec(Base):
    recording = {'recording_mode': 'press_to_toggle', 'sound_device': 'USB Mic',
                 'sample_rate': 44100}

    def test_stream_parameters_and_device(self):
        t = self.make()
        audio = self.run_with(t, frames(SPEECH, 4))
        kw = dict(audio.stream_kwargs)
        kw.pop('callback')
        self.assertEqual(kw, {'samplerate': 16000, 'channels': 1, 'dtype': 'int16',
                              'blocksize': 480, 'device': 7})
        self.assertEqual(self.resolved, ['USB Mic'])
        self.assertEqual((audio.entered, audio.exited), (1, 1))

    def test_sample_rate_is_fixed_16k_whatever_the_config_says(self):
        t = self.make()
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(t.sample_rate, 16000)

    def test_only_the_first_channel_is_recorded(self):
        t = self.make()
        stereo = []
        for _ in range(4):
            b = block(5, channels=2)
            b[:, 1] = 9
            stereo.append(b)
        self.run_with(t, stereo)
        audio = self.recorded()
        self.assertEqual(audio.dtype, np.int16)
        self.assertEqual(audio.shape, (4 * FRAME,))
        self.assertTrue((audio == 5).all())

    def test_partial_blocks_are_joined_into_frames(self):
        t = self.make()
        # 8 half-frames = 4 frames; a trailing half-frame at stop is discarded
        self.run_with(t, [block(i + 1, n=240) for i in range(9)])
        audio = self.recorded()
        self.assertEqual(audio.size, 4 * FRAME)
        expected = np.concatenate([np.full(240, i + 1, dtype=np.int16) for i in range(8)])
        self.assertTrue((audio == expected).all())

    def test_oversized_block_keeps_every_sample(self):
        # #71 (was a [QUIRK]: the buffer held one frame, and the older 120 samples of this
        # block were dropped). The 120 samples over a frame start the next frame.
        t = self.make()
        big = np.arange(600, dtype=np.int16).reshape(600, 1)
        self.run_with(t, [big] + frames(SPEECH, 3))
        audio = self.recorded()
        self.assertEqual(audio.size, 4 * FRAME)
        self.assertTrue((audio[:600] == np.arange(600, dtype=np.int16)).all())
        self.assertTrue((audio[600:] == SPEECH).all())

    def test_blocks_delivered_together_after_a_stall_are_all_kept(self):
        # #71: after the process stalled (a garbage collection held the GIL for 0.13 s), the
        # device hands over the blocks it buffered meanwhile back to back, before the loop wakes.
        # The buffer used to hold one frame: two of these three were lost.
        t = self.make()
        burst = [block(i + 1) for i in range(3)]

        def stalled():
            for b in burst:
                self.audio.callback(b, len(b), None, None)
        self.run_with(t, [stalled] + frames(SPEECH, 4))
        audio = self.recorded()
        expected = np.concatenate([np.full(FRAME, i + 1, dtype=np.int16) for i in range(3)]
                                  + [np.full(FRAME, SPEECH, dtype=np.int16)] * 4)
        self.assertEqual(audio.size, expected.size)
        self.assertTrue((audio == expected).all())

    def test_callback_status_is_logged(self):
        t = self.make()
        self.run_with(t, [('status', block(SPEECH), 'input overflow')] + frames(SPEECH, 3))
        self.assertIn('Audio callback status: input overflow', self.console)
        self.assertEqual(self.recorded().size, 4 * FRAME)


# --------------------------------------------------------------------------------------------
# Recording modes without VAD
# --------------------------------------------------------------------------------------------

class ManualModesSpec(Base):
    def check_mode(self, mode):
        self.cm.config['recording_options']['recording_mode'] = mode
        t = self.make()
        script = frames(SILENT, 20) + frames(SPEECH, 3) + frames(SILENT, 60)
        self.run_with(t, script)
        self.assertEqual(self.vad.created, [], 'no VAD in a manual mode')
        audio = self.recorded()
        self.assertEqual(audio.size, 83 * FRAME)
        self.assertEqual(self.transcribe_calls[0][1], 'MODEL')
        self.assertEqual(self.statuses, ['recording', 'transcribing', 'idle'])
        self.assertEqual(self.results, ['TEXT'])
        self.assertFalse(t.is_recording)

    def test_press_to_toggle_records_until_stop_recording(self):
        self.check_mode('press_to_toggle')

    def test_hold_to_record_records_until_stop_recording(self):
        self.check_mode('hold_to_record')


# --------------------------------------------------------------------------------------------
# Recording modes with VAD
# --------------------------------------------------------------------------------------------

class VadModesSpec(Base):
    def run_vad(self, mode, script, silence=None):
        self.cm.config['recording_options']['recording_mode'] = mode
        if silence is not None:
            self.cm.config['recording_options']['silence_duration'] = silence
        t = self.make()
        # the script must end by itself: running out means the VAD never stopped it
        self.run_with(t, script, on_exhausted=lambda: self.fail('VAD did not end the recording'))
        return t

    def test_vad_ends_after_more_than_silence_frames_of_silence(self):
        for mode in ('continuous', 'voice_activity_detection'):
            with self.subTest(mode=mode):
                self.setUp()
                # 900 ms / 30 ms = 30 frames; the 31st silent frame after speech ends it
                script = frames(SILENT, 5) + frames(SPEECH, 2) + frames(SILENT, 31) + [
                    lambda: self.fail('read past the end')]
                self.run_vad(mode, script)
                self.assertEqual(self.vad.created, [2])
                self.assertEqual(self.recorded().size, 38 * FRAME)
                self.assertEqual(self.statuses, ['recording', 'transcribing', 'idle'])

    def test_thirty_silent_frames_do_not_end_it(self):
        self.cm.config['recording_options']['recording_mode'] = 'voice_activity_detection'
        t = self.make()
        self.run_with(t, frames(SILENT, 5) + frames(SPEECH, 2) + frames(SILENT, 30))
        self.assertEqual(self.recorded().size, 37 * FRAME)   # ended by stop_recording instead

    def test_first_five_frames_are_recorded_but_not_given_to_the_vad(self):
        # speech inside the first 150 ms (5 frames) is not seen, so it does not arm the end
        script = frames(SPEECH, 5) + frames(SILENT, 40) + frames(SPEECH, 1) + frames(SILENT, 31)
        self.run_vad('continuous', script)
        self.assertEqual(self.recorded().size, 77 * FRAME)
        self.assertEqual(len(self.vad.calls), 72)
        self.assertEqual(self.vad.calls[0], (960, 16000))

    def test_silence_before_speech_never_ends_the_recording(self):
        self.cm.config['recording_options']['recording_mode'] = 'continuous'
        t = self.make()
        self.run_with(t, frames(SILENT, 200))
        self.assertEqual(self.recorded().size, 200 * FRAME)

    def test_speech_resets_the_silence_count(self):
        script = (frames(SILENT, 5) + frames(SPEECH, 1) + frames(SILENT, 30) + frames(SPEECH, 1)
                  + frames(SILENT, 31))
        self.run_vad('continuous', script)
        self.assertEqual(self.recorded().size, 68 * FRAME)
        self.assertEqual(self.console.count('Speech detected.'), 1)

    def test_silence_duration_is_floored_to_whole_frames(self):
        # 100 ms -> 3 frames -> the 4th silent frame ends it
        script = frames(SILENT, 5) + frames(SPEECH, 1) + frames(SILENT, 4)
        self.run_vad('continuous', script, silence=100)
        self.assertEqual(self.recorded().size, 10 * FRAME)

    def test_missing_mode_and_silence_fall_back_to_continuous_and_900ms(self):
        del self.cm.config['recording_options']['recording_mode']
        self.cm.config['recording_options']['silence_duration'] = 0
        t = self.make()
        script = frames(SILENT, 5) + frames(SPEECH, 1) + frames(SILENT, 31)
        self.run_with(t, script, on_exhausted=lambda: self.fail('not ended by VAD'))
        self.assertEqual(self.vad.created, [2])
        self.assertEqual(self.recorded().size, 37 * FRAME)


# --------------------------------------------------------------------------------------------
# Minimum duration
# --------------------------------------------------------------------------------------------

class MinDurationSpec(Base):
    recording = {'recording_mode': 'press_to_toggle'}

    def outcome(self, n_frames, min_duration=None):
        if min_duration is not None:
            self.cm.config['recording_options']['min_duration'] = min_duration
        t = self.make()
        self.run_with(t, frames(SPEECH, n_frames))
        return t

    def test_default_100ms_discards_90ms(self):
        self.outcome(3)
        self.assertEqual(self.transcribe_calls, [])
        self.assertEqual(self.statuses, ['recording', 'idle'])
        self.assertEqual(self.results, [])
        self.assertIn('Discarded due to being too short.', self.console)

    def test_default_100ms_keeps_120ms(self):
        self.outcome(4)
        self.assertEqual(self.recorded().size, 4 * FRAME)
        self.assertEqual(self.results, ['TEXT'])

    def test_the_kept_take_length_is_published_for_the_status_page(self):
        t = self.outcome(4)
        self.assertAlmostEqual(t.audio_seconds, 4 * FRAME / 16000)

    def test_a_discarded_take_publishes_no_length(self):
        t = self.outcome(3)
        self.assertIsNone(t.audio_seconds)

    def test_exactly_the_minimum_is_kept(self):
        self.outcome(3, min_duration=90)
        self.assertEqual(self.recorded().size, 3 * FRAME)

    def test_a_longer_minimum_discards(self):
        self.outcome(10, min_duration=301)
        self.assertEqual(self.transcribe_calls, [])

    def test_zero_minimum_is_treated_as_100ms(self):
        # [QUIRK] `or 100`: a configured 0 still discards anything under 100 ms
        self.outcome(3, min_duration=0)
        self.assertEqual(self.transcribe_calls, [])
        self.assertEqual(self.statuses, ['recording', 'idle'])

    def test_empty_recording_is_discarded(self):
        self.outcome(0)
        self.assertEqual(self.transcribe_calls, [])
        self.assertIn('Recording finished. Size: 0 samples, Duration: 0.00 seconds',
                      self.console)


# --------------------------------------------------------------------------------------------
# Status / result signals, logs, stop() and errors
# --------------------------------------------------------------------------------------------

class TimingSpec(Base):
    """#26: the status page's 「最近一次轉寫」 comes from the thread that transcribed, with the
    length of the very take it timed (never read back later from whichever thread is current)."""

    recording = {'recording_mode': 'press_to_toggle'}

    def timings_of(self, n_frames):
        t = self.make()
        timings = []
        t.timingSignal.connect(timings.append)
        with mock.patch.object(transcription_timing, 'output_tokens', return_value=9) as count:
            self.run_with(t, frames(SPEECH, n_frames))
            transcription_timing.wait()
        QApplication.processEvents()        # emitted on the worker: delivered queued
        return timings, count

    def test_a_kept_take_reports_its_processing_time_length_and_tokens(self):
        self.transcribe_result = '你好 world'
        timings, count = self.timings_of(4)
        self.assertEqual(timings, [{'seconds': 1.25, 'audio_s': 4 * FRAME / 16000, 'tokens': 9}])
        self.assertEqual(count.call_args.args[0], '你好 world')
        self.assertEqual(count.call_args.args[1], self.cm.config['model_options'])

    def test_an_api_take_reports_where_its_time_went(self):
        # #47: what transcribe_api() noted on this thread goes out with the timing
        def note_the_api_timing():
            api_timing.note(api_timing.split(1.0, {'queue': 0.1, 'decode': 0.4}, 'ab' * 16))
            return 'TEXT'
        self.transcribe_side_effect = note_the_api_timing
        timings, _count = self.timings_of(4)
        self.assertEqual(timings[0]['api'], {'trace_id': 'ab' * 16, 'total_s': 1.0,
                                             'queue_s': 0.1, 'decode_s': 0.4, 'network_s': 0.5})
        self.assertEqual(timings[0]['seconds'], 1.25)

    def test_a_take_that_was_not_an_api_take_has_no_api_part(self):
        api_timing.note(api_timing.split(9.0, {}))      # a stale note of an earlier take
        api_timing.take()
        timings, _count = self.timings_of(4)
        self.assertNotIn('api', timings[0])

    def test_a_discarded_take_reports_nothing(self):
        timings, _count = self.timings_of(3)
        self.assertEqual(timings, [])

    def test_a_failed_transcription_reports_nothing(self):
        def boom():
            raise RuntimeError('engine')
        self.transcribe_side_effect = boom
        timings, _count = self.timings_of(4)
        self.assertEqual(timings, [])


class LifecycleSpec(Base):
    recording = {'recording_mode': 'press_to_toggle'}

    def test_console_lines_of_a_normal_run(self):
        self.transcribe_result = '你好 world'
        t = self.make()
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(self.console, [
            'Recording...',
            'Recording finished. Size: 1920 samples, Duration: 0.12 seconds',
            'Transcribing...',
            'Transcription completed in 1.25 seconds. Post-processed line: 你好 world',
        ])
        self.assertEqual(self.results, ['你好 world'])

    def test_result_is_emitted_verbatim_after_idle(self):
        self.transcribe_result = '  spaced  '
        t = self.make()
        order = []
        t.statusSignal.connect(lambda s: order.append(('status', s)))
        t.resultSignal.connect(lambda r: order.append(('result', r)))
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(order, [('status', 'recording'), ('status', 'transcribing'),
                                 ('status', 'idle'), ('result', '  spaced  ')])

    def test_an_empty_transcription_is_still_emitted(self):
        self.transcribe_result = ''
        t = self.make()
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(self.results, [''])
        self.assertEqual(self.statuses, ['recording', 'transcribing', 'idle'])

    def test_run_when_already_stopped_does_nothing(self):
        t = self.make()
        t.is_running = False
        audio = self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(self.statuses, [])
        self.assertEqual(self.results, [])
        self.assertIsNone(audio.stream_kwargs)
        self.assertFalse(t.is_recording)

    def test_is_recording_is_true_while_recording(self):
        t = self.make()
        seen = []
        self.run_with(t, frames(SPEECH, 2) + [lambda: seen.append(t.is_recording)]
                      + frames(SPEECH, 2))
        self.assertEqual(seen, [True])
        self.assertFalse(t.is_recording)

    def test_stop_during_recording_abandons_it(self):
        t = self.make()
        self.run_with(t, frames(SPEECH, 10) + [t.stop] + frames(SPEECH, 10))
        self.assertEqual(self.transcribe_calls, [])
        self.assertEqual(self.statuses, ['recording', 'idle'])   # idle comes from stop()
        self.assertEqual(self.results, [])
        self.assertFalse(t.is_running)
        self.assertEqual(len(self.audio.script), 10, 'loop must stop reading after stop()')

    def test_stop_during_transcription_discards_the_result(self):
        # [QUIRK] the finished text is thrown away when stop() lands mid-transcription
        t = self.make()

        def stop_then_return():
            t.stop()
            return 'LOST'
        self.transcribe_side_effect = stop_then_return
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(len(self.transcribe_calls), 1)
        self.assertEqual(self.statuses, ['recording', 'transcribing', 'idle'])
        self.assertEqual(self.results, [])

    def test_transcription_error_emits_error_and_empty_result(self):
        t = self.make()

        def boom():
            raise RuntimeError('model exploded')
        self.transcribe_side_effect = boom
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(self.statuses, ['recording', 'transcribing', 'error'])
        self.assertEqual(self.results, [''])
        self.assertIn('RuntimeError: model exploded', self.stderr)
        self.assertFalse(t.is_recording)

    def test_the_loop_waits_with_a_timeout(self):
        # #76 (was a [QUIRK]: the wait had no timeout, so a device that delivers nothing held
        # stop_recording() and stop() up for ever). The wait now ends after LISTEN_TIMEOUT_S, and
        # the flags are read again after each one.
        t = self.make()
        audio = self.run_with(t, frames(SPEECH, 4))
        self.assertGreater(audio.waits, 0)
        self.assertEqual(set(audio.timeouts), {ResultThread.LISTEN_TIMEOUT_S})
        self.assertEqual(ResultThread.LISTEN_TIMEOUT_S, 0.25)

    def test_stream_open_error_emits_error_and_empty_result(self):
        t = self.make()
        self.run_with(t, [], open_error=OSError('no such device'))
        self.assertEqual(self.statuses, ['recording', 'error'])
        self.assertEqual(self.results, [''])
        self.assertIn('OSError: no such device', self.stderr)
        self.assertEqual(self.transcribe_calls, [])
        self.assertFalse(t.is_recording)


if __name__ == '__main__':
    unittest.main()
