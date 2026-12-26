# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 3, the app's side: main.WhisperWriterApp acts on what the settings window applied
(settings_applied: the strongest `apply` level and the changed paths).

  live            nothing more (a few settings need a nudge: the activation chord, the label)
  reload_backend  the local engine is rebuilt in place -- or dropped when the API is chosen --
                  at once, or after the recording that is running
  restart         nothing here: the window's Message offers 「立即重新啟動」

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_apply_dispatch
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import main  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402


class Host:
    """Just the state the apply dispatch touches (main.WhisperWriterApp's own methods)."""
    on_settings_applied = main.WhisperWriterApp.on_settings_applied
    reload_backend = main.WhisperWriterApp.reload_backend
    reload_backend_if_pending = main.WhisperWriterApp.reload_backend_if_pending
    rebuild_backend = main.WhisperWriterApp.rebuild_backend
    _follow_model_switch = main.WhisperWriterApp._follow_model_switch
    _build_engine = main.WhisperWriterApp._build_engine
    _engine_rebuilt = main.WhisperWriterApp._engine_rebuilt
    _show_reloading = main.WhisperWriterApp._show_reloading
    start_result_thread = main.WhisperWriterApp.start_result_thread
    apply_update_settings = main.WhisperWriterApp.apply_update_settings

    def _run_off_gui(self, work, done):
        """The worker thread and the queued signal are tests/test_status_wiring.py's subject;
        here the job runs where it was asked, so the dispatch can be asserted line by line."""
        try:
            result, error = work(), None
        except Exception as exc:
            result, error = None, exc
        done(result, error)

    def __init__(self):
        self.key_listener = mock.Mock()
        self.update_controller = mock.Mock()
        self.settings_window = mock.Mock()
        self.apply_status_indicator = mock.Mock()
        self.attach_backend_notices = mock.Mock()
        self.notify = mock.Mock()
        self.local_model = mock.Mock(name='old model')
        self.old_model = self.local_model
        self.result_thread = None
        self.rec_indicator = None
        self.update_tray_status = mock.Mock()
        self.note_status = mock.Mock()
        self.note_transcription_timing = mock.Mock()
        self.on_transcription_complete = mock.Mock()
        self.on_session_ended = mock.Mock()         # #75
        self.on_take_recorded = mock.Mock()         # #150
        self.tell_long_wait = mock.Mock()           # #357
        # #13: the recommended-settings notice and review (tests/test_review_dialog.py)
        self.refresh_model_review = mock.Mock()
        self.open_model_review = mock.Mock()
        self.redownload_failed_model = mock.Mock()      # #62: the status page's download action
        self._backend_reload_pending = False
        self._backend_reloading = False


class Base(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        self.host = Host()
        patch = mock.patch.object(main, 'create_local_model')
        self.create = patch.start()
        self.addCleanup(patch.stop)
        there = mock.patch.object(main.shipped_files, 'missing', return_value=[])
        there.start()                   # whisper-server, wherever this runs
        self.addCleanup(there.stop)
        self.new_model = self.create.return_value

    def set_use_api(self, value):
        self.cm.config['model_options']['use_api'] = value


class Wiring(unittest.TestCase):
    def test_the_window_signals_are_connected(self):
        host = Host()
        host.settings_window = window = mock.MagicMock()
        host.on_window_closed = host.restart_app = host.open_correction_popup_from_tray = mock.Mock()
        host._ensure_transcripts_view = mock.Mock()
        host.on_simulate_error = mock.Mock()        # 0.3.0 #69: the dev menu's arming
        host._dictation_under_way = host.watch_place_windows = mock.Mock()      # #254
        host.on_device_answered = mock.Mock()       # #307
        main.WhisperWriterApp.connect_window(host)
        connected = [c.args[0] for c in window.settings_applied.connect.call_args_list]
        self.assertEqual(connected, [host.on_settings_applied])
        restart = [c.args[0] for c in window.restart_requested.connect.call_args_list]
        self.assertEqual(restart, [host.restart_app])
        popup = [c.args[0] for c in window.correctionPopupRequested.connect.call_args_list]
        self.assertEqual(popup, [host.open_correction_popup_from_tray])
        simulated = [c.args[0] for c in window.simulateErrorRequested.connect.call_args_list]
        self.assertEqual(simulated, [host.on_simulate_error])
        # saving no longer restarts the program by itself
        self.assertEqual(window.settings_saved.connect.call_args_list, [])


class Dispatch(Base):
    def test_live_changes_need_nothing_more(self):
        with mock.patch.object(Host, 'reload_backend') as reload_backend:
            self.host.on_settings_applied('live', ['misc.print_to_terminal'])
        reload_backend.assert_not_called()
        self.host.key_listener.update_activation_keys.assert_not_called()
        self.host.apply_status_indicator.assert_not_called()
        self.create.assert_not_called()

    def test_the_activation_chord_is_reloaded_in_the_listener(self):
        self.host.on_settings_applied('live', ['recording_options.activation_key'])
        self.host.key_listener.update_activation_keys.assert_called_once_with()

    def test_the_status_page_shows_the_new_keys(self):
        self.host.on_settings_applied('live', ['recording_options.activation_key'])
        self.host.settings_window.show_activation_keys.assert_called_once_with()

    def test_the_status_indicator_is_created_or_removed(self):
        self.host.on_settings_applied('live', ['misc.status_indicator'])
        self.host.apply_status_indicator.assert_called_once_with()

    def test_an_update_setting_reaches_the_update_controller(self):
        self.cm.config['updates']['auto_check'] = False
        self.cm.config['updates']['channel'] = 'beta'
        self.host.on_settings_applied('live', ['updates.channel'])
        self.host.update_controller.apply_settings.assert_called_once_with(False, 'beta')
        # #314: and the page shows it
        self.host.settings_window.show_update_channel.assert_called_once_with()

    def test_other_settings_leave_the_update_controller_alone(self):
        self.host.on_settings_applied('live', ['misc.print_to_terminal'])
        self.host.update_controller.apply_settings.assert_not_called()

    def test_a_build_without_an_update_controller_ignores_an_update_setting(self):
        self.host.update_controller = None
        self.host.on_settings_applied('live', ['updates.auto_check'])

    def test_reload_backend_rebuilds_once(self):
        self.host.on_settings_applied('reload_backend', ['model_options.whispercpp.device',
                                                         'model_options.whispercpp.threads'])
        self.create.assert_called_once_with()
        self.assertIs(self.host.local_model, self.new_model)

    def test_restart_level_does_not_reload_and_does_not_restart(self):
        with mock.patch.object(Host, 'reload_backend') as reload_backend, \
                mock.patch.object(main.WhisperWriterApp, 'restart_app', create=True) as restart:
            self.host.on_settings_applied('restart', ['misc.ui_language',
                                                      'model_options.whispercpp.device'])
        reload_backend.assert_not_called()
        restart.assert_not_called()

    def test_a_restart_level_still_applies_its_live_changes(self):
        self.host.on_settings_applied('restart', ['misc.ui_language', 'misc.status_indicator'])
        self.host.apply_status_indicator.assert_called_once_with()


class Reloading(Base):
    def test_the_old_engine_is_closed_before_the_new_one_is_built(self):
        order = []
        self.host.local_model.close.side_effect = lambda: order.append('close')
        self.create.side_effect = lambda: order.append('create') or self.new_model
        self.host.reload_backend()
        self.assertEqual(order, ['close', 'create'])
        self.assertIs(self.host.local_model, self.new_model)
        self.host.attach_backend_notices.assert_called_once_with()

    def test_an_engine_without_close_is_just_replaced(self):
        self.host.local_model = object()
        self.host.reload_backend()
        self.assertIs(self.host.local_model, self.new_model)

    def test_choosing_the_api_drops_the_local_engine(self):
        self.set_use_api(True)
        self.host.reload_backend()
        self.host.old_model.close.assert_called_once_with()
        self.create.assert_not_called()
        self.assertIsNone(self.host.local_model)

    def test_leaving_the_api_builds_the_local_engine(self):
        self.host.local_model = None
        self.set_use_api(False)
        self.host.reload_backend()
        self.create.assert_called_once_with()
        self.assertIs(self.host.local_model, self.new_model)

    def test_a_failed_build_says_so_and_leaves_no_engine(self):
        self.create.side_effect = RuntimeError('model file missing')
        self.host.reload_backend()
        self.assertIsNone(self.host.local_model)
        self.host.notify.assert_called_once()
        self.assertIn('model file missing', self.host.notify.call_args.args[1])

    def test_a_model_switched_by_a_download_refreshes_the_windows_scoped_values(self):
        with mock.patch.object(main.ConfigManager, 'refresh_model', return_value=True):
            self.host.reload_backend()
        self.host.settings_window.show_model_scoped_values.assert_called_once()

    def test_no_switch_no_refresh(self):
        with mock.patch.object(main.ConfigManager, 'refresh_model', return_value=False):
            self.host.reload_backend()
        self.host.settings_window.show_model_scoped_values.assert_not_called()

    def test_a_good_build_is_announced(self):
        self.host.reload_backend()
        self.host.notify.assert_called_once()
        self.assertIn('引擎', self.host.notify.call_args.args[1])
        # #13: the new model may recommend settings: the notice is refreshed after the build
        self.host.refresh_model_review.assert_called_once()

    def test_a_running_recording_keeps_its_engine_until_it_ends(self):
        running = mock.Mock()
        running.isRunning.return_value = True
        self.host.result_thread = running
        self.host.reload_backend()
        self.create.assert_not_called()
        self.host.old_model.close.assert_not_called()
        self.assertIs(self.host.local_model, self.host.old_model)
        running.isRunning.return_value = False
        self.host.reload_backend_if_pending()                    # the thread finished
        self.create.assert_called_once_with()
        self.assertIs(self.host.local_model, self.new_model)

    def test_nothing_is_rebuilt_when_nothing_is_pending(self):
        self.host.reload_backend_if_pending()
        self.create.assert_not_called()

    def test_a_pending_reload_runs_once(self):
        running = mock.Mock()
        running.isRunning.return_value = True
        self.host.result_thread = running
        self.host.reload_backend()
        self.host.reload_backend()
        running.isRunning.return_value = False
        self.host.reload_backend_if_pending()
        self.host.reload_backend_if_pending()
        self.create.assert_called_once_with()

    def test_the_next_recording_uses_the_new_engine(self):
        class FakeThread:
            instances = []

            def __init__(self, model):
                self.model = model
                self.statusSignal = self.resultSignal = self.finished = mock.MagicMock()
                self.timingSignal = mock.MagicMock()
                self.sessionEndedSignal = mock.MagicMock()      # #75
                FakeThread.instances.append(self)

            def isRunning(self):
                return False

            def start(self):
                pass

        with mock.patch.object(main, 'ContinuousRecorder', FakeThread), \
                mock.patch.object(main, 'ResultThread', FakeThread):
            self.host.start_result_thread()
            self.host.reload_backend()
            self.host.result_thread = None
            self.host.start_result_thread()
        first, second = FakeThread.instances
        self.assertEqual((first.model, second.model), (self.host.old_model, self.new_model))

    def test_a_started_recording_asks_to_be_told_when_it_finishes(self):
        thread = mock.MagicMock()
        thread.isRunning.return_value = False
        with mock.patch.object(main, 'ContinuousRecorder', return_value=thread):
            self.host.start_result_thread()
        thread.finished.connect.assert_called_once_with(self.host.reload_backend_if_pending)


class TheHotkeyAtTheSameMoment(Base):
    """review-050: a press of the hotkey (the key listener's thread) and a rebuild (this one, the GUI's) meet.
    Each side is held at the point where the other one comes; neither may wait for the other."""

    class Recorder:
        made = []

        def __init__(self, model):
            self.model, self.running = model, False
            for name in ('statusSignal', 'resultSignal', 'finished', 'timingSignal', 'sessionEndedSignal'):
                setattr(self, name, mock.MagicMock())
            self.made.append(self)

        def isRunning(self):
            return self.running

        def start(self):
            self.running = True

        def stop_recording(self):
            pass

    def setUp(self):
        super().setUp()
        self.Recorder.made = []
        for name in ('ContinuousRecorder', 'ResultThread'):
            patch = mock.patch.object(main, name, self.Recorder)
            patch.start()
            self.addCleanup(patch.stop)
        self.host._last_activation, self.jobs = float('-inf'), []
        self.host.guiJob = mock.Mock(emit=self.jobs.append)
        self.host.end_take = mock.Mock()
        self.at_the_window, self.go_on = threading.Event(), threading.Event()
        self.addCleanup(self.go_on.set)
        self.host.input_simulator = mock.Mock(target_window_id='111')
        self.host.input_simulator.remember_target_window.side_effect = self.which_window

    def which_window(self):
        """The listener asks which window is in front, and that takes a moment."""
        self.at_the_window.set()
        self.go_on.wait(30)
        return 1

    def press(self):
        thread = threading.Thread(target=lambda: main.WhisperWriterApp.on_activation(self.host))
        thread.start()
        self.addCleanup(thread.join, 30)
        return thread

    def run_jobs(self):
        while self.jobs:
            self.jobs.pop(0)()

    def test_a_rebuild_while_the_recording_starts_waits_for_its_end(self):
        press = self.press()
        self.assertTrue(self.at_the_window.wait(30))
        self.host.reload_backend()              # returns, although the listener is held
        self.create.assert_not_called()
        self.host.old_model.close.assert_not_called()
        self.go_on.set()
        press.join(30)
        recorder, = self.Recorder.made
        self.assertIs(recorder.model, self.host.old_model)
        self.run_jobs()
        self.create.assert_not_called()         # it records
        recorder.running = False
        self.host.reload_backend_if_pending()   # what `finished` is connected to
        self.create.assert_called_once_with()
        self.assertIs(self.host.local_model, self.new_model)

    def test_a_recording_that_does_not_start_does_not_keep_it_waiting(self):
        self.host.start_result_thread = mock.Mock(side_effect=OSError('no microphone'))
        with mock.patch.object(threading, 'excepthook', lambda args: None):
            press = self.press()
            self.assertTrue(self.at_the_window.wait(30))
            self.host.reload_backend()
            self.go_on.set()
            press.join(30)
        self.create.assert_not_called()
        self.run_jobs()
        self.create.assert_called_once_with()

    def test_a_recording_that_began_since_the_rebuild_was_decided_keeps_its_engine(self):
        self.go_on.set()
        rebuild = self.host.rebuild_backend

        def after_a_press():
            self.press().join(30)
            rebuild()
        self.host.rebuild_backend = after_a_press
        self.host.reload_backend()
        self.create.assert_not_called()
        self.assertIs(self.Recorder.made[0].model, self.host.old_model)
        self.assertIs(self.host.local_model, self.host.old_model)
        self.assertTrue(self.host._backend_reload_pending)

    def test_a_press_that_comes_during_the_rebuild_is_told(self):
        self.go_on.set()

        def begun_meanwhile(_options):
            """The rebuild begins behind the listener's first look."""
            self.host._backend_reloading = True
            return False
        self.host.local_model = None
        with mock.patch.object(main.models, 'model_missing', begun_meanwhile):
            self.press().join(30)
        self.assertEqual(self.Recorder.made, [])
        self.run_jobs()
        self.assertIn('引擎', self.host.notify.call_args.args[1])

    def test_control_a_press_alone_records(self):
        self.go_on.set()
        self.press().join(30)
        self.assertIs(self.Recorder.made[0].model, self.host.old_model)
        self.assertEqual(self.jobs, [])


if __name__ == '__main__':
    unittest.main()
