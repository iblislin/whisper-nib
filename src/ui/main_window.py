import os
import sys
from PySide6.QtWidgets import QApplication, QPushButton, QHBoxLayout
from PySide6.QtCore import Signal

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from ui import theme
from ui.base_window import BaseWindow

class MainWindow(BaseWindow):
    openSettings = Signal()
    startListening = Signal()
    # Emitted when the user closes the window. The window only hides; the application keeps
    # running in the tray and is ended from the tray menu's Exit.
    closedToTray = Signal()

    def __init__(self):
        """
        Initialize the main window.
        """
        super().__init__('WhisperWriter', 320, 180)
        self.initMainUI()

    def initMainUI(self):
        """
        Initialize the main user interface.
        """
        # The application font and Semantic UI button styles come from ui/theme.py.
        start_btn = QPushButton('Start')
        theme.mark(start_btn, theme.PRIMARY_VARIANT)
        start_btn.setFixedSize(120, 60)
        start_btn.clicked.connect(self.startPressed)

        settings_btn = QPushButton('Settings')
        theme.mark(settings_btn, theme.SECONDARY_VARIANT)
        settings_btn.setFixedSize(120, 60)
        settings_btn.clicked.connect(self.openSettings.emit)

        button_layout = QHBoxLayout()
        button_layout.addStretch(1)
        button_layout.addWidget(start_btn)
        button_layout.addWidget(settings_btn)
        button_layout.addStretch(1)

        self.main_layout.addStretch(1)
        self.main_layout.addLayout(button_layout)
        self.main_layout.addStretch(1)

    def closeEvent(self, event):
        """
        Hide to the tray instead of ending the application.

        The event is accepted on purpose: Qt hides an accepted window, and ignoring it would
        make QApplication's session-end handling (Windows logoff / shutdown) believe this
        window refuses to close and cancel the shutdown. Whether closing the last window
        ends the process is decided by quitOnLastWindowClosed, which main.py turns off.
        """
        event.accept()
        self.closedToTray.emit()

    def startPressed(self):
        """
        Emit the startListening signal when the start button is pressed.
        """
        self.startListening.emit()
        self.hide()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
