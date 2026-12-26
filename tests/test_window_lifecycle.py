# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Closing a window must not end WhisperWriter, and the settings window must be a real window.

Why (2026-12-03, a colleague on Windows with the MSI): the frameless settings window had no
way to be closed or minimised that did not kill the app -- the main window's close button
quit, and with the main window hidden after Start, closing the settings window closed the
last visible window, which quits a Qt application by default.

Run: DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_window_lifecycle
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QScrollArea, QSystemTrayIcon)

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.buttons import Button  # noqa: E402


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so every window a test leaves behind would stay alive and each later
    theme restyle would walk it again."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

from app_timer_support import running_timers, stop_timers  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter.ui.widgets.inputs import TextInput  # noqa: E402
from whisperwriter.ui.widgets.modal import REJECT, Modal  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402


def patched_config(testcase):
    """A ConfigManager holding the schema defaults, with reload_config() put back to them
    instead of reading the developer's real src/config.yaml."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    # #235: with the preview on, status_facts() of an app built here starts a worker that nobody
    # joins, and it reads what the NEXT test has patched; test_preview_needs.py tests that worker
    cm.config['misc']['whisper_stream_preview'] = False

    def reload_defaults():
        cm.config = cm.load_default_config()

    for p in (mock.patch.object(ConfigManager, '_instance', cm),
              mock.patch.object(ConfigManager, 'reload_config', reload_defaults)):
        p.start()
        testcase.addCleanup(p.stop)
    return cm


class QuitPolicy(unittest.TestCase):
    def test_helper_turns_quit_on_last_window_closed_off(self):
        self.addCleanup(APP.setQuitOnLastWindowClosed, APP.quitOnLastWindowClosed())
        APP.setQuitOnLastWindowClosed(True)
        main.keep_running_without_windows(APP)
        self.assertFalse(APP.quitOnLastWindowClosed())

    def launch(self, config_exists, seeded=False):
        """WhisperWriterApp() with the components and the window stubbed."""
        fake_app = mock.MagicMock()
        window = mock.MagicMock()
        # No application object yet (0.2.1: the constructor reuses one single_instance made).
        qapp = mock.MagicMock(return_value=fake_app)
        qapp.instance.return_value = None
        with mock.patch.object(main, 'QApplication', qapp), \
                mock.patch.object(main.ConfigManager, 'initialize'), \
                mock.patch.object(main.ConfigManager, 'config_file_exists', return_value=config_exists), \
                mock.patch.object(main, 'AppWindow', return_value=window), \
                mock.patch.object(main.WhisperWriterApp, 'initialize_components') as init, \
                mock.patch.object(main.WhisperWriterApp, 'notify') as notify, \
                mock.patch.object(main, 'apply_theme') as apply_theme, \
                mock.patch.object(main.ConfigManager, 'get_config_value', return_value='zh_TW'), \
                mock.patch.object(main.models, 'ensure_models_dir') as ensure_models, \
                mock.patch.object(main.i18n, 'apply', return_value='zh_TW') as apply_language:
            # 0.2.1 #63: the start-up creates the models folder; stubbed, so a test never
            # touches the developer's real data folder
            main.WhisperWriterApp(config_seeded=seeded)
        self.ensure_models = ensure_models
        self.apply_language = apply_language
        return fake_app, window, init, notify, apply_theme

    def test_the_interface_language_is_installed_before_the_window(self):
        # rc.4 wave F: misc.ui_language (or the system's language) before any text exists
        fake_app, window, *_ = self.launch(config_exists=True)
        self.apply_language.assert_called_once_with('zh_TW', fake_app)

    def test_app_init_applies_it(self):
        fake_app, window, init, _notify, apply_theme = self.launch(config_exists=False)
        apply_theme.assert_called_once_with(fake_app)  # the theme, before any window
        fake_app.setQuitOnLastWindowClosed.assert_called_once_with(False)
        init.assert_called_once_with()                 # M3: everything starts at launch
        window.bring_to_front.assert_called_once_with()  # M5: first run shows the window

    def test_later_launch_starts_in_the_tray_with_one_notice(self):
        _app, window, _init, notify, _theme = self.launch(config_exists=True)
        window.bring_to_front.assert_not_called()
        window.show.assert_not_called()
        notify.assert_called_once_with(main.TRAY_HINT_TITLE, main.tr(main.LAUNCH_HINT_MESSAGE))

    def test_msi_first_run_with_a_seeded_config_opens_the_window(self):
        # The frozen build writes config.yaml from default-config.yaml before the app starts
        # (app_paths.prepare_frozen_environment), so "no config file" is never true there.
        _app, window, _init, notify, _theme = self.launch(config_exists=True, seeded=True)
        window.bring_to_front.assert_called_once_with()
        notify.assert_not_called()


def build_app(testcase, window=None):
    """The real initialize_components() with everything but the window stubbed."""
    host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
    main.QObject.__init__(host)
    host.settings_window = window if window is not None else mock.MagicMock()
    host.app = APP
    patches = [mock.patch.object(main, name) for name in (
        'InputSimulator', 'KeyListener', 'RecIndicator', 'CorrectionPopup')]
    patches += [mock.patch.object(main, 'create_local_model'),
                mock.patch.object(main.WhisperWriterApp, 'start_ipc_server'),
                mock.patch.object(main.WhisperWriterApp, 'create_tray_icon'),
                mock.patch.object(main.WhisperWriterApp, 'exit_app'),
                mock.patch.object(main.WhisperWriterApp, 'notify')]
    mocks = [p.start() for p in patches]
    for p in patches:
        testcase.addCleanup(p.stop)
    # never the real per-day counters of the user (#16): the host gets a mock to count into
    # nor the real ring of token rates (#27): a timing fed to the host would be appended to the
    # user's token-rate.bin
    for module in (main.daily_stats, main.token_rate):
        patch = mock.patch.object(module, 'default')
        patch.start()
        testcase.addCleanup(patch.stop)
    host.key_listener_cls = mocks[1]
    host.exit_app_mock, host.notify_mock = mocks[-2], mocks[-1]
    host.initialize_components()
    # #50: the engine is built on a worker thread and handed over through the event loop; wait
    # for that here, so a test that sets local_model afterwards is not overwritten later.
    import time
    deadline = time.monotonic() + 10
    while host._engine_loading and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(0.005)
    testcase.assertFalse(host._engine_loading, 'the engine was never handed over')
    # #69: the popup is built once the engine has arrived; drain it while CorrectionPopup is
    # still patched, and let nothing queued outlive the test
    deadline = time.monotonic() + 10
    while getattr(host, 'correction_popup', None) is None and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(0.005)
    testcase.addCleanup(setattr, host, '_shutting_down', True)
    testcase.addCleanup(drop_error_toaster, host)
    testcase.addCleanup(stop_timers, host)
    return host


class TheTestsLeaveNoTimer(unittest.TestCase):
    def test_none_runs_after_the_clean_up(self):
        test = unittest.TestCase()
        patched_config(test)
        host = build_app(test)
        try:
            self.assertIn(host.key_timer, running_timers(host))       # control: there is one to stop
            host.pause_watch._wake()                                  # as when a window has the focus
            self.assertTrue(host.pause_watch.running())
        finally:
            test.doCleanups()
        self.assertEqual(running_timers(host), [])


def drop_error_toaster(host):
    """Hide and really delete the failure toast a test made the host show (`show_error` builds
    it on the first failure). Left shown it is repainted by the next module's `processEvents`,
    and that paint is fomantic-qt's first read of its root em, which freezes the configuration
    before the module has applied its own theme."""
    from PySide6.QtCore import QCoreApplication, QEvent
    toaster = getattr(host, 'error_toaster', None)
    if toaster is not None:
        toaster.hide()
        toaster.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class OneWindow(unittest.TestCase):
    """rc.4 wave E: the main window is merged into the settings window (ui.app_window)."""

    def setUp(self):
        patched_config(self)

    def test_key_listener_starts_at_launch(self):
        host = build_app(self)
        host.key_listener.start.assert_called_once_with()
        self.assertFalse(hasattr(host, 'main_window'))

    def test_the_old_main_window_is_gone(self):
        self.assertFalse(hasattr(main, 'MainWindow'))
        self.assertFalse(os.path.exists(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'main_window.py')))
        self.assertFalse(os.path.exists(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'base_window.py')))

    def test_window_gets_the_runtime_hooks(self):
        window = mock.MagicMock()
        host = build_app(self, window)
        window.set_runtime_provider.assert_called_once_with(host.runtime_facts)
        window.set_log_folder_opener.assert_called_once_with(host.open_log_folder)
        window.set_update_controller.assert_called_once()
        controller, reason = window.set_update_controller.call_args.args
        self.assertIsNone(controller)                 # source run: no updater
        self.assertTrue(reason)

    def test_runtime_facts(self):
        host = build_app(self)
        host.key_listener.active_backend = type('PynputBackend', (), {})()
        with mock.patch('whisperwriter.sound_devices.list_input_devices', return_value=(['Mic'], 'Mic')):
            facts = host.runtime_facts()
        self.assertEqual(facts['key_listener_backend'], 'PynputBackend')
        self.assertEqual(facts['input_devices'], ['Mic'])
        # the diagnostics page shows the chords as one text, joined with ', '
        self.assertEqual(facts['activation_keys'], 'ctrl+shift+space')
        self.assertEqual(ConfigManager.get_config_value('recording_options', 'activation_key'),
                         ['ctrl+shift+space'])


class NoPause(unittest.TestCase):
    """rc.5 item 20: there is no pause. Once started the app always listens for the activation
    key; to stop listening the user exits the program (tray 「結束」)."""

    def setUp(self):
        patched_config(self)
        self.host = build_app(self)
        self.host.start_result_thread = mock.MagicMock()

    def test_an_activation_always_starts_a_recording(self):
        self.host.on_activation()
        self.host.start_result_thread.assert_called_once_with()

    def test_the_pause_state_and_its_entry_points_are_gone(self):
        self.assertFalse(hasattr(self.host, 'paused'))
        self.assertFalse(hasattr(main.WhisperWriterApp, 'set_paused'))
        self.assertFalse(hasattr(main.WhisperWriterApp, 'on_tray_activated'))

    def test_the_window_has_no_pause_signal_or_button(self):
        from whisperwriter.ui.app_window import AppWindow
        window = AppWindow()
        self.addCleanup(dispose, window)
        self.assertFalse(hasattr(window, 'pauseToggled'))
        self.assertFalse(hasattr(window, 'set_paused'))
        self.assertIsNone(window.findChild(Button, 'status_pause_button'))

    def test_the_tray_has_no_paused_tooltip_state(self):
        from whisperwriter import tray
        self.assertNotIn('paused', tray.TRAY_STATES)


class NotifyViaTray(unittest.TestCase):
    def test_notify_goes_through_the_tray(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.tray = mock.MagicMock()
        host.notify('WhisperNib', 'hello')
        host.tray.show_message.assert_called_once_with('WhisperNib', 'hello')


class WindowClose(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        from whisperwriter.ui.app_window import AppWindow
        self.window = AppWindow()
        self.addCleanup(dispose, self.window)
        self.host = build_app(self, self.window)
        self.host.connect_window()

    def test_close_hides_and_does_not_exit(self):
        self.window.show()
        with mock.patch.object(main.QApplication, 'quit') as quit_:
            self.window.close()
        self.assertFalse(self.window.isVisible())
        self.host.exit_app_mock.assert_not_called()
        quit_.assert_not_called()

    def test_balloon_once_per_session(self):
        for _ in range(2):
            self.window.show()
            self.window.close()
        self.host.notify_mock.assert_called_once_with(
            # rc.4 wave F: the tray item is 「結束」 in zh_TW, so the hint names it so
            'WhisperNib', 'WhisperNib 仍在系統匣執行，從系統匣選單選「結束」結束')

    def test_no_balloon_after_the_launch_notice(self):
        self.host._tray_hint_shown = True     # the launch said it already
        self.window.show()
        self.window.close()
        self.host.notify_mock.assert_not_called()

    def test_main_window_no_longer_has_a_quit_signal(self):
        # Exit is still reachable from the tray menu (exit_app, which cleans up); the window
        # has no way to trigger it.
        self.assertTrue(callable(main.WhisperWriterApp.exit_app))
        self.assertFalse(hasattr(self.window, 'closeApp'))


class SettingsClose(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        patch = mock.patch.object(sw, 'ask_unapplied', return_value='discard')
        self.question = patch.start()
        self.addCleanup(patch.stop)
        self.w = sw.SettingsWindow()
        self.addCleanup(dispose, self.w)
        self.closed = []
        self.w.settings_closed.connect(lambda: self.closed.append(1))

    def checkbox(self):
        # a toggle the default (local) mode shows; use_api is a mode switch's
        # buttons since 0.2.1 #59
        return self.w.findChild(Toggle, 'model_options_local_vad_filter_input')

    def edit_something(self):
        box = self.checkbox()
        box.setChecked(not box.isChecked())
        return box

    # --- shape of the window ---------------------------------------------------------

    def test_native_frame_not_frameless(self):
        self.assertFalse(self.w.windowFlags() & Qt.FramelessWindowHint)
        self.assertFalse(self.w.testAttribute(Qt.WA_TranslucentBackground))
        self.assertGreater(self.w.maximumWidth(), 10000)  # not setFixedSize: resizable
        self.assertLess(self.w.minimumHeight(), self.w.height() + 1)

    def test_every_tab_scrolls(self):
        self.assertGreater(self.w.tabs.count(), 1)
        for i in range(self.w.tabs.count()):
            self.assertIsInstance(self.w.tabs.widget(i), QScrollArea, self.w.tabs.tabText(i))
            self.assertTrue(self.w.tabs.widget(i).widgetResizable())

    def test_setting_widgets_still_found_inside_the_scroll_areas(self):
        self.assertIsNotNone(self.checkbox())
        self.assertGreater(len(self.w.widget_values()), 20)

    def test_initial_size_fits_the_screen(self):
        available = QApplication.primaryScreen().availableGeometry()
        self.assertLessEqual(self.w.height(), available.height())
        self.assertLessEqual(self.w.width(), available.width())

    def test_small_screen_caps_size_and_minimum(self):
        # 1366x768 at 125 % is 1093x614 logical pixels, minus a taskbar.
        screen = mock.MagicMock()
        screen.availableGeometry.return_value = QRect(0, 0, 1093, 574)
        with mock.patch.object(sw.QGuiApplication, 'primaryScreen', return_value=screen):
            w = sw.SettingsWindow()
        self.addCleanup(dispose, w)
        self.assertLessEqual(w.height(), 574)
        self.assertLessEqual(w.minimumHeight(), w.height())
        self.assertLessEqual(w.minimumWidth(), w.width())

    def test_buttons_row(self):
        names = [b.objectName() for b in self.w.findChildren(Button)
                 if b.objectName().startswith('settings_')]
        self.assertEqual(names, ['settings_restart_now_button', 'settings_reset_button',
                                 'settings_apply_button', 'settings_ok_button'])
        # rc.5 item 4: no Cancel / Close button; the title bar's X closes
        self.assertEqual(self.w.findChild(Button, 'settings_ok_button').text(), '確定')

    # --- closing ---------------------------------------------------------------------

    def test_clean_close_is_silent(self):
        self.w.show()
        self.w.close()
        self.question.assert_not_called()
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.closed, [1])

    def test_clean_close_by_ok_and_escape(self):
        for how in ('ok', 'escape'):
            self.w.show()
            if how == 'ok':
                self.w.findChild(Button, 'settings_ok_button').click()
            else:
                QTest.keyClick(self.w, Qt.Key_Escape)
            self.assertFalse(self.w.isVisible(), how)
        self.question.assert_not_called()

    def test_untouched_window_with_api_key_in_env_is_clean(self):
        # The API key field is filled from the environment, not from the config.
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test-not-a-key'}):
            w = sw.SettingsWindow()
        self.addCleanup(dispose, w)
        w.show()
        w.close()
        self.question.assert_not_called()
        self.assertFalse(w.isVisible())

    def test_dirty_close_asks_in_zh_tw(self):
        self.question.return_value = 'keep'
        self.w.show()
        self.edit_something()
        self.w.close()
        self.question.assert_called_once_with(self.w)

    def test_answering_keep_editing_keeps_window_and_edits(self):
        self.question.return_value = 'keep'
        self.w.show()
        box = self.edit_something()
        changed = box.isChecked()
        self.w.close()
        self.assertTrue(self.w.isVisible())
        self.assertEqual(box.isChecked(), changed)
        self.assertEqual(self.closed, [])

    def test_answering_discard_reverts_and_closes(self):
        self.w.show()
        box = self.checkbox()
        original = box.isChecked()
        self.edit_something()
        self.w.close()
        self.assertFalse(self.w.isVisible())
        self.assertEqual(box.isChecked(), original)
        self.assertEqual(self.closed, [1])
        # Reopened, it is clean again: nothing to ask about.
        self.question.reset_mock()
        self.w.show()
        self.w.close()
        self.question.assert_not_called()

    def test_text_edit_counts_as_dirty(self):
        self.w.show()
        edit = next(e for e in self.w.findChildren(TextInput) if e.objectName().endswith('_input'))
        edit.setText(edit.text() + 'x')
        self.question.return_value = 'keep'
        self.w.close()
        self.question.assert_called_once()

    def test_editing_back_to_the_original_is_clean(self):
        self.w.show()
        self.edit_something()
        self.edit_something()
        self.w.close()
        self.question.assert_not_called()

    def test_apply_then_close_does_not_ask(self):
        self.w.show()
        self.edit_something()
        with mock.patch.object(sw, 'credentials'), \
                mock.patch.object(ConfigManager, 'save_config'), \
                mock.patch.dict(os.environ):
            self.w.apply_settings()
        self.assertTrue(self.w.isVisible())        # Apply keeps the window open (rc.5 item 4)
        self.w.close()
        self.question.assert_not_called()
        self.assertFalse(self.w.isVisible())

    def test_reset_makes_it_clean(self):
        self.w.show()
        self.edit_something()
        self.w.reset_settings()
        self.assertFalse(self.w.has_unsaved_changes())
        self.w.close()
        self.question.assert_not_called()


class KeysBehindAQuestion(unittest.TestCase):
    """A click beside the buttons of a question, then a key: the settings window behind it applied its
    settings (Enter) or went away under the question (Esc)."""
    REAL_MODALS = True          # tests/modal_guard.py

    def setUp(self):
        self.cm = patched_config(self)
        self.w = sw.SettingsWindow()
        self.addCleanup(dispose, self.w)
        patch = mock.patch.object(self.w, 'apply_settings', return_value='live')
        self.apply = patch.start()
        self.addCleanup(patch.stop)
        self.w.show()
        self.w.activateWindow()

    def ask(self, question, key):
        """The state just after `key`, sent to the window while `question()` waits: Qt chooses who
        gets it. Then the question is answered with "no"."""
        seen = {}

        def press():
            modal = Modal.running()
            if modal is None or modal.phase() != 'shown':
                QTimer.singleShot(20, press)
                return
            title = QPoint(modal.box_geometry().toRect().center().x(), modal.box_geometry().toRect().top() + 12)
            QTest.mouseClick(self.w.windowHandle(), Qt.LeftButton, Qt.NoModifier, modal.mapTo(self.w, title))
            seen['focus'] = QApplication.focusWidget()
            QTest.keyClick(self.w.windowHandle(), key)
            seen['waits'] = modal.phase() == 'shown'
            seen['window'] = self.w.isVisible()
            if seen['waits']:
                modal.finish_with(REJECT)
        QTimer.singleShot(0, press)
        question()
        self.assertIsNone(seen.pop('focus'))        # (control: the click took the focus from the buttons)
        return {**seen, 'applied': self.apply.call_count}

    def delete(self):
        Modal.confirm(self.w, '刪除？', '確定要刪除嗎？')

    def close_with_edits(self):
        box = self.w.findChild(Toggle, 'model_options_local_vad_filter_input')
        box.setChecked(not box.isChecked())
        self.w.close()

    ANSWERED = {'waits': False, 'window': True, 'applied': 0}
    NOTHING = {'waits': True, 'window': True, 'applied': 0}

    def test_escape_answers_the_question_before_a_delete(self):
        self.assertEqual(self.ask(self.delete, Qt.Key_Escape), self.ANSWERED)

    def test_escape_answers_the_question_about_the_edits(self):
        self.assertEqual(self.ask(self.close_with_edits, Qt.Key_Escape), self.ANSWERED)

    def test_enter_before_a_delete_does_not_apply_the_settings(self):
        self.assertEqual(self.ask(self.delete, Qt.Key_Return), self.NOTHING)

    def test_enter_at_the_question_about_the_edits_does_not_apply_them(self):
        self.assertEqual(self.ask(self.close_with_edits, Qt.Key_Return), self.NOTHING)


class FirstRun(unittest.TestCase):
    """No config file: the components start at launch with the defaults (rc.4 wave E), so
    closing the window on first run only hides it -- no second start, no dialog."""

    def test_closing_on_first_run_hides_to_the_tray(self):
        patched_config(self)
        from whisperwriter.ui.app_window import AppWindow
        window = AppWindow()
        self.addCleanup(dispose, window)
        host = build_app(self, window)
        host.connect_window()
        with mock.patch.object(main.ConfigManager, 'config_file_exists', return_value=False), \
                mock.patch.object(main.WhisperWriterApp, 'initialize_components') as init:
            window.show()
            window.close()
        self.assertFalse(window.isVisible())
        init.assert_not_called()
        host.notify_mock.assert_called_once()


class BackendNoticesAndLogs(unittest.TestCase):
    """0.1.2: the whisper.cpp backend's tray notifications, and 「開啟記錄資料夾」."""

    def host(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.app = APP
        host.settings_window = mock.MagicMock()
        return host

    def test_pending_and_later_notices_reach_notify(self):
        from whisperwriter import whispercpp_backend as wcpp
        backend = wcpp.WhisperCppBackend.__new__(wcpp.WhisperCppBackend)
        backend.notify, backend.pending_notices = None, [('t1', 'm1')]
        backend._notice_lock = __import__('threading').Lock()
        backend.server_log = wcpp.ServerLog(None)
        host = self.host()
        host.local_model = backend
        with mock.patch.object(main.WhisperWriterApp, 'notify') as notify:
            host.attach_backend_notices()
            notify.assert_called_once_with('t1', 'm1')
            # from another thread later: the queued signal delivers it on the GUI thread
            import threading
            t = threading.Thread(target=backend._notice, args=('t2', 'm2'))
            t.start()
            t.join()
            APP.processEvents()
            notify.assert_called_with('t2', 'm2')

    def test_no_backend_no_wiring(self):
        host = self.host()
        host.local_model = None          # API mode
        host.attach_backend_notices()    # nothing to attach, no error

    def test_open_log_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, 'WhisperWriter', 'logs')
            with mock.patch.object(main.app_paths, 'log_dir', return_value=target), \
                    mock.patch.object(main.QDesktopServices, 'openUrl', return_value=True) as open_url:
                self.host().open_log_folder()
            self.assertTrue(os.path.isdir(target), 'created if missing')
            self.assertEqual(open_url.call_args.args[0].toLocalFile(), target)

    def test_tray_menu_has_the_item(self):
        host = self.host()
        with mock.patch.object(QSystemTrayIcon, 'show'):
            host.create_tray_icon()
        self.addCleanup(host.tray_icon.hide)
        labels = [a.text() for a in host.tray_icon.contextMenu().actions()]
        self.assertIn('開啟記錄資料夾', labels)
        self.assertLess(labels.index('開啟記錄資料夾'), labels.index('結束'))   # Exit

    def test_tray_settings_item_opens_the_window(self):
        # rc.4 wave E: one 「設定」 item replaces 'WhisperWriter Main Menu' and 'Open Settings'
        host = self.host()
        with mock.patch.object(QSystemTrayIcon, 'show'):
            host.create_tray_icon()
        self.addCleanup(host.tray_icon.hide)
        actions = {a.text(): a for a in host.tray_icon.contextMenu().actions()}
        self.assertEqual(list(actions)[0], '設定')
        self.assertNotIn('WhisperWriter Main Menu', actions)
        self.assertNotIn('Open Settings', actions)
        actions['設定'].trigger()
        host.settings_window.bring_to_front.assert_called_once_with()


class FlashAttnSetting(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)

    def test_button_group_shows_the_setting(self):
        # Three options: a Semantic button group (ui-design.md: fewer than 4 options).
        mo = self.cm.config['model_options']
        mo['local']['backend'] = 'whispercpp'
        for stored, shown in (('auto', 'auto'), ('on', 'on'), (False, 'off'), (True, 'on')):
            mo['whispercpp']['flash_attn'] = stored    # False/True: a hand-written bare off/on
            window = sw.SettingsWindow()
            self.addCleanup(dispose, window)
            group = window.findChild(sw.ButtonGroup, 'model_options_whispercpp_flash_attn_input')
            self.assertIsNotNone(group)
            self.assertEqual(group.options(), ['auto', 'on', 'off'])
            self.assertEqual(group.value(), shown, stored)
            self.assertIsNone(window.settings['model_options.whispercpp.flash_attn'].validate())


if __name__ == '__main__':
    unittest.main()
