# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The shell every top-level WhisperWriter window starts from (rc.4 wave E).

Two shapes, chosen by the class attribute FRAMELESS:

- framed (False): a regular window with the platform's title bar -- movable, resizable,
  minimisable (ui-design.md "Windows and layout"); started at the given size and centred on
  the screen it opens on;
- frameless (True): a small fixed-size panel drawn as a Semantic `ui segment` (white, thin
  border, rounded corners), with a close button in its top-right corner and the whole
  background as a drag strip (QWindow.startSystemMove). The close button never takes the
  keyboard focus, so a key that reaches the window (e.g. the dictation hotkey's Space)
  cannot press it.

Subclasses put their content into `self.main_layout`. Every length is an em of the
application font (ui-design.md: sizes are relative); `em()` converts.
"""
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontInfo, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QToolButton, QVBoxLayout, QWidget

from whisperwriter import icons
from whisperwriter.i18n import translate
from whisperwriter.ui import theme

# The close button's icon, in em of the base font (Semantic's icon size is 1em).
CLOSE_ICON_EM = 1.0


def em(value, font=None):
    """`value` em of `font` (default: the application font) in logical pixels."""
    font = font or QApplication.font()
    return theme.px(value, max(1, QFontInfo(font).pixelSize()))


class Window(QWidget):
    FRAMELESS = False

    def __init__(self, title, width, height):
        super().__init__()
        self.setWindowTitle(title)
        base = max(1, self.fontInfo().pixelSize())
        self.main_layout = QVBoxLayout(self)
        if self.FRAMELESS:
            self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
            self.setAttribute(Qt.WA_TranslucentBackground)
            pad = theme.px(theme.SEGMENT_PADDING_EM, base)
            self.main_layout.setContentsMargins(pad, pad, pad, pad)
            self._add_close_button(base)
            self.setFixedSize(width, height)
        else:
            self.resize(width, height)

    # frameless parts -------------------------------------------------------------------------
    def _add_close_button(self, base):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        button = QToolButton(self)
        button.setObjectName('window_close_button')
        button.setFocusPolicy(Qt.NoFocus)
        button.setAutoRaise(True)
        size = theme.px(CLOSE_ICON_EM, base)
        button.setIconSize(QSize(size, size))
        button.setIcon(icons.icon('x', size, theme.BUTTON_TEXT))
        button.setToolTip(translate('window_base', 'Close'))
        button.clicked.connect(self.close)
        row.addWidget(button)
        self.main_layout.addLayout(row)
        self.close_button = button

    def paintEvent(self, event):
        if not self.FRAMELESS:
            super().paintEvent(event)
            return
        base = max(1, self.fontInfo().pixelSize())
        radius = theme.scaled(theme.RADIUS_PX, base)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, QColor(theme.PAGE_BACKGROUND))
        painter.setPen(QPen(QColor(theme.BORDER_SEGMENT), 1))
        painter.drawPath(path)
        painter.end()

    def mousePressEvent(self, event):
        """Frameless: a press on the background moves the window (the drag strip)."""
        if self.FRAMELESS and event.button() == Qt.LeftButton:
            handle = self.windowHandle()
            if handle is not None:
                handle.startSystemMove()
                event.accept()
                return
        super().mousePressEvent(event)

    # placement -------------------------------------------------------------------------------
    def center_on_screen(self):
        """Centre the window (frame included) on the available area of its screen."""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(area.center())
        self.move(frame.topLeft())
