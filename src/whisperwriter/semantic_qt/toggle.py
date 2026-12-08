# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.toggle.checkbox`: a sliding switch with its label text to the right.

A QCheckBox underneath (checked state, Space to toggle, focus, `toggled`/`stateChanged`
signals all behave like a check box); only the drawing is Semantic's toggle: a pill-shaped
track that turns PRIMARY when on and a white knob that slides right over 0.3 s.
"""
from PySide6.QtCore import QRect, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QCheckBox

from . import motion, tokens
from .form import qcolor


def toggle_track_size(base_px):
    """(width, height) of the toggle's track for a base font of base_px."""
    return tokens.px(tokens.TOGGLE_TRACK_REM[0], base_px), tokens.px(tokens.TOGGLE_TRACK_REM[1], base_px)


def paint_toggle(painter, track, position, checked, base_px, hovered=False, focused=False):
    """Draw a Semantic toggle's track and knob into the QRectF `track`.

    position: the knob, 0.0 (off, left) to 1.0 (on, right). Shared by Toggle and by item
    delegates that show a toggle inside a list or table cell.
    """
    radius = track.height() / 2
    if checked:
        colour = tokens.TOGGLE_TRACK_ON_FOCUS if focused else tokens.TOGGLE_TRACK_ON
    else:
        colour = tokens.TOGGLE_TRACK_HOVER if (focused or hovered) else tokens.TOGGLE_TRACK_OFF
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.setBrush(qcolor(colour))
    painter.drawRoundedRect(track, radius, radius)
    if focused:
        # The visible focus ring the UI rules ask for, in the dropdown focus colour.
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(qcolor(tokens.FOCUS_DROPDOWN), 1))
        painter.drawRoundedRect(track.adjusted(-0.5, -0.5, 0.5, 0.5), radius + 0.5, radius + 0.5)
    scale = track.height() / tokens.TOGGLE_TRACK_REM[1]    # px per rem at this track size
    knob = tokens.TOGGLE_KNOB_REM * scale
    # input ~ label:after { left: -0.05rem }; :checked ~ label:after { left: 2.15rem }
    off, on = -0.05 * scale, tokens.TOGGLE_KNOB_ON_LEFT_REM * scale
    left = track.left() + off + position * (on - off)
    knob_rect = QRectF(left, track.top() + (track.height() - knob) / 2, knob, knob)
    painter.setPen(QPen(qcolor(tokens.TOGGLE_KNOB_EDGE), 1))
    painter.setBrush(qcolor(tokens.TOGGLE_KNOB))
    painter.drawEllipse(knob_rect.adjusted(0.5, 0.5, -0.5, -0.5))
    painter.restore()


class Toggle(QCheckBox):
    def __init__(self, text='', checked=False, parent=None):
        super().__init__(text, parent)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._position = 1.0 if checked else 0.0     # knob: 0 = left (off), 1 = right (on)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(tokens.TOGGLE_SLIDE_MS)
        self._slide.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE))     # CSS `ease`
        self._slide.valueChanged.connect(self._set_position)
        self.toggled.connect(self._animate)

    # geometry ------------------------------------------------------------------------------
    def _base_px(self):
        return max(1, self.fontInfo().pixelSize())

    def _track_size(self):
        base = self._base_px()
        return tokens.px(tokens.TOGGLE_TRACK_REM[0], base), tokens.px(tokens.TOGGLE_TRACK_REM[1], base)

    def _track_rect(self):
        width, height = self._track_size()
        return QRect(1, (self.height() - height) // 2, width, height)

    def sizeHint(self):
        width, height = self._track_size()
        gap = tokens.px(tokens.TOGGLE_LABEL_PADDING_REM - tokens.TOGGLE_TRACK_REM[0], self._base_px())
        fm = QFontMetrics(self.font())
        text_w = fm.horizontalAdvance(self.text()) if self.text() else 0
        return QSize(width + 2 + (gap + text_w if text_w else 0), max(height + 2, fm.height()))

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    # animation -----------------------------------------------------------------------------
    def _animate(self, checked):
        self._slide.stop()
        self._slide.setStartValue(self._position)
        self._slide.setEndValue(1.0 if checked else 0.0)
        if self.isVisible():
            self._slide.start()
        else:
            self._set_position(1.0 if checked else 0.0)

    def _set_position(self, value):
        self._position = float(value)
        self.update()

    def knob_position(self):
        """0.0 = off (left) ... 1.0 = on (right); exposed for tests."""
        return self._position

    # painting ------------------------------------------------------------------------------
    def text_color(self):
        """The label's colour: .95 black when on or pressed (checkbox.css `input:checked ~ label`,
        `input:active ~ label`), .87 black otherwise."""
        return tokens.TEXT_STRONG if self.isChecked() or self.isDown() else tokens.TEXT

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(tokens.DISABLED_OPACITY)
        track = QRectF(self._track_rect())
        base = self._base_px()
        paint_toggle(painter, track, self._position, self.isChecked(), base,
                     hovered=self.underMouse() and self.isEnabled(), focused=self.hasFocus())
        if self.text():
            gap = tokens.px(tokens.TOGGLE_LABEL_PADDING_REM - tokens.TOGGLE_TRACK_REM[0], base)
            painter.setPen(qcolor(self.text_color()))
            painter.setFont(self.font())
            text_rect = QRect(int(track.right()) + gap, 0, self.width() - int(track.right()) - gap, self.height())
            painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, self.text())
