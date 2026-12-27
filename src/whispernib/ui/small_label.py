# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the small labels beside the status label share: the one of a window's recording (capture_label.py,
#376) and the one of the messages (message_label.py, #434).

- a window that never takes the focus and stays on top;
- the size: SIZE of the status label's, in its font, one line with an icon;
- the way to a new place in GLIDE_MS, at once with less motion.

Where they stand is label_place.beside().
"""
from collections import namedtuple

from PySide6.QtCore import QAbstractAnimation, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QFontInfo, QFontMetrics, QFontMetricsF, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from whispernib import icons
from whispernib.ui import motion, tokens
from whispernib.ui.joined_shape import rounded_path, rounded_region
from whispernib.ui.rec_indicator import plain_label_font, playful_label_font
from whispernib.ui.widgets.live_animation import live_animation, while_alive

SIZE = 0.75             # of the status label; smaller, and the thin strokes of its font fade
GLIDE_MS = tokens.DURATION_FAST_MS

# A text laid out: `cells` are (x, text).
Line = namedtuple('Line', 'size font em cells icon_x')
# What a screen asks for: its free area, the gap to its edges, and the label's scale, font and height.
Measures = namedtuple('Measures', 'area margin scale font height')


def measures(area, full, playful):
    """`area`: the screen's free area; `full`: the status label's scale there (label_scale)."""
    margin = round(tokens.BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize() * full)
    # never smaller than the program's text, unless the user made the status label smaller still
    # (#487): then never smaller than that one
    scale = max(min(tokens.LABEL_SCALE_MIN, full), full * SIZE)
    plain = plain_label_font(scale)
    font = playful_label_font(scale) if playful else plain
    pad = round(tokens.LABEL_PADDING_EM[0] * QFontInfo(font).pixelSize())
    # one height for both fonts, as the status label
    return Measures(area, margin, scale, font, 2 * pad + QFontMetrics(plain).height())


def icon_and_text(em):
    """(where the icon begins, where the text begins) in a label whose font is `em` px high."""
    pad = round(tokens.LABEL_PADDING_EM[1] * em)
    return pad, pad + em + round(tokens.LABEL_ICON_GAP_EM * em)


class SmallLabel(QWidget):
    placed = Signal()           # it stands at, or is on its way to, another place, or has gone

    def __init__(self, masked, more_flags=Qt.WindowType.Widget):
        super().__init__(None)
        self.masked = masked
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.X11BypassWindowManagerHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.Tool | more_flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, not masked)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._line = None
        self._goal = None               # the QRect it stands at, or glides to
        self._from = QPoint()
        self._scale = 1.0
        self._sign = None               # (key, pixmap)
        self.glide = live_animation(self)
        self.glide.setStartValue(0.0)
        self.glide.setEndValue(1.0)
        self.glide.setDuration(GLIDE_MS)
        self.glide.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE_IN_OUT))
        self.glide.valueChanged.connect(while_alive(self, self._glided))

    # -- its place ---------------------------------------------------------------------------------

    def stands(self):
        """The QRect it stands at or is on its way to; None while it does not show."""
        return None if self._goal is None else QRect(self._goal)

    def _go(self, goal, glide):
        if goal == self._goal:
            return              # it stands there, or is on its way
        running = self.glide.state() == QAbstractAnimation.State.Running
        self._goal = goal
        if glide and self.isVisible() and not motion.motion_reduced():
            self.resize(goal.size())
            self._from = self.pos()
            self.glide.stop()
            self.glide.start()
        elif running:           # a new text on the way: the way goes on, to the new place
            self.resize(goal.size())
        else:
            self.setGeometry(goal)
        self.placed.emit()

    def _glided(self, part):
        if self._goal is not None:
            way = self._goal.topLeft() - self._from
            self.move(self._from + QPoint(round(way.x() * part), round(way.y() * part)))

    # -- the look ----------------------------------------------------------------------------------

    def corner_radius(self):
        base = QFontInfo(plain_label_font()).pixelSize() / 2 * self._scale      # (it is twice the base font)
        return tokens.ABSOLUTE_RADIUS_PX * base / tokens.SEMANTIC_REM_PX

    def outline(self):
        """The whole label as a QRegion."""
        return rounded_region(self.rect(), self.corner_radius())

    def _draw(self, painter, fill, ink, icon, icon_ink):
        """The label with its line. `fill`, `ink` and `icon_ink` are QColors, `icon` a Phosphor name or None."""
        line = self._line
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPath(rounded_path(QRectF(self.rect()), self.corner_radius()))
        ratio = self.devicePixelRatioF()
        if icon:
            key = (icon, line.em, icon_ink.rgba(), ratio)
            if self._sign is None or self._sign[0] != key:      # (it is read from a file)
                self._sign = (key, icons.pixmap(icon, line.em, icon_ink, ratio))
            sign = self._sign[1]
            painter.drawPixmap(QRectF(line.icon_x, (self.height() - line.em) / 2, line.em, line.em), sign,
                               QRectF(sign.rect()))
        metrics = QFontMetricsF(line.font)
        baseline = round(((self.height() - metrics.height()) / 2 + metrics.ascent()) * ratio) / ratio
        painter.setFont(line.font)
        painter.setPen(ink)
        for x, text in line.cells:
            painter.drawText(QPointF(x, baseline), text)
