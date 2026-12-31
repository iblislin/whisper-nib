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
import contextlib
import datetime
import functools
import io
import signal
import subprocess
import textwrap
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import shiboken6

import test_live_session as tls
import test_transcript_queue as tq
import transcript_job_support as support
from wait_support import assert_within, wait_out_timers
from whispernib import update_blockers
from whispernib.transcripts import live_session as ls
from whispernib.transcripts import recording_files, session_audio, store
from whispernib.transcripts.program_recording import LiveText, ProgramRecording

E = ls.CaptureEvents
SOURCE = ls.AudioSource('key', 'Finch Player', True)
NOW = datetime.datetime(2026, 12, 25, 14, 5)


class RecordingCase(tls.Case):
    def make(self, **over):
        self.queue = self.make_queue()
        kwargs = dict(capture=self.capture, now=lambda: NOW, session=functools.partial(
            ls.LiveSession, clock=self.clock, clock_every_s=3600, log=self.logged.append),
            disk_usage=lambda _path: SimpleNamespace(free=10 ** 12))
        kwargs.update(over)
        recording = ProgramRecording(self.store, self.queue, **kwargs)
        self.addCleanup(recording.interrupt)
        self.changes, self.ends = [], []
        recording.changed.connect(lambda: self.changes.append(recording.recording()))
        recording.ended.connect(lambda *args: self.ends.append(args))
        self.told = []
        recording.textFinished.connect(lambda *args: self.told.append(args))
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


class TextWhileItRecords(RecordingCase):
    """#218: live text, from the setting to the store. The engine is invented, the job is the real one.
    No window of a model here: each sentence goes alone, so the lines can be counted."""

    def make(self, *, on=True, **live):
        self.on = on
        self.transcribe = support.FakeTranscribe()
        given = dict(engine=lambda: 'model-a', unavailable=lambda: None, keeper=self.keeper, gate=self.gate,
                     transcribe=self.transcribe, low_priority=lambda: False)
        given.update(live)
        recording = super().make(live_text=lambda: self.on, live=LiveText(**given))
        self.sessions = []
        make_session = recording._make_session

        def noted(*args, **kwargs):
            session = make_session(*args, **kwargs)
            self.sessions.append((session, kwargs))
            self.addCleanup(self.end_threads, session)
            return session
        recording._make_session = noted
        self.addCleanup(recording.interrupt)        # before the threads are waited for
        return recording

    def end_threads(self, session):
        if shiboken6.isValid(session):
            session.interrupt()
            super().end_threads(session)

    def record_speech(self, recording, seconds=9.0):
        self.began = self.clock.now
        tid = recording.start(SOURCE)
        self.capture.event(E.STARTED, tls.MONO)
        self.until(lambda: recording.state().phase == ls.RECORDING, 'the start')
        self.play(tls.speech(tls.BURSTS, seconds), 16000)
        return tid

    def lines(self, tid):
        return len(self.store.load(tid).cues)

    def wait_done(self, tid):
        self.until(lambda: self.status(tid) == 'done', 'the end of the text')
        self.assertEqual(self.lines(tid), len(tls.BURSTS))

    def test_the_first_line_is_in_the_store_before_the_recording_ends(self):
        recording = self.make()
        tid = self.record_speech(recording, 3.5)            # one sentence and the pause after it
        self.until(lambda: self.lines(tid) == 1, 'the first line')
        self.assertTrue(recording.recording())
        self.assertEqual((self.status(tid), self.ends), ('recording', []))
        recording.stop()
        self.until(lambda: self.status(tid) == 'done', 'the end')
        self.assertEqual(self.lines(tid), 1)
        self.assertEqual(self.keeper.kept, [(tid, 'done')])
        self.assertEqual(self.finished, [], 'the queue had nothing to do')
        assert_within(self, lambda: not recording.findChildren(ls.LiveSession), 'the end of the session')
        self.assertEqual(recording._live_sessions, [])
        self.assertNoViolations()

    def test_the_engine_goes_away_and_comes_back(self):
        back = threading.Event()
        self.addCleanup(back.set)
        recording = self.make(engine=lambda: 'model-a' if back.is_set() else None,
                              unavailable=lambda: None if back.is_set() else 'reloading')
        tid = self.record_speech(recording)
        self.until(lambda: recording.state().engine_notice == 'reloading', 'the notice')
        self.assertEqual((recording.state().elapsed_s, self.lines(tid)), (9.0, 0), 'the sound goes on')
        back.set()
        self.until(lambda: self.lines(tid) >= 2, 'the lines that waited')
        self.assertTrue(recording.recording())
        self.assertEqual(recording.state().engine_notice, '')
        recording.stop()
        self.wait_done(tid)

    def test_the_end_while_sentences_wait_loses_no_text(self):
        blocker = tq.Blocker(at=0)
        self.addCleanup(blocker.release.set)
        recording = self.make(transcribe=support.FakeTranscribe(blocker))
        first = self.record_speech(recording)
        self.until(blocker.reached.is_set, 'the request')
        recording.stop()
        self.assertEqual((self.ends, self.status(first), self.lines(first)),
                         ([(first, ls.STOP_USER)], 'running', 0))
        self.on = False
        second = self.record(recording)                     # the next one need not wait for that text
        self.assertEqual(recording.tid(), second)
        blocker.release.set()
        self.wait_done(first)
        self.assertTrue(recording.recording())

    def test_off_there_is_no_live_job(self):
        with mock.patch.object(ls, 'run_text') as run:
            recording = self.make(on=False)
            tid = self.record_speech(recording)
            (_session, given), = self.sessions
            self.assertEqual(set(given), {'source', 'name', 'queue', 'max_s', 'engine_info', 'parent'},
                             'what a session got before there was live text')
            self.assertEqual((self.lines(tid), self.transcribe.calls), (0, []))
            self.assertFalse(self.store.load(tid).live_text)
            recording.stop()
            self.until(lambda: self.finished == [(tid, 'done')], 'the text of the queue')
        run.assert_not_called()
        self.assertGreater(self.lines(tid), 0)
        self.assertEqual(recording._live_sessions, [])

    def test_the_setting_is_asked_at_each_start(self):
        recording = self.make(on=False)
        for on in (False, True, False):
            self.on = on
            tid = self.record_speech(recording, 0.5)
            self.assertEqual(self.store.load(tid).live_text, on)
            self.on = not on                                # not for the one that runs
            recording.stop()
            self.until(lambda: self.status(tid) == 'done', 'the end')
        self.assertEqual([given.get('live_text', False) for _session, given in self.sessions],
                         [False, True, False])

    def test_the_program_ends_while_the_text_of_an_ended_recording_waits(self):
        recording = self.make(engine=lambda: None, unavailable=lambda: 'reloading')
        tid = self.record_speech(recording)
        recording.stop()
        self.assertEqual(self.status(tid), 'running')
        recording.interrupt()
        self.until(lambda: self.status(tid) == 'interrupted', 'the end of the job')
        self.assertFalse(self.queue.active(), 'nothing begins while the program ends')
        self.assertTrue(self.queue.resume(tid))             # 「繼續」 in the next program
        self.wait_done(tid)

    def test_a_deleted_transcript_waits_for_no_engine(self):
        recording = self.make(engine=lambda: None, unavailable=lambda: 'api')
        tid = self.record_speech(recording)
        session = self.sessions[0][0]
        self.until(lambda: session.state().engine_notice == 'api', 'the job that waits')    # (it has its sound)
        recording.stop()
        self.assertTrue(session._text_running)
        self.assertEqual(self.store.delete([tid]), [])
        self.until(lambda: not recording._live_sessions, 'the end of the job')

    # -- what the page asks for (part 2) --

    def test_whose_text_is_made(self):
        blocker = tq.Blocker(at=1)
        self.addCleanup(blocker.release.set)
        recording = self.make(transcribe=support.FakeTranscribe(blocker))
        self.assertEqual((recording.live_tid(), recording.texts()), (None, {}))
        tid = self.record_speech(recording)
        self.until(blocker.reached.is_set, 'the request')
        self.assertEqual((recording.live_tid(), recording.texts()), (tid, {}), 'it records')
        recording.stop()
        self.assertIsNone(recording.live_tid())
        self.assertEqual({t: (s.phase, s.elapsed_s) for t, s in recording.texts().items()}, {tid: (ls.TEXT, 9.0)})
        self.on = False
        self.record(recording)
        self.assertIsNone(recording.live_tid(), 'the next one is without live text')
        self.assertEqual(list(recording.texts()), [tid])
        blocker.release.set()
        self.wait_done(tid)
        self.until(lambda: recording.texts() == {}, 'the end of the session')

    def test_what_the_queue_has_taken_over_is_not_among_them(self):
        recording = self.make()
        with mock.patch.object(ls.live_job, 'run_live_job', side_effect=ZeroDivisionError):     # the job is broken
            tid = self.record_speech(recording)
            self.until(lambda: not self.sessions[0][0]._text_running, 'the end of the job')
        with mock.patch.object(self.queue, '_pump'):
            recording.stop()
            self.assertEqual(self.queue.queued_ids(), [tid])
            self.assertEqual(recording.texts(), {})
            self.assertFalse(recording.cancel_text(tid), 'the queue does that')
        self.queue._pump()
        self.wait_done(tid)

    def test_a_text_that_is_not_wanted_any_more(self):
        blocker = tq.Blocker(at=1)
        self.addCleanup(blocker.release.set)
        recording = self.make(transcribe=support.FakeTranscribe(blocker))
        tid = self.record_speech(recording)
        self.until(blocker.reached.is_set, 'the request')
        self.assertFalse(recording.cancel_text(tid), 'not while it records')
        recording.stop()
        self.assertTrue(recording.cancel_text(tid))
        self.assertEqual(list(recording.texts()), [tid], 'until the request is answered')
        blocker.release.set()
        self.until(lambda: self.status(tid) == 'cancelled', 'the end of the job')
        self.assertGreaterEqual(self.lines(tid), 1, 'what it has stays')
        self.assertLess(self.lines(tid), len(tls.BURSTS))
        self.assertEqual((recording.texts(), self.finished), ({}, []), 'and the queue does not go on with it')
        self.assertEqual(self.keeper.kept, [(tid, 'cancelled')])
        self.assertFalse(recording.cancel_text(tid))

    def test_a_cancel_reaches_a_job_that_waits_for_the_engine(self):
        recording = self.make(engine=lambda: None, unavailable=lambda: 'api')
        tid = self.record_speech(recording)
        recording.stop()
        self.until(lambda: recording.texts()[tid].engine_notice == 'api', 'the notice')
        recording.cancel_text(tid)
        self.until(lambda: self.status(tid) == 'cancelled', 'the end of the job')

    # -- the notice at the end, and the end of the program (part 3) --

    def gone(self, recording):
        self.until(lambda: not recording._live_sessions, 'the end of the session')

    def away(self, reason='api', **over):
        """A recording that has ended, whose text waits for an engine that does not come by itself."""
        self.engine, self.reason = None, reason
        recording = self.make(engine=lambda: self.engine, unavailable=lambda: self.reason, **over)
        tid = self.record_speech(recording)
        self.until(lambda: recording.state().engine_notice == reason, 'the notice')
        recording.stop()
        return recording, tid

    def next_program(self):
        """The program has ended without a word to anybody, and the next one reads the folder as main.py does.
        Returns its queue."""
        self.store._write = lambda _transcript: True        # what a job of the old one still says
        self.store = store.TranscriptStore(self.store.root)
        self.finished.clear()
        recording_files.recover(self.store)
        later = self.make_queue()
        later.go_on_from_before()
        return later

    def test_the_end_of_the_text_is_told_once(self):
        recording = self.make()
        tid = self.record_speech(recording)
        self.until(lambda: self.lines(tid) >= 1, 'a line')
        self.assertEqual(self.told, [], 'it still records')
        recording.stop()
        self.gone(recording)
        self.assertEqual((self.status(tid), self.told, self.finished), ('done', [(tid, 'done')], []))

    def test_what_the_queue_took_over_is_told_by_the_queue_alone(self):
        for transcribe, end in ((None, 'done'), (mock.Mock(side_effect=ZeroDivisionError), 'failed')):
            with self.subTest(end=end):
                recording = self.make()
                with mock.patch.object(ls.live_job, 'run_live_job', side_effect=ZeroDivisionError):
                    tid = self.record_speech(recording)
                    self.until(lambda: not self.sessions[0][0]._text_running, 'the end of the job')
                if transcribe is not None:
                    self.queue._transcribe = transcribe
                self.finished.clear()
                recording.stop()
                self.gone(recording)
                self.assertEqual((self.finished, self.told), ([(tid, end)], []))
                self.assertEqual((recording._taken_over, recording._waiting), (set(), set()))

    def test_no_end_is_told_that_the_user_or_the_program_made(self):
        for name, end in (('cancel', lambda recording, tid: recording.cancel_text(tid)),
                          ('program', lambda recording, tid: recording.interrupt()),
                          ('deleted', lambda recording, tid: self.store.delete([tid]))):
            with self.subTest(name):
                blocker = tq.Blocker(at=1)
                self.addCleanup(blocker.release.set)
                recording = self.make(transcribe=support.FakeTranscribe(blocker))
                tid = self.record_speech(recording)
                self.until(blocker.reached.is_set, 'the request')
                recording.stop()
                end(recording, tid)
                blocker.release.set()
                self.gone(recording)
                self.assertEqual((self.told, self.finished), ([], []))

    def test_a_text_that_was_done_before_it_saw_the_cancel_is_not_told(self):
        blocker = tq.Blocker(at=len(tls.BURSTS) - 1)
        self.addCleanup(blocker.release.set)
        recording = self.make(transcribe=support.FakeTranscribe(blocker))
        tid = self.record_speech(recording)
        recording.stop()
        self.until(blocker.reached.is_set, 'the last request')
        with mock.patch.object(self.sessions[0][0], 'interrupt'):       # the job does not see it
            self.assertTrue(recording.cancel_text(tid))
        blocker.release.set()
        self.gone(recording)
        self.assertEqual((self.status(tid), self.told), ('done', []))

    def test_a_recording_without_sound_is_told_by_its_end(self):
        recording = self.make()
        tid = recording.start(SOURCE)
        self.capture.event(E.STARTED, tls.MONO)
        self.until(lambda: recording.state().phase == ls.RECORDING, 'the start')
        self.capture.event(E.TARGET_EXITED)
        self.gone(recording)
        self.assertEqual((self.status(tid), self.ends, self.told), ('failed', [(tid, ls.STOP_TARGET)], []))

    def test_off_only_the_queue_tells(self):
        recording = self.make(on=False)
        tid = self.record_speech(recording)
        self.assertFalse(recording.holds_an_update())
        with mock.patch.object(self.queue, '_pump'):
            recording.stop()
            self.assertFalse(recording.holds_an_update(), 'the queue says that')
        self.queue._pump()
        self.until(lambda: self.finished == [(tid, 'done')], 'the text of the queue')
        self.assertEqual((self.told, recording._taken_over), ([], set()))

    def test_an_end_of_the_program_costs_the_text_that_is_made(self):
        blocker = tq.Blocker(at=1)
        self.addCleanup(blocker.release.set)
        recording = self.make(transcribe=support.FakeTranscribe(blocker))
        app = SimpleNamespace(program_recording=recording)
        self.assertFalse(recording.holds_an_update())
        self.record_speech(recording)
        self.until(blocker.reached.is_set, 'the request')
        self.assertFalse(recording.holds_an_update(), 'the recording has a question of its own')
        # the first question after an earlier test's kept recording may say 'dictation' a moment too long
        self.until(lambda: update_blockers.find(app) == ['recording'], 'the writer of kept recordings')
        self.assertEqual(update_blockers.find(app), ['recording'])
        recording.stop()
        self.assertTrue(recording.holds_an_update())
        self.assertEqual(update_blockers.find(app), ['transcripts'])
        blocker.release.set()
        self.gone(recording)
        self.assertFalse(recording.holds_an_update())
        self.assertEqual(update_blockers.find(app), [])

    def test_not_one_that_waits_for_an_engine_that_does_not_come_by_itself(self):
        for reason in ('api', 'no_model', 'error', 'reloading'):
            with self.subTest(reason):
                recording, tid = self.away(reason)
                comes = reason == 'reloading'
                self.assertEqual((recording.holds_an_update(), self.store.head(tid).goes_on), (comes, not comes))
                self.engine = 'model-a'
                self.gone(recording)
                self.assertEqual((self.status(tid), self.store.head(tid).goes_on), ('done', False))

    def test_what_only_waited_goes_on_in_the_next_program(self):
        """However this one ends: at once, as in an update or a crash, or when the job has reported."""
        for name in ('crash', 'exit', 'exit that waits'):
            with self.subTest(name):
                recording, tid = self.away()
                if name != 'crash':
                    recording.interrupt()
                if name == 'exit that waits':
                    self.gone(recording)
                    self.assertEqual(self.status(tid), 'interrupted')
                before = self.lines(tid)
                later = self.next_program()
                self.assertEqual((later.current_id(), before), (tid, 0))
                self.run_to_idle(later)
                self.assertEqual((self.finished, self.lines(tid)), ([(tid, 'done')], len(tls.BURSTS)))
                again = self.next_program()                 # once
                self.assertFalse(again.active())

    def test_what_was_being_transcribed_is_the_users_to_continue(self):
        """Also when it had waited before."""
        blocker = tq.Blocker(at=1)
        self.addCleanup(blocker.release.set)
        recording, tid = self.away(transcribe=support.FakeTranscribe(blocker))
        self.assertTrue(self.store.head(tid).goes_on)
        self.engine = 'model-a'
        self.until(lambda: blocker.reached.is_set() and not self.store.head(tid).goes_on, 'the second sentence')
        recording.interrupt()
        blocker.release.set()
        self.gone(recording)
        later = self.next_program()
        self.assertEqual((later.active(), self.status(tid)), (False, 'interrupted'))
        self.assertTrue(later.resume(tid))
        self.run_to_idle(later)

    def test_a_recording_that_the_end_of_the_program_stopped_is_the_users_to_continue(self):
        """The question before the exit has just said so."""
        recording = self.make(engine=lambda: None, unavailable=lambda: 'api')
        tid = self.record_speech(recording)
        self.until(lambda: recording.state().engine_notice == 'api', 'the notice')
        recording.interrupt()
        self.assertFalse(self.store.head(tid).goes_on)
        self.gone(recording)
        self.assertFalse(self.next_program().active())

    def test_a_cancelled_text_does_not_go_on(self):
        recording, tid = self.away()
        recording.cancel_text(tid)
        self.assertFalse(self.store.head(tid).goes_on, 'also when the program dies now')
        self.gone(recording)
        self.assertEqual((self.next_program().active(), self.status(tid)), (False, 'cancelled'))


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


class TheRoom(RecordingCase):
    """How long the disk has room for, and the longest time (#376, step 7)."""

    HOUR = 3600.0
    AN_HOUR_TAKES = session_audio.bytes_needed(48000, 2, HOUR)

    def room(self, free, limit=4 * HOUR):
        recording = self.make(limit=lambda: limit, disk_usage=lambda _path: SimpleNamespace(free=free))
        return recording.room()

    def test_the_room_is_what_is_left_over_the_reserve(self):
        room = self.room(session_audio.MIN_FREE_BYTES + 2 * self.AN_HOUR_TAKES)
        self.assertAlmostEqual(room.seconds, 2 * self.HOUR, delta=5)
        self.assertEqual(room.limit_s, 4 * self.HOUR)

    def test_less_than_the_reserve_is_less_than_nothing(self):
        self.assertLess(self.room(0).seconds, 0)

    def test_what_has_to_be_freed_for_the_shortest_recording(self):
        room = self.room(0)
        again = self.room(room.missing_for(600))
        self.assertAlmostEqual(again.seconds, 600, delta=1)
        self.assertEqual(self.room(10 ** 12).missing_for(600), 0)

    def test_a_disk_that_does_not_answer(self):
        def broken(_path):
            raise OSError(5, 'io')
        self.assertIsNone(self.make(disk_usage=broken).room())

    def test_a_folder_that_is_not_there_yet(self):
        asked = []
        recording = self.make(disk_usage=lambda path: asked.append(path) or SimpleNamespace(free=1))
        with mock.patch.object(self.store, 'root', os.path.join(self.store.root, 'new', 'newer')):
            recording.room()
        self.assertTrue(os.path.isdir(asked[0]), asked)

    def test_the_longest_time_is_asked_at_each_start(self):
        limits = [7200.0, None]
        recording = self.make(limit=lambda: limits[0])
        tid = self.record(recording)
        self.assertEqual(recording._session._max_s, 7200.0)
        limits.pop(0)
        self.assertEqual(recording._session._max_s, 7200.0, 'not for one that runs')
        with mock.patch.object(self.queue, '_pump'):       # (no job for its text)
            recording.stop()
        self.record(recording)
        self.assertIsNone(recording._session._max_s)
        self.assertNotEqual(recording.tid(), tid)


class ThePrograms(RecordingCase):
    """The list of what plays: asked on a thread, only while somebody wants it."""

    def setUp(self):
        super().setUp()
        self.found = [SOURCE]
        self.asked = []             # the thread of each question
        self.answer = threading.Event()
        self.answer.set()

        def list_sources():
            self.asked.append(threading.current_thread())
            self.answer.wait(20)
            if isinstance(self.found, Exception):
                raise self.found
            return self.found
        self.capture.list_sources = list_sources

    def make(self, **over):
        recording = super().make(look_every_s=0.01, **over)
        self.addCleanup(self.no_thread_is_left, recording)
        self.addCleanup(self.answer.set)
        self.news = []
        recording.sourcesChanged.connect(lambda: self.news.append(recording.sources()))
        return recording

    def no_thread_is_left(self, recording):
        recording.close()
        for thread in set(self.asked):
            thread.join(20)
            self.assertFalse(thread.is_alive())

    def test_nobody_is_asked_before_the_list_is_wanted(self):
        recording = self.make()
        self.assertIsNone(recording.sources(), 'not known yet, which is not "none"')
        wait_out_timers(self, 50)
        self.assertEqual(self.asked, [])
        recording.watch(True)                               # control
        self.until(lambda: self.news, 'the list')
        self.assertEqual(recording.sources(), [SOURCE])
        self.assertNotIn(threading.main_thread(), self.asked)

    def test_only_a_change_is_told(self):
        recording = self.make()
        recording.watch(True)
        self.until(lambda: len(self.asked) > 5, 'some looks')
        self.assertEqual(self.news, [[SOURCE]])
        other = SOURCE._replace(playing=False)
        self.found = [other]
        self.until(lambda: len(self.news) == 2, 'the change')
        self.found = []
        self.until(lambda: len(self.news) == 3, 'the end of the program')
        self.assertEqual(self.news, [[SOURCE], [other], []])

    def test_it_is_not_asked_while_nobody_looks_nor_while_it_records(self):
        recording = self.make()
        for off, on in ((lambda: recording.watch(False), lambda: recording.watch(True)),
                        (lambda: self.record(recording), recording.stop)):
            recording.watch(True)
            before = len(self.asked)
            self.until(lambda: len(self.asked) > before, 'a look')
            off()
            wait_out_timers(self, 50)                       # one that was on its way is over
            asked = len(self.asked)
            wait_out_timers(self, 100)
            self.assertEqual(len(self.asked), asked)
            on()
            self.until(lambda: len(self.asked) > asked, 'a look again')

    def test_a_list_that_hangs_holds_nobody_up_and_makes_no_more_threads(self):
        self.answer.clear()
        recording = self.make()
        for _ in range(5):
            recording.watch(True)
            recording.watch(False)
        recording.watch(True)
        self.until(lambda: self.asked, 'the question')
        self.record(recording)
        self.assertTrue(recording.recording())
        self.assertEqual(len(self.asked), 1)
        self.answer.set()
        recording.stop()
        self.until(lambda: self.news, 'the list')
        self.assertEqual(len(set(self.asked)), 1)

    def test_a_list_that_fails_is_not_an_empty_one_and_is_asked_again(self):
        """An empty one says that no program plays."""
        for error, said, why in ((RuntimeError('Finch Player'), 'RuntimeError', ls.STOP_CAPTURE),
                                 (ls.CaptureUnavailable(ls.STOP_SERVICE), ls.STOP_SERVICE, ls.STOP_SERVICE)):
            with self.subTest(said):
                self.found = error
                recording = self.make()
                asked = len(self.asked)
                with contextlib.redirect_stdout(io.StringIO()) as log:
                    recording.watch(True)
                    self.until(lambda: self.news, 'an answer')
                    self.until(lambda: len(self.asked) > asked + 3, 'more questions')
                self.assertEqual((recording.sources(), recording.why_unknown()), (None, why))
                self.assertEqual(log.getvalue().count(said), 1, 'said once')
                self.assertNotIn('Finch', log.getvalue())
                self.found = [SOURCE]
                self.until(lambda: recording.sources() == [SOURCE], 'the list')
                self.assertIsNone(recording.why_unknown())
                recording.close()

    def test_what_runs_for_the_list_is_told_when_nobody_looks(self):
        stops = []
        self.capture.stop_listing = lambda: stops.append(threading.current_thread())
        recording = self.make()
        recording.watch(True)
        self.until(lambda: self.asked, 'a look')
        self.assertEqual(stops, [])
        for on in (True, False):
            before = len(stops)
            recording.watch(False)
            self.until(lambda: len(stops) > before, 'the word that nobody looks')
            recording.watch(on)
        before = len(stops)
        recording.watch(True)
        recording.close()
        self.until(lambda: len(stops) > before, 'and at the end')
        self.assertEqual(set(stops), set(self.asked), 'on the thread that asks')

    def test_the_thread_ends_with_the_recording_object(self):
        recording = self.make()
        recording.watch(True)
        self.until(lambda: self.asked, 'the question')
        shiboken6.delete(recording)
        self.asked[0].join(20)
        self.assertFalse(self.asked[0].is_alive())

    def test_without_a_capture_nobody_is_asked(self):
        recording = self.make(capture=None)
        recording.watch(True)
        wait_out_timers(self, 50)
        self.assertEqual((recording.sources(), self.asked), (None, []))


KILLED = textwrap.dedent('''
    import os, signal, sys
    sys.path[:0] = [{tests!r}, {src!r}]
    import test_live_session as tls             # (it makes the application)
    from wait_support import wait_for
    from whispernib.transcripts import live_session as ls, queue, store
    from whispernib.transcripts.program_recording import ProgramRecording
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
