from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QPainter, QBrush, QFontInfo, QPainterPath, QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QMainWindow

from semantic_qt import tokens
from semantic_qt.form import qcolor
from semantic_qt.icons import line_icon

# Lengths of the frameless windows, in em of the application font (ui-design.md: sizes are
# relative, like CSS rem). They reproduce the earlier pixel sizes at the 13 pt (17 px) base font.
# The content margin of every window, the settings window included (was 10 px; kept at that
# size so the settings window's layout does not move).
WINDOW_PADDING_EM = 0.6
# The close button: a Phosphor x in a square 1.5em button (was 25 x 25 px).
CLOSE_BUTTON_EM = 1.5
CLOSE_ICON_EM = 0.92857143        # label.css `.delete.icon { font-size: .92857143em }`
# The rounded frame (was a 20 px radius). Not a Semantic value: Semantic has no window frame.
FRAME_RADIUS_EM = 1.2
# The frame's translucent white (was QColor(255, 255, 255, 220)).
FRAME_ALPHA = 220


def em(value, font=None):
    """An em length in logical pixels of the application font (or `font`)."""
    font = font or QApplication.font()
    return tokens.px(value, max(1, QFontInfo(font).pixelSize()))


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
        pad = em(WINDOW_PADDING_EM)
        self.main_layout.setContentsMargins(pad, pad, pad, pad)

        if not self.FRAMELESS:
            self.setCentralWidget(self.main_widget)
            return

        # Create a widget for the title bar
        title_bar = QWidget()
        title_bar_layout = QHBoxLayout(title_bar)
        title_bar_layout.setContentsMargins(0, 0, 0, 0)

        # Add the title label: the application font, bold, in the theme's text colour.
        title_label = QLabel('WhisperWriter')
        title_font = QApplication.font()
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setStyleSheet(f"color: {tokens.TEXT};")

        # Create a widget for the close button
        close_button_widget = QWidget()
        close_button_layout = QHBoxLayout(close_button_widget)
        close_button_layout.setContentsMargins(0, 0, 0, 0)

        # A Phosphor x painted at the screen's resolution, not a '×' glyph (ui-design.md).
        close_button = QPushButton()
        close_button.setIcon(line_icon('x', tokens.TEXT))
        close_button.setIconSize(QSize(em(CLOSE_ICON_EM), em(CLOSE_ICON_EM)))
        close_button.setToolTip('關閉')
        side = em(CLOSE_BUTTON_EM)
        close_button.setFixedSize(side, side)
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
        # padding reset: the app-wide theme (ui/theme.py) gives every QPushButton Semantic
        # UI's padding, which does not fit this small icon button.
        close_button.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                border: none;
                padding: 0px;
            }}
            QPushButton:hover {{
                background-color: {tokens.ITEM_HOVER};
                border-radius: {tokens.RADIUS_PX}px;
            }}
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
        radius = em(FRAME_RADIUS_EM, self.font())
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        background = qcolor(tokens.PAGE_BACKGROUND)
        background.setAlpha(FRAME_ALPHA)
        painter.setBrush(QBrush(background))
        painter.setPen(Qt.NoPen)
        painter.drawPath(path)
