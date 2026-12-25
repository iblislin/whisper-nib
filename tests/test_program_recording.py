# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.program_recording (#376): the one recording that can run, as the page, the end of the
program and an update see it. The capture is a fake: no sound device, no program is recorded.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_program_recording -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import functools
import signal
import subprocess
import textwrap
import unittest
from unittest import mock

import test_live_session as tls
from wait_support import assert_within
from whisperwriter.transcripts import live_session as ls
from whisperwriter.transcripts import recording_files, store
from whisperwriter.transcripts.program_recording import ProgramRecording

E = ls.CaptureEvents
SOURCE = ls.AudioSource('key', 'Finch Player', True)
NOW = datetime.datetime(2026, 12, 25, 14, 5)


class RecordingCase(tls.Case):
    def make(self, **over):
        self.queue = self.make_queue()
        kwargs = dict(capture=self.capture, now=lambda: NOW, session=functools.partial(
            ls.LiveSession, clock=self.clock, clock_every_s=3600, log=self.logged.append))
        kwargs.update(over)
        recording = ProgramRecording(self.store, self.queue, **kwargs)
        self.addCleanup(recording.interrupt)
        self.changes, self.ends = [], []
        recording.changed.connect(lambda: self.changes.append(recording.recording()))
        recording.ended.connect(lambda *args: self.ends.append(args))
        return recording

    def record(self, recording):
        self.began = self.clock.now
        tid = recording.start(SOURCE)
        self.capture.event(E.STARTED, tls.FORMAT)
        self.until(lambda: recording.state().phase == ls.RECORDING, 'the start')
        self.play_value(500)
        return tid


class OneRecording(RecordingCase):
    def test_nothing_is_recorded_at_first(self):
        recording = self.make()
        self.assertTrue(recording.available())
        self.assertEqual((recording.recording(), recording.state(), recording.tid(), recording.source()),
                         (False, None, None, None))
        recording.stop()
        recording.interrupt()
        self.assertEqual((self.ends, self.capture.calls), ([], []))

    def test_it_records_the_program_that_was_chosen(self):
        recording = self.make()
        tid = self.record(recording)
        self.assertTrue(recording.recording())
        self.assertEqual((recording.tid(), recording.source()), (tid, SOURCE))
        self.assertEqual(self.capture.source, 'key')
        self.assertEqual(self.store.load(tid).source_name, 'Finch Player 2026-12-25 14:05')
        self.assertEqual(recording.state().elapsed_s, 1.0)
        self.assertEqual(self.changes[0], True)

    def test_one_at_a_time(self):
        recording = self.make()
        self.record(recording)
        with self.assertRaises(RuntimeError):
            recording.start(SOURCE)
        self.assertEqual(len(self.capture.runs), 1)

    def test_the_stop_and_the_next_one_while_the_text_is_made(self):
        recording = self.make()
        first = self.record(recording)
        with mock.patch.object(self.queue, '_pump'):        # its text has to wait
            recording.stop()
            self.assertEqual(self.ends, [(first, ls.STOP_USER)])
            self.assertEqual((recording.recording(), recording.tid(), self.changes[-1]), (False, None, False))
            second = self.record(recording)
        self.assertNotEqual(first, second)
        self.queue._pump()
        self.until(lambda: self.store.head(first).status == 'done', 'the text of the first')
        self.assertEqual(recording.tid(), second)
        recording.stop()
        self.until(lambda: self.store.head(second).status == 'done', 'the text of the second')
        self.assertEqual(self.ends, [(first, ls.STOP_USER), (second, ls.STOP_USER)])

    def test_an_end_that_nobody_asked_for_says_why(self):
        recording = self.make()
        tid = self.record(recording)
        self.capture.event(E.TARGET_EXITED)
        self.until(lambda: self.ends, 'the end')
        self.assertEqual(self.ends, [(tid, ls.STOP_TARGET)])
        self.assertFalse(recording.recording())

    def test_the_program_ends(self):
        recording = self.make()
        tid = self.record(recording)
        recording.interrupt()
        self.assertEqual(self.ends, [(tid, ls.STOP_QUIT)])
        self.assertEqual(self.store.head(tid).status, 'interrupted')
        self.assertFalse(self.queue.active())

    def test_a_session_goes_when_its_text_is_there(self):
        recording = self.make()
        tid = self.record(recording)
        self.assertEqual(len(recording.findChildren(ls.LiveSession)), 1)
        recording.stop()
        self.until(lambda: self.store.head(tid).status == 'done', 'the text')
        assert_within(self, lambda: not recording.findChildren(ls.LiveSession), 'the end of the session')


class NoRecording(RecordingCase):
    def test_a_computer_that_cannot_capture(self):
        recording = self.make(capture=None)
        self.assertFalse(recording.available())
        with self.assertRaises(RuntimeError):
            recording.start(SOURCE)

    def test_a_folder_that_cannot_be_made(self):
        recording = self.make()
        with mock.patch.object(self.store, 'create_recording', side_effect=OSError('full')):
            with self.assertRaises(OSError):
                recording.start(SOURCE)
        self.assertFalse(recording.recording())
        self.record(recording)
        self.assertTrue(recording.recording())


KILLED = textwrap.dedent('''
    import os, signal, sys
    sys.path[:0] = [{tests!r}, {src!r}]
    import test_live_session as tls             # (it makes the application)
    from wait_support import wait_for
    from whisperwriter.transcripts import live_session as ls, queue, store
    from whisperwriter.transcripts.program_recording import ProgramRecording
    transcripts = store.TranscriptStore({root!r})
    waiting = queue.TranscriptQueue(transcripts, ffmpeg=lambda: None, engine=lambda: None,
                                    unavailable=lambda: 'no_model')
    capture = tls.FakeCapture()
    recording = ProgramRecording(transcripts, waiting, capture)
    recording.start(ls.AudioSource('key', 'Finch Player', True))
    capture.event(ls.CaptureEvents.STARTED, tls.FORMAT)
    wait_for(lambda: recording.state().phase == ls.RECORDING)
    capture.pcm(tls.value_block(1.0, 500))
    print('recorded', recording.state().bytes, flush=True)
    os.kill(os.getpid(), signal.SIGKILL)
''')


@unittest.skipIf(sys.platform == 'win32', 'there is no SIGKILL')
class KilledWhileItRecords(RecordingCase):
    def test_the_next_start_makes_the_text_of_what_was_recorded(self):
        here = os.path.dirname(os.path.abspath(__file__))
        child = subprocess.run(
            [sys.executable, '-c', KILLED.format(tests=here, src=os.path.join(os.path.dirname(here), 'src'),
                                                 root=self.store.root)],
            capture_output=True, text=True, timeout=120, env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
        self.assertEqual(child.returncode, -signal.SIGKILL, child.stderr)
        self.assertIn('recorded 192000', child.stdout)
        self.store = store.TranscriptStore(self.store.root)
        tid, = recording_files.recover(self.store)
        self.assertEqual(self.store.head(tid).duration_s, 1.0)
        queue = self.make_queue()
        self.assertTrue(queue.resume(tid))
        self.run_to_idle(queue)
        transcript = self.store.load(tid)
        self.assertEqual((transcript.status, len(transcript.cues)), ('done', 1))


if __name__ == '__main__':
    unittest.main()
