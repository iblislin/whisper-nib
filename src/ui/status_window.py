import sys
import os
from PySide6.QtCore import QSize, Qt, Signal, Slot, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QLabel, QHBoxLayout

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import app_paths
from i18n import translate
from ui.window_base import Window, em

# In em of the application font (ui-design.md: sizes are relative); at the 13 pt (17 px) base
# font these are the earlier 320 x 120 window, 32 px icon and 120 px gap above the screen edge.
WINDOW_EM = (18.8, 7.0)
ICON_EM = 1.88
BOTTOM_GAP_EM = 7.0


def asset_icon(name):
    """An icon from the bundled assets/ (not the current directory). QIcon picks a `@2x`
    file next to it when one exists, and renders an SVG at any size."""
    return QIcon(os.path.join(app_paths.bundle_dir(), 'assets', name))


class StatusWindow(Window):
    FRAMELESS = True

    statusSignal = Signal(str)
    closeSignal = Signal()

    def __init__(self):
        """
        Initialize the status window.
        """
        super().__init__('WhisperWriter Status', em(WINDOW_EM[0]), em(WINDOW_EM[1]))
        self.initStatusUI()
        self.statusSignal.connect(self.updateStatus)

    def initStatusUI(self):
        """
        Initialize the status user interface.
        """
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        # A status indicator must never take focus. Without this the window activated itself
        # on show(), which had two consequences: the activation hotkey's SPACE reached this
        # window's close button (now a NoFocus button, ui/window_base.py) and cancelled the in-flight transcription,
        # and the window stole focus from the paste target -- the reason
        # InputSimulator.remember_target_window() had to exist as a workaround at all.
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)

        self.icon_size = em(ICON_EM)
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(self.icon_size, self.icon_size)
        self.microphone_icon = asset_icon('microphone.png')
        self.pencil_icon = asset_icon('pencil.png')
        self.icon_label.setAlignment(Qt.AlignCenter)
        self._icon = self.microphone_icon
        self._show_icon()

        # The application font (theme.BASE_FONT_PT), no size of its own.
        self.status_label = QLabel(translate('status_window', 'Recording...'))

        status_layout.addStretch(1)
        status_layout.addWidget(self.icon_label)
        status_layout.addWidget(self.status_label)
        status_layout.addStretch(1)

        self.main_layout.addLayout(status_layout)

    def _show_icon(self):
        """The current icon rendered at this screen's physical size (crisp at 125-200 %)."""
        size = QSize(self.icon_size, self.icon_size)
        self.icon_label.setPixmap(self._icon.pixmap(size, self.devicePixelRatioF()))

    def set_icon(self, icon):
        self._icon = icon
        self._show_icon()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.DevicePixelRatioChange and hasattr(self, 'icon_label'):
            self._show_icon()     # moved to a screen with another scale

    def show(self):
        """
        Position the window in the bottom center of the screen and show it.
        """
        screen = QApplication.primaryScreen()
        screen_geometry = screen.geometry()
        screen_width = screen_geometry.width()
        screen_height = screen_geometry.height()
        window_width = self.width()
        window_height = self.height()

        x = (screen_width - window_width) // 2
        y = screen_height - window_height - em(BOTTOM_GAP_EM)

        self.move(x, y)
        super().show()
        
    def closeEvent(self, event):
        """
        Emit the close signal when the window is closed.
        """
        self.closeSignal.emit()
        super().closeEvent(event)

    @Slot(str)
    def updateStatus(self, status):
        """
        Update the status window based on the given status.
        """
        if status == 'recording':
            self.set_icon(self.microphone_icon)
            self.status_label.setText(translate('status_window', 'Recording...'))
            self.show()
        elif status == 'transcribing':
            self.set_icon(self.pencil_icon)
            self.status_label.setText(translate('status_window', 'Transcribing...'))

        if status in ('idle', 'error', 'cancel'):
            self.close()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    
    status_window = StatusWindow()
    status_window.show()

    # Simulate status updates
    QTimer.singleShot(3000, lambda: status_window.statusSignal.emit('transcribing'))
    QTimer.singleShot(6000, lambda: status_window.statusSignal.emit('idle'))
    
    sys.exit(app.exec())
