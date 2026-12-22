# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every failure of a take reaches the error log before the label says 'error' (0.3.0 #69): the
recorder's two bodies, the continuous recorder's workers, the typing worker, and the floating
label that shows the short reason instead of the bare word.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_error_reporting
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import queue
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import error_log  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from rewrite_specs.test_result_thread_spec import Base as TakeBase, SPEECH, frames  # noqa: E402

OOM = 'CUDA failed with error out of memory'


class LogMixin:
    def use_a_log(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'errors.json'))
        patch = mock.patch.object(error_log, '_default', self.log)
        patch.start()
        self.addCleanup(patch.stop)


class TakeThread(LogMixin, TakeBase):
    def setUp(self):
        super().setUp()
        self.use_a_log()

    def test_a_transcription_error_is_logged_before_the_label_hears_error(self):
        order = []
        self.log.add_listener(lambda entry: order.append('report'))
        t = self.make()
        t.statusSignal.connect(lambda status: order.append(status))

        def boom():
            raise RuntimeError(OOM)
        self.transcribe_side_effect = boom
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(order, ['recording', 'transcribing', 'report', 'error'])
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('gpu', 'cuda-oom'))

    def test_the_traceback_still_goes_to_stderr(self):
        t = self.make()

        def boom():
            raise RuntimeError('model exploded')
        self.transcribe_side_effect = boom
        self.run_with(t, frames(SPEECH, 4))
        self.assertIn('RuntimeError: model exploded', self.stderr)
        self.assertEqual(self.results, [''])

    def test_a_microphone_that_cannot_be_opened_is_a_microphone_error(self):
        t = self.make()
        self.run_with(t, [], open_error=OSError('no such device'))
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('microphone', 'microphone'))

    def test_a_take_that_works_logs_nothing(self):
        t = self.make()
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual(self.log.entries(), [])

    def test_a_cancelled_take_that_fails_is_still_a_failure_worth_knowing(self):
        # a card that is gone fails whoever pressed stop
        t = self.make()

        def stop_then_fail():
            t.stop()
            raise RuntimeError(OOM)
        self.transcribe_side_effect = stop_then_fail
        self.run_with(t, frames(SPEECH, 4))
        self.assertEqual([e['code'] for e in self.log.entries()], ['cuda-oom'])


class Segments(LogMixin, unittest.TestCase):
    def test_a_continuous_segment_that_fails_is_logged_and_the_session_goes_on(self):
        self.use_a_log()
        recorder = rt_mod.ContinuousRecorder('MODEL')
        statuses = []
        recorder.statusSignal.connect(statuses.append)
        recorder._listening = False
        recorder.sample_rate = 16000
        calls = []

        def fake_transcribe(audio, model, context=None, session=None):
            calls.append(audio)
            if len(calls) == 1:
                raise RuntimeError(OOM)
            return 'second'
        recorder._jobs.put((0, np.zeros(4800, dtype=np.int16)))
        recorder._jobs.put((1, np.zeros(4800, dtype=np.int16)))
        recorder._jobs.put(None)
        with mock.patch.object(rt_mod, 'transcribe', fake_transcribe), \
                mock.patch.object(rt_mod.transcription_timing, 'report_async'), \
                mock.patch.object(rt_mod.ConfigManager, 'get_config_section', return_value={}), \
                mock.patch.object(rt_mod.ConfigManager, 'console_print'), \
                mock.patch('traceback.print_exc'):
            recorder._transcribe_jobs(False)
        entry, = self.log.entries()
        self.assertEqual(entry['code'], 'cuda-oom')
        self.assertEqual(len(calls), 2)
        self.assertIn('error', statuses)

    def test_a_session_that_cannot_open_the_microphone_is_a_microphone_error(self):
        self.use_a_log()
        recorder = rt_mod.ContinuousRecorder('MODEL')
        statuses = []
        recorder.statusSignal.connect(statuses.append)
        with mock.patch.object(recorder, '_listen', side_effect=OSError('no microphone')), \
                mock.patch('traceback.print_exc'):
            recorder.run()
        entry, = self.log.entries()
        self.assertEqual(entry['category'], 'microphone')
        self.assertEqual(statuses[-1], 'error')


class Typing(LogMixin, unittest.TestCase):
    def test_a_job_that_raises_is_reported_and_the_next_still_runs(self):
        seen, done = [], threading.Event()
        worker = OrderedWorker('t', on_error=seen.append)

        def bad():
            raise OSError('no paste')
        worker.submit(bad)
        worker.submit(done.set)
        self.assertTrue(done.wait(5))
        worker.drain(5)
        self.assertEqual([type(e).__name__ for e in seen], ['OSError'])

    def test_without_a_handler_it_is_what_it_was(self):
        worker = OrderedWorker('t')
        with mock.patch('traceback.print_exc') as printed:
            worker.submit(lambda: 1 / 0)
            self.assertTrue(worker.drain(5))
        printed.assert_called()

    def test_a_handler_that_raises_does_not_kill_the_worker(self):
        done = threading.Event()

        def bad_handler(error):
            raise ValueError('handler')
        worker = OrderedWorker('t', on_error=bad_handler)
        worker.submit(lambda: 1 / 0)
        worker.submit(done.set)
        self.assertTrue(done.wait(5))


class FarAway:
    pos = QPoint(-5000, -5000)


class LabelReason(unittest.TestCase):
    def label(self):
        badge = RecIndicator(playful_source=lambda: False, opacity_source=lambda: 80,
                             cursor_source=lambda: FarAway.pos)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        return badge

    def test_the_label_says_the_reason_instead_of_error(self):
        badge = self.label()
        badge.set_error_reason('GPU 錯誤')
        badge.updateStatus('error')
        self.assertEqual(badge.text(), 'GPU 錯誤')
        self.assertEqual(badge.icon_name(), 'warning-circle')

    def test_without_a_reason_it_is_the_plain_error_label_as_before(self):
        badge = self.label()
        badge.updateStatus('error')
        self.assertEqual(badge.text(), '錯誤')

    def test_a_reason_is_for_one_error_only(self):
        badge = self.label()
        badge.set_error_reason('GPU 錯誤')
        badge.updateStatus('error')
        badge.updateStatus('error')
        self.assertEqual(badge.text(), '錯誤')

    def test_a_reason_that_arrives_while_error_is_shown_replaces_the_word(self):
        badge = self.label()
        badge.updateStatus('error')
        badge.set_error_reason('貼上失敗')
        self.assertEqual(badge.text(), '貼上失敗')

    def test_a_reason_does_not_leak_into_the_next_dictation(self):
        badge = self.label()
        badge.set_error_reason('GPU 錯誤')
        badge.updateStatus('recording')
        badge.updateStatus('error')
        self.assertEqual(badge.text(), '錯誤')

    def test_the_label_is_as_tall_with_a_reason_as_with_the_word(self):
        badge = self.label()
        badge.updateStatus('error')
        plain = badge.height()
        badge.set_error_reason('模型載入失敗')
        self.assertEqual(badge.height(), plain)

    def test_it_is_still_hidden_after_the_error_time(self):
        badge = self.label()
        badge.set_error_reason('GPU 錯誤')
        badge.updateStatus('error')
        self.assertTrue(badge._hide_timer.isActive())


if __name__ == '__main__':
    unittest.main()
