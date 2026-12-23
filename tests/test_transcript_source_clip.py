# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#118: the clip jobs of a `TranscriptSource` emit on a `_Relay` that is a child of the source, and
`TranscriptsView._close_review` deletes the source on EVERY transcript switch. That is safe, and
measured to be (2026-12-14, PySide6 6.12, Python 3.14, one CPU, tests/fixtures/clip_source_probe.py:
0 crashes in 10 runs of 1000 rounds with a Python decode and 10 of 300 with the fake FFmpeg),
only because the source creates its `QThreadPool` BEFORE its relay: Qt deletes the children of a
QObject in the order they were created, and `~QThreadPool` waits for every running job, so each
job has finished emitting while the relay is still alive. With the two lines swapped the same
probe died of SIGSEGV in 10 of 10 runs. These tests pin that order and replay the probe; the
`WorkerRelay` of #116 / #117 was not needed here. Qt's own words: "~QThreadPool(): Destroys the
QThreadPool. This function will block until all runnables have been completed"
(doc.qt.io/qt-6/qthreadpool.html); the sibling order is not in the docs (objecttrees.html says
only that a destructor "deletes each child"), so the swapped-order crash above is the evidence.

Run: QT_QPA_PLATFORM=offscreen python tests/test_transcript_source_clip.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import subprocess
import tempfile
import threading
import types
import unittest
import weakref
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.transcripts.store import TranscriptCue, TranscriptStore  # noqa: E402
from whisperwriter.ui import transcript_source as tsource  # noqa: E402
from whisperwriter.ui.transcript_source import TranscriptSource  # noqa: E402

# Rounds of build / start a clip job / delete in the probe, per mode. The FFmpeg mode starts a
# process per round, so it runs fewer.
PROBE_ROUNDS = {'loader': 1000, 'ffmpeg': 100}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        media_path = os.path.join(tmp.name, 'talk.mp4')
        with open(media_path, 'wb') as f:
            f.write(b'x' * 1000)
        self.store = TranscriptStore(root=os.path.join(tmp.name, 'transcripts'))
        self.record = self.store.create(media_path, 10.0, 'model.bin', 'whisper.cpp')
        self.store.append_cues(self.record.id, [TranscriptCue(1.0 + 3 * i, 2.5 + 3 * i, f'cue {i}')
                                                for i in range(3)], 0.0)

    def source(self, **kwargs):
        # the view is the parent of the source in the app
        self.parent = QObject()
        return TranscriptSource(self.store, self.record.id, parent=self.parent, **kwargs)


class DestructionOrder(Case):
    def test_the_pool_is_created_before_the_relay_so_it_is_deleted_first(self):
        source = self.source(clip_loader=lambda *a: b'')
        children = source.children()
        self.assertLess(children.index(source._pool), children.index(source._relay),
                        'the destructor of the pool must wait for the jobs while the relay '
                        'they emit on is still alive')
        self.assertIsInstance(source._pool, QThreadPool)


class ResultAfterTheSourceIsGone(Case):
    def test_a_clip_that_ends_after_the_source_was_deleted_is_dropped_without_error(self):
        started, release = threading.Event(), threading.Event()
        finished, errors, answers = threading.Event(), [], []

        def slow(path, start_s, duration_s):
            started.set()
            release.wait(5)
            return b'\0\0' * 100

        original = tsource._ClipJob.run

        def watched(job):
            try:
                original(job)
            except BaseException as error:
                errors.append(error)
            finally:
                finished.set()

        with mock.patch.object(tsource._ClipJob, 'run', watched):
            source = self.source(clip_loader=slow)
            source.load_audio('1', lambda key, data, message: answers.append(key))
            self.assertTrue(started.wait(5), 'the job is in the decode')
            # `_close_review`: the answer is still being decoded when the source goes away; the
            # pool's destructor waits for the job, which is let go from another thread
            threading.Timer(0.05, release.set).start()
            source.close()
            source.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertTrue(finished.is_set(), 'the job ended before the source was destroyed')
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(errors, [])
        self.assertEqual(answers, [], 'nothing is delivered to a source that is gone')


class AJobKeepsNothing(Case):
    """#268: PySide 6.12.1 now and then never lets go of a QRunnable that the pool has deleted (the
    job ran and was deleted before `QThreadPool.start` had handed it over to C++, so its reference
    is given back to nobody). That is a race of a few microseconds: 17 to 21 of 60 on a busy machine,
    0 of 400 on an idle one. So the test plays the worst case, which no speed changes: EVERY job
    stays for good. What the job refers to stays with it; that must not be the source or the panel."""
    OPENINGS = 20

    def opened(self, jobs, loader, load=1):
        """Open and close one review: (its source, its panel), weakly."""
        class Panel(QWidget):
            def ready(self, *answer):
                self.answer = answer

        panel = Panel()
        source = self.source(clip_loader=loader)
        original = tsource._ClipJob.__init__

        def kept(job, *args, **kwargs):
            original(job, *args, **kwargs)
            jobs.append(job)

        with mock.patch.object(tsource._ClipJob, '__init__', kept):
            for key in range(load):
                source.load_audio(str(key), lambda *answer: panel.ready(*answer))
        self.assertTrue(source.wait_for_clips())
        APP.processEvents()
        self.assertEqual(panel.answer[0], str(load - 1), 'control: the clip was answered')
        source.close()
        return weakref.ref(source), weakref.ref(panel)

    def left(self, loader, load=1):
        jobs, opened = [], []
        for _ in range(self.OPENINGS):
            opened.append(self.opened(jobs, loader, load))
            self.parent.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.parent = None
        gc.collect()
        self.assertEqual(len(jobs), self.OPENINGS * load, 'control: every job is still here')
        return [sum(ref() is not None for ref in refs) for refs in zip(*opened)]

    def test_a_job_that_stays_keeps_no_source_and_no_panel(self):
        self.assertEqual(self.left(lambda *a: b''), [0, 0])

    def test_nor_does_one_that_failed(self):
        def broken(*_a):
            raise tsource.media.MediaError('decode_failed', 'broken')
        self.assertEqual(self.left(broken), [0, 0])

    def test_nor_do_the_ones_the_user_has_left(self):
        self.assertEqual(self.left(lambda *a: b'', load=3), [0, 0])

    def test_a_running_job_reaches_no_source_and_no_panel(self):
        """pyside-pitfalls.md rule 3, while the job is in its decode: from the job, over everything
        it refers to, there is no way to the source or to the callback of the panel."""
        started, gate, jobs, reached = threading.Event(), threading.Event(), [], []

        def slow(*_a):
            started.set()
            gate.wait(20)
            return b''

        def answered(*_answer):
            pass

        original = tsource._ClipJob.__init__
        with mock.patch.object(tsource._ClipJob, '__init__',
                               lambda job, *args: (original(job, *args), jobs.append(job))[0]):
            source = self.source(clip_loader=slow)
            source.load_audio('1', answered)
        self.addCleanup(source.wait_for_clips)
        self.addCleanup(gate.set)
        self.assertTrue(started.wait(20), 'the job is in the decode')
        todo, seen = [vars(jobs[0])], set()
        while todo:
            obj = todo.pop()
            if id(obj) in seen or isinstance(obj, (type, types.ModuleType)):
                continue
            seen.add(id(obj))
            if obj is source or obj is answered:
                reached.append(obj)
            elif isinstance(obj, types.FunctionType):       # its closure, not its module's globals
                todo += obj.__closure__ or ()
            else:
                todo += gc.get_referents(obj)
        self.assertIn(id(source._relay), seen, 'control: the walk follows what the job holds')
        self.assertEqual(reached, [])

    def test_a_source_forgets_the_requests_that_are_over(self):
        gate = threading.Event()
        source = self.source(clip_loader=lambda *a: gate.wait(20) and b'')
        answers = []
        # Which of them decode depends on when the pool's threads get a CPU: a job that starts late
        # finds a newer request and is left. Two may decode at once, so their order says nothing.
        for number, key in enumerate('0120'):
            source.load_audio(key, lambda *answer, number=number: answers.append((number, answer[0])))
        self.assertEqual(len(source._answers), 4)
        gate.set()
        self.assertTrue(source.wait_for_clips())
        APP.processEvents()
        self.assertEqual(source._answers, {})
        self.assertIn((3, '0'), answers, 'the newest one is answered')


class Crash(Case):
    """A child process deletes the source while its clip job emits, many times on one CPU."""

    def run_probe(self, mode):
        probe = os.path.join(REPO, 'tests', 'fixtures', 'clip_source_probe.py')
        rounds = PROBE_ROUNDS[mode]
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', probe, REPO, mode,
                               str(rounds)],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn(f'survived {rounds}', done.stdout)

    def test_deleting_the_source_while_a_python_decode_is_running_never_crashes(self):
        self.run_probe('loader')

    def test_deleting_the_source_while_ffmpeg_decodes_never_crashes(self):
        self.run_probe('ffmpeg')


if __name__ == '__main__':
    unittest.main()
