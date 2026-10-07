import os
import sys
import time
from pynput.keyboard import Controller

# audioplayer is only needed for the optional completion beep, but on Linux it pulls
# in GStreamer via PyGObject. Import it lazily so a machine without those libraries
# can still run WhisperWriter with noise_on_completion disabled.
try:
    from audioplayer import AudioPlayer
except Exception:
    AudioPlayer = None
from PyQt5.QtCore import QObject, QProcess
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication, QSystemTrayIcon, QMenu, QAction, QMessageBox

from key_listener import KeyListener
from result_thread import ResultThread
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow
from ui.status_window import StatusWindow
from ui.rec_indicator import RecIndicator
from transcription import create_local_model
from input_simulation import InputSimulator
from utils import ConfigManager


class WhisperWriterApp(QObject):
    def __init__(self):
        """
        Initialize the application, opening settings window if no configuration file is found.
        """
        super().__init__()
        self.app = QApplication(sys.argv)
        self.app.setWindowIcon(QIcon(os.path.join('assets', 'ww-logo.png')))

        ConfigManager.initialize()

        self.settings_window = SettingsWindow()
        self.settings_window.settings_closed.connect(self.on_settings_closed)
        self.settings_window.settings_saved.connect(self.restart_app)

        if ConfigManager.config_file_exists():
            self.initialize_components()
        else:
            print('No valid configuration file found. Opening settings window...')
            self.settings_window.show()

    def initialize_components(self):
        """
        Initialize the components of the application.
        """
        self.input_simulator = InputSimulator()

        # Set before the key listener is wired up: create_local_model() below takes
        # ~10s, and a hotkey pressed during that window reaches on_activation, which
        # dereferences this attribute. Assigning it later left the listener raising
        # AttributeError and dying on the first press after a restart.
        self.result_thread = None

        self.key_listener = KeyListener()
        self.key_listener.add_callback("on_activate", self.on_activation)
        self.key_listener.add_callback("on_deactivate", self.on_deactivation)

        model_options = ConfigManager.get_config_section('model_options')
        model_path = model_options.get('local', {}).get('model_path')
        self.local_model = create_local_model() if not model_options.get('use_api') else None

        self.main_window = MainWindow()
        self.main_window.openSettings.connect(self.settings_window.show)
        self.main_window.startListening.connect(self.key_listener.start)
        self.main_window.closeApp.connect(self.exit_app)

        if not ConfigManager.get_config_value('misc', 'hide_status_window'):
            self.status_window = StatusWindow()
        self.rec_indicator = RecIndicator() if ConfigManager.get_config_value('misc', 'recording_indicator') else None

        self.create_tray_icon()
        self.main_window.show()

    def create_tray_icon(self):
        """
        Create the system tray icon and its context menu.
        """
        # The tray icon doubles as the status indicator, so it still reports what the app is
        # doing when hide_status_window is enabled. These three assets already existed and map
        # exactly onto the three states ResultThread.statusSignal emits.
        self.tray_icons = {
            'idle': QIcon(os.path.join('assets', 'ww-logo.png')),
            'recording': QIcon(os.path.join('assets', 'microphone.png')),
            'transcribing': QIcon(os.path.join('assets', 'pencil.png')),
        }
        self.tray_icon = QSystemTrayIcon(self.tray_icons['idle'], self.app)
        self.tray_icon.setToolTip('WhisperWriter — idle')

        tray_menu = QMenu()

        show_action = QAction('WhisperWriter Main Menu', self.app)
        show_action.triggered.connect(self.main_window.show)
        tray_menu.addAction(show_action)

        settings_action = QAction('Open Settings', self.app)
        settings_action.triggered.connect(self.settings_window.show)
        tray_menu.addAction(settings_action)

        exit_action = QAction('Exit', self.app)
        exit_action.triggered.connect(self.exit_app)
        tray_menu.addAction(exit_action)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.show()

    def update_tray_status(self, status):
        """
        Reflect the recording/transcription state in the tray icon and its tooltip.

        The icon is the glanceable part -- microphone while recording, pencil while
        transcribing, logo otherwise -- and the tooltip carries the wording for a hover.

        Note the completion beep is NOT a substitute for this: it needs an audio sink, and it
        only fires once the text has been inserted, so it says nothing about whether recording
        actually started.

        Runs on the main thread: statusSignal is emitted from ResultThread, so Qt delivers this
        through a queued connection, which is what makes the GUI calls below safe.
        """
        self.tray_icon.setIcon(self.tray_icons.get(status, self.tray_icons['idle']))
        label = status if status in ('recording', 'transcribing', 'error') else 'idle'
        self.tray_icon.setToolTip(f'WhisperWriter — {label}')

    def cleanup(self):
        if self.key_listener:
            self.key_listener.stop()
        if self.input_simulator:
            self.input_simulator.cleanup()

    def exit_app(self):
        """
        Exit the application.
        """
        self.cleanup()
        QApplication.quit()

    def restart_app(self):
        """Restart the application to apply the new settings."""
        self.cleanup()
        QApplication.quit()
        QProcess.startDetached(sys.executable, sys.argv)

    def on_settings_closed(self):
        """
        If settings is closed without saving on first run, initialize the components with default values.
        """
        if not os.path.exists(os.path.join('src', 'config.yaml')):
            QMessageBox.information(
                self.settings_window,
                'Using Default Values',
                'Settings closed without saving. Default values are being used.'
            )
            self.initialize_components()

    def on_activation(self):
        """
        Called when the activation key combination is pressed.
        """
        if self.result_thread and self.result_thread.isRunning():
            recording_mode = ConfigManager.get_config_value('recording_options', 'recording_mode')
            if recording_mode == 'press_to_toggle':
                self.result_thread.stop_recording()
            elif recording_mode == 'continuous':
                self.stop_result_thread()
            return

        # Capture the paste target before the status window appears and steals focus.
        if self.input_simulator:
            self.input_simulator.remember_target_window()

        self.start_result_thread()

    def on_deactivation(self):
        """
        Called when the activation key combination is released.
        """
        if ConfigManager.get_config_value('recording_options', 'recording_mode') == 'hold_to_record':
            if self.result_thread and self.result_thread.isRunning():
                self.result_thread.stop_recording()

    def start_result_thread(self):
        """
        Start the result thread to record audio and transcribe it.
        """
        if self.result_thread and self.result_thread.isRunning():
            return

        self.result_thread = ResultThread(self.local_model)
        # Connected unconditionally: with hide_status_window enabled the tray icon is the ONLY
        # status feedback, and when the window is shown this is merely harmless duplication.
        self.result_thread.statusSignal.connect(self.update_tray_status)
        if self.rec_indicator:
            self.result_thread.statusSignal.connect(self.rec_indicator.updateStatus)
        if not ConfigManager.get_config_value('misc', 'hide_status_window'):
            self.result_thread.statusSignal.connect(self.status_window.updateStatus)
            self.status_window.closeSignal.connect(self.stop_result_thread)
        self.result_thread.resultSignal.connect(self.on_transcription_complete)
        self.result_thread.start()

    def stop_result_thread(self):
        """
        Stop the result thread.
        """
        if self.result_thread and self.result_thread.isRunning():
            self.result_thread.stop()

    def on_transcription_complete(self, result):
        """
        When the transcription is complete, type the result and start listening for the activation key again.
        """
        self.input_simulator.typewrite(result)

        if ConfigManager.get_config_value('misc', 'noise_on_completion'):
            if AudioPlayer is None:
                ConfigManager.console_print(
                    'noise_on_completion is enabled but audioplayer is unavailable; skipping beep.'
                )
            else:
                AudioPlayer(os.path.join('assets', 'beep.wav')).play(block=True)

        if ConfigManager.get_config_value('recording_options', 'recording_mode') == 'continuous':
            self.start_result_thread()
        else:
            self.key_listener.start()

    def run(self):
        """
        Start the application.
        """
        sys.exit(self.app.exec_())


if __name__ == '__main__':
    app = WhisperWriterApp()
    app.run()
