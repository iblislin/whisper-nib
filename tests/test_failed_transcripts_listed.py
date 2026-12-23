# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A transcript that failed is listed on the 診斷 page's 「最近的錯誤」 (#271): one entry, in the words of
ui.failure_words, with the stored text and the traceback to copy, and no toast (the notification of
the finished job says it already).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_failed_transcripts_listed -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

import test_error_wiring as wiring  # noqa: E402
import test_live_session as live  # noqa: E402
import test_transcript_queue as tq  # noqa: E402
import transcript_job_support as support  # noqa: E402
from whisperwriter import error_log  # noqa: E402
from whisperwriter.transcripts import failure, live_session, recording_files  # noqa: E402
from whisperwriter.ui import error_list, failure_words, recent_errors  # noqa: E402

RATE = support.SAMPLE_RATE


def private_log(case):
    """An ErrorLog of this test, in place of the app's."""
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    log = error_log.ErrorLog(os.path.join(folder.name, 'errors.json'))
    patch = mock.patch.object(error_log, '_default', log)
    patch.start()
    case.addCleanup(patch.stop)
    return log


def engine_that_breaks(_index, _audio):
    raise RuntimeError('the engine broke')


class Listed:
    def assert_one_entry(self, tid):
        entry, = self.log.entries()
        self.assertEqual((entry['code'], entry['category']), ('transcript', 'transcribe'))
        self.assertEqual(entry['message'], self.store.load(tid).error)
        return entry


class FromTheQueue(Listed, tq.QueueCase):
    recording = tq.Recordings.recording

    def setUp(self):
        super().setUp()
        self.log = private_log(self)

    def run_one(self, queue, name='a.mp4'):
        (tid,) = queue.add([self.source(name)])
        self.run_to_idle(queue)
        return tid

    def test_a_file_that_cannot_be_read_makes_one_entry_and_a_good_one_none(self):
        queue = self.make_queue()
        bad, good = queue.add([self.source('CORRUPT.mp4'), self.source('good.mp4')])
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(bad, 'failed'), (good, 'done')])
        entry = self.assert_one_entry(bad)
        self.assertIn('MediaError', entry['traceback'])
        self.assertIn('Traceback', entry['traceback'])

    def test_an_exception_of_the_engine_is_listed_with_its_traceback(self):
        tid = self.run_one(self.make_queue(transcribe=support.FakeTranscribe(engine_that_breaks)))
        entry = self.assert_one_entry(tid)
        self.assertEqual(entry['message'], 'RuntimeError: the engine broke')
        self.assertIn('engine_that_breaks', entry['traceback'])

    def test_a_recording_whose_live_text_is_continued(self):
        # noise in bursts, which the live segmenter takes for speech (a tone it does not)
        t = np.arange(12 * RATE) / RATE
        sound = np.random.default_rng(1).normal(0, 4000, len(t)) * np.abs(np.sin(4 * np.pi * t))
        for second in range(2, 12, 3):
            sound[second * RATE:(second + 1) * RATE] = 0
        tid = self.recording(status='interrupted',
                             pcm=sound.clip(-32000, 32000).astype('<i2').tobytes())
        self.store.mark_live_text(tid)
        queue = self.make_queue(transcribe=support.FakeTranscribe(engine_that_breaks))
        self.assertTrue(queue.add_recording(tid))
        self.run_to_idle(queue)
        self.assertEqual(self.finished, [(tid, 'failed')])
        self.assertIn('engine_that_breaks', self.assert_one_entry(tid)['traceback'])

    def test_the_bug_net_of_the_thread(self):
        def runner(_path, **_kwargs):
            raise RuntimeError('outside the job')
        tid = self.run_one(self.make_queue(runner=runner))
        self.assertIn('outside the job', self.assert_one_entry(tid)['traceback'])

    def test_a_cancelled_and_an_interrupted_one_are_not_listed(self):
        for stop, status in (('cancel', 'cancelled'), ('cancel_all', 'interrupted')):
            with self.subTest(stop=stop):
                blocker = tq.Blocker(at=0)
                self.addCleanup(blocker.release.set)
                queue = self.make_queue(transcribe=support.FakeTranscribe(blocker))
                (tid,) = queue.add([self.source(f'{stop}.mp4')])
                tq.wait_until(blocker.reached.is_set, what='the first sentence')
                getattr(queue, stop)(*([tid] if stop == 'cancel' else []))
                blocker.release.set()
                self.run_to_idle(queue)
                self.assertEqual(self.status(tid), status)
                self.assertEqual(self.log.entries(), [])

    def test_the_next_start_lists_nothing_that_failed_before(self):
        self.recording(status='recording')
        old = self.recording(status='failed')
        recording_files.recover(self.store)
        self.assertEqual(self.status(old), 'failed')
        self.make_queue()
        self.assertEqual(self.log.entries(), [])


class FromARecording(Listed, live.Case):
    def setUp(self):
        super().setUp()
        self.log = private_log(self)

    def test_a_capture_that_cannot_start(self):
        self.capture.fail = 2
        session = self.session(queue=self.make_queue())
        tid = session.start()
        self.assertEqual(self.wait_end(session), 'failed')
        self.assertEqual(self.assert_one_entry(tid)['message'], live_session.STOP_CAPTURE)

    def test_one_that_the_user_ends_without_sound_is_not_listed(self):
        session = self.session()
        self.begin(session)
        session.stop()
        self.assertEqual(self.wait_end(session), 'cancelled')
        self.assertEqual(self.log.entries(), [])


class OnThePage(unittest.TestCase):
    def setUp(self):
        self.log = private_log(self)

    def test_the_words_are_those_of_the_transcript_and_there_is_no_second_advice(self):
        for stored in ('no_audio: the file has no audio stream', 'engine_lost',
                       'CUDA failed with error out of memory'):
            with self.subTest(stored=stored):
                entry = self.log.report_transcript(stored)
                said = failure_words.failure_text(stored)
                self.assertEqual(recent_errors.summary_line(entry), said)
                advice, note, line, trace = recent_errors.detail_lines(entry)
                self.assertEqual((advice, note, line, trace), ('', '', stored, ''))
                text = recent_errors.entry_text(entry)
                self.assertIn(said, text)
                self.assertTrue(text.endswith(stored), text)
                self.assertNotIn('建議', text)

    def test_copy_has_the_stored_text_and_the_traceback(self):
        try:
            engine_that_breaks(0, None)
        except RuntimeError as error:
            stored = failure.error_of(error)
        entry = self.log.report_transcript(stored)
        text = recent_errors.entry_text(entry)
        self.assertIn('\nRuntimeError: the engine broke\n', text)
        self.assertIn('engine_that_breaks', text)
        self.assertIn('engine_that_breaks', recent_errors.detail_lines(entry)[3])

    def test_copy_has_the_stored_text_where_the_traceback_says_another(self):
        try:
            engine_that_breaks(0, None)
        except RuntimeError as error:
            entry = self.log.report_transcript(failure.Stored(failure.ENGINE_LOST, error))
        self.assertIn('\nengine_lost\n', recent_errors.entry_text(entry))

    def test_it_is_still_there_after_a_restart_and_in_the_model(self):
        self.log.report_transcript('no_audio')
        entries = error_log.ErrorLog(self.log.path).entries()
        model = recent_errors.ErrorsModel()
        model.set_entries(entries)
        self.assertEqual(model.index(0).data(error_list.SUMMARY_ROLE),
                         failure_words.failure_text('no_audio'))


class NoToast(wiring.Scene):
    def test_it_is_only_listed(self):
        self.log.report_transcript('no_audio')
        wiring.pump(lambda: self.window.refresh_recent_errors.called)
        self.window.refresh_recent_errors.assert_called()
        self.assertFalse(self.toasters and self.toaster().notify.called)
        self.indicator.set_error_reason.assert_not_called()
        self.indicator.updateStatus.assert_not_called()


if __name__ == '__main__':
    unittest.main()
