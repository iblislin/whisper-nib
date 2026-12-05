# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A small "● REC" badge that can never take focus, not even on hover.

Why this exists instead of the status window: this user runs a focus-follows-mouse
window manager, so any ordinary window the pointer crosses takes focus, and the status
window is switched off for exactly that reason (2026-10-08). The microphone's own LED
is no substitute either -- it tracks the input level whether or not WhisperWriter is
recording, so a missed hotkey looks exactly like a working one.

Three window properties together make the badge inert:
- X11BypassWindowManagerHint: override-redirect, so the window manager never manages
  it and never hands it focus;
- WindowTransparentForInput: Qt sets an empty X11 input shape, so pointer events pass
  through to the window underneath and hovering it cannot move focus;
- WA_ShowWithoutActivating: showing it never requests activation.
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCursor, QFont
from PySide6.QtWidgets import QApplication, QLabel

STYLES = {
    'recording': ('● REC', '#d32f2f'),
    'transcribing': ('… 轉寫中', '#616161'),
    'error': ('✕ 錯誤', '#6a1b9a'),
}
MARGIN = 12  # px below the screen's top edge
ERROR_HIDE_MS = 3000  # an error is not always followed by 'idle', so hide it ourselves
NOTICE_HIDE_MS = 3500  # long enough to read why a correction was only pasted


class RecIndicator(QLabel):
    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.X11BypassWindowManagerHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        font = QFont()
        font.setPointSize(26)  # doubled from 13 at the user's request, 2026-10-08
        font.setBold(True)
        self.setFont(font)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def updateStatus(self, status):
        self._hide_timer.stop()
        if status not in STYLES:
            self.hide()
            return
        text, color = STYLES[status]
        self._present(text, color)
        if status == 'error':
            self._hide_timer.start(ERROR_HIDE_MS)

    def show_notice(self, text, color, hide_ms=NOTICE_HIDE_MS):
        """Flash a one-off message in the badge (what a correction paste just did)."""
        self._hide_timer.stop()
        self._present(text, color)
        self._hide_timer.start(hide_ms)

    def _present(self, text, color):
        self.setText(text)
        self.setStyleSheet(
            f'QLabel {{ color: white; background: {color}; padding: 8px 20px; border-radius: 12px; }}')
        self.adjustSize()
        # The screen under the pointer is the one being looked at; primary may not be.
        screen = (QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
        # Horizontally centred, MARGIN below the top edge (the user's choice, 2026-10-08).
        self.move(screen.center().x() - self.width() // 2, screen.top() + MARGIN)
        self.show()
        self.raise_()
