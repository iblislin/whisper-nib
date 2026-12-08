# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.dividing.header`: a bold section title with a thin rule under it, which groups the fields
that follow it (a settings section). Its margins are Semantic's (`.ui.header`), in em of the
application's base font.
"""
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from . import tokens
from .stylesheet import ROLE


class DividingHeader(QWidget):
    def __init__(self, text='', parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        base = max(1, self.fontInfo().pixelSize())
        top, bottom = (tokens.px(rem, base) for rem in tokens.DIVIDING_HEADER_MARGIN_REM)
        layout.setContentsMargins(0, top, 0, bottom)
        self.label = QLabel(text)
        self.label.setProperty(ROLE, 'dividing-header')
        self.label.setWordWrap(True)
        layout.addWidget(self.label)

    def text(self):
        return self.label.text()

    def setText(self, text):
        self.label.setText(text)
