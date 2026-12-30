# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.queue: the GUI-thread owner of the offline transcriber's jobs (#14, plan Task 8).

A real TranscriptStore over a temp folder, the real job pipeline over tests/fake_ffmpeg.py's
synthetic audio, a fake engine, a real EngineGate. `gui_thread.strict` is on, so a store write
from the worker thread would raise instead of passing quietly (single writer, Review Focus 1).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_queue -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from whispernib import engine_gate, gui_thread, transcription, update_blockers, whispercpp_backend  # noqa: E402
from whispernib.transcription import TimedText  # noqa: E402
from whispernib.transcripts import failure, job, recording_files, session_audio, store  # noqa: E402
from whispernib.transcripts import queue as tqueue  # noqa: E402
from whispernib.transcripts.store import TranscriptCue  # noqa: E402

import transcript_job_support as support  # noqa: E402

# A QApplication, never a QCoreApplication: see tests/test_transcript_job.py.
_APP = QApplication.instance() or QApplication([])
RATE = support.SAMPLE_RATE


def wait_until(condition, timeout=30.0, what='the condition'):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f'timed out waiting for {what}')
        QCoreApplication.processEvents()
        time.sleep(0.005)


class Blocker:
    """A FakeTranscribe answer that stops the engine at call number `at` until released."""

    def __init__(self, at):
        self.at = at
        self.reached = threading.Event()
        self.release = threading.Event()

    def __call__(self, index, audio):
        if index == self.at:
            self.reached.set()
            if not self.release.wait(30):
                raise AssertionError('the test never released the engine')
        return [TimedText(0.2, 1.8, f'句{index}')]


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class QueueCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        temp_dir = os.path.join(self.tmp, 'tmp')
        os.makedirs(temp_dir)
        self.temp_dir = temp_dir
        for patcher in (mock.patch.object(tempfile, 'tempdir', temp_dir),
                        mock.patch.object(job, 'WAIT_RETRY_S', 0.01)):
            patcher.start()
            self.addCleanup(patcher.stop)
        was_strict = gui_thread.strict
        gui_thread.strict = True
        del gui_thread.violations[:]
        self.addCleanup(setattr, gui_thread, 'strict', was_strict)
        self.addCleanup(gui_thread.violations.clear)

        self.pcm = support.tone_pcm()
        self.total_s = len(self.pcm) // 2 / RATE
        self.ffmpeg = support.FakeFfmpegDir(self.tmp).make(self.pcm, duration_s=self.total_s)
        self.gate = engine_gate.EngineGate()
        self.store = store.TranscriptStore(os.path.join(self.tmp, 'transcripts'))
        self.finished = []
        self.notices = []
        self.queues = []

    def source(self, name):
        path = os.path.join(self.tmp, name)
        with open(path, 'wb') as f:
            f.write(b'media ' + name.encode())
        return path

    def make_queue(self, **over):
        kwargs = dict(ffmpeg=self.ffmpeg, engine=lambda: 'model-a', unavailable=lambda: None,
                      engine_info=lambda: ('ggml-small.bin', 'whisper.cpp'), gate=self.gate,
                      transcribe=support.FakeTranscribe())
        kwargs.update(over)
        queue = tqueue.TranscriptQueue(self.store, **kwargs)
        queue.jobFinished.connect(lambda tid, status: self.finished.append((tid, status)))
        queue.engineNotice.connect(self.notices.append)
        self.queues.append(queue)
        return queue

    def run_to_idle(self, queue, timeout=60.0):
        wait_until(lambda: not queue.active(), timeout, 'the queue to go idle')
        QCoreApplication.processEvents()

    def status(self, tid):
        return self.store.load(tid).status

    def assertNoViolations(self):
        self.assertEqual(gui_thread.violations, [], 'the store was written off the GUI thread')


class Running(QueueCase):
    def test_two_files_run_in_order_and_finish_done(self):
        queue = self.make_queue()
        a, b = queue.add([self.source('a.mp4'), self.source('b.mp4')])
        self.assertEqual(self.status(a), 'running')      # the first is already going
        self.assertEqual(queue.queued_ids(), [b])
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(a, 'done'), (b, 'done')])
        for tid, first in ((a, 0), (b, 3)):         # the fake engine counts across files
            transcript = self.store.load(tid)
            self.assertEqual([c.recognized for c in transcript.cues],
                             [f'句{first + i}' for i in range(3)])
            self.assertAlmostEqual(transcript.duration_s, self.total_s, places=3)
            self.assertEqual((transcript.model, transcript.backend),
                             ('ggml-small.bin', 'whisper.cpp'))
        self.assertNoViolations()

    def test_decode_failure_finishes_failed_with_reason_and_queue_continues(self):
        queue = self.make_queue()
        bad, good = queue.add([self.source('CORRUPT.mp4'), self.source('good.mp4')])
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(bad, 'failed'), (good, 'done')])
        failed = self.store.load(bad)
        self.assertTrue(failed.error.startswith('decode_failed'), failed.error)
        self.assertIn('Invalid data found', failed.error)
        self.assertEqual(len(self.store.load(good).cues), 3)

    def test_nothing_but_the_transcript_store_is_written(self):
        rec = os.path.join(self.tmp, 'recordings')
        saved = [mock.patch.object(transcription, name) for name in
                 ('save_recording', 'log_recording', 'log_session_segment', 'log_decode')]
        mocks = [p.start() for p in saved]
        for p in saved:
            self.addCleanup(p.stop)
        patcher = mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': rec})
        patcher.start()
        self.addCleanup(patcher.stop)
        queue = self.make_queue()
        (tid,) = queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        self.assertEqual(self.status(tid), 'done')
        for m in mocks:
            m.assert_not_called()
        found = []
        for folder, _dirs, files in os.walk(self.tmp):
            found += [os.path.join(os.path.relpath(folder, self.tmp), f) for f in files]
        offenders = [p for p in found if os.path.basename(p) in
                     ('index.tsv', 'sessions.tsv', 'corrections.jsonl', 'corrections-weak.jsonl')
                     or p.endswith('.wav')]
        self.assertEqual(offenders, [])
        self.assertFalse(os.path.exists(rec), 'the recordings folder was created')
        self.assertEqual(os.listdir(self.temp_dir), [], 'a temp PCM was left behind')

    def test_engine_change_is_announced(self):
        models = iter(['model-a', 'model-a', 'model-b'])
        queue = self.make_queue(engine=lambda: next(models))
        queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        self.assertEqual(self.notices.count('changed'), 1)
        self.assertEqual(self.notices[-1], '')


class EngineLoss(QueueCase):
    def test_engine_loss_pauses_the_job_and_does_not_fail_it(self):
        engine_back = threading.Event()
        queue = self.make_queue(engine=lambda: 'model-a' if engine_back.is_set() else None,
                                unavailable=lambda: 'no_model')
        (tid,) = queue.add([self.source('a.mp4')])
        self.addCleanup(engine_back.set)
        wait_until(lambda: 'no_model' in self.notices, what='the pause notice')
        time.sleep(0.1)
        self.assertEqual(self.status(tid), 'running')       # paused, not failed
        self.assertEqual(self.finished, [])
        engine_back.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'done')])
        self.assertEqual(len(self.store.load(tid).cues), 3)
        self.assertIn('', self.notices)


class AnUpdateIsReady(QueueCase):
    """An update waits for the files, but not for files that wait for an engine that is not there: without a
    model it would wait for ever. They go on after it."""

    def setUp(self):
        super().setUp()
        transcription.finish_recordings()       # one of an earlier module may still count as being written

    def waiting(self, reason, *names):
        self.engine = None
        queue = self.make_queue(engine=lambda: self.engine, unavailable=lambda: reason)
        self.addCleanup(self.run_to_idle, queue)
        self.addCleanup(queue.cancel_all)
        tids = queue.add([self.source(name) for name in names])
        wait_until(lambda: reason in self.notices, what='the pause notice')
        return queue, tids

    def blockers(self, queue):
        return update_blockers.find(SimpleNamespace(transcripts_queue=queue))

    def test_it_does_not_wait_for_an_engine_that_does_not_come_by_itself(self):
        for reason in ('no_model', 'api', 'error'):
            with self.subTest(reason):
                self.notices.clear()
                queue, _tids = self.waiting(reason, 'a.mp4', 'b.mp4')
                self.assertEqual(self.blockers(queue), [])
                self.assertTrue(queue.active(), 'the files are still in the queue')

    def test_it_waits_for_one_that_is_being_loaded(self):
        queue, _tids = self.waiting('reloading', 'a.mp4')
        self.assertEqual(self.blockers(queue), ['transcripts'])

    def test_it_waits_again_when_the_engine_has_come(self):
        blocker = Blocker(at=0)
        self.addCleanup(blocker.release.set)
        self.engine = None
        queue = self.make_queue(engine=lambda: self.engine, unavailable=lambda: 'no_model',
                                transcribe=support.FakeTranscribe(blocker))
        queue.add([self.source('a.mp4')])
        wait_until(lambda: 'no_model' in self.notices, what='the pause notice')
        self.assertEqual(self.blockers(queue), [])
        self.engine = 'model-a'
        wait_until(blocker.reached.is_set, what='the first sentence')
        blocker.release.set()
        wait_until(lambda: not queue.active() or self.blockers(queue) == ['transcripts'], what='the blocker')
        self.run_to_idle(queue)
        self.assertEqual(self.blockers(queue), [])

    def next_program(self):
        """The program has ended, and the next one reads the folder."""
        self.finished.clear()
        self.store = store.TranscriptStore(os.path.join(self.tmp, 'transcripts'))

    def goes_on(self, tids):
        self.assertEqual([self.status(tid) for tid in tids], ['interrupted'] * len(tids))
        later = self.make_queue()
        later.go_on_from_before()
        self.assertEqual([later.current_id(), *later.queued_ids()], tids)
        self.run_to_idle(later)
        self.assertEqual(self.finished, [(tid, 'done') for tid in tids])

    def test_the_files_go_on_after_it_in_their_order(self):
        """An end that asks the queue nothing: an update, the end of a Windows session, a crash."""
        queue, tids = self.waiting('no_model', 'a.mp4', 'b.mp4')
        self.next_program()
        self.goes_on(tids)
        # once: what the user stops after that stays stopped
        again = self.make_queue()
        again.go_on_from_before()
        self.assertFalse(again.active())

    def test_they_go_on_after_the_program_was_exited(self):
        """#495: Exit and restart stop the queue, which writes the files as interrupted."""
        queue, tids = self.waiting('no_model', 'a.mp4', 'b.mp4')
        queue.cancel_all()
        wait_until(lambda: not queue.active(), what='the queue to stop')
        self.next_program()
        self.goes_on(tids)

    def test_one_added_while_the_others_wait_goes_on_too(self):
        queue, tids = self.waiting('no_model', 'a.mp4')
        tids += queue.add([self.source('b.mp4')])
        self.next_program()
        self.goes_on(tids)

    def test_one_that_was_no_longer_waiting_does_not_go_on(self):
        """The engine came, the text was being made, and then the program ended."""
        blocker = Blocker(at=1)
        self.addCleanup(blocker.release.set)
        self.engine = None
        queue = self.make_queue(engine=lambda: self.engine, unavailable=lambda: 'no_model',
                                transcribe=support.FakeTranscribe(blocker))
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(lambda: 'no_model' in self.notices, what='the pause notice')
        self.engine = 'model-a'
        wait_until(blocker.reached.is_set, what='the second sentence')
        # the job says from its own thread that the engine is back
        wait_until(lambda: not self.store.head(tid).goes_on, what='the note to go')
        blocker.release.set()
        self.run_to_idle(queue)

    def test_one_that_the_user_cancels_does_not_go_on(self):
        queue, (tid,) = self.waiting('no_model', 'a.mp4')
        queue.cancel(tid)
        wait_until(lambda: not queue.active(), what='the queue to stop')
        self.next_program()
        later = self.make_queue()
        later.go_on_from_before()
        self.assertEqual((later.active(), self.status(tid)), (False, 'cancelled'))

    def test_a_file_whose_source_has_gone_is_not_asked_for_again(self):
        queue, (tid,) = self.waiting('no_model', 'a.mp4')
        self.next_program()
        source = self.store.load(tid).source_path
        os.rename(source, source + '.away')
        later = self.make_queue()
        later.go_on_from_before()
        self.assertEqual((later.active(), self.status(tid)), (False, 'interrupted'))
        os.rename(source + '.away', source)
        later.go_on_from_before()
        self.assertFalse(later.active())

    def test_a_file_that_is_being_transcribed_is_not_started_again_by_itself(self):
        blocker = Blocker(at=1)
        self.addCleanup(blocker.release.set)
        queue = self.make_queue(transcribe=support.FakeTranscribe(blocker))
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(blocker.reached.is_set, what='the second sentence')
        self.assertFalse(self.store.head(tid).goes_on)
        blocker.release.set()
        self.run_to_idle(queue)


class Stopping(QueueCase):
    def test_cancel_running_keeps_the_cues_and_marks_cancelled(self):
        blocker = Blocker(at=1)
        self.addCleanup(blocker.release.set)
        queue = self.make_queue(transcribe=support.FakeTranscribe(blocker))
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(blocker.reached.is_set, what='the second sentence')
        self.assertTrue(queue.cancel(tid))
        blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'cancelled')])
        self.assertEqual(self.status(tid), 'cancelled')
        self.assertEqual([c.recognized for c in self.store.load(tid).cues], ['句0', '句1'])

    def test_cancel_queued_file_never_runs(self):
        blocker = Blocker(at=0)
        self.addCleanup(blocker.release.set)
        fake = support.FakeTranscribe(blocker)
        queue = self.make_queue(transcribe=fake)
        first, second = queue.add([self.source('a.mp4'), self.source('b.mp4')])
        wait_until(blocker.reached.is_set, what='the first sentence')
        self.assertTrue(queue.cancel(second))
        self.assertEqual(self.status(second), 'cancelled')
        self.assertFalse(queue.cancel('nothing'))
        blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(sorted(self.finished), sorted([(first, 'done'), (second, 'cancelled')]))
        self.assertEqual(len(fake.calls), 3, 'only the first file was transcribed')

    def test_cancel_all_interrupts_and_resume_continues_after_the_last_sentence(self):
        blocker = Blocker(at=1)
        self.addCleanup(blocker.release.set)
        fake = support.FakeTranscribe(blocker)
        queue = self.make_queue(transcribe=fake)
        first, second = queue.add([self.source('a.mp4'), self.source('b.mp4')])
        wait_until(blocker.reached.is_set, what='the second sentence')
        queue.cancel_all()
        self.assertEqual(self.status(second), 'interrupted')     # it never started
        blocker.release.set()
        self.run_to_idle(queue)
        interrupted = self.store.load(first)
        self.assertEqual(interrupted.status, 'interrupted')
        self.assertEqual([c.recognized for c in interrupted.cues], ['句0', '句1'])
        self.assertGreater(interrupted.processed_s, 0)
        calls_before = len(fake.calls)

        self.assertTrue(queue.resume(first))
        self.assertEqual(self.status(first), 'running')
        self.run_to_idle(queue)
        resumed = self.store.load(first)
        self.assertEqual(resumed.status, 'done')
        # one more sentence, not three: the resumed job skipped what was finished
        self.assertEqual(len(fake.calls) - calls_before, 1)
        self.assertEqual([c.recognized for c in resumed.cues], ['句0', '句1', '句2'])
        self.assertNoViolations()

    def interrupted(self, queue, blocker, name):
        """The id of a transcript with two of its three sentences, whose source is `name`."""
        (tid,) = queue.add([self.source(name)])
        wait_until(blocker.reached.is_set, what='the second sentence')
        queue.cancel_all()
        blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual((self.status(tid), len(self.store.load(tid).cues)), ('interrupted', 2))
        return tid

    def test_another_file_of_the_same_name_is_not_joined_to_the_text(self):          # #359
        def another_size(path):
            with open(path, 'ab') as f:
                f.write(b'more')

        def another_time(path):         # a recorder that always writes files of one size
            os.utime(path, (1.0, 1.0))
        for name, change in (('size.mp4', another_size), ('time.mp4', another_time), ('gone.mp4', os.remove)):
            with self.subTest(name):
                blocker = Blocker(at=1)
                self.addCleanup(blocker.release.set)
                fake = support.FakeTranscribe(blocker)
                queue = self.make_queue(transcribe=fake)
                tid = self.interrupted(queue, blocker, name)
                calls = len(fake.calls)
                change(self.store.load(tid).source_path)
                self.assertFalse(queue.resume(tid))
                self.assertEqual((self.status(tid), len(fake.calls), queue.active()),
                                 ('interrupted', calls, False))

    def test_a_file_that_changed_while_it_waited_is_not_joined_either(self):         # #359
        blocker = Blocker(at=1)
        self.addCleanup(blocker.release.set)
        queue = self.make_queue(transcribe=support.FakeTranscribe(blocker))
        tid = self.interrupted(queue, blocker, 'a.mp4')
        runner = StubRunner()
        self.addCleanup(runner.release.set)
        real, queue._runner = queue._runner, runner
        (first,) = queue.add([self.source('first.mp4')])
        wait_until(runner.started.is_set, what='the file before it')
        self.assertTrue(queue.resume(tid))
        (after,) = queue.add([self.source('after.mp4')])
        os.utime(self.store.load(tid).source_path, (1.0, 1.0))
        queue._runner = real
        runner.release.set()
        self.run_to_idle(queue)
        changed = self.store.load(tid)
        self.assertEqual((changed.status, changed.error, len(changed.cues)),
                         ('interrupted', 'source_changed', 2))
        self.assertIn((tid, 'interrupted'), self.finished)
        self.assertEqual((self.status(first), self.status(after)), ('done', 'done'), 'the queue goes on')

    def test_only_an_interrupted_transcript_can_be_resumed(self):
        queue = self.make_queue()
        (tid,) = queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        self.assertFalse(queue.resume(tid))
        self.assertFalse(queue.resume('not-there'))


class StubRunner:
    """A job that does nothing by itself: the test emits its events from the GUI thread."""

    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.events = None

    def __call__(self, source_path, *, events, **kwargs):
        self.events = events
        self.started.set()
        self.release.wait(30)
        events.finished.emit('done', None)


class Events(QueueCase):
    def stub_queue(self, **over):
        runner = StubRunner()
        self.addCleanup(runner.release.set)
        return self.make_queue(runner=runner, **over), runner

    def test_edit_during_running_job_survives(self):
        queue, runner = self.stub_queue()
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(runner.started.is_set, what='the job')
        runner.events.cues.emit([TranscriptCue(0.0, 1.0, '甲')], 1.0)
        self.store.set_edit(tid, 0, '甲 (edited)')
        runner.events.cues.emit([TranscriptCue(1.0, 2.0, '乙')], 2.0)
        runner.release.set()
        self.run_to_idle(queue)
        cues = self.store.load(tid).cues
        self.assertEqual([(c.recognized, c.edited) for c in cues],
                         [('甲', '甲 (edited)'), ('乙', None)])
        fresh = store.TranscriptStore(self.store.root)             # and it is on disk
        self.assertEqual([c.text for c in fresh.load(tid).cues], ['甲 (edited)', '乙'])

    def test_remaining_time_comes_from_the_last_minute(self):
        clock = FakeClock()
        queue, runner = self.stub_queue(monotonic=clock)
        queue.add([self.source('a.mp4')])
        wait_until(runner.started.is_set, what='the job')
        events = runner.events
        events.phase.emit('decoding')
        events.progress.emit(5.0, 1000.0)
        self.assertEqual(queue.phase(), 'decoding')
        self.assertIsNone(queue.remaining_s())
        events.phase.emit('transcribing')
        events.progress.emit(0.0, 1000.0)
        self.assertIsNone(queue.remaining_s(), 'one sample is no rate')
        clock.now = 100.0
        events.progress.emit(100.0, 1000.0)                 # 1 audio second per second
        self.assertAlmostEqual(queue.remaining_s(), 900.0)
        clock.now = 130.0
        events.progress.emit(400.0, 1000.0)                 # the last minute: 300 s in 30 s
        self.assertAlmostEqual(queue.remaining_s(), 60.0)
        runner.release.set()
        self.run_to_idle(queue)
        self.assertIsNone(queue.remaining_s())

    def test_progress_is_forwarded_with_the_transcript_id(self):
        queue, runner = self.stub_queue()
        seen = []
        queue.jobProgress.connect(lambda tid, done, total: seen.append((tid, done, total)))
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(runner.started.is_set, what='the job')
        runner.events.progress.emit(3.0, 12.0)
        self.assertEqual(seen, [(tid, 3.0, 12.0)])
        runner.release.set()
        self.run_to_idle(queue)

    def test_unreadable_path_is_skipped(self):
        queue, _runner = self.stub_queue()
        self.assertEqual(queue.add([os.path.join(self.tmp, 'gone.mp4')]), [])
        self.assertFalse(queue.active())


class ALateReport(QueueCase):
    def test_a_job_that_reports_after_its_end_does_not_touch_the_next_one(self):
        # the bug net of the thread (`_thread_main`) reports a runner that raises after it has
        # already finished; by then the next file may be running (#134: the job's events are not
        # deleted any more, so they are silenced)
        second, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        ended = threading.Event()

        def runner(source_path, *, events, **_kwargs):
            if source_path.endswith('a.mp4'):
                events.finished.emit('done', None)
                second.wait(30)
                events.cues.emit([TranscriptCue(0.0, 1.0, 'late')], 1.0)
                events.finished.emit('failed', 'late')
                ended.set()
            else:
                second.set()
                release.wait(30)
                events.finished.emit('done', None)

        queue = self.make_queue(runner=runner)
        a, b = queue.add([self.source('a.mp4'), self.source('b.mp4')])
        wait_until(ended.is_set, what='the late report')
        for _ in range(5):
            QCoreApplication.processEvents()
        self.assertEqual(self.finished, [(a, 'done')])
        self.assertEqual((queue.current_id(), self.status(b)), (b, 'running'))
        self.assertEqual(self.store.load(b).cues, [])
        release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(a, 'done'), (b, 'done')])


class LowPriority(QueueCase):
    """#79: the job's flag, and the lowering of the worker thread from inside the thread."""

    def run_stub(self, **over):
        seen = {}

        def runner(source_path, *, events, **kwargs):
            seen['kwargs'] = kwargs
            seen['thread'] = threading.current_thread().name
            events.finished.emit('done', None)

        queue = self.make_queue(runner=runner, **over)
        queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        return seen

    def lowered_from(self, **over):
        calls = []
        with mock.patch.object(tqueue.priority, 'lower_current_thread',
                               side_effect=lambda: calls.append(threading.current_thread().name)):
            seen = self.run_stub(**over)
        return seen, calls

    def test_on_by_default(self):
        seen, calls = self.lowered_from()
        self.assertIs(seen['kwargs']['low_priority'], True)
        self.assertEqual(calls, ['transcript-job'])
        self.assertEqual(seen['thread'], 'transcript-job')

    def test_the_setting_is_asked_when_a_job_starts(self):
        answers = iter([False, True])
        calls = []
        with mock.patch.object(tqueue.priority, 'lower_current_thread',
                               side_effect=lambda: calls.append(1)):
            queue = self.make_queue(low_priority=lambda: next(answers), runner=lambda *a, **k: k[
                'events'].finished.emit('done', None))
            queue.add([self.source('a.mp4')])
            self.run_to_idle(queue)
            self.assertEqual(calls, [])
            queue.add([self.source('b.mp4')])
            self.run_to_idle(queue)
        self.assertEqual(calls, [1])

    def test_off_leaves_the_thread_and_the_children_alone(self):
        seen, calls = self.lowered_from(low_priority=lambda: False)
        self.assertIs(seen['kwargs']['low_priority'], False)
        self.assertEqual(calls, [])

    def test_a_refused_nice_does_not_fail_the_job(self):
        with mock.patch.object(tqueue.priority.os, 'setpriority',
                               side_effect=PermissionError('no'), create=True), \
                mock.patch.object(tqueue.priority.sys, 'platform', 'linux'):
            seen = self.run_stub()
        self.assertIn('kwargs', seen)
        self.assertEqual([s for _t, s in self.finished], ['done'])


class Recordings(QueueCase):
    """#216: a transcript of kind recording, whose sound is in its own folder."""

    def recording(self, status='recording', pcm=None):
        tid = self.store.create_recording('Program 1', 'ggml-small.bin', 'whisper.cpp').id
        writer = session_audio.SessionWriter(
            os.path.join(self.store.folder(tid), 'audio.wav'), RATE, 1, max_s=3600)
        self.assertIsNone(writer.append(self.pcm if pcm is None else pcm))
        writer.close()
        self.store.set_audio(tid, 'audio.wav', writer.seconds)
        self.store.set_status(tid, status)
        return tid

    def test_one_that_waits_for_a_model_goes_on_after_the_program_was_exited(self):
        """#495: stopped in the ordinary way, its text never begun for want of a model."""
        queue = self.make_queue(engine=lambda: None, unavailable=lambda: 'no_model')
        tid = self.recording()
        self.assertTrue(queue.add_recording(tid))
        wait_until(lambda: 'no_model' in self.notices, what='the pause notice')
        queue.cancel_all()
        wait_until(lambda: not queue.active(), what='the queue to stop')
        self.store = store.TranscriptStore(os.path.join(self.tmp, 'transcripts'))
        self.assertEqual(recording_files.recover(self.store), [tid])     # (as main.py does first)
        later = self.make_queue()
        later.go_on_from_before()
        self.assertEqual(later.current_id(), tid)
        self.run_to_idle(later)
        self.assertEqual(self.status(tid), 'done')

    def test_one_that_was_cut_off_stays_interrupted(self):
        """The program died while it was recorded: nobody stopped it and nothing waited."""
        tid = self.recording()
        self.store = store.TranscriptStore(os.path.join(self.tmp, 'transcripts'))
        recording_files.recover(self.store)
        later = self.make_queue()
        later.go_on_from_before()
        self.assertEqual((later.active(), self.status(tid)), (False, 'interrupted'))

    def test_a_recording_that_ended_is_transcribed_as_a_file_is_and_then_kept(self):
        keeper = support.FakeKeeper(self.store)
        queue = self.make_queue(keeper=keeper)
        tid = self.recording()
        self.assertTrue(queue.add_recording(tid))
        self.assertEqual((queue.current_id(), self.status(tid)), (tid, 'running'))
        self.assertEqual(keeper.kept, [])
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'done')])
        self.assertEqual(len(self.store.load(tid).cues), 3)
        self.assertEqual(self.store.load(tid).duration_s, self.total_s)
        self.assertEqual(keeper.kept, [(tid, 'done')])
        self.assertNoViolations()

    def test_only_its_own_wav_is_read_without_ffmpeg(self):
        seen = []

        def runner(path, *, events, **kwargs):
            seen.append((os.path.basename(path), kwargs.get('recording')))
            events.finished.emit('done', None)
        queue = self.make_queue(runner=runner)
        wav, flac = self.recording(), self.recording()
        self.store.set_audio(flac, 'audio.flac', 1.0)
        os.rename(os.path.join(self.store.folder(flac), 'audio.wav'), self.store.load(flac).source_path)
        self.assertTrue(queue.add_recording(wav))
        self.assertTrue(queue.add_recording(flac))
        queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        self.assertEqual(seen, [('audio.wav', True), ('audio.flac', None), ('a.mp4', None)])

    def test_it_waits_behind_a_file_that_is_running(self):
        blocker = Blocker(at=0)
        self.addCleanup(blocker.release.set)
        queue = self.make_queue(transcribe=support.FakeTranscribe(blocker))
        (first,) = queue.add([self.source('a.mp4')])
        tid = self.recording()
        self.assertTrue(queue.add_recording(tid))
        self.assertEqual((queue.queued_ids(), self.status(tid)), ([tid], 'queued'))
        blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(first, 'done'), (tid, 'done')])

    def test_what_is_no_waiting_recording_is_refused(self):
        queue = self.make_queue()
        (file_tid,) = queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        self.store.set_status(file_tid, 'interrupted')
        self.assertFalse(queue.add_recording(file_tid), 'a file')
        self.assertFalse(queue.add_recording('not-there'))
        self.assertFalse(queue.add_recording(self.recording(status='done')))
        self.assertEqual(queue.queued_ids(), [])
        tid = self.recording()
        self.assertTrue(queue.add_recording(tid))
        self.assertFalse(queue.add_recording(tid), 'twice')
        self.run_to_idle(queue)

    def test_resume_continues_a_recording_after_its_last_sentence(self):
        blocker = Blocker(at=1)
        self.addCleanup(blocker.release.set)
        fake = support.FakeTranscribe(blocker)
        keeper = support.FakeKeeper(self.store)
        queue = self.make_queue(transcribe=fake, keeper=keeper)
        tid = self.recording()
        queue.add_recording(tid)
        wait_until(blocker.reached.is_set, what='the second sentence')
        queue.cancel_all()
        blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.status(tid), 'interrupted')
        self.assertEqual(keeper.kept, [], 'the rest of the text still needs the WAV')
        self.assertTrue(queue.resume(tid))
        self.run_to_idle(queue)
        self.assertEqual([c.recognized for c in self.store.load(tid).cues], ['句0', '句1', '句2'])
        self.assertEqual(keeper.kept, [(tid, 'done')])

    def test_a_recording_without_sound_is_not_resumed(self):
        queue = self.make_queue()
        gone = self.recording(status='interrupted')
        os.remove(self.store.load(gone).source_path)
        never = self.store.create_recording('Program 1', 'm', 'b').id
        self.store.set_status(never, 'interrupted')
        deleted = self.recording(status='interrupted')      # a deletion that has not ended (#216)
        held = self.store.load(deleted)     # never saved: it is there as long as somebody has it
        held.audio_removed = True
        for tid in (gone, never, deleted):
            self.assertFalse(queue.resume(tid))
            self.assertFalse(queue.add_recording(tid))
            self.assertEqual(self.status(tid), 'interrupted')
        self.assertFalse(queue.active())

    def test_the_sound_of_one_that_is_cancelled_while_it_waits_is_kept(self):
        blocker = Blocker(at=0)
        self.addCleanup(blocker.release.set)
        keeper = support.FakeKeeper(self.store)
        queue = self.make_queue(transcribe=support.FakeTranscribe(blocker), keeper=keeper)
        queue.add([self.source('a.mp4'), self.source('b.mp4')])
        tid = self.recording()
        queue.add_recording(tid)
        for waiting in queue.queued_ids():
            queue.cancel(waiting)
        self.assertEqual(keeper.kept, [(tid, 'cancelled')])
        blocker.release.set()
        self.run_to_idle(queue)

    def test_the_sound_of_a_cancelled_or_failed_one_is_kept_and_a_file_never(self):
        keeper = support.FakeKeeper(self.store)
        ends = iter(['failed', 'cancelled', 'done'])

        def runner(_path, *, events, **_kwargs):
            events.finished.emit(next(ends), None)
        queue = self.make_queue(runner=runner, keeper=keeper)
        tids = [self.recording(), self.recording()]
        for tid in tids:
            queue.add_recording(tid)
        queue.add([self.source('a.mp4')])
        self.run_to_idle(queue)
        self.assertEqual([s for _t, s in self.finished], ['failed', 'cancelled', 'done'])
        self.assertEqual(keeper.kept, list(zip(tids, ['failed', 'cancelled'])))


LOST_IN_0_3 = ('WhisperCppError: whisper-server failed again after a restart: Remote end closed '
               'connection without response')


class FailedOnTheWay(QueueCase):
    """#271: a transcript that lost its engine is continued after its last sentence."""

    recording = Recordings.recording

    def setUp(self):
        super().setUp()
        self.pcm = support.tone_pcm(bursts=(1.0, 1.2, 1.4, 1.6, 1.8))
        self.ffmpeg = support.FakeFfmpegDir(self.tmp).make(self.pcm, duration_s=len(self.pcm) / 2 / RATE)
        self.fail_at = {2}
        self.fake = support.FakeTranscribe(self.answer)

    def answer(self, index, _audio):
        if index in self.fail_at:       # the backend has restarted the server once by then
            raise whispercpp_backend.ServerLost('whisper-server failed again after a restart: gone')
        return [TimedText(0.2, 0.9, f'句{index}')]

    def lose_engine(self, queue, tid):
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'failed')])
        transcript = self.store.load(tid)
        self.assertEqual([c.recognized for c in transcript.cues], ['句0', '句1'])
        self.assertEqual(transcript.error, failure.ENGINE_LOST)

    def go_on(self, queue, tid):
        self.store.set_edit(tid, 0, 'mine')
        self.store.set_draft(tid, 1, 'half')
        first = [(c.start, c.end) for c in self.store.load(tid).cues]
        self.assertTrue(queue.resume(tid))
        self.run_to_idle(queue)
        transcript = self.store.load(tid)
        self.assertEqual((transcript.status, transcript.error), ('done', None))
        self.assertEqual([c.text for c in transcript.cues], ['mine', '句1', '句3', '句4', '句5'])
        self.assertEqual([c.recognized for c in transcript.cues][:2], ['句0', '句1'])
        self.assertEqual(transcript.drafts, {1: 'half'})
        self.assertEqual([(c.start, c.end) for c in transcript.cues][:2], first)
        lengths = [n / RATE for n, _model, _context in self.fake.calls]
        for got, burst in zip(lengths, (1.0, 1.2, 1.4, 1.4, 1.6, 1.8), strict=True):
            self.assertAlmostEqual(got, burst + 0.4, delta=0.1)     # each sentence once, the third twice

    def test_a_file(self):
        queue = self.make_queue(transcribe=self.fake)
        (tid,) = queue.add([self.source('a.mp4')])
        self.lose_engine(queue, tid)
        self.go_on(queue, tid)
        self.assertNoViolations()

    def test_a_file_after_the_next_start(self):
        queue = self.make_queue(transcribe=self.fake)
        (tid,) = queue.add([self.source('a.mp4')])
        self.lose_engine(queue, tid)
        self.store = store.TranscriptStore(self.store.root)
        self.go_on(self.make_queue(transcribe=self.fake), tid)

    def test_a_recording_that_is_a_flac_by_then(self):
        for live in (False, True):
            for restart in (False, True):
                with self.subTest(live=live, restart=restart):
                    del self.finished[:]
                    self.fake = support.FakeTranscribe(self.answer)
                    keeper = recording_files.FlacKeeper(self.store)
                    self.addCleanup(keeper.stop)
                    queue = self.make_queue(transcribe=self.fake, keeper=None if restart else keeper)
                    tid = self.recording()
                    queue.add_recording(tid)
                    self.lose_engine(queue, tid)
                    if live:            # the live job cannot read a FLAC: the rest is made as a file
                        self.store.mark_live_text(tid)
                    if restart:         # it ended before the conversion: the next start does it
                        self.assertEqual(self.store.load(tid).audio, 'audio.wav')
                        self.store = store.TranscriptStore(self.store.root)
                        self.assertEqual(recording_files.recover(self.store), [])
                        self.assertEqual(recording_files.unkept(self.store), [tid])
                        keeper = recording_files.FlacKeeper(self.store)
                        self.addCleanup(keeper.stop)
                        keeper.keep(tid)
                        queue = self.make_queue(transcribe=self.fake, keeper=keeper)
                    wait_until(lambda: self.store.load(tid).audio == 'audio.flac', what='the FLAC')
                    self.go_on(queue, tid)
                    self.assertEqual(self.store.load(tid).audio, 'audio.flac')
                    self.store.delete([tid])

    def test_a_conversion_in_progress_is_given_up_first(self):
        """Or the WAV goes while the job reads it."""
        order = []
        keeper = support.FakeKeeper(self.store)
        keeper.release = lambda tid: order.append((tid, self.status(tid)))
        queue = self.make_queue(transcribe=self.fake, keeper=keeper)
        tid = self.recording()
        queue.add_recording(tid)
        self.lose_engine(queue, tid)
        del order[:]
        self.go_on(queue, tid)
        self.assertEqual(order, [(tid, 'failed')])

    def test_live_text_goes_on_as_live_text(self):
        """The live job on the closed file fails, and there is no keeper: still a WAV."""
        t = np.arange(12 * RATE) / RATE
        sound = np.random.default_rng(1).normal(0, 4000, len(t)) * np.abs(np.sin(4 * np.pi * t))
        for second in range(2, 12, 3):
            sound[second * RATE:(second + 1) * RATE] = 0
        tid = self.recording(status='interrupted', pcm=sound.clip(-32000, 32000).astype('<i2').tobytes())
        self.store.mark_live_text(tid)

        def runner(*_args, **_kwargs):
            raise AssertionError('not cut again as a file')
        queue = self.make_queue(transcribe=self.fake, runner=runner)
        self.assertTrue(queue.resume(tid))
        self.lose_engine(queue, tid)
        self.assertTrue(queue.resume(tid))
        self.run_to_idle(queue)
        self.assertEqual([c.text for c in self.store.load(tid).cues], ['句0', '句1', '句3', '句4'])

    def test_which_errors_can_be_continued(self):
        queue = self.make_queue()
        yes = [failure.ENGINE_LOST, LOST_IN_0_3,
               'WhisperCppError: whisper-server died and could not be restarted: no memory',
               'WhisperCppError: whisper-server answered HTTP 500 (failed to process audio)',
               'RuntimeError: CUDA out of memory', 'MemoryError: ']
        no = ['no_audio: the file has no audio stream', 'no_audio', 'bad_file',
              'decode_failed: Invalid data found when processing input', 'no_ffmpeg: not found',
              'WhisperCppError: whisper-server answered HTTP 400 (bad request)',
              'TypeError: a fault of the program', 'capture_failed', '', None]
        for error, expected in [(e, True) for e in yes] + [(e, False) for e in no]:
            with self.subTest(error=error):
                tid = self.store.create(self.source('a.mp4'), 60.0, 'm', 'b').id
                self.store.append_cues(tid, [TranscriptCue(0.0, 1.0, 'x')], 1.0)
                self.store.set_status(tid, 'failed', error)
                self.assertEqual(failure.can_continue(self.store, self.store.load(tid)), expected)
                if not expected:
                    self.assertFalse(queue.resume(tid))
                    self.assertEqual(self.status(tid), 'failed')

    def test_what_has_no_source_or_nothing_left_is_refused(self):
        def failed(processed_s, **over):
            tid = self.store.create(self.source('a.mp4'), 60.0, 'm', 'b').id
            self.store.append_cues(tid, [TranscriptCue(0.0, 1.0, 'x')], processed_s)
            self.store.set_status(tid, over.get('status', 'failed'), failure.ENGINE_LOST)
            return self.store.load(tid)
        self.assertTrue(failure.can_continue(self.store, failed(1.0)), 'the control')
        self.assertFalse(failure.can_continue(self.store, failed(60.0)))
        for status in ('done', 'cancelled', 'running', 'queued'):
            self.assertFalse(failure.can_continue(self.store, failed(1.0, status=status)), status)
        gone = failed(1.0)
        os.remove(gone.source_path)
        self.assertFalse(failure.can_continue(self.store, gone))
        deleted = self.store.load(self.recording())
        self.store.set_status(deleted.id, 'failed', failure.ENGINE_LOST)
        self.assertTrue(failure.can_continue(self.store, deleted), 'the control')
        deleted.audio_removed = True
        self.assertFalse(failure.can_continue(self.store, deleted))

    def test_the_log_has_the_detail_and_no_text_or_path(self):
        lines, err = [], io.StringIO()

        def lost(*_args, **_kwargs):
            try:
                raise ConnectionError(f'機密 {self.tmp}')
            except ConnectionError as e:
                raise whispercpp_backend.ServerLost(f'failed again: {e}') from e
        with mock.patch('whispernib.utils.ConfigManager.console_print', lines.append), \
                contextlib.redirect_stderr(err):
            queue = self.make_queue(transcribe=lost)
            queue.add([self.source('a.mp4')])
            self.run_to_idle(queue)
        said = [line for line in lines if 'ServerLost' in line]
        self.assertEqual(len(said), 1, lines)
        self.assertIn('ConnectionError', said[0])
        self.assertIn('test_transcript_queue.py:', said[0])
        for secret in ('機密', self.tmp):
            self.assertNotIn(secret, ''.join(lines) + err.getvalue())


class SoundThatCannotBeRead(QueueCase):
    def test_the_log_names_the_code_and_no_path(self):          # #271: the detail stays in the store
        lines = []
        with mock.patch('whispernib.utils.ConfigManager.console_print', lines.append):
            queue = self.make_queue()
            (tid,) = queue.add([self.source('CORRUPT.mp4')])
            self.run_to_idle(queue)
        self.assertTrue(self.store.load(tid).error.startswith('decode_failed: '))
        self.assertIn('transcripts: the sound could not be read: decode_failed', lines)     # and no more
        self.assertNotIn('CORRUPT', ''.join(lines))


class Deleted(QueueCase):
    """The store no longer has a transcript that the queue holds: its job is over, and the next one
    starts."""

    recording = Recordings.recording

    def setUp(self):
        super().setUp()
        self.blocker = Blocker(at=0)
        self.addCleanup(self.blocker.release.set)
        self.fake = support.FakeTranscribe(self.blocker)
        self.keeper = support.FakeKeeper(self.store)
        self.changes = []

    def deleting_queue(self, **over):
        kwargs = dict(transcribe=self.fake, keeper=self.keeper)
        kwargs.update(over)
        queue = self.make_queue(**kwargs)
        queue.queueChanged.connect(lambda: self.changes.append(queue.current_id()))
        return queue

    def live_recording(self):
        """One that the live job continues. Its loudness moves: a steady tone is background there."""
        t = np.arange(3 * RATE) / RATE
        sound = np.random.default_rng(1).normal(0, 4000, len(t)) * np.abs(np.sin(4 * np.pi * t))
        sound[2 * RATE:] = 0
        tid = self.recording(status='interrupted', pcm=sound.clip(-32000, 32000).astype('<i2').tobytes())
        self.store.mark_live_text(tid)
        return tid

    def delete_while_running(self, queue, tid):
        (after,) = queue.add([self.source('after.mp4')])
        self.assertEqual((queue.current_id(), queue.queued_ids()), (tid, [after]))
        wait_until(self.blocker.reached.is_set, what='the first sentence')
        self.assertEqual(self.store.delete([tid]), [])
        del self.changes[:]
        self.blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'cancelled'), (after, 'done')])
        self.assertIn(after, self.changes)
        self.assertEqual(len(self.store.load(after).cues), 3)
        self.assertEqual([t.id for t in self.store.list()], [after])
        self.assertFalse(os.path.exists(self.store.folder(tid)), 'nothing of it was written')
        self.assertEqual(self.keeper.kept, [])

    def test_a_file_while_it_runs(self):
        queue = self.deleting_queue()
        (tid,) = queue.add([self.source('a.mp4')])
        self.delete_while_running(queue, tid)
        self.assertEqual(len(self.fake.calls), 1 + 3, 'the deleted one sent nothing more')

    def test_a_recording_while_it_runs(self):
        queue = self.deleting_queue()
        tid = self.recording()
        queue.add_recording(tid)
        self.delete_while_running(queue, tid)

    def test_a_recording_that_the_live_job_continues(self):
        runs = []

        def runner(path, **kwargs):
            runs.append(path)
            job.run_job(path, **kwargs)
        queue = self.deleting_queue(runner=runner)
        tid = self.live_recording()
        self.assertTrue(queue.resume(tid))
        self.delete_while_running(queue, tid)
        self.assertEqual([os.path.basename(p) for p in runs], ['after.mp4'], 'the control')

    def test_while_it_waits_for_the_engine(self):
        """Nothing is reported then: the deletion itself has to end the job."""
        queue = self.deleting_queue(engine=lambda: None, unavailable=lambda: 'api')
        tid, after = queue.add([self.source('a.mp4'), self.source('after.mp4')])
        wait_until(lambda: 'api' in self.notices, what='the notice')
        self.store.delete([tid])
        wait_until(lambda: queue.current_id() == after, what='the next job')
        self.assertEqual(self.finished, [(tid, 'cancelled')])
        queue.cancel_all()
        self.run_to_idle(queue)

    def test_every_report_of_a_deleted_one(self):
        """Reports that were on their way when it was deleted."""
        runner = StubRunner()
        self.addCleanup(runner.release.set)
        queue = self.deleting_queue(runner=runner)
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(runner.started.is_set, what='the job')
        seen = []
        queue.jobProgress.connect(lambda *args: seen.append(args))
        self.store.delete([tid])
        queue._on_phase('decoding')
        queue._on_progress(1.0, 9.0)
        queue._on_cues([TranscriptCue(0.0, 1.0, 'late')], 1.0)
        queue._on_live(('sentence', ([TranscriptCue(0.0, 1.0, 'late')], 1.0, (0.0, 1.0))))
        queue._on_live(('reviewed', ({0: 'late'}, 1.0)))
        self.assertEqual(seen, [])
        self.assertFalse(os.path.exists(self.store.folder(tid)))
        runner.release.set()            # it reports DONE
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'cancelled')])

    def test_while_they_wait(self):
        queue = self.deleting_queue()
        running, *waiting = queue.add([self.source(f'{n}.mp4') for n in 'abcd'])
        recording = self.recording()
        queue.add_recording(recording)
        wait_until(self.blocker.reached.is_set, what='the first sentence')
        first, last = waiting[0], waiting[2]
        del self.changes[:]
        self.store.delete([first, last, recording])
        self.assertEqual(queue.queued_ids(), [waiting[1]])
        self.assertEqual(self.finished, [(t, 'cancelled') for t in (first, last, recording)])
        self.assertEqual(self.changes, [running])
        self.assertFalse(queue.cancel(first))
        self.blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished[3:], [(running, 'done'), (waiting[1], 'done')])
        self.assertEqual(self.keeper.kept, [])

    def test_the_exit_after_a_deletion(self):
        queue = self.deleting_queue()
        running, gone, waits = queue.add([self.source(f'{n}.mp4') for n in 'abc'])
        wait_until(self.blocker.reached.is_set, what='the first sentence')
        self.store.delete([running, gone])
        queue.cancel_all()
        self.blocker.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(gone, 'cancelled'), (waits, 'interrupted'),
                                         (running, 'cancelled')])

    def test_another_failure_is_not_taken_for_a_deletion(self):
        runner = StubRunner()
        self.addCleanup(runner.release.set)
        queue = self.deleting_queue(runner=runner)
        (tid,) = queue.add([self.source('a.mp4')])
        wait_until(runner.started.is_set, what='the job')
        with mock.patch.object(self.store, 'append_cues', side_effect=KeyError('a fault')):
            with self.assertRaises(KeyError):
                queue._on_cues([], 1.0)
        with mock.patch.object(self.store, 'load', side_effect=OSError('not readable')):
            with self.assertRaises(OSError):
                queue._on_cues([], 1.0)
            self.store.listChanged.emit()
        self.assertFalse(queue._current.cancel.is_set())
        runner.release.set()
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'done')])


if __name__ == '__main__':
    unittest.main()
