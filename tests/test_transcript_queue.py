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
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter import engine_gate, gui_thread, transcription  # noqa: E402
from whisperwriter.transcription import TimedText  # noqa: E402
from whisperwriter.transcripts import job, session_audio, store  # noqa: E402
from whisperwriter.transcripts import queue as tqueue  # noqa: E402
from whisperwriter.transcripts.store import TranscriptCue  # noqa: E402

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
        self.store.load(deleted).audio_removed = True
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


if __name__ == '__main__':
    unittest.main()
