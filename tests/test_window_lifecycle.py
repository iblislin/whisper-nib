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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSystemTrayIcon)

APP = QApplication.instance() or QApplication(sys.argv)

import main  # noqa: E402
from utils import ConfigManager  # noqa: E402
from ui import settings_window as sw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.status_window import StatusWindow  # noqa: E402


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

    def test_app_init_applies_it(self):
        fake_app = mock.MagicMock()
        window = mock.MagicMock()
        with mock.patch.object(main, 'QApplication', return_value=fake_app), \
                mock.patch.object(main.ConfigManager, 'initialize'), \
                mock.patch.object(main.ConfigManager, 'config_file_exists', return_value=False), \
                mock.patch.object(main, 'SettingsWindow', return_value=window), \
                mock.patch.object(main, 'apply_theme') as apply_theme:
            main.WhisperWriterApp()
        apply_theme.assert_called_once_with(fake_app)  # the theme, before any window
        fake_app.setQuitOnLastWindowClosed.assert_called_once_with(False)
        window.show.assert_called_once_with()  # first run: the settings window is what shows


class MainWindowClose(unittest.TestCase):
    def build_app(self):
        """The real initialize_components() with everything but the main window stubbed."""
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = mock.MagicMock()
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
            self.addCleanup(p.stop)
        host.exit_app_mock, host.notify_mock = mocks[-2], mocks[-1]
        host.initialize_components()
        self.addCleanup(host.main_window.deleteLater)
        return host

    def setUp(self):
        patched_config(self)

    def test_close_hides_and_does_not_exit(self):
        host = self.build_app()
        self.assertTrue(host.main_window.isVisible())
        with mock.patch.object(main.QApplication, 'quit') as quit_:
            host.main_window.close()
        self.assertFalse(host.main_window.isVisible())
        host.exit_app_mock.assert_not_called()
        quit_.assert_not_called()

    def test_balloon_once_per_session(self):
        host = self.build_app()
        host.main_window.close()
        host.main_window.show()
        host.main_window.close()
        host.notify_mock.assert_called_once_with(
            'WhisperWriter', 'WhisperWriter 仍在系統匣執行，從系統匣選單選 Exit 結束')

    def test_start_hides_without_balloon(self):
        host = self.build_app()
        host.main_window.startPressed()
        self.assertFalse(host.main_window.isVisible())
        host.notify_mock.assert_not_called()

    def test_tray_double_click_shows_main_window(self):
        host = self.build_app()
        host.main_window.hide()
        host.on_tray_activated(QSystemTrayIcon.Trigger)
        self.assertFalse(host.main_window.isVisible())
        host.on_tray_activated(QSystemTrayIcon.DoubleClick)
        self.assertTrue(host.main_window.isVisible())

    def test_main_window_no_longer_has_a_quit_signal(self):
        # Exit is still reachable from the tray menu (exit_app, which cleans up); the main
        # window just no longer has a way to trigger it.
        self.assertTrue(callable(main.WhisperWriterApp.exit_app))
        self.assertFalse(hasattr(MainWindow, 'closeApp'))


class WindowFrames(unittest.TestCase):
    def test_other_windows_stay_frameless(self):
        for cls in (MainWindow, StatusWindow):
            w = cls()
            self.addCleanup(w.deleteLater)
            self.assertTrue(w.windowFlags() & Qt.FramelessWindowHint, cls.__name__)


class SettingsClose(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        patch = mock.patch.object(sw.QMessageBox, 'question', return_value=QMessageBox.Yes)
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
        self.question.return_value = QMessageBox.No
        self.w.show()
        self.edit_something()
        self.w.close()
        self.question.assert_called_once()
        self.assertEqual(self.question.call_args[0][2], '設定有變更尚未儲存，要放棄變更並關閉嗎？')
        self.assertEqual(self.question.call_args[0][4], QMessageBox.No)  # default button

    def test_answering_no_keeps_window_and_edits(self):
        self.question.return_value = QMessageBox.No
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
        self.question.return_value = QMessageBox.No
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
                mock.patch.object(sw.QMessageBox, 'information'):
            self.w.save_settings()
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
    """No config file: only the settings window exists. Closing it must lead to the tray icon
    and main window (initialize_components), not to a process with no window and no tray."""

    def run_first_run(self, dirty):
        patched_config(self)
        question = mock.patch.object(sw.QMessageBox, 'question', return_value=QMessageBox.Yes)
        question.start()
        self.addCleanup(question.stop)
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.initialize_components = mock.MagicMock()
        window = sw.SettingsWindow()
        self.addCleanup(window.deleteLater)
        host.settings_window = window
        window.settings_closed.connect(host.on_settings_closed)
        with mock.patch.object(main.ConfigManager, 'config_file_exists', return_value=False), \
                mock.patch.object(main.QMessageBox, 'information') as info:
            window.show()
            if dirty:
                box = window.findChild(QCheckBox, 'model_options_use_api_input')
                box.setChecked(not box.isChecked())
            window.close()
        return host, window, info

    def test_clean_close_continues_with_defaults(self):
        host, window, info = self.run_first_run(dirty=False)
        self.assertFalse(window.isVisible())
        info.assert_called_once()
        host.initialize_components.assert_called_once_with()

    def test_discarding_changes_continues_with_defaults(self):
        host, window, info = self.run_first_run(dirty=True)
        self.assertFalse(window.isVisible())
        host.initialize_components.assert_called_once_with()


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
        self.assertLess(labels.index('開啟記錄資料夾'), labels.index('Exit'))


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
