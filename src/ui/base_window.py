from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QBrush, QColor, QFont, QPainterPath, QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QMainWindow


class BaseWindow(QMainWindow):
    # True: the custom rounded, draggable window with its own "x" button, fixed size. That
    # look suits the small status / main windows, but it has no minimise, no resize and
    # nothing a window manager can address. A subclass that needs a normal window (the
    # settings window: long, scrolling, minimisable) sets this to False and gets the
    # platform's native frame instead; it then sizes itself (see SettingsWindow).
    FRAMELESS = True

    def __init__(self, title, width, height):
        """
        Initialize the base window.
        """
        super().__init__()
        self.initUI(title, width, height)
        self.setWindowPosition()
        self.is_dragging = False

    def initUI(self, title, width, height):
        """
        Initialize the user interface.
        """
        self.setWindowTitle(title)
        if self.FRAMELESS:
            self.setWindowFlags(Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setFixedSize(width, height)

        self.main_widget = QWidget(self)
        self.main_layout = QVBoxLayout(self.main_widget)
        self.main_layout.setContentsMargins(10, 10, 10, 10)

        if not self.FRAMELESS:
            self.setCentralWidget(self.main_widget)
            return

        # Create a widget for the title bar
        title_bar = QWidget()
        title_bar_layout = QHBoxLayout(title_bar)
        title_bar_layout.setContentsMargins(0, 0, 0, 0)

        # Add the title label
        title_label = QLabel('WhisperWriter')
        title_label.setFont(QFont('Segoe UI', 12, QFont.Bold))
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setStyleSheet("color: #404040;")

        # Create a widget for the close button
        close_button_widget = QWidget()
        close_button_layout = QHBoxLayout(close_button_widget)
        close_button_layout.setContentsMargins(0, 0, 0, 0)

        close_button = QPushButton('×')
        close_button.setFixedSize(25, 25)
        # NoFocus, because a focused QPushButton is activated by SPACE, and the activation
        # hotkey is ctrl+shift+space. In the status window this button is the ONLY focusable
        # widget (everything else is a QLabel, which is NoFocus by default), so it received
        # focus whenever that window appeared -- and the second press of the hotkey, the one
        # meant to STOP recording, clicked it instead. That closed the window, which is wired
        # to ResultThread.stop(), so is_running went False while transcription was still
        # running and result_thread.py silently discarded the finished text. Diagnosed
        # 2026-08-14 from the stack: handleCloseButton -> closeEvent -> closeSignal ->
        # stop_result_thread -> stop.
        close_button.setFocusPolicy(Qt.NoFocus)
        # padding/font-weight reset: the app-wide theme (ui/theme.py) gives every QPushButton
        # Semantic UI's padding, which does not fit this 25x25 glyph button.
        close_button.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                border: none;
                padding: 0px;
                font-weight: normal;
                color: #404040;
            }
            QPushButton:hover {
                color: #000000;
            }
        """)
        close_button.clicked.connect(self.handleCloseButton)

        close_button_layout.addWidget(close_button, alignment=Qt.AlignRight)

        # Add widgets to the title bar layout
        title_bar_layout.addWidget(QWidget(), 1)  # Left spacer
        title_bar_layout.addWidget(title_label, 3)  # Title (with more width)
        title_bar_layout.addWidget(close_button_widget, 1)  # Close button

        self.main_layout.addWidget(title_bar)
        self.setCentralWidget(self.main_widget)

    def setWindowPosition(self):
        """
        Set the window position to the center of the screen.
        """
        center_point = QGuiApplication.primaryScreen().availableGeometry().center()
        frame_geometry = self.frameGeometry()
        frame_geometry.moveCenter(center_point)
        self.move(frame_geometry.topLeft())

    def handleCloseButton(self):
        """
        Close the window.
        """
        self.close()

    def mousePressEvent(self, event):
        """
        Allow the window to be moved by clicking and dragging anywhere on the window.
        """
        if not self.FRAMELESS:
            return super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self.is_dragging = True
            self.start_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        """
        Move the window when dragging.
        """
        if not self.FRAMELESS:
            return super().mouseMoveEvent(event)
        if Qt.LeftButton and self.is_dragging:
            self.move(event.globalPosition().toPoint() - self.start_position)
            event.accept()

    def mouseReleaseEvent(self, event):
        """
        Stop dragging the window.
        """
        self.is_dragging = False

    def paintEvent(self, event):
        """
        Create a rounded rectangle with a semi-transparent white background.
        """
        if not self.FRAMELESS:
            return super().paintEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 20, 20)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QBrush(QColor(255, 255, 255, 220)))
        painter.setPen(Qt.NoPen)
        painter.drawPath(path)
