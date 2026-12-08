# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui text loader` (loader.css, Fomantic 2.9.4): a ring with a quarter-circle arc that turns once
every 0.6 s (linear), and the loader's text centred under it.

    loader = Loader('Reloading the engine…', inverted=True)
    dimmer = Dimmer(content_area, inverted=True)
    dimmer.set_content(loader)

Inside an inverted dimmer (`.ui.inverted.dimmer > .ui.loader`) the text is rgba(0,0,0,.87) and
the ring track rgba(0,0,0,.1); inside a black one (`.ui.dimmer > .ui.loader`) the text is
rgba(255,255,255,.9) and the track rgba(255,255,255,.15). The arc is #767676 in both. The text
starts 3.07142857rem below the top of the loader: the 2.28571429rem ring plus a gap.

There is no percentage: a Loader says that something runs, not how far it is. The ring only
turns while the loader is shown, so a hidden one costs no timer ticks. (The loading arc of a
button is `loading.py`'s `set_loading`: the same arc, sized for a button.)
"""
from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import tokens
from .form import qcolor


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


class LoaderRing(QWidget):
    """The ring and its arc (`.ui.loader::before` and `::after`)."""

    def __init__(self, inverted=True, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.inverted = bool(inverted)
        self._phase = 0.0
        side = tokens.px(tokens.LOADER_SPINNER_EM, _base(self))
        self.setFixedSize(side, side)
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(tokens.LOADER_MS)
        self.animation.setEasingCurve(QEasingCurve.Linear)
        self.animation.setLoopCount(-1)
        self.animation.valueChanged.connect(self.set_phase)

    def arc_color(self):
        return tokens.LOADER_RING_ARC

    def track_color(self):
        return tokens.LOADER_RING_TRACK if self.inverted else tokens.LOADER_RING_TRACK_ON_DARK

    def phase(self):
        return self._phase

    def set_phase(self, phase):
        self._phase = float(phase)
        self.update()

    def paintEvent(self, _event):
        stroke = max(1.0, tokens.LOADER_BORDER_EM * _base(self))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        box = QRectF(self.rect()).adjusted(stroke / 2, stroke / 2, -stroke / 2, -stroke / 2)
        painter.setPen(QPen(qcolor(self.track_color()), stroke))
        painter.drawEllipse(box)
        # `border-color: #767676 transparent transparent`: the top border only, a quarter of the
        # ring centred on 12 o'clock, turning clockwise
        arc = QPen(qcolor(self.arc_color()), stroke)
        arc.setCapStyle(Qt.FlatCap)
        painter.setPen(arc)
        start = (90 - 45 - 360 * self._phase) * 16      # Qt: 0 = 3 o'clock, counter-clockwise
        painter.drawArc(box, round(start), 90 * 16)
        painter.end()


class Loader(QWidget):
    def __init__(self, text='', inverted=True, parent=None):
        super().__init__(parent)
        self.setObjectName('semantic_loader')
        self.inverted = bool(inverted)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.ring = LoaderRing(self.inverted)
        layout.addWidget(self.ring, 0, Qt.AlignHCenter)
        gap = tokens.px(tokens.LOADER_TEXT_GAP_EM, _base(self))
        layout.addSpacing(gap)
        self.label = QLabel(text)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.label.setStyleSheet(f'QLabel {{ color: {self.text_color()}; }}')
        layout.addWidget(self.label)

    def text_color(self):
        return tokens.LOADER_TEXT if self.inverted else tokens.LOADER_TEXT_ON_DARK

    def text(self):
        return self.label.text()

    def set_text(self, text):
        self.label.setText(text)

    def is_running(self):
        return self.ring.animation.state() == QVariantAnimation.Running

    def showEvent(self, event):
        super().showEvent(event)
        self.ring.animation.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.ring.animation.stop()
