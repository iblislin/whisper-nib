# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.text.loader` in a dimmer: the ring and the words of the engine-reload overlay (#16 F5, #202).

The ring is fomantic-qt's `Loader` (0.9.0, public API only): the circle, the quarter arc that turns
once every 0.6 s and its colours in a `dimmer` / `inverted-dimmer`. The words under it are the
program's own label, because fomantic-qt's loader draws ONE line fixed at construction
(`text()` only, no setter) and the overlay says up to three lines that change every half second
(「正在重新載入引擎…」, the seconds so far, the last time), so the text is drawn here. It
keeps loader.css's distances: the text starts 3.07142857rem under the top of the loader, centred.

    loader = Loader('Reloading the engine…', inverted=True)
    dimmer.set_content(loader)
    loader.set_text('Reloading the engine…\\n4 s')

The ring turns only while the loader is shown, so a hidden one costs no timer ticks.
"""
from fomantic_qt.loader import Loader as RingLoader
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from whisperwriter.ui import tokens


class Loader(QWidget):
    def __init__(self, text='', inverted=True, parent=None):
        super().__init__(parent)
        self.setObjectName('semantic_loader')
        self.inverted = bool(inverted)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # fomantic-qt's loader centres itself in its parent: a holder as big as the ring
        holder = QWidget()
        self.ring = RingLoader(holder, '', context='inverted-dimmer' if self.inverted else 'dimmer')
        holder.setFixedSize(self.ring.sizeHint())
        self.ring.reposition()
        layout.addWidget(holder, 0, Qt.AlignmentFlag.AlignHCenter)
        base = max(1, self.fontInfo().pixelSize())
        layout.addSpacing(tokens.px(tokens.LOADER_TEXT_GAP_EM, base))
        self.label = QLabel(text)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.label.setStyleSheet(f'QLabel {{ color: {self.text_color()}; }}')
        layout.addWidget(self.label)
        self.ring.set_active(False)         # it turns while the loader is shown (showEvent)

    def text_color(self):
        return tokens.LOADER_TEXT if self.inverted else tokens.LOADER_TEXT_ON_DARK

    def text(self):
        return self.label.text()

    def set_text(self, text):
        self.label.setText(text)

    def is_running(self):
        return self.ring.is_active()

    def showEvent(self, event):
        super().showEvent(event)
        self.ring.set_active(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.ring.set_active(False)
