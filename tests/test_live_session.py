# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.live_session: a recording from its start to the finished transcript (#216, #218, design
sections 6.1, 7, 9 and 13). A fake capture and a fake clock: no sound device, no program is recorded.

The clock thread looks once an hour here; `Case.at` does its work at the times of the fake clock.
`TheClockThread` has the real one.

With `--probe N` this file is its own stress probe: N sessions, each deleted while its threads
report, on one CPU (see tests/test_worker_relay.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_live_session -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import contextlib
import errno
import functools
import gc
import io
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent

import test_transcript_queue as tq
import transcript_job_support as support
from wait_support import assert_within, wait_out_timers
from whisperwriter import audio_clip, engine_gate, transcription
from whisperwriter.transcription import TimedText
from whisperwriter.transcripts import live_session as ls
from whisperwriter.transcripts import recording_files, session_audio, store
from whisperwriter.transcripts.context_window import ContextWindowError
from whisperwriter.ui.widgets import worker_relay

RATE, CHANNELS = 48000, 2
FORMAT = ls.AudioFormat(RATE, CHANNELS)
MONO = ls.AudioFormat(16000, 1)
SECRET = 'Secret Program'
Usage = collections.namedtuple('Usage', 'total used free')
E = ls.CaptureEvents


def value_block(seconds, value):
    """PCM whose every sample is `value`: it shows where it is in the file."""
    return np.full((round(seconds * RATE), CHANNELS), value, '<i2').tobytes()


def speech(bursts, total_s, rate=16000, channels=1):
    """Noise in bursts [(start_s, end_s)], its loudness going up and down as that of speech."""
    t = np.arange(round(total_s * rate)) / rate
    noise = np.random.default_rng(5).normal(0, 1, len(t))
    sound = noise * (0.1 + np.abs(np.sin(2 * np.pi * 2 * t)))
    gate = np.zeros(len(t))
    for start, end in bursts:
        gate[round(start * rate):round(end * rate)] = 1
    mono = (sound * gate * 4000).clip(-32000, 32000).astype('<i2')
    return np.repeat(mono[:, None], channels, axis=1)


class FakeCapture:
    """A `Capture` that sends what the test says, on the thread that calls pcm() and event()."""

    def __init__(self):
        self.calls = []             # 'start', 'stop'
        self.runs = []              # (on_pcm, on_event) of each start
        self.source = None
        self.fail = 0               # how many starts raise
        self.on_stop = lambda: None

    def list_sources(self):
        return [ls.AudioSource('key', SECRET, True)]

    def start(self, source, on_pcm, on_event):
        self.calls.append('start')
        self.source = source
        self.runs.append((on_pcm, on_event))
        if self.fail:
            self.fail -= 1
            raise RuntimeError(f'{SECRET} is not there')

    def stop(self):
        self.on_stop()
        self.calls.append('stop')

    def pcm(self, block, run=-1):
        self.runs[run][0](block)

    def event(self, kind, detail=None, run=-1):
        self.runs[run][1](kind, detail)


class NoFile:
    """A SessionWriter that only counts."""

    def __init__(self, rate, channels):
        self.rate, self.channels, self.frames = rate, channels, 0

    @property
    def seconds(self):
        return self.frames / self.rate

    def append(self, pcm):
        self.frames += len(pcm) // (2 * self.channels)

    def append_silence(self, frames):
        self.frames += frames

    def close(self):
        pass


class Case(tq.QueueCase):
    def setUp(self):
        super().setUp()
        self.clock = tq.FakeClock()
        self.clock.now = 1000.0
        self.capture = FakeCapture()
        self.keeper = support.FakeKeeper(self.store)
        self.logged, self.ended = [], []

    def session(self, **over):
        self.began = self.clock.now
        kwargs = dict(source='key', name=SECRET, clock=self.clock, clock_every_s=3600,
                      log=self.logged.append, engine_info=lambda: ('m.bin', 'whisper.cpp'))
        kwargs.update(over)
        session = ls.LiveSession(self.store, self.capture, **kwargs)
        session.finished.connect(lambda tid, status: self.ended.append((tid, status)))
        self.addCleanup(self.end_threads, session)
        self.addCleanup(session.interrupt)
        return session

    def end_threads(self, session):
        """The text thread of the session, if it has one, has reported (tests-waiting rule 5)."""
        if session.tid is not None:
            assert_within(self, lambda: not session._text_running, 'the end of the text thread')

    def live(self, **over):
        """A session that makes its text while it records, with an engine that answers at once."""
        kwargs = dict(live_text=True, engine=lambda: 'model-a', unavailable=lambda: None,
                      transcribe=support.FakeTranscribe(), gate=self.gate, keeper=self.keeper)
        kwargs.update(over)
        return self.session(**kwargs)

    def begin(self, session, audio_format=FORMAT):
        tid = session.start()
        self.capture.event(E.STARTED, audio_format)
        self.until(lambda: session.state().phase == ls.RECORDING, 'the start')
        return tid

    def until(self, condition, what):
        assert_within(self, condition, what)

    def at(self, session, seconds):
        """Go to `seconds` after the start, the clock thread looking on the way."""
        while self.clock.now < self.began + seconds - 1e-9:
            self.clock.now = min(self.clock.now + ls.CLOCK_EVERY_S, self.began + seconds)
            session._sink.fill()

    def play(self, sound, rate, start=0.0):
        """Send `sound` (frames, channels) in blocks of 0.1 s, each at its time."""
        step = rate // 10
        for first in range(0, len(sound), step):
            block = sound[first:first + step]
            self.clock.now = self.began + start + (first + len(block)) / rate
            self.capture.pcm(block.tobytes())

    def play_value(self, value, start=0.0):
        """One second of `value`."""
        self.play(np.full((RATE, CHANNELS), value, '<i2'), RATE, start)

    def wait_end(self, session):
        self.until(lambda: self.ended, 'the end of the session')
        self.assertFalse(session.active())
        self.assertNoViolations()
        return self.ended[-1][1]

    def sound(self, tid):
        return audio_clip.read_original(
            os.path.join(self.store.folder(tid), 'audio.wav')).samples

    def place(self, tid, value):
        """(start_s, end_s) of the samples with this value in the file."""
        found = np.flatnonzero(self.sound(tid)[:, 0] == value)
        return found[0] / RATE, (found[-1] + 1) / RATE


class TheStop(Case):
    def test_the_order_capture_file_store_text_flac(self):
        order = []
        queue = self.make_queue(keeper=self.keeper)
        session = self.session(queue=queue)
        tid = self.begin(session)
        self.play_value(500)
        writer = session._sink._writer
        self.capture.on_stop = lambda: order.append(('capture', writer._file is None))
        set_audio, add = self.store.set_audio, queue.add_recording

        def noted_set_audio(*args):
            order.append(('store', writer._file is None))
            set_audio(*args)

        def noted_add(tid_):
            order.append(('text', self.store.load(tid_).duration_s))
            return add(tid_)
        with mock.patch.object(self.store, 'set_audio', noted_set_audio), \
                mock.patch.object(queue, 'add_recording', noted_add):
            session.stop()
        self.assertEqual(order, [('capture', False), ('store', True), ('text', 1.0)])
        self.assertEqual(self.keeper.kept, [])
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(self.keeper.kept, [(tid, 'done')])
        self.assertEqual(self.ended, [(tid, 'done')])
        transcript = self.store.load(tid)
        self.assertEqual((transcript.source_name, transcript.model, transcript.kind),
                         (SECRET, 'm.bin', 'recording'))
        self.assertEqual([c.text for c in transcript.cues], ['句0'])     # one second of sound
        self.assertEqual(session.state().stop_reason, ls.STOP_USER)

    def test_stop_twice_and_late_reports_do_nothing(self):
        session = self.session()
        tid = self.begin(session)
        self.capture.pcm(value_block(0.1, 7))
        session.stop()
        session.stop()
        self.capture.pcm(value_block(1.0, 9))
        self.capture.event(E.ERROR, 'late')
        QCoreApplication.processEvents()
        self.assertEqual(self.capture.calls, ['start', 'stop'])
        self.assertEqual(len(self.sound(tid)), RATE // 10)
        self.assertEqual(self.ended, [(tid, 'interrupted')])    # no queue: `resume` makes the text

    def test_a_stop_before_any_sound_leaves_no_sound_file(self):
        for started in (False, True):
            with self.subTest(started=started):
                del self.ended[:]
                session = self.session(queue=self.make_queue())
                tid = self.begin(session) if started else session.start()
                session.stop()
                self.assertEqual(self.ended, [(tid, 'cancelled')])
                self.assertIsNone(self.store.load(tid).audio)
                self.assertEqual(os.listdir(self.store.folder(tid)), ['transcript.json'])

    def test_the_silence_before_the_stop_is_in_the_file(self):
        session = self.session()
        tid = self.begin(session)
        self.play_value(500)
        self.at(session, 7.0)
        session.stop()
        self.assertEqual(self.store.load(tid).duration_s, 7.0)
        self.assertEqual(len(self.sound(tid)), 7 * RATE)

    def test_a_session_records_once(self):
        session = self.session()
        session.start()
        with self.assertRaises(RuntimeError):
            session.start()

    def test_a_deleted_transcript_ends_the_recording(self):
        session = self.session(queue=self.make_queue())
        tid = self.begin(session)
        self.capture.pcm(value_block(0.1, 7))
        self.store.delete([tid])
        session._tick()
        self.assertEqual(self.capture.calls, ['start', 'stop'])
        self.assertEqual(self.ended, [(tid, 'cancelled')])
        self.assertFalse(os.path.exists(self.store.folder(tid)))


class Events(Case):
    """The table of design 6.1."""

    def test_started_starts_the_time(self):
        session = self.session()
        session.start()
        self.assertEqual(self.capture.source, 'key')
        self.capture.pcm(value_block(0.1, 7))           # not confirmed: thrown away
        self.clock.now += 5
        self.assertEqual((session.state().phase, session.state().elapsed_s), ('starting', 0.0))
        self.capture.event(E.STARTED, FORMAT)
        self.until(lambda: session.state().phase == 'recording', 'the start')
        self.clock.now += 2
        self.assertEqual(session.state().elapsed_s, 2.0)
        self.assertEqual(session.state().bytes, 0)
        self.assertEqual(self.status(session.tid), 'recording')
        self.assertEqual(self.store.source_state(self.store.load(session.tid)), 'ok')

    def test_source_gone_goes_on_with_silence_and_source_back_in_the_same_file(self):
        session = self.session()
        tid = self.begin(session)
        self.play_value(1000)
        self.capture.event(E.SOURCE_GONE)
        self.until(lambda: session.state().source_gone, 'source_gone')
        self.at(session, 40.0)
        state = session.state()
        self.assertEqual((state.phase, state.elapsed_s), ('recording', 40.0))
        self.assertAlmostEqual(state.silent_since_s, 1.0, delta=0.01)
        self.assertAlmostEqual(state.bytes / (4 * RATE), 40.0 - ls.HOLD_UP_S, delta=0.3)
        self.capture.event(E.SOURCE_BACK)
        self.until(lambda: not session.state().source_gone, 'source_back')
        self.play_value(2000, start=42.0)
        self.assertIsNone(session.state().silent_since_s)
        session.stop()
        self.assertEqual(self.place(tid, 1000), (0.0, 1.0))
        start, end = self.place(tid, 2000)
        self.assertAlmostEqual(start, 42.0, places=3)
        self.assertAlmostEqual(end, 43.0, places=3)
        self.assertEqual(self.capture.calls, ['start', 'stop'])

    def test_target_exited_is_a_normal_end(self):
        session = self.session(queue=self.make_queue())
        self.begin(session)
        self.capture.pcm(value_block(0.5, 7))
        self.capture.event(E.TARGET_EXITED)
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(session.state().stop_reason, ls.STOP_TARGET)

    def test_violation_ends_at_once_and_is_never_started_again(self):
        session = self.session(queue=self.make_queue())
        tid = self.begin(session)
        self.capture.pcm(value_block(0.5, 7))
        self.capture.event(E.VIOLATION, 'wrong_link')
        self.capture.pcm(value_block(0.5, 9))       # before the GUI thread has heard of it
        self.assertEqual(self.capture.calls, ['start'])
        self.assertEqual(self.wait_end(session), 'done')        # the confirmed sound gets its text
        self.assertEqual(self.capture.calls, ['start', 'stop'])
        self.assertEqual(session.state().stop_reason, ls.STOP_VIOLATION)
        self.assertEqual(len(self.sound(tid)), RATE // 2)
        self.assertFalse((self.sound(tid) == 9).any())

    def test_a_violation_after_an_error_still_ends_it(self):
        session = self.session()
        self.begin(session)
        self.capture.pcm(value_block(0.5, 7))
        self.capture.event(E.ERROR, 'x')
        self.capture.event(E.VIOLATION, 'wrong_link')
        self.wait_end(session)
        self.assertEqual(session.state().stop_reason, ls.STOP_VIOLATION)

    def test_an_error_starts_it_again_once_and_the_gap_is_silence(self):
        session = self.session(queue=self.make_queue())
        tid = self.begin(session)
        self.play_value(1000)
        self.capture.pcm(b'\x01')                   # it died inside a frame
        self.capture.event(E.ERROR, 'helper_died')
        self.until(lambda: len(self.capture.runs) == 2, 'the second start')
        self.assertEqual(self.capture.calls, ['start', 'stop', 'start'])
        self.clock.now = self.began + 3.0
        self.capture.event(E.STARTED, FORMAT)
        self.capture.pcm(value_block(1.0, 9), run=0)        # what the first one still sends
        self.capture.event(E.ERROR, 'late', run=0)
        self.play_value(2000, start=3.5)
        self.assertTrue(session.recording())
        self.assertEqual(self.place(tid, 1000), (0.0, 1.0))
        self.assertAlmostEqual(self.place(tid, 2000)[0], 3.5, places=3)
        self.assertFalse((self.sound(tid) == 9).any())
        self.capture.event(E.ERROR, 'helper_died')
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(self.capture.calls, ['start', 'stop', 'start', 'stop'])
        self.assertEqual(session.state().stop_reason, ls.STOP_CAPTURE)

    def fail_after(self, session, seconds):
        """The capture that runs now says an error `seconds` after its start."""
        runs = len(self.capture.runs)
        self.clock.now += seconds
        self.capture.event(E.ERROR, 'device_gone')
        self.until(lambda: len(self.capture.runs) > runs or not session.recording(), 'the answer to the error')

    def restarted(self, session):
        """... and the one started after it runs."""
        self.assertTrue(session.recording())
        self.capture.event(E.STARTED, FORMAT)
        self.until(lambda: session._start_by is None, 'the start')

    def test_after_a_minute_of_sound_it_may_be_started_again(self):
        # a headset that is changed twice in a long meeting
        session = self.session()
        self.begin(session)
        self.fail_after(session, 5)
        self.restarted(session)
        self.fail_after(session, ls.RESTART_AGAIN_S)
        self.restarted(session)
        self.assertEqual(len(self.capture.runs), 3)
        self.fail_after(session, ls.RESTART_AGAIN_S - 1)
        self.assertFalse(session.recording())
        self.assertEqual(session.state().stop_reason, ls.STOP_CAPTURE)

    def test_time_without_a_capture_earns_no_start(self):
        session = self.session()
        self.begin(session)
        self.fail_after(session, 5)                 # the second one never says that it has started
        self.fail_after(session, ls.RESTART_AGAIN_S + 1)
        self.assertEqual(session.state().stop_reason, ls.STOP_CAPTURE)

    def test_two_errors_of_one_start_are_one(self):
        session = self.session()
        self.begin(session)
        self.capture.event(E.ERROR, 'x')
        self.capture.event(E.ERROR, 'x')            # before the GUI thread has heard of the first
        self.until(lambda: len(self.capture.runs) == 2, 'the second start')
        self.capture.event(E.STARTED, FORMAT)
        self.capture.event(E.SOURCE_GONE)
        self.until(lambda: session.state().source_gone, 'an event of the second start')
        self.assertTrue(session.recording())
        self.assertEqual(self.capture.calls, ['start', 'stop', 'start'])

    def test_a_second_start_in_another_format_ends_it(self):
        session = self.session()
        self.begin(session)
        self.capture.pcm(value_block(0.5, 7))
        self.capture.event(E.ERROR, 'x')
        self.until(lambda: len(self.capture.runs) == 2, 'the second start')
        self.capture.event(E.STARTED, ls.AudioFormat(44100, 2))
        self.wait_end(session)
        self.assertEqual(session.state().stop_reason, ls.STOP_FORMAT)

    def test_a_capture_that_cannot_start_fails_after_the_second_try(self):
        self.capture.fail = 2
        session = self.session(queue=self.make_queue())
        tid = session.start()
        self.assertEqual(self.ended, [], 'the caller has the id before the end')
        self.assertEqual(self.wait_end(session), 'failed')
        self.assertEqual(self.capture.calls, ['start', 'stop', 'start', 'stop'])
        self.assertEqual(self.store.load(tid).error, ls.STOP_CAPTURE)

    def test_a_capture_that_never_says_started_fails(self):
        session = self.session()
        session.start()
        session._tick()
        self.assertEqual(len(self.capture.runs), 1)
        for _ in range(2):
            self.clock.now += ls.START_TIMEOUT_S + 1
            session._tick()
            self.assertEqual(len(self.capture.runs), 2)
        self.assertEqual(self.ended, [(session.tid, 'failed')])


class TheClock(Case):
    def test_short_pauses_do_not_add_up(self):
        """A source that sends 0.1 s of sound every 0.5 s and nothing between."""
        session = self.session()
        tid = self.begin(session)
        for i in range(1, 121):
            self.at(session, i * 0.5)
            self.capture.pcm(value_block(0.1, i))
        session.stop()
        for i in (1, 30, 60, 120):
            self.assertAlmostEqual(self.place(tid, i)[1], i * 0.5, delta=ls.MAX_BEHIND_S)

    def test_sound_without_a_pause_gets_no_silence(self):
        """The clock of the sound card is slower than ours, and a block comes late now and then."""
        session = self.session()
        tid = self.begin(session)
        late = np.random.default_rng(3).uniform(0, 0.35, 600)
        for i in range(600):
            self.clock.now = max(self.clock.now, self.began + 0.1 + i * 0.10002 + late[i])
            session._sink.fill()
            self.capture.pcm(value_block(0.1, 500))
        self.assertEqual(len(self.sound(tid)), 60 * RATE)
        self.assertTrue((self.sound(tid) == 500).all())

    def test_a_block_that_ends_inside_a_frame_goes_on_after_a_pause(self):
        session = self.session()
        tid = self.begin(session)
        block = value_block(0.1, 0x0102)
        self.capture.pcm(block[:-3])
        self.at(session, 5.0)
        self.capture.pcm(block[-3:] + block)
        self.assertEqual(set(np.unique(self.sound(tid)).tolist()), {0, 0x0102})

    def test_no_silence_for_the_time_the_computer_slept(self):
        session = self.session()
        tid = self.begin(session)
        self.capture.pcm(value_block(0.1, 100))
        self.at(session, 2.0)
        self.clock.now += 3600
        session._sink.fill()
        self.assertLess(session.state().elapsed_s, 3.0)
        self.clock.now += 0.1
        self.capture.pcm(value_block(0.1, 200))
        session.stop()
        self.assertAlmostEqual(self.place(tid, 200)[0], 2.0, delta=0.01)

    def test_the_level_and_the_silence(self):
        session = self.session()
        self.begin(session)
        self.capture.pcm(value_block(0.1, 16384))
        self.assertAlmostEqual(session.state().level_dbfs, -6.02, places=1)
        self.assertIsNone(session.state().silent_since_s)
        for _ in range(3):
            self.capture.pcm(value_block(0.1, 0))
        self.assertEqual(session.state().level_dbfs, ls.NO_LEVEL_DBFS)
        self.assertAlmostEqual(session.state().silent_since_s, 0.1)


class TheClockThread(Case):
    def test_it_writes_silence_by_itself_and_ends_with_the_recording(self):
        before = set(threading.enumerate())
        session = self.session(clock_every_s=0.01)
        self.begin(session)
        (thread,) = [t for t in set(threading.enumerate()) - before if t.name == 'recording-clock']
        self.clock.now += 10
        self.until(lambda: session.state().bytes >= 6.9 * RATE * 4, 'the silence')
        self.assertTrue(thread.is_alive())
        session.stop()
        self.until(lambda: not thread.is_alive(), 'the end of the thread')


class TheFile(Case):
    """The limit, the disk and the file system (design 7)."""

    def ends_with(self, reason, seconds, max_s=ls.MAX_SESSION_S, **options):
        options.setdefault('disk_usage', lambda _folder: Usage(10 ** 13, 0, 10 ** 13))
        session = self.session(queue=self.make_queue(), max_s=max_s, open_writer=functools.partial(
            session_audio.SessionWriter, **options))
        tid = self.begin(session)
        for _ in range(20):
            self.capture.pcm(value_block(0.1, 7))
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(session.state().stop_reason, reason)
        self.assertAlmostEqual(self.store.load(tid).duration_s, seconds)
        self.assertEqual(len(self.sound(tid)), round(seconds * RATE))
        self.assertEqual(self.capture.calls, ['start', 'stop'])

    def test_the_longest_recording(self):
        self.ends_with(session_audio.STOP_LIMIT, 1.5, max_s=1.5)

    def test_silence_reaches_the_limit_too(self):
        session = self.session(max_s=10)
        self.begin(session)
        self.at(session, 10.5 + ls.HOLD_UP_S)
        self.wait_end(session)
        self.assertEqual((session.state().stop_reason, session.state().elapsed_s), ('limit', 10.0))

    def test_no_limit(self):
        """100 h (69 GB, on no disk) of a source that sends nothing, then a block."""
        asked = []

        def open_writer(_path, rate, channels, *, max_s):
            asked.append(max_s)
            return NoFile(rate, channels)
        session = self.session(max_s=None, open_writer=open_writer)
        self.begin(session)
        for _ in range(100 * 3600 // 20):
            self.clock.now += 20
            session._sink.fill()
        self.assertEqual(session.state().elapsed_s, 360000.0)
        self.assertAlmostEqual(session._sink.seconds, 360000.0 - ls.HOLD_UP_S, places=4)
        self.capture.pcm(value_block(0.1, 7))
        self.clock.now += ls.HOLD_S         # nothing more came: it was a pause, not late sound
        session._sink.fill()
        self.assertAlmostEqual(session._sink.seconds, 360000.0, places=4)
        self.assertGreater(session.state().bytes, 69 * 10 ** 9)
        self.assertTrue(session.recording())
        self.assertEqual(asked, [None])

    def test_little_space_on_the_disk(self):
        free = iter([10 ** 12] * 4 + [1000] * 100)
        self.ends_with(session_audio.STOP_DISK, 0.5,
                       disk_usage=lambda _folder: Usage(10 ** 12, 0, next(free)))

    def test_the_file_is_full(self):
        self.ends_when_the_sync_fails(session_audio.STOP_FILE_FULL, errno.EFBIG)    # FAT32 at 4 GB

    def test_the_file_system_fails(self):
        self.ends_when_the_sync_fails(ls.STOP_FILE, errno.EIO)

    def ends_when_the_sync_fails(self, reason, code):
        def fsync(_fd):
            raise OSError(code, 'no')
        session = self.session(queue=self.make_queue(), open_writer=functools.partial(
            session_audio.SessionWriter, fsync=fsync, sync_every_s=0,
            disk_usage=lambda _folder: Usage(10 ** 13, 0, 10 ** 13)))
        tid = self.begin(session)
        self.capture.pcm(value_block(0.1, 7))
        session._sink._writer._syncing.join()
        self.assertTrue(session.recording())
        for _ in range(3):                      # the first of them hears of it, and is kept
            self.capture.pcm(value_block(0.1, 8))
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(session.state().stop_reason, reason)
        self.assertEqual(len(self.sound(tid)), round(0.2 * RATE))

    def test_a_disk_that_syncs_slowly_holds_nobody_up(self):
        """stop() during a sync: the text and the FLAC come although no sync has ended."""
        began, go_on, ended = threading.Event(), threading.Event(), []

        def fsync(_fd):
            began.set()
            go_on.wait(5)                       # a limit: else a wrong session hangs here
            ended.append(True)
        session = self.session(queue=self.make_queue(keeper=self.keeper), open_writer=functools.partial(
            session_audio.SessionWriter, fsync=fsync, sync_every_s=0,
            disk_usage=lambda _folder: Usage(10 ** 13, 0, 10 ** 13)))
        tid = self.begin(session)
        writer = session._sink._writer
        self.addCleanup(lambda: writer._syncing.join())
        self.addCleanup(go_on.set)
        self.play_value(500)
        self.assertTrue(began.wait(20))
        session.stop()
        self.assertEqual(self.store.load(tid).duration_s, 1.0)
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(self.keeper.kept, [(tid, 'done')])
        self.assertEqual(ended, [])

    def test_the_file_cannot_be_made(self):
        def refuse(*_args, **_kwargs):
            raise session_audio.SessionAudioError('io')
        session = self.session(open_writer=refuse)
        session.start()
        self.capture.event(E.STARTED, FORMAT)
        self.assertEqual(self.wait_end(session), 'failed')
        self.assertEqual(self.store.load(session.tid).error, ls.STOP_FILE)


BURSTS = [(1.0, 2.5), (4.0, 5.5), (7.0, 8.5)]


class LiveText(Case):
    """live_text=True: the real reader, segmenter, second pass and job."""

    def start_live(self, **over):
        session = self.live(**over)
        return session, self.begin(session, MONO)

    def cues(self, tid):
        return self.store.load(tid).cues

    def assert_bursts(self, tid):
        cues = self.cues(tid)
        self.assertEqual(len(cues), len(BURSTS), cues)
        for cue, (start, _end) in zip(cues, BURSTS):
            self.assertAlmostEqual(cue.start, start, delta=0.3)     # padding 0.2 s, answer at 0.2 s

    def test_lines_come_while_it_records_and_the_last_after_the_stop(self):
        session, tid = self.start_live()
        self.play(speech(BURSTS, 8.6), 16000)
        self.until(lambda: len(self.cues(tid)) == 2, 'two lines')
        self.assertEqual(self.status(tid), 'recording')
        self.assertTrue(session.recording())
        session.stop()
        self.assertEqual((session.state().phase, self.status(tid)), ('text', 'running'))
        self.assertEqual(self.wait_end(session), 'done')
        self.assert_bursts(tid)
        self.assertEqual(self.store.load(tid).pending, [], 'no second pass, nothing to review')
        self.assertEqual(self.keeper.kept, [(tid, 'done')])

    def test_every_reader_is_closed_before_the_flac(self):
        opened, closed, at_keep = [], set(), []

        class Counted(session_audio.GrowingReader):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                opened.append(self)

            def close(self):
                super().close()
                closed.add(self)
        self.keeper.keep = lambda _tid: at_keep.append((len(opened), len(closed)))
        with mock.patch.object(session_audio, 'GrowingReader', Counted):
            session, _tid = self.start_live()
            self.play(speech(BURSTS, 9.0), 16000)
            session.stop()
            self.wait_end(session)
        self.assertEqual(at_keep, [(4, 4)])         # the job's own and one for each sentence

    def test_the_sound_of_a_sentence_is_that_of_the_file(self):
        heard = []

        def answer(_index, audio):
            heard.append(np.array(audio))
            return []
        session = self.live(transcribe=support.FakeTranscribe(answer))
        tid = self.begin(session)                                       # 48 kHz stereo
        self.play(speech([(1.0, 2.5), (4.0, 5.0)], 5.0, RATE, 2), RATE)
        session.stop()                          # the last sentence reaches the end of the file
        self.wait_end(session)
        whole = audio_clip.read_model(os.path.join(self.store.folder(tid), 'audio.wav')).tobytes()
        self.assertEqual(len(heard), 2)
        self.assertIn(heard[0].tobytes(), whole)
        self.assertTrue(whole.endswith(heard[1].tobytes()))

    def test_a_dictation_in_the_middle_holds_the_text_and_not_the_sound(self):
        session, tid = self.start_live()
        sound = speech(BURSTS, 9.5)
        self.play(sound[:56000], 16000)
        self.until(lambda: len(self.cues(tid)) == 1, 'the first line')
        self.gate.set_paused('dictation', True)
        self.addCleanup(self.gate.set_paused, 'dictation', False)
        self.play(sound[56000:], 16000, start=3.5)
        self.until(lambda: session.state().lag_s > 2.5, 'the lag')
        self.assertEqual(len(self.cues(tid)), 1)
        self.assertEqual(session.state().bytes, len(sound) * 2)
        with self.gate.dictation():
            self.gate.set_paused('dictation', False)
        self.until(lambda: len(self.cues(tid)) == 3, 'the lines after the dictation')
        self.until(lambda: session.state().lag_s == 0, 'no lag')
        session.stop()
        self.assertEqual(self.wait_end(session), 'done')
        self.assert_bursts(tid)

    def test_a_stop_while_the_engine_is_away(self):
        back = threading.Event()
        self.addCleanup(back.set)
        session, tid = self.start_live(engine=lambda: 'model-a' if back.is_set() else None,
                                       unavailable=lambda: 'reloading')
        self.play(speech(BURSTS, 9.0), 16000)
        self.until(lambda: session.state().engine_notice == 'reloading', 'the notice')
        session.stop()
        self.assertTrue(session.active())
        self.assertEqual(self.store.load(tid).duration_s, 9.0)
        back.set()
        self.assertEqual(self.wait_end(session), 'done')
        self.assert_bursts(tid)
        self.assertEqual(session.state().engine_notice, '')

    def test_api_mode_sends_nothing(self):
        fake = support.FakeTranscribe()
        api = dict(engine=lambda: None, unavailable=lambda: 'api', transcribe=fake)
        session, tid = self.start_live(**api)
        self.play(speech(BURSTS, 9.0), 16000)
        self.until(lambda: session.state().engine_notice == 'api', 'the notice')
        session.interrupt()
        self.assertEqual(self.wait_end(session), 'interrupted')
        queue = self.make_queue(**api)
        self.assertTrue(queue.resume(tid))
        self.until(lambda: 'api' in self.notices, 'the notice of the queue')
        queue.cancel_all()
        self.run_to_idle(queue)
        self.assertEqual((fake.calls, self.cues(tid)), ([], []))

    def test_an_edit_while_lines_come(self):
        session, tid = self.start_live()
        sound = speech(BURSTS, 9.5)
        self.play(sound[:56000], 16000)
        self.until(lambda: len(self.cues(tid)) == 1, 'the first line')
        self.store.set_edit(tid, 0, 'mine')
        self.play(sound[56000:], 16000, start=3.5)
        session.stop()
        self.wait_end(session)
        fresh = store.TranscriptStore(self.store.root).load(tid)
        self.assertEqual([c.text for c in fresh.cues], ['mine', '句1', '句2'])

    def test_the_second_pass_leaves_the_line_that_is_edited_or_has_a_draft(self):
        first = iter(['一二三四', '五六七八', '九十百千'])

        def answer(_index, audio):
            if len(audio) > 5 * 16000:                              # a window
                return [TimedText(0.0, 7.0, '一二三肆 五六七捌 九十百仟')]
            return [TimedText(0.2, 1.0, next(first))]
        session, tid = self.start_live(transcribe=support.FakeTranscribe(answer), second_pass=True,
                                       context_window=lambda: 30.0)
        self.play(speech(BURSTS, 9.5), 16000)
        self.until(lambda: len(self.cues(tid)) == 3, 'three lines')
        self.assertEqual(len(self.store.load(tid).pending), 3)
        self.store.set_edit(tid, 0, 'mine')
        self.store.set_draft(tid, 1, 'typing')
        session.stop()
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual([c.text for c in self.cues(tid)], ['mine', '五六七八', '九十百仟'])
        self.assertEqual(self.store.load(tid).pending, [])

    def test_an_unknown_window_means_no_second_pass(self):
        def window():
            raise ContextWindowError(SECRET)
        session, tid = self.start_live(second_pass=True, context_window=window)
        self.play(speech(BURSTS, 9.5), 16000)
        session.stop()
        self.assertEqual(self.wait_end(session), 'done')
        self.assert_bursts(tid)
        self.assertEqual(self.store.load(tid).pending, [])

    def test_a_live_job_that_fails_leaves_the_rest_to_the_queue(self):
        def broken(_index, _audio):
            raise ValueError('no')
        queue = self.make_queue(keeper=self.keeper)
        session, tid = self.start_live(transcribe=support.FakeTranscribe(broken), queue=queue)
        self.play(speech(BURSTS, 9.0), 16000)
        self.until(lambda: session._text_status == 'failed', 'the failure')
        self.assertTrue(session.recording(), 'the sound goes on')
        self.assertEqual(self.status(tid), 'recording')
        session.stop()
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(len(self.cues(tid)), 3)
        self.assertEqual(self.keeper.kept, [(tid, 'done')])


class TheProgramExits(Case):
    def test_in_any_order_with_the_queue_and_it_can_be_resumed(self):
        for first in ('session', 'queue'):
            with self.subTest(first=first):
                del self.ended[:]
                queue = self.make_queue()
                session = self.session(queue=queue)
                tid = self.begin(session)
                self.capture.pcm(value_block(0.5, 7))
                stops = [session.interrupt, queue.cancel_all]
                for stop in stops if first == 'session' else reversed(stops):
                    stop()
                self.assertFalse(queue.active())
                self.assertEqual(self.ended, [(tid, 'interrupted')])
                self.store.flush()
                fresh = store.TranscriptStore(self.store.root).load(tid)
                self.assertEqual((fresh.status, fresh.audio, fresh.duration_s),
                                 ('interrupted', 'audio.wav', 0.5))
                self.assertTrue(queue.resume(tid))
                self.run_to_idle(queue)
                self.assertEqual(self.status(tid), 'done')

    def test_while_the_queue_makes_the_text(self):
        blocker = tq.Blocker(at=1)
        self.addCleanup(blocker.release.set)
        queue = self.make_queue(transcribe=support.FakeTranscribe(blocker), keeper=self.keeper)
        session = self.session(queue=queue)
        self.begin(session)
        self.play(speech(BURSTS, 9.5, RATE, CHANNELS), RATE)
        session.stop()
        self.until(blocker.reached.is_set, 'the second sentence')
        session.interrupt()
        queue.cancel_all()
        blocker.release.set()
        self.assertEqual(self.wait_end(session), 'interrupted')
        self.assertEqual(self.keeper.kept, [])

    def test_after_the_stop_while_the_live_text_waits_for_the_engine(self):
        session = self.live(engine=lambda: None, unavailable=lambda: 'reloading')
        self.begin(session, MONO)
        self.play(speech(BURSTS, 9.5), 16000)
        session.stop()
        self.until(lambda: session.state().engine_notice == 'reloading', 'the notice')
        session.interrupt()
        self.assertEqual(self.wait_end(session), 'interrupted')

    def test_with_live_text_the_engine_gets_nothing_more(self):
        blocker = tq.Blocker(at=1)
        fake = support.FakeTranscribe(blocker)
        queue = self.make_queue()
        session = self.live(transcribe=fake, queue=queue)
        self.addCleanup(blocker.release.set)
        tid = self.begin(session, MONO)
        self.play(speech(BURSTS, 9.5), 16000)
        self.until(blocker.reached.is_set, 'the second sentence')
        session.interrupt()
        self.assertEqual(self.capture.calls, ['start', 'stop'])
        self.assertTrue(session.active(), 'the request is still out')
        blocker.release.set()
        self.assertEqual(self.wait_end(session), 'interrupted')
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(len(self.store.load(tid).cues), 2)
        self.assertFalse(queue.active())
        self.assertEqual(self.keeper.kept, [])


class FromStartToEnd(Case):
    """With the real recording_files (#216): the FLAC, and the next start after an exit."""

    def real_keeper(self):
        keeper = recording_files.FlacKeeper(self.store)
        self.addCleanup(keeper.stop)
        self.kept = []
        keeper.kept.connect(lambda *args: self.kept.append(args))
        return keeper

    def assert_flac(self, tid, expected):
        self.until(lambda: self.kept, 'the FLAC')
        self.assertEqual(self.kept, [(tid, True)])
        transcript = self.store.load(tid)
        self.assertEqual((transcript.audio, transcript.status), ('audio.flac', 'done'))
        self.assertEqual(sorted(os.listdir(self.store.folder(tid))),
                         ['audio.flac', 'transcript.json'])
        np.testing.assert_array_equal(
            audio_clip.read_original(transcript.source_path).samples, expected)

    def test_text_after_the_stop(self):
        session = self.session(queue=self.make_queue(keeper=self.real_keeper()))
        tid = self.begin(session)
        self.play_value(500)
        session.stop()
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(len(self.store.load(tid).cues), 1)
        self.assert_flac(tid, np.full((RATE, CHANNELS), 500, np.int16))

    def test_live_text(self):
        session = self.live(keeper=self.real_keeper())
        tid = self.begin(session, MONO)
        sound = speech(BURSTS, 9.5)
        self.play(sound, 16000)
        session.stop()
        self.assertEqual(self.wait_end(session), 'done')
        self.assertEqual(len(self.store.load(tid).cues), len(BURSTS))
        self.assert_flac(tid, sound)

    def test_an_exit_and_the_next_start(self):
        session = self.session(queue=self.make_queue())
        tid = self.begin(session)
        self.play_value(500)
        session.interrupt()
        self.assertEqual(self.ended, [(tid, 'interrupted')])
        self.store = store.TranscriptStore(self.store.root)     # the next start
        self.assertEqual(recording_files.recover(self.store), [tid])
        queue = self.make_queue(keeper=self.real_keeper())
        self.assertTrue(queue.resume(tid))
        self.run_to_idle(queue)
        self.assertEqual(len(self.store.load(tid).cues), 1)
        self.assert_flac(tid, np.full((RATE, CHANNELS), 500, np.int16))


class ContinuedByTheQueue(Case):
    """Live text with a second pass that was interrupted: the queue goes on with both (design 8.2)."""

    def setUp(self):
        super().setUp()
        self.lines = []
        patcher = mock.patch('whisperwriter.utils.ConfigManager.console_print', self.lines.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.windows = 0

    def answer(self, _index, audio):
        """A sentence is known by its length; a window has better words for all three."""
        if len(audio) > 5 * 16000:
            self.windows += 1
            return [TimedText(0.0, 7.0, '一二三肆 五六七捌 九十百仟')]
        return [TimedText(0.2, 1.0, next(self.words))]

    def interrupted(self, lines, second_pass=True):
        """The id of a recording that was interrupted when it had that many lines."""
        self.words = iter(['一二三四', '五六七八', '九十百千'])
        del self.ended[:]
        session = self.live(transcribe=support.FakeTranscribe(self.answer),
                            second_pass=second_pass, context_window=lambda: 30.0)
        tid = self.begin(session, MONO)
        sound = speech(BURSTS, 9.5)
        cut = 16000 * (3 * lines + 1)               # in the pause after that line
        self.play(sound[:cut], 16000)
        self.until(lambda: len(self.store.load(tid).cues) == lines, 'the lines')
        gate = self.gate
        gate.set_paused('dictation', True)          # the rest of the sound gets no text
        self.play(sound[cut:], 16000, start=cut / 16000)
        session.interrupt()
        self.assertEqual(self.wait_end(session), 'interrupted')
        gate.set_paused('dictation', False)
        self.assertEqual(len(self.store.load(tid).pending), lines if second_pass else 0)
        self.store.flush()
        self.store = store.TranscriptStore(self.store.root)     # the next start
        return tid

    def go_on(self, tid, **over):
        runs = []

        def runner(path, **kwargs):
            runs.append(path)
            tq.job.run_job(path, **kwargs)
        kwargs = dict(transcribe=support.FakeTranscribe(self.answer), runner=runner)
        kwargs.update(over)
        queue = self.make_queue(**kwargs)
        self.assertTrue(queue.resume(tid))
        self.run_to_idle(queue)
        self.assertNoViolations()
        self.assertEqual(self.finished[-1], (tid, 'done'))
        transcript = self.store.load(tid)
        self.assertEqual(transcript.pending, [])
        return transcript, runs

    def test_both_passes_go_on_where_they_stopped(self):
        for lines in (1, 2, 3):
            with self.subTest(lines=lines):
                self.windows = 0
                tid = self.interrupted(lines)
                transcript, runs = self.go_on(tid, second_pass=lambda: True,
                                              context_window=lambda: 30.0)
                self.assertEqual(runs, [], 'not cut again as a file')
                self.assertEqual([c.text for c in transcript.cues],
                                 ['一二三肆', '五六七捌', '九十百仟'])
                for cue, (start, _end) in zip(transcript.cues, BURSTS):
                    self.assertAlmostEqual(cue.start, start, delta=0.3)
                self.assertEqual(self.windows, 1)
                self.assertGreater(transcript.reviewed_s, BURSTS[-1][1])
        self.assertEqual(self.lines, [])

    def test_the_line_that_the_user_edits_stays(self):
        tid = self.interrupted(2)
        self.store.set_edit(tid, 0, 'mine')
        self.store.set_draft(tid, 1, 'typing')
        transcript, _runs = self.go_on(tid, second_pass=lambda: True, context_window=lambda: 30.0)
        self.assertEqual([c.text for c in transcript.cues], ['mine', '五六七八', '九十百仟'])

    def test_without_a_second_pass_nothing_stays_pending(self):
        def unknown():
            raise ContextWindowError(SECRET)
        for name, over in (
                ('off', dict(second_pass=lambda: False, context_window=lambda: 30.0)),
                ('no window', dict(second_pass=lambda: True, context_window=unknown)),
                ('no way to ask', dict(second_pass=lambda: True)),
                ('the default', {})):
            with self.subTest(name):
                self.windows = 0
                del self.lines[:]
                transcript, runs = self.go_on(self.interrupted(2), **over)
                self.assertEqual([c.text for c in transcript.cues[:2]], ['一二三四', '五六七八'])
                self.assertEqual((runs, self.windows), ([], 0))
                said = [line for line in self.lines if 'for 2 sentence(s)' in line]
                self.assertEqual(len(said), 1, self.lines)
                self.assertNotIn(SECRET, ''.join(self.lines))

    def test_text_that_came_after_the_stop_goes_on_as_a_file(self):
        session = self.session(queue=self.make_queue())
        tid = self.begin(session)
        self.play_value(500)
        session.interrupt()
        self.words = iter('abc')
        _transcript, runs = self.go_on(tid, second_pass=lambda: True, context_window=lambda: 30.0)
        self.assertEqual(len(runs), 1)

    def test_live_text_that_never_had_a_second_pass_goes_on_as_live_text(self):
        for lines in (0, 1):                        # 0: it ended before the first line
            with self.subTest(lines=lines):
                transcript, runs = self.go_on(self.interrupted(lines, second_pass=False))
                self.assertEqual((runs, self.windows), ([], 0))
                self.assertEqual([c.text for c in transcript.cues],
                                 ['一二三四', '五六七八', '九十百千'])
        self.assertEqual(self.lines, [])

    def test_the_next_start_reviews_a_text_that_is_complete(self):
        """The first pass reached the end of the sound, the second did not (recording_files)."""
        tid = self.interrupted(3)
        transcript = self.store.load(tid)
        transcript.processed_s = transcript.duration_s
        self.assertEqual(recording_files.recover(self.store), [tid])
        transcript, _runs = self.go_on(tid, second_pass=lambda: True, context_window=lambda: 30.0)
        self.assertEqual((self.windows, transcript.cues[0].text), (1, '一二三肆'))

    def test_live_text_that_is_all_reviewed_goes_on_as_live_text(self):
        tid = self.interrupted(1)
        self.store.review(tid, {}, self.store.load(tid).pending[-1][1])
        transcript, runs = self.go_on(tid, second_pass=lambda: True, context_window=lambda: 30.0)
        self.assertEqual((runs, len(transcript.cues)), ([], 3))

    def test_a_flac_goes_on_as_a_file(self):
        tid = self.interrupted(1)
        session_audio.to_flac(self.store.load(tid).source_path)
        self.store.set_audio(tid, 'audio.flac', 9.5)
        self.words = iter('abc')
        _transcript, runs = self.go_on(tid, second_pass=lambda: True, context_window=lambda: 30.0)
        self.assertEqual(len(runs), 1)

    def test_a_sentence_of_the_continued_text_waits_for_its_review_too(self):
        tid = self.interrupted(1)
        models = iter(['model-a'])
        queue = self.make_queue(transcribe=support.FakeTranscribe(self.answer),
                                engine=lambda: next(models, None), unavailable=lambda: 'reloading',
                                second_pass=lambda: True, context_window=lambda: 30.0)
        queue.resume(tid)
        self.until(lambda: 'reloading' in self.notices, 'the engine to go away')
        queue.cancel_all()
        self.run_to_idle(queue)
        self.assertEqual([p[2:] for p in self.store.load(tid).pending], [[0, 1], [1, 2]])

    def test_an_exit_in_the_continued_text_can_be_continued_again(self):
        tid = self.interrupted(1)
        queue = self.make_queue(engine=lambda: None, unavailable=lambda: 'reloading',
                                second_pass=lambda: True, context_window=lambda: 30.0)
        queue.resume(tid)
        self.until(lambda: 'reloading' in self.notices, 'the notice')
        self.assertEqual(queue.phase(), 'transcribing')
        queue.cancel_all()
        self.run_to_idle(queue)
        self.assertEqual(self.finished[-1], (tid, 'interrupted'))
        self.assertEqual(len(self.store.load(tid).pending), 1, 'still to be reviewed')
        transcript, _runs = self.go_on(tid, second_pass=lambda: True, context_window=lambda: 30.0)
        self.assertEqual([c.text for c in transcript.cues], ['一二三肆', '五六七捌', '九十百仟'])


class Privacy(Case):
    """Design 13: nothing that says who or what was recorded leaves the transcript's folder."""

    TEXT = '機密的一句'

    def record(self, session, audio_format, sound):
        """A recording with an error, a second start and a violation that carry a title."""
        starts = len(self.capture.runs)
        tid = self.begin(session, audio_format)
        self.play(sound, audio_format.rate)
        self.capture.event(E.ERROR, f'{SECRET}: a title')
        self.until(lambda: len(self.capture.runs) == starts + 2, 'the second start')
        self.capture.event(E.STARTED, audio_format)
        self.capture.event(E.VIOLATION, SECRET)
        self.wait_end(session)
        return tid

    def test_no_name_title_or_text_in_the_log_and_no_corrections(self):
        saved = [mock.patch.object(transcription, name) for name in
                 ('save_recording', 'log_recording', 'log_session_segment', 'log_decode')]
        mocks = [p.start() for p in saved]
        for p in saved:
            self.addCleanup(p.stop)

        def answer(_index, _audio):
            return [TimedText(0.2, 1.0, self.TEXT)]

        def broken(_index, _audio):
            raise ValueError(self.TEXT)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch('whisperwriter.utils.ConfigManager.console_print', print):
            for text in (answer, broken):
                del self.ended[:]
                self.record(self.live(transcribe=support.FakeTranscribe(text), log=None),
                            MONO, speech(BURSTS, 9.5))
            del self.ended[:]
            queue = self.make_queue(transcribe=support.FakeTranscribe(answer), keeper=self.keeper)
            tid = self.record(self.session(queue=queue, log=None), FORMAT,
                              np.full((RATE, 2), 500, '<i2'))
            self.assertEqual(self.store.load(tid).cues[0].text, self.TEXT)
            del self.ended[:]
            self.capture.fail = 2
            session = self.session(log=None)
            session.start()
            self.wait_end(session)
        log = out.getvalue()
        for line in ('recording: ended reason=violation seconds=', 'violation=unknown',
                     'live job failed: ValueError', 'did not start: RuntimeError', 'kind=chunk'):
            self.assertIn(line, log)            # the control: each of them wrote something
        for secret in (SECRET, 'title', self.TEXT, self.TEXT[:2], self.tmp):
            self.assertNotIn(secret, log)
        for m in mocks:
            m.assert_not_called()
        names = {f for _folder, _dirs, files in os.walk(self.tmp) for f in files}
        self.assertIn('audio.wav', names)
        self.assertFalse([n for n in names if n.startswith('corrections') or n.endswith('.tsv')])


class TheThreads(Case):
    def test_a_capture_on_its_own_thread(self):
        """Every byte is in the file in order, and the store is only written on the GUI thread."""
        session = self.session(clock_every_s=0.001, queue=self.make_queue())
        tid = session.start()
        sound = np.random.default_rng(1).integers(-9000, 9000, (RATE * 3, 2)).astype('<i2')
        data = sound.tobytes()

        def send():
            self.capture.event(E.STARTED, FORMAT)
            for i, first in enumerate(range(0, len(data), 7001)):
                if i % 9 == 0:
                    self.capture.event(E.SOURCE_GONE if i % 2 else E.SOURCE_BACK)
                self.capture.pcm(data[first:first + 7001])
            self.capture.event(E.TARGET_EXITED)
        thread = threading.Thread(target=send)
        thread.start()
        self.addCleanup(thread.join)
        self.assertEqual(self.wait_end(session), 'done')
        np.testing.assert_array_equal(self.sound(tid), sound)

    def test_a_session_dropped_while_its_threads_run_is_destroyed_at_once(self):
        session = ls.LiveSession(self.store, self.capture, name='x', clock_every_s=0.001,
                                 log=self.logged.append)
        gone = []
        session.destroyed.connect(lambda *_: gone.append(1))
        session.start()
        self.addCleanup(session._sink.close)
        self.capture.event(E.STARTED, FORMAT)
        del session
        gc.collect()
        self.assertEqual(gone, [1], 'no thread and no capture holds the session')
        self.capture.pcm(value_block(0.1, 7))
        self.capture.event(E.TARGET_EXITED)
        QCoreApplication.processEvents()

    def test_after_the_exit_handler_nothing_is_delivered(self):
        session = self.session()
        self.addCleanup(worker_relay._reopen_for_tests)
        session.start()
        worker_relay._close()
        self.capture.event(E.STARTED, FORMAT)
        wait_out_timers(self, 50)
        self.assertEqual(session.state().phase, 'starting')

    def test_deleting_it_while_its_threads_report_never_crashes(self):
        done = subprocess.run([sys.executable, '-X', 'faulthandler', os.path.abspath(__file__),
                               '--probe', '200'], env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn('survived 200', done.stdout)
        self.assertNotIn('Traceback', done.stderr)


def probe(rounds):
    """Delete a session while its capture, its clock and its text thread report, on one CPU."""
    if hasattr(os, 'sched_setaffinity'):
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    app = QCoreApplication.instance()
    folder = tempfile.mkdtemp(prefix='live-session-probe')
    transcripts = store.TranscriptStore(folder)
    sound = speech([(0.2, 1.2)], 2.0).tobytes()
    heard = 0
    for _ in range(rounds):
        capture, reporting, ends = FakeCapture(), threading.Event(), threading.Event()
        session = ls.LiveSession(transcripts, capture, name='x', live_text=True,
                                 engine=lambda: 'm', unavailable=lambda: None,
                                 transcribe=support.FakeTranscribe(), log=lambda _line: None,
                                 gate=engine_gate.EngineGate(), clock_every_s=0.0001,
                                 low_priority=lambda: False)
        tid = session.start()
        sink, cancel = session._sink, session._cancel_text

        def send():
            capture.event(E.STARTED, MONO)
            capture.pcm(sound)
            while not ends.is_set():
                reporting.set()
                capture.event(E.SOURCE_GONE)
                capture.event(E.SOURCE_BACK)
        thread = threading.Thread(target=send)
        thread.start()
        reporting.wait(5)
        app.processEvents()
        heard += session.state().phase == ls.RECORDING
        session.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        ends.set()
        thread.join()
        cancel.set()
        sink.close()
        for text in [t for t in threading.enumerate() if t.name == 'recording-text']:
            text.join(5)
        transcripts.delete([tid])
    shutil.rmtree(folder, ignore_errors=True)
    assert heard, 'the control: no session heard its capture'
    print(f'survived {rounds}', flush=True)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--probe']:
        probe(int(sys.argv[2]))
    else:
        unittest.main()
