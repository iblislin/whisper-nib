# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
main.py's side of the failure handling (0.3.0 #69): a report from any thread shows the toast and
tells the label the reason on the GUI thread; a failed paste, a failed engine load and a
simulated failure all arrive there; the toast's 「詳細」 opens the 診斷 page; the dev switch is read
from the command line.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_error_wiring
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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import error_log, simulate  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter.i18n import translate  # noqa: E402
from whisperwriter.notice import TEXT_IN_THE_WINDOW  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402

OOM = 'CUDA failed with error out of memory'


def pump(until, limit=500):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return until()


def raised(error):
    try:
        raise error
    except Exception as caught:
        return caught


class Scene(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'errors.json'))
        patch = mock.patch.object(error_log, '_default', self.log)
        patch.start()
        self.addCleanup(patch.stop)
        self.toasters = []

        def make_toaster(*args, **kwargs):
            toaster = mock.MagicMock()
            self.toasters.append(toaster)
            return toaster
        patch = mock.patch.object(main, 'ErrorToaster', side_effect=make_toaster)
        patch.start()
        self.addCleanup(patch.stop)
        self.window = mock.MagicMock()
        self.host = build_app(self, self.window)
        self.addCleanup(error_log.remove_listener, self.host._error_listener)
        self.indicator = self.host.rec_indicator
        self.indicator.reset_mock()

    def toaster(self):
        return self.toasters[0]


class Reporting(Scene):
    def test_a_report_from_another_thread_shows_a_toast_on_the_gui_thread(self):
        threads = []

        def work():
            self.log.report(raised(RuntimeError(OOM)), stage='transcribe')
            threads.append(threading.current_thread())
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        self.assertTrue(pump(lambda: self.toasters and self.toaster().notify.called))
        entry, = self.toaster().notify.call_args.args
        self.assertEqual(entry['code'], 'cuda-oom')

    def test_the_label_is_told_the_reason_for_a_recorder_error_and_nothing_else(self):
        self.log.report(raised(RuntimeError(OOM)), stage='transcribe')
        pump(lambda: self.indicator.set_error_reason.called)
        self.indicator.set_error_reason.assert_called_once_with(error_log.category_label('gpu'))
        self.indicator.updateStatus.assert_not_called()     # the recorder's own 'error' follows

    def test_a_paste_failure_shows_the_error_label_itself(self):
        self.host.result_thread = None
        self.log.report(raised(OSError('no paste')), stage='paste')
        pump(lambda: self.indicator.updateStatus.called)
        self.indicator.set_error_reason.assert_called_once_with(translate('correction_paste', TEXT_IN_THE_WINDOW))
        self.indicator.updateStatus.assert_called_once_with('error')
        self.indicator.show_notice.assert_not_called()

    def test_a_paste_failure_does_not_take_the_label_from_a_recording_in_progress(self):
        """It stands beside it, in red (#434, decided by the maintainer)."""
        running = mock.MagicMock()
        running.isRunning.return_value = True
        self.host.result_thread = running
        self.log.report(raised(OSError('no paste')), stage='paste')
        pump(lambda: self.toasters and self.toaster().notify.called)
        self.indicator.updateStatus.assert_not_called()
        self.indicator.set_error_reason.assert_not_called()
        self.indicator.show_notice.assert_called_once_with(
            translate('correction_paste', TEXT_IN_THE_WINDOW), tokens.RED, icon='warning-circle')

    def test_a_retry_on_the_cpu_is_a_toast_and_no_error_label(self):
        self.log.report(raised(RuntimeError(OOM)), stage='transcribe', fallback='cpu')
        pump(lambda: self.toasters and self.toaster().notify.called)
        self.indicator.set_error_reason.assert_not_called()
        self.indicator.updateStatus.assert_not_called()

    def test_a_refused_replace_is_listed_without_a_second_toast_or_an_error_label(self):
        from whisperwriter.correction_paste import ReplaceRefused
        self.log.report(ReplaceRefused('disarmed (a key was pressed after the paste)'),
                        stage='replace')
        pump(lambda: self.window.refresh_recent_errors.called)
        self.window.refresh_recent_errors.assert_called()
        self.assertEqual(self.log.entries()[-1]['code'], 'replace-refused')
        self.assertEqual(self.log.entries()[-1]['category'], 'paste')
        self.assertFalse(self.toasters and self.toaster().notify.called)
        self.indicator.set_error_reason.assert_not_called()
        self.indicator.updateStatus.assert_not_called()

    def test_the_open_window_re_reads_its_list(self):
        self.log.report(raised(RuntimeError(OOM)), stage='transcribe')
        pump(lambda: self.window.refresh_recent_errors.called)
        self.window.refresh_recent_errors.assert_called()

    def test_with_the_label_switched_off_the_toast_still_shows(self):
        self.host.rec_indicator = None
        self.log.report(raised(RuntimeError(OOM)), stage='transcribe')
        self.assertTrue(pump(lambda: self.toasters and self.toaster().notify.called))

    def test_the_toast_is_made_once_and_reused(self):
        for _ in range(3):
            self.log.report(raised(RuntimeError(OOM)), stage='transcribe')
        pump(lambda: self.toasters and self.toaster().notify.call_count == 3)
        self.assertEqual(len(self.toasters), 1)

    def test_its_details_link_opens_the_diagnostics_page(self):
        self.log.report(raised(RuntimeError(OOM)), stage='transcribe')
        pump(lambda: self.toasters)
        callback = self.toaster().detailsRequested.connect.call_args.args[0]
        callback()
        self.window.show_diagnostics.assert_called_once_with()


class Sources(Scene):
    def test_a_job_of_the_typing_worker_that_raises_is_a_paste_failure(self):
        def bad():
            raise OSError('target gone')
        self.host.typist.submit(bad)
        self.host.typist.drain(5)
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['stage']), ('paste', 'paste'))

    def test_a_failed_first_engine_load_is_a_model_load_failure(self):
        self.host._engine_loading = True
        with mock.patch.object(self.host, 'notify'), \
                mock.patch.object(main, '_begin_failure_check'):
            self.host._engine_loaded(None, raised(RuntimeError('cannot open model.bin')))
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['stage']), ('model_load', 'model_load'))

    def test_a_failed_rebuild_is_one_too(self):
        self.host._backend_reloading = True
        with mock.patch.object(self.host, 'notify'), \
                mock.patch.object(main, '_begin_failure_check'):
            self.host._engine_rebuilt(None, raised(RuntimeError('cannot open model.bin')))
        entry, = self.log.entries()
        self.assertEqual(entry['category'], 'model_load')

    def test_a_good_engine_logs_nothing(self):
        self.assertEqual(self.log.entries(), [])


class DevSwitch(unittest.TestCase):
    def tearDown(self):
        simulate.disarm()

    def test_the_flag_arms_the_next_failure(self):
        main._arm_simulated_errors(['--simulate-error', 'paste'], {})
        self.assertEqual(simulate.armed(), ['paste'])

    def test_without_the_flag_nothing_is_armed(self):
        main._arm_simulated_errors([], {})
        self.assertEqual(simulate.armed(), [])

    def test_a_misspelt_kind_ends_the_start_with_the_list_of_kinds(self):
        with mock.patch('sys.stderr') as stderr, self.assertRaises(SystemExit) as caught:
            main._arm_simulated_errors(['--simulate-error', 'cuda-oomm'], {})
        self.assertEqual(caught.exception.code, 2)
        written = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('cuda-oom|cuda-device|model-load|paste|network|dead-mic', written)
        self.assertEqual(simulate.armed(), [])


class Menu(Scene):
    def test_arming_model_load_reloads_the_engine_so_the_failure_can_happen(self):
        with mock.patch.object(self.host, 'reload_backend') as reload:
            self.host.on_simulate_error('model-load')
        reload.assert_called_once_with()

    def test_the_other_kinds_wait_for_the_next_take(self):
        with mock.patch.object(self.host, 'reload_backend') as reload:
            self.host.on_simulate_error('paste')
        reload.assert_not_called()

    def test_the_window_signal_is_connected_to_it(self):
        self.host.connect_window()
        self.window.simulateErrorRequested.connect.assert_called_once_with(
            self.host.on_simulate_error)


if __name__ == '__main__':
    unittest.main()
