# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
app_capture/windows.py (#376): the helper started, listened to and ended, over real pipes, with a program that
speaks like it (fake_app_audio_helper.py). What Windows itself does is shown by the install test
(packaging/windows/ci.py app-audio-test), not here.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_app_capture_windows -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import contextlib
import io
import json
import re
import signal
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

import test_transcript_queue as tq
from wait_support import assert_within
from whispernib import audio_clip
from whispernib.app_capture import windows
from whispernib.transcripts import live_session as ls
from whispernib.transcripts.live_session import AudioFormat, AudioSource, CaptureEvents, CaptureUnavailable

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fake_app_audio_helper.py')
KEY = (7, 134112345678901234)
SECRET = 'SECRET'


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = os.path.join(folder.name, 'starts.txt')
        self.sound, self.events = [], []
        self.ended = threading.Event()

    def capture(self, do=None):
        command = [sys.executable, HELPER, json.dumps({'do': do, 'log': self.log})]
        capture = windows.WindowsCapture(command)
        self.addCleanup(capture.stop)
        self.addCleanup(capture.stop_listing)
        return capture

    def on_event(self, kind, detail=None):
        self.events.append((kind, detail, len(b''.join(self.sound))))
        if kind != CaptureEvents.STARTED:
            self.ended.set()

    def start(self, do=None, key=KEY):
        capture = self.capture(do)
        capture.start(key, self.sound.append, self.on_event)
        return capture

    def end(self, do):
        """The one event with which a capture ends by itself: (kind, detail)."""
        capture = self.start(do)
        self.assertTrue(self.ended.wait(30))
        capture.stop()
        last = [event[:2] for event in self.events if event[0] != CaptureEvents.STARTED]
        self.assertEqual(len(last), 1, self.events)
        self.assertNotIn(SECRET, repr(self.events))
        return last[0]

    def starts(self):
        with open(self.log, encoding='utf-8') as f:
            return f.read().splitlines()

    def values(self):
        """The values of the samples that came, in order, each once."""
        samples = np.frombuffer(b''.join(self.sound), '<i2')
        return [int(v) for v in samples[np.r_[True, samples[1:] != samples[:-1]]]] if len(samples) else []


class TheSound(Case):
    def test_it_comes_in_blocks_after_the_word_that_it_has_started(self):
        capture = self.start()
        assert_within(self, lambda: len(self.sound) >= 3, 'three blocks')
        capture.stop()
        self.assertEqual(self.events, [(CaptureEvents.STARTED, AudioFormat(48000, 2), 0)])
        self.assertEqual({len(block) for block in self.sound[:-1]}, {19200}, 'a tenth of a second each')

    def test_sound_that_comes_before_that_word_is_not_lost(self):
        capture = self.start('sound_first')
        assert_within(self, lambda: self.values() == [1, 2], 'both parts')
        capture.stop()
        self.assertEqual(self.events[0][2], 0, 'none was handed over before it')
        self.assertEqual(np.count_nonzero(np.frombuffer(b''.join(self.sound), '<i2') == 1), 48000)

    def test_the_last_sound_of_a_program_that_ends_comes_before_its_end(self):
        self.assertEqual(self.end('exits'), (CaptureEvents.TARGET_EXITED, None))
        self.assertEqual(self.values(), [1, 3])
        self.assertEqual(self.events[-1][2], round(0.63 * 48000) * 4, 'all of it')

    def test_the_program_that_was_chosen_is_named_with_its_start_time(self):
        self.start().stop()
        self.start(key=(9, None)).stop()
        self.assertEqual(self.starts(), ['--pid 7 --started 134112345678901234', '--pid 9'])

    def test_words_that_nobody_knows_are_passed_over(self):
        capture = self.start('nonsense')
        assert_within(self, lambda: self.sound, 'sound')
        capture.stop()
        self.assertEqual([event[0] for event in self.events], [CaptureEvents.STARTED])


class TheEnd(Case):
    def test_each_reason(self):
        for do, wanted in (
                ('gone', (CaptureEvents.TARGET_EXITED, None)), ('another', (CaptureEvents.TARGET_EXITED, None)),
                ('service', (CaptureEvents.ERROR, ls.STOP_SERVICE)), ('read_error', (CaptureEvents.ERROR, 'read')),
                ('crash', (CaptureEvents.ERROR, 'helper_ended'))):
            with self.subTest(do):
                self.sound, self.events = [], []
                self.ended.clear()
                self.assertEqual(self.end(do), wanted)

    def test_a_question_that_gets_no_answer_ends_even_when_the_pipe_stays_open(self):
        note = self.log + '.holder'
        capture = self.capture(['probe_held', note])

        def let_go():
            with contextlib.suppress(OSError, ValueError), open(note, encoding='ascii') as f:
                os.kill(int(f.read()), signal.SIGTERM)
        self.addCleanup(let_go)
        began = time.monotonic()
        with mock.patch.object(windows, 'PROBE_S', 3.0), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(CaptureUnavailable):
                windows.probe(capture._command)
        self.assertTrue(os.path.exists(note), 'the control: the pipe was held')
        self.assertLess(time.monotonic() - began, 30.0)

    def test_a_helper_that_sends_nothing_any_more_is_ended(self):
        with mock.patch.object(windows, 'QUIET_S', 0.5), mock.patch.object(windows, 'LOOK_S', 0.1):
            self.assertEqual(self.end('silent'), (CaptureEvents.ERROR, 'stalled'))

    def test_a_helper_that_is_slow_to_start_does_not_hang(self):
        with mock.patch.object(windows, 'QUIET_S', 0.5), mock.patch.object(windows, 'LOOK_S', 0.1):
            capture = self.start('slow_start')
            assert_within(self, lambda: len(self.sound) > 5, 'its sound')
            capture.stop()
        self.assertEqual([event[0] for event in self.events], [CaptureEvents.STARTED])

    def test_a_disk_that_is_slow_is_not_a_helper_that_hangs(self):
        def slow(block):
            self.sound.append(block)
            if len(self.sound) == 1:
                time.sleep(1.5)
        with mock.patch.object(windows, 'QUIET_S', 0.5), mock.patch.object(windows, 'LOOK_S', 0.1):
            capture = self.capture()
            capture.start(KEY, slow, self.on_event)
            assert_within(self, lambda: len(self.sound) > 5, 'it goes on')
            capture.stop()
        self.assertEqual([event[0] for event in self.events], [CaptureEvents.STARTED])

    def test_a_helper_that_is_not_there_or_may_not_run(self):
        """A virus scanner takes the file away, or Windows refuses to start it."""
        for error in (FileNotFoundError(2, SECRET), PermissionError(13, SECRET), OSError(22, SECRET)):
            with self.subTest(type(error).__name__), mock.patch.object(windows.subprocess, 'Popen', side_effect=error):
                self.events = []
                self.start().stop()
                self.assertEqual([event[:2] for event in self.events], [(CaptureEvents.ERROR, ls.STOP_BLOCKED)])

    def test_stop_ends_the_process_and_the_threads_and_says_nothing(self):
        before = threading.active_count()
        for do in (None, 'deaf', 'silent'):
            with self.subTest(do):
                self.sound, self.events = [], []
                capture = self.start(do)
                # Not its sound: two of these send a short piece and then nothing. When `started` is read after
                # that piece, the piece waits for more, here until the watch ends the helper: a true error.
                assert_within(self, lambda: self.events, 'the word that it has started')
                process = capture.process()
                began = time.monotonic()
                capture.stop()
                self.assertLess(time.monotonic() - began, 5.0)
                self.assertIsNotNone(process.poll())
                assert_within(self, lambda: threading.active_count() == before, 'no thread is left')
                self.assertEqual([event[0] for event in self.events], [CaptureEvents.STARTED])

    def test_it_can_be_started_again(self):
        capture = self.start()
        assert_within(self, lambda: self.sound, 'sound')
        capture.stop()
        capture.stop()
        self.sound.clear()
        capture.start(KEY, self.sound.append, self.on_event)
        assert_within(self, lambda: self.sound, 'sound again')

    def test_it_dies_with_the_program(self):
        with mock.patch.object(windows.win_job, 'bind_to_app', return_value=True) as bind:
            capture = self.start()
            bind.assert_called_once_with(capture.process())
            self.assertTrue(capture.in_job)
        with mock.patch.object(windows.win_job, 'bind_to_app', side_effect=OSError('no job')):
            self.assertFalse(self.start().in_job)       # it records all the same


class TheList(Case):
    PROGRAMS = [AudioSource(KEY, 'Finch Browser', True, True), AudioSource((8, None), '山雀 "Wren"', False)]

    def refusal(self, capture):
        with self.assertRaises(CaptureUnavailable) as caught:
            capture.list_sources()
        self.assertNotIn(SECRET, str(caught.exception))
        return caught.exception.code

    def test_the_programs(self):
        capture = self.capture()
        self.assertEqual(capture.list_sources(), self.PROGRAMS)

    def test_one_helper_serves_all_questions_until_nobody_asks(self):
        capture = self.capture()
        for _ in range(3):
            capture.list_sources()
        self.assertEqual(self.starts(), ['--probe', f'--list --watch --without {os.getpid()}'])
        process = capture.listing_process()
        capture.stop_listing()
        self.assertIsNotNone(process.poll())
        capture.list_sources()
        self.assertEqual(len(self.starts()), 3, 'a new list, without a new probe')

    def test_why_there_is_none(self):
        for do, code in (('probe_service', ls.STOP_SERVICE), ('probe_old', ls.STOP_UNSUPPORTED),
                         ('probe_nothing', ls.STOP_CAPTURE)):
            with self.subTest(do):
                self.assertEqual(self.refusal(self.capture(do)), code)
        with mock.patch.object(windows.subprocess, 'Popen', side_effect=FileNotFoundError(2, SECRET)):
            self.assertEqual(self.refusal(self.capture()), ls.STOP_BLOCKED)

    def test_a_list_that_cannot_be_read_is_not_an_empty_one(self):
        with mock.patch.object(windows, 'LIST_S', 0.5):
            self.assertEqual(self.refusal(self.capture('list_fails')), ls.STOP_CAPTURE)

    def test_old_lines_are_not_shown_for_ever(self):
        for do in ('list_hangs', 'list_ends'):
            with self.subTest(do), mock.patch.object(windows, 'LIST_S', 0.5):
                capture = self.capture(do)
                self.assertEqual(capture.list_sources(), self.PROGRAMS)
                process = capture.listing_process()
                time.sleep(0.8)
                self.assertEqual(self.refusal(capture), ls.STOP_CAPTURE)
                self.assertIsNotNone(process.poll())

    def test_after_a_failure_it_is_not_asked_every_second(self):
        capture = self.capture('probe_service')
        for _ in range(3):
            self.assertEqual(self.refusal(capture), ls.STOP_SERVICE)
        self.assertEqual(self.starts(), ['--probe'])
        with mock.patch.object(windows, 'AGAIN_S', 0.0):
            self.refusal(capture)
        self.assertEqual(len(self.starts()), 2, 'but later, the user may have started the service')


class ARecording(tq.QueueCase):
    """The whole way: the helper, the session, the file."""

    def record(self, do, log=None):
        ended = []
        capture = windows.WindowsCapture([sys.executable, HELPER, json.dumps({'do': do, 'log': log})])
        session = ls.LiveSession(self.store, capture, source=KEY, name='x', log=lambda line: self.lines.append(line))
        session.finished.connect(lambda *args: ended.append(args))
        self.addCleanup(session.interrupt)
        tid = session.start()
        return session, tid, ended

    def setUp(self):
        super().setUp()
        self.lines = []

    def test_the_last_sound_of_a_program_that_ended_is_in_the_file(self):
        session, tid, ended = self.record('exits')
        assert_within(self, lambda: ended, 'the end')
        self.assertEqual(session.state().stop_reason, ls.STOP_TARGET)
        sound = audio_clip.read_original(self.store.load(tid).source_path).samples
        self.assertEqual(int(np.count_nonzero(sound[:, 0] == 3)), round(0.13 * 48000))

    def test_a_helper_that_windows_asked_to_end_is_not_started_again(self):
        """An installer replaces the exe: a second helper would be in its way again."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        log = os.path.join(folder.name, 'starts.txt')
        session, tid, ended = self.record('asked', log)
        assert_within(self, lambda: ended, 'the end')
        with open(log, encoding='utf-8') as f:
            self.assertEqual(len(f.read().splitlines()), 1)
        self.assertEqual(session.state().stop_reason, ls.STOP_CAPTURE)
        self.assertGreater(len(audio_clip.read_original(self.store.load(tid).source_path).samples), 0)

    def test_no_word_of_windows_gets_into_the_log(self):
        for do in ('read_error', 'service', 'gone'):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                _session, _tid, ended = self.record(do)
                assert_within(self, lambda: ended, 'the end')
            self.assertNotIn(SECRET, out.getvalue() + ''.join(self.lines))


class TheSources(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
            return f.read()

    def test_there_is_no_way_to_the_microphone(self):
        """What records a program must never record the user instead."""
        folder = os.path.join(REPO, 'src', 'whispernib', 'app_capture')
        for name in sorted(n for n in os.listdir(folder) if n.endswith('.py')):
            tree = ast.parse(self.read('src', 'whispernib', 'app_capture', name))
            used = {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                    for alias in node.names} | {
                getattr(node, 'module', None) or '' for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            for word in ('sounddevice', 'capture', 'result_thread', 'pyaudio', 'continuous'):
                self.assertFalse([u for u in used if u == word or u.endswith('.' + word)], (name, word))

    def test_the_helper_answers_before_the_session_gives_up(self):
        said = re.search(r'ACTIVATE_TIMEOUT: Duration = Duration::from_secs\((\d+)\)',
                         self.read('tools', 'app-audio', 'src', 'win.rs'))
        self.assertLess(int(said.group(1)), ls.START_TIMEOUT_S)

    def test_the_line_of_the_list_has_what_is_read(self):
        line = self.read('tools', 'app-audio', 'src', 'win.rs').split('fn programs_line')[1].split('\n}\n')[0]
        self.assertEqual(re.findall(r'"(\w+)"', line), ['pid', 'started', 'name', 'exe', 'active', 'programs'])


if __name__ == '__main__':
    unittest.main()
