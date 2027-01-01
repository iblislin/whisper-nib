# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#69: the tray comes up before the settings window and the correction popup are built.

On Windows B the tray appeared 3 s after "Qt ready", 2.4 s of it building `AppWindow()` and
0.44 s `CorrectionPopup`. They are now built one event-loop turn after the tray, or earlier by
whichever caller needs one first (a tray click, a wake request, the first-run window). These
tests pin the order, and that no caller ever sees a window or popup that is not there yet.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_deferred_window
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from app_timer_support import stop_timers  # noqa: E402
from idle_queue_support import no_waiting  # noqa: E402
from test_window_lifecycle import drop_error_toaster  # noqa: E402
from whispernib import main, single_instance, update_ui, updater  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402


REAL_CREATE_TRAY_ICON = main.WhisperWriterApp.create_tray_icon


def pump(until, limit=500):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Base(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        no_waiting(self)                      # #409: the popup comes in a quiet moment
        cm.config = cm.load_default_config()
        for p in (mock.patch.object(ConfigManager, '_instance', cm),
                  mock.patch.object(ConfigManager, 'console_print', lambda m: None)):
            p.start()
            self.addCleanup(p.stop)
        self.events = []                      # what was built, in order
        self.window = mock.MagicMock(name='window')
        self.window.correction_state = 'not a state object'
        self.pieces = [True, True, False]     # what the window says to each `build_piece()`
        self.window.build_piece.side_effect = lambda: self.pieces.pop(0)
        self.popup = mock.MagicMock(name='popup')

        self.host = None                      # set by start()
        self.engine_loading_at_build = []     # _engine_loading when the window was built

        def app_window(at_once=True):
            self.events.append('AppWindow')
            self.engine_loading_at_build.append(getattr(self.host, '_engine_loading', None))
            return self.window

        def popup_cls(state=None):
            self.events.append('CorrectionPopup')
            return self.popup

        def create_tray(host):
            self.events.append('tray')
            host.tray = mock.MagicMock(name='tray')

        patches = [mock.patch.object(main, 'AppWindow', app_window),
                   mock.patch.object(main, 'CorrectionPopup', popup_cls),
                   mock.patch.object(main, 'InputSimulator'),
                   mock.patch.object(main, 'KeyListener'),
                   mock.patch.object(main, 'RecIndicator'),
                   mock.patch.object(main, 'create_local_model'),
                   mock.patch.object(main.daily_stats, 'default'),
                   mock.patch.object(main.token_rate, 'default'),
                   mock.patch.object(main.WhisperWriterApp, 'start_ipc_server'),
                   mock.patch.object(main.WhisperWriterApp, 'create_tray_icon', create_tray),
                   mock.patch.object(main.WhisperWriterApp, 'exit_app'),
                   mock.patch.object(main.WhisperWriterApp, 'notify'),
                   mock.patch.object(main.WhisperWriterApp, 'update_tray_status')]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def start(self, settle=True):
        """initialize_components() as the constructor leaves things: no window, no popup. With
        `settle`, the engine handed over and the deferred build run."""
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = None
        host.correction_popup = None
        host.app = APP
        host.initialize_components()
        self.host = host
        # a deferred build still queued when the test ends must not run in the next test
        self.addCleanup(setattr, host, '_shutting_down', True)
        self.addCleanup(drop_error_toaster, host)       # left shown, it paints in the next module
        self.addCleanup(stop_timers, host)
        if settle:
            self.assertTrue(pump(lambda: not host._engine_loading), 'the engine never arrived')
            self.assertTrue(pump(lambda: host.correction_popup is not None))
        return host


class TrayFirst(Base):
    def test_the_tray_exists_before_the_window_and_the_popup_are_built(self):
        self.start()
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])

    def test_nothing_is_built_inside_initialize_components(self):
        host = self.start(settle=False)
        self.assertEqual(self.events, ['tray'])
        self.assertIsNone(host.settings_window)
        self.assertIsNone(host.correction_popup)

    def test_the_deferred_build_wires_the_window_like_the_old_start_up_did(self):
        host = self.start()
        self.assertIs(host.settings_window, self.window)
        self.assertIs(host.correction_popup, self.popup)
        self.window.set_runtime_provider.assert_called_once_with(host.runtime_facts)
        self.window.set_capture_source.assert_called_once()
        self.window.set_status_provider.assert_called_once_with(host.status_facts)
        self.popup.paste_requested.connect.assert_called_once_with(host.paste_correction)
        self.assertIs(host.input_simulator.last_paste.popup_active, self.popup.in_use)

    def test_the_startup_lines_name_the_deferred_build(self):
        with mock.patch('builtins.print') as printed:
            self.start()
        lines = [str(c.args[0]) for c in printed.call_args_list if c.args]
        phases = [ln.split(' at ')[0] for ln in lines if ln.startswith('Startup:')]
        self.assertIn('Startup: tray shown', phases)
        self.assertLess(phases.index('Startup: tray shown'),
                        phases.index('Startup: settings window ready'))
        self.assertLess(phases.index('Startup: settings window ready'),
                        phases.index('Startup: correction popup ready'))


class EngineFirst(Base):
    """The engine's load is never overlapped by the window build, and never waits behind it.

    On Windows B the build (3 s of the GUI thread's Python work) ran while whisper-server loaded
    the model: the load went from 2.7 s to 8.0 s and the engine came up 3 s later, so the tray
    gained what dictation lost. Nothing here depends on the wall clock: the engine is held on an
    Event, and "the window is built while the engine loads" is read off the order of events."""

    def hold_engine(self, error=None):
        gate = threading.Event()

        def build():
            gate.wait(10)
            if error is not None:
                raise error
            return mock.MagicMock(name='engine')
        main.create_local_model.side_effect = build
        self.addCleanup(gate.set)
        return gate

    def test_the_window_is_not_built_while_the_engine_loads(self):
        gate = self.hold_engine()
        host = self.start(settle=False)
        for _ in range(50):                      # more event-loop turns than any deferral needs
            APP.processEvents()
        self.assertTrue(host._engine_loading)
        self.assertEqual(self.events, ['tray'])
        gate.set()
        self.assertTrue(pump(lambda: not host._engine_loading))
        self.assertTrue(pump(lambda: host.correction_popup is not None))
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])
        self.assertEqual(self.engine_loading_at_build, [False])
        self.assertIsNotNone(host.local_model)

    def test_a_slow_window_does_not_delay_the_engine_hand_over(self):
        # The window is slow: it takes a clock-less "2 s" by blocking the GUI thread until the
        # test lets it go. The engine must already be in place when that build starts, i.e. its
        # hand-over (a queued job for the GUI thread) is not stuck behind the build.
        release = threading.Event()
        built = []
        host = self.start(settle=False)

        def slow_window(at_once=True):
            self.events.append('AppWindow')
            built.append(host.local_model)       # what the GUI thread had adopted by then
            release.set()
            return self.window
        with mock.patch.object(main, 'AppWindow', slow_window):
            self.assertTrue(pump(lambda: not host._engine_loading))
            self.assertTrue(pump(lambda: host.settings_window is not None))
        self.assertTrue(release.is_set())
        self.assertEqual(len(built), 1)
        self.assertIsNotNone(built[0], 'the build began before the engine was adopted')

    def test_a_failed_engine_still_gets_the_window_afterwards(self):
        gate = self.hold_engine(error=RuntimeError('no GPU'))
        host = self.start(settle=False)
        self.assertEqual(self.events, ['tray'])
        gate.set()
        self.assertTrue(pump(lambda: not host._engine_loading))
        self.assertTrue(pump(lambda: host.correction_popup is not None))
        self.assertEqual(self.engine_loading_at_build, [False])
        self.assertIsNotNone(host._engine_error)

    def test_a_tray_click_while_the_engine_loads_still_builds_the_window_at_once(self):
        self.hold_engine()
        host = self.start(settle=False)
        host.show_window()
        self.window.bring_to_front.assert_called_once_with()
        self.assertEqual(self.engine_loading_at_build, [True])    # on demand: not deferred
        self.assertEqual(self.events, ['tray', 'AppWindow'])

    def test_the_build_is_queued_once(self):
        host = self.start()
        self.events.clear()
        with mock.patch.object(main.QTimer, 'singleShot') as single_shot:
            host._engine_loaded(mock.MagicMock(), None)    # a rebuild's hand-over would too
        single_shot.assert_not_called()
        self.assertEqual(self.events, [])


class NeededBeforeTheDeferredBuild(Base):
    """A caller that comes first builds what it needs; the deferred build adds nothing twice."""

    def test_opening_settings_from_the_tray_shows_the_window(self):
        host = self.start(settle=False)
        host.show_window()               # what the tray's 「設定」 / a click calls
        self.window.bring_to_front.assert_called_once_with()
        self.assertEqual(self.events, ['tray', 'AppWindow'])
        self.window.set_runtime_provider.assert_called_once_with(host.runtime_facts)
        pump(lambda: host.correction_popup is not None)
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])   # one window

    def test_a_click_while_the_window_is_made_in_pieces_gets_that_window_whole(self):
        """#409: nobody sees half of it, and it is not built twice."""
        self.pieces = [True] * 10 ** 6
        host = self.start(settle=False)
        self.assertTrue(pump(lambda: self.window.build_piece.call_count > 3))
        self.assertIsNone(host.settings_window)
        self.window.finish.assert_not_called()
        host.show_window()
        self.window.finish.assert_called_once_with()
        self.window.bring_to_front.assert_called_once_with()
        self.window.set_runtime_provider.assert_called_once_with(host.runtime_facts)
        pieces = self.window.build_piece.call_count
        self.assertTrue(pump(lambda: host.correction_popup is not None))
        self.assertEqual(self.window.build_piece.call_count, pieces)
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])

    def test_a_second_launch_while_the_window_is_made_in_pieces_shows_it_whole(self):
        self.pieces = [True] * 10 ** 6
        host = self.start(settle=False)
        self.assertTrue(pump(lambda: self.window.build_piece.call_count > 3))
        order = mock.Mock()
        order.attach_mock(self.window.finish, 'finish')
        order.attach_mock(self.window.bring_to_front, 'bring_to_front')
        sock = mock.MagicMock(name='sock')
        sock.canReadLine.return_value = True
        sock.readLine.return_value = (single_instance.SHOW_REQUEST + '\n').encode()
        host.on_ipc_ready(sock)
        self.assertEqual(order.mock_calls, [mock.call.finish(), mock.call.bring_to_front()])
        self.assertEqual(self.events, ['tray', 'AppWindow'])

    def test_a_correction_in_the_first_seconds_gets_its_popup_at_once(self):
        """#409: the hotkey does not wait for a quiet moment, neither with the window half made ..."""
        self.pieces = [True] * 10 ** 6
        host = self.start(settle=False)
        self.assertTrue(pump(lambda: self.window.build_piece.call_count > 3))
        host.toggle_correction_popup()
        self.window.finish.assert_called_once_with()
        self.popup.toggle.assert_called_once_with()
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])

    def test_a_correction_before_the_queue_has_begun_gets_its_popup_at_once(self):
        """... nor while the queue waits for its first piece."""
        with mock.patch.object(main.update_blockers, 'find', return_value=['a dictation']):
            host = self.start(settle=False)
            self.assertTrue(pump(lambda: getattr(host, 'idle_queue', None) is not None))
            self.assertEqual(self.events, ['tray'])
            host.toggle_correction_popup()
        self.popup.toggle.assert_called_once_with()
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])

    def test_what_the_engine_says_meanwhile_does_not_reach_the_half_made_window(self):
        """#409: it comes to the complete one, as it does to a window that is built later."""
        self.pieces = [True] * 10 ** 6
        host = self.start(settle=False)
        self.assertTrue(pump(lambda: self.window.build_piece.call_count > 3))
        host._show_reloading(True, 12.5, first=True)
        host._follow_model_switch()
        host.refresh_model_review()
        main._tell_window_the_engine_changed(host)
        main._offer_new_model(host)
        host.engine_notice = 'a notice'
        with mock.patch('whispernib.engine_notice.pending', return_value=True):
            main._show_engine_notice_line(host)
            self.assertEqual({call[0] for call in self.window.mock_calls}, {'build_piece'})
            host.show_window()
        self.window.set_reloading.assert_called_with(True, 12.5, first=True)
        self.window.set_engine_notice.assert_called_with('a notice')

    def test_a_piece_that_fails_leaves_no_half_window_behind(self):
        self.window.build_piece.side_effect = RuntimeError('a page')
        host = self.start(settle=False)
        self.assertTrue(pump(lambda: self.window.build_piece.called))
        self.assertTrue(pump(lambda: host.correction_popup is not None))
        self.window.finish.assert_not_called()
        self.assertEqual(self.events, ['tray', 'AppWindow', 'AppWindow', 'CorrectionPopup'])

    def test_the_tray_is_given_a_callback_that_builds_the_window(self):
        with mock.patch.object(main, 'Tray') as tray_cls, \
                mock.patch.object(main.WhisperWriterApp, 'create_tray_icon',
                                  REAL_CREATE_TRAY_ICON):
            host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
            main.QObject.__init__(host)
            host.app = APP
            host.settings_window = None
            host.correction_popup = None
            host.create_tray_icon()
        kwargs = tray_cls.call_args.kwargs
        kwargs['on_open_window']()
        self.window.bring_to_front.assert_called_once_with()
        self.assertEqual(self.events, ['AppWindow'])

    def test_a_wake_request_from_a_second_launch_shows_the_window(self):
        host = self.start(settle=False)
        sock = mock.MagicMock(name='sock')
        sock.canReadLine.return_value = True
        sock.readLine.return_value = (single_instance.SHOW_REQUEST + '\n').encode()
        host.on_ipc_ready(sock)
        sock.write.assert_called_once_with(single_instance.SHOW_ACK)
        self.window.bring_to_front.assert_called_once_with()
        sock.disconnectFromServer.assert_called_once_with()

    def test_the_first_run_notice_window_comes_after_the_tray(self):
        host = self.start(settle=False)
        host.show_window()               # what the constructor calls on a first run
        self.assertEqual(self.events, ['tray', 'AppWindow'])
        self.window.bring_to_front.assert_called_once_with()

    def test_the_correction_popup_opens_from_the_tray_before_it_is_built(self):
        host = self.start(settle=False)
        host.input_simulator.target_window_id = 'TARGET'
        host.open_correction_popup_from_tray()
        self.popup.open_popup.assert_called_once_with('TARGET', from_tray=True)
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])

    def test_the_toggle_request_and_the_hotkey_build_the_popup_too(self):
        host = self.start(settle=False)
        sock = mock.MagicMock(name='sock')
        sock.canReadLine.return_value = True
        sock.readLine.return_value = b'toggle\n'
        host.on_ipc_ready(sock)
        self.popup.toggle.assert_called_once_with()
        host.toggle_correction_popup()    # the Windows hotkey's callback
        self.assertEqual(self.popup.toggle.call_count, 2)
        self.assertEqual(self.events, ['tray', 'AppWindow', 'CorrectionPopup'])

    def test_the_popup_is_built_over_the_windows_state(self):
        from whispernib.ui.correction_panel import CorrectionState
        state = mock.Mock(spec=CorrectionState)
        self.window.correction_state = state
        seen = []
        host = self.start(settle=False)
        with mock.patch.object(main, 'CorrectionPopup',
                               lambda state=None: seen.append(state) or self.popup):
            host.open_correction_popup()
        self.assertEqual(seen, [state])

    def test_a_finished_dictation_before_the_popup_exists_is_harmless(self):
        host = self.start(settle=False)
        host.chime = mock.Mock()
        host.typist = mock.Mock()
        host.daily_stats = None
        host.key_listener = mock.Mock()
        main.WhisperWriterApp.on_transcription_complete(host, 'text')    # no popup to refresh
        self.assertEqual(self.events, ['tray'])


class WhatTheWindowMissed(Base):
    """State pushed to the window while it did not exist reaches it when it is built."""

    def test_an_engine_load_in_progress_is_shown_on_the_late_window(self):
        host = self.start(settle=False)
        host._show_reloading(True, 12.5, first=True)     # load_engine()'s call
        self.assertIsNone(host.settings_window)
        host.show_window()
        self.window.set_reloading.assert_called_with(True, 12.5, first=True)

    def test_a_load_that_has_finished_is_not_replayed_as_loading(self):
        host = self.start(settle=False)
        host._show_reloading(True, None)
        host._show_reloading(False)
        host.show_window()
        self.window.set_reloading.assert_called_with(False, None)

    def test_the_model_review_notice_is_set_once_the_first_engine_has_arrived(self):
        host = self.start()
        self.assertFalse(host._engine_loading)
        # the window was built after the engine (or before it: the notice is then _engine_loaded's)
        with mock.patch.object(host, 'refresh_model_review') as review:
            host.settings_window = None
            host._components_ready = True
            host._ensure_settings_window()
        review.assert_called_once_with()

    def test_the_hotkey_controller_made_before_the_window_is_handed_over_later(self):
        host = self.start(settle=False)
        controller = mock.Mock(name='controller')
        host.hotkey_controller = controller
        host.show_window()
        self.window.set_hotkey_controller.assert_called_once_with(controller)


class Wiring(Base):
    def test_the_host_never_owns_a_real_token_rate_store(self):
        from whispernib import token_rate
        self.start()
        self.assertNotIsInstance(self.host.token_rates, token_rate.TokenRateStore)

    def test_a_stub_host_that_never_ran_initialize_components_gets_a_window_unwired(self):
        # main.WhisperWriterApp.launch tests mock initialize_components: the window is then
        # only connected, and wired by initialize_components if that ever runs.
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = None
        window = host._ensure_settings_window()
        self.assertIs(window, self.window)
        self.window.set_runtime_provider.assert_not_called()
        self.assertIs(host._ensure_settings_window(), window)     # built once


class TheFirstStartAfterAnUpdate(Base):
    """#575: Windows shows one notification of a program at a time, and the start after an update sends
    several at once: "updated to" was replaced before anybody could read it. So the last one of them,
    "ready", says it again. The real update controller, the real start."""

    VERSION = '0.6.0'

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

        def setup_updater(host):
            upd = SimpleNamespace(installed=self.VERSION, check=lambda: (None, []))
            host.update_controller = update_ui.UpdateController(
                host.notify, lambda: None, auto_check=False, upd=upd, reason='', updates_dir=self.folder)
            self.addCleanup(host.update_controller._relay.deleteLater)

        patcher = mock.patch.object(main.WhisperWriterApp, 'setup_updater', setup_updater)
        patcher.start()
        self.addCleanup(patcher.stop)

    def notices(self, exit_code=0, use_api=False):
        """The texts of all notices, as run() and the start send them."""
        ConfigManager.set_config_value(use_api, 'model_options', 'use_api')
        with open(os.path.join(self.folder, updater.RESULT_FILE), 'w', encoding='utf-8') as f:
            json.dump({'version': self.VERSION, 'exit_code': exit_code}, f)
        host = self.start(settle=False)
        host.notify(main.TRAY_HINT_TITLE, 'the hint that run() gives at once')
        self.assertTrue(pump(lambda: not host._engine_loading), 'the engine never arrived')
        self.assertTrue(pump(lambda: host.correction_popup is not None))
        return [call.args[1] for call in main.WhisperWriterApp.notify.call_args_list]

    def told_last(self, notices):
        hint = notices.index('the hint that run() gives at once')
        later = notices[hint + 1:]
        self.assertEqual(len(later), 1, notices)
        return later[0]

    def test_the_last_notice_says_the_version_and_that_one_can_dictate(self):
        for use_api in (False, True):
            with self.subTest(use_api=use_api):
                main.WhisperWriterApp.notify.reset_mock()
                last = self.told_last(self.notices(use_api=use_api))
                self.assertIn('Updated to 0.6.0.', last)
                self.assertIn('Ready: you can dictate now.', last)

    def test_the_call_to_restart_windows_is_said_there_too(self):
        last = self.told_last(self.notices(exit_code=3010))
        self.assertIn('Restart Windows now', last)

    def test_a_failed_update_is_not_followed_by_ready(self):
        notices = self.notices(exit_code=1602)
        self.assertEqual(notices[-1], 'the hint that run() gives at once', notices)


if __name__ == '__main__':
    unittest.main()
