# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Closing a window must not end WhisperWriter, and the settings window must be a real window.

Why (2026-12-03, a colleague on Windows with the MSI): the frameless settings window had no
way to be closed or minimised that did not kill the app -- the main window's close button
quit, and with the main window hidden after Start, closing the settings window closed the
last visible window, which quits a Qt application by default.

Run: DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_window_lifecycle
"""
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

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QLineEdit, QPushButton, QScrollArea, QSystemTrayIcon)

APP = QApplication.instance() or QApplication(sys.argv)

import main  # noqa: E402
from utils import ConfigManager  # noqa: E402
from ui import settings_window as sw  # noqa: E402
from ui.status_window import StatusWindow  # noqa: E402

REAL_CONFIRM_DISCARD = sw.confirm_discard


def patched_config(testcase):
    """A ConfigManager holding the schema defaults, with reload_config() put back to them
    instead of reading the developer's real src/config.yaml."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()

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
        with mock.patch.object(main, 'QApplication', return_value=fake_app), \
                mock.patch.object(main.ConfigManager, 'initialize'), \
                mock.patch.object(main.ConfigManager, 'config_file_exists', return_value=config_exists), \
                mock.patch.object(main, 'AppWindow', return_value=window), \
                mock.patch.object(main.WhisperWriterApp, 'initialize_components') as init, \
                mock.patch.object(main.WhisperWriterApp, 'notify') as notify, \
                mock.patch.object(main, 'apply_theme') as apply_theme, \
                mock.patch.object(main.ConfigManager, 'get_config_value', return_value='zh_TW'), \
                mock.patch.object(main.i18n, 'apply', return_value='zh_TW') as apply_language:
            main.WhisperWriterApp(config_seeded=seeded)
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
        'InputSimulator', 'KeyListener', 'StatusWindow', 'RecIndicator', 'CorrectionPopup')]
    patches += [mock.patch.object(main, 'create_local_model'),
                mock.patch.object(main.WhisperWriterApp, 'start_ipc_server'),
                mock.patch.object(main.WhisperWriterApp, 'create_tray_icon'),
                mock.patch.object(main.WhisperWriterApp, 'exit_app'),
                mock.patch.object(main.WhisperWriterApp, 'notify')]
    mocks = [p.start() for p in patches]
    for p in patches:
        testcase.addCleanup(p.stop)
    host.key_listener_cls = mocks[1]
    host.exit_app_mock, host.notify_mock = mocks[-2], mocks[-1]
    host.initialize_components()
    return host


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
        self.assertFalse(os.path.exists(os.path.join(REPO, 'src', 'ui', 'main_window.py')))
        self.assertFalse(os.path.exists(os.path.join(REPO, 'src', 'ui', 'base_window.py')))

    def test_window_gets_the_runtime_hooks(self):
        window = mock.MagicMock()
        host = build_app(self, window)
        window.set_runtime_provider.assert_called_once_with(host.runtime_facts)
        window.set_log_folder_opener.assert_called_once_with(host.open_log_folder)
        window.set_update_check.assert_called_once()
        check, reason = window.set_update_check.call_args.args
        self.assertIsNone(check)                      # source run: no updater
        self.assertTrue(reason)

    def test_runtime_facts(self):
        host = build_app(self)
        host.key_listener.active_backend = type('PynputBackend', (), {})()
        with mock.patch('sound_devices.list_input_devices', return_value=(['Mic'], 'Mic')):
            facts = host.runtime_facts()
        self.assertEqual(facts['key_listener_backend'], 'PynputBackend')
        self.assertEqual(facts['input_devices'], ['Mic'])
        self.assertEqual(facts['activation_keys'],
                         ConfigManager.get_config_value('recording_options', 'activation_key'))


class Pause(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.host = build_app(self)
        self.host.start_result_thread = mock.MagicMock()

    def test_paused_activation_is_ignored_and_resume_restores_it(self):
        self.host.set_paused(True)
        self.host.on_activation()
        self.host.start_result_thread.assert_not_called()
        self.host.settings_window.set_paused.assert_called_with(True)
        self.host.set_paused(False)
        self.host._last_activation = float('-inf')
        self.host.on_activation()
        self.host.start_result_thread.assert_called_once_with()

    def test_the_window_toggle_reaches_the_app(self):
        window = mock.MagicMock()
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = window
        host.connect_window()
        connected = [c.args[0] for c in window.pauseToggled.connect.call_args_list]
        self.assertIn(host.set_paused, connected)


class WindowClose(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        from ui.app_window import AppWindow
        self.window = AppWindow()
        self.addCleanup(self.window.deleteLater)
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
            'WhisperWriter', 'WhisperWriter 仍在系統匣執行，從系統匣選單選「結束」結束')

    def test_no_balloon_after_the_launch_notice(self):
        self.host._tray_hint_shown = True     # the launch said it already
        self.window.show()
        self.window.close()
        self.host.notify_mock.assert_not_called()

    def test_tray_double_click_shows_the_window(self):
        self.window.hide()
        self.host.on_tray_activated(QSystemTrayIcon.Trigger)
        self.assertFalse(self.window.isVisible())
        self.host.on_tray_activated(QSystemTrayIcon.DoubleClick)
        self.assertTrue(self.window.isVisible())

    def test_main_window_no_longer_has_a_quit_signal(self):
        # Exit is still reachable from the tray menu (exit_app, which cleans up); the window
        # has no way to trigger it.
        self.assertTrue(callable(main.WhisperWriterApp.exit_app))
        self.assertFalse(hasattr(self.window, 'closeApp'))


class WindowFrames(unittest.TestCase):
    def test_status_window_stays_frameless(self):
        w = StatusWindow()
        self.addCleanup(w.deleteLater)
        self.assertTrue(w.windowFlags() & Qt.FramelessWindowHint)


class SettingsClose(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        patch = mock.patch.object(sw, 'confirm_discard', return_value=True)
        self.question = patch.start()
        self.addCleanup(patch.stop)
        self.w = sw.SettingsWindow()
        self.addCleanup(self.w.deleteLater)
        self.closed = []
        self.w.settings_closed.connect(lambda: self.closed.append(1))

    def checkbox(self):
        return self.w.findChild(QCheckBox, 'model_options_use_api_input')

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
        self.addCleanup(w.deleteLater)
        self.assertLessEqual(w.height(), 574)
        self.assertLessEqual(w.minimumHeight(), w.height())
        self.assertLessEqual(w.minimumWidth(), w.width())

    def test_buttons_row(self):
        names = [b.objectName() for b in self.w.findChildren(QPushButton)
                 if b.objectName().startswith('settings_')]
        self.assertEqual(names, ['settings_reset_button', 'settings_save_button', 'settings_close_button'])
        self.assertEqual(self.w.findChild(QPushButton, 'settings_close_button').text(), '關閉')

    # --- closing ---------------------------------------------------------------------

    def test_clean_close_is_silent(self):
        self.w.show()
        self.w.close()
        self.question.assert_not_called()
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.closed, [1])

    def test_clean_close_by_button_and_escape(self):
        for how in ('button', 'escape'):
            self.w.show()
            if how == 'button':
                self.w.findChild(QPushButton, 'settings_close_button').click()
            else:
                QTest.keyClick(self.w, Qt.Key_Escape)
            self.assertFalse(self.w.isVisible(), how)
        self.question.assert_not_called()

    def test_untouched_window_with_api_key_in_env_is_clean(self):
        # The API key field is filled from the environment, not from the config.
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test-not-a-key'}):
            w = sw.SettingsWindow()
        self.addCleanup(w.deleteLater)
        w.show()
        w.close()
        self.question.assert_not_called()
        self.assertFalse(w.isVisible())

    def test_dirty_close_asks_in_zh_tw(self):
        self.question.return_value = False
        self.w.show()
        self.edit_something()
        self.w.close()
        self.question.assert_called_once_with(self.w)

    def test_discard_question_is_a_themed_modal_with_a_safe_default(self):
        shown = []

        def fake_exec(modal):
            shown.append(modal)
            return 0       # rejected: Esc / 繼續編輯

        with mock.patch.object(sw.Modal, 'exec', fake_exec):
            answer = REAL_CONFIRM_DISCARD(self.w)    # setUp patched the module attribute
        self.assertFalse(answer)
        modal = shown[0]
        self.assertEqual(modal.text_label.text(), '設定有變更尚未儲存，要放棄變更並關閉嗎？')
        self.assertEqual(modal.primary_button().text(), '繼續編輯')   # Enter keeps the edits
        self.assertEqual([b.text() for b in modal.buttons()], ['放棄變更', '繼續編輯'])

    def test_answering_no_keeps_window_and_edits(self):
        self.question.return_value = False
        self.w.show()
        box = self.edit_something()
        changed = box.isChecked()
        self.w.close()
        self.assertTrue(self.w.isVisible())
        self.assertEqual(box.isChecked(), changed)
        self.assertEqual(self.closed, [])

    def test_answering_yes_reverts_and_closes(self):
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
        edit = next(e for e in self.w.findChildren(QLineEdit) if e.objectName().endswith('_input'))
        edit.setText(edit.text() + 'x')
        self.question.return_value = False
        self.w.close()
        self.question.assert_called_once()

    def test_editing_back_to_the_original_is_clean(self):
        self.w.show()
        self.edit_something()
        self.edit_something()
        self.w.close()
        self.question.assert_not_called()

    def test_save_then_close_does_not_ask(self):
        self.w.show()
        self.edit_something()
        with mock.patch.object(sw, 'set_key'), \
                mock.patch.object(ConfigManager, 'save_config'), \
                mock.patch.object(sw.Modal, 'message') as message:
            self.w.save_settings()
        message.assert_called_once()
        self.assertEqual(message.call_args.args[1], '設定已儲存')
        self.question.assert_not_called()
        self.assertFalse(self.w.isVisible())

    def test_reset_makes_it_clean(self):
        self.w.show()
        self.edit_something()
        self.w.reset_settings()
        self.assertFalse(self.w.has_unsaved_changes())
        self.w.close()
        self.question.assert_not_called()


class FirstRun(unittest.TestCase):
    """No config file: the components start at launch with the defaults (rc.4 wave E), so
    closing the window on first run only hides it -- no second start, no dialog."""

    def test_closing_on_first_run_hides_to_the_tray(self):
        patched_config(self)
        from ui.app_window import AppWindow
        window = AppWindow()
        self.addCleanup(window.deleteLater)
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
        import whispercpp_backend as wcpp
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
        with mock.patch.object(main.QSystemTrayIcon, 'show'):
            host.create_tray_icon()
        self.addCleanup(host.tray_icon.hide)
        labels = [a.text() for a in host.tray_icon.contextMenu().actions()]
        self.assertIn('開啟記錄資料夾', labels)
        self.assertLess(labels.index('開啟記錄資料夾'), labels.index('結束'))   # Exit

    def test_tray_settings_item_opens_the_window(self):
        # rc.4 wave E: one 「設定」 item replaces 'WhisperWriter Main Menu' and 'Open Settings'
        host = self.host()
        with mock.patch.object(main.QSystemTrayIcon, 'show'):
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
            self.addCleanup(window.deleteLater)
            group = window.findChild(sw.ButtonGroup, 'model_options_whispercpp_flash_attn_input')
            self.assertIsNotNone(group)
            self.assertEqual(group.options(), ['auto', 'on', 'off'])
            self.assertEqual(group.value(), shown, stored)
            self.assertIsNone(window.settings['model_options.whispercpp.flash_attn'].validate())


if __name__ == '__main__':
    unittest.main()
