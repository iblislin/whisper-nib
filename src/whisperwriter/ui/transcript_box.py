# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The transcript box (#89): what a continuous session has said so far, in a window of its own beside
the REC label (it used to pile up inside the label, which squeezed long sentences out).

It is a Fomantic `ui label` look like the REC label: the same rounded fill at the opacity setting,
the label's padding and grey text (`TRANSCRIPT_BOX_TEXT`), and the label's inertness -- never
focusable, never activated, always on top, input-transparent (the same window flags, see
rec_indicator.py for why each one is there). The text flows on up to the whole width of the one
screen the label is on and shows the newest SESSION_TEXT_MAX_LINES lines.

This module only draws and places. The owner (`RecIndicator`) decides WHEN the box shows, which
font it has and where the label is: it hands all three to `place()`.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QFont, QFontInfo, QFontMetrics, QFontMetricsF, QPainter, QPainterPath, QRegion, QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QApplication, QWidget

from whisperwriter.ui.theme import (
    ABSOLUTE_RADIUS_PX, BADGE_MARGIN_EM, BASE_FONT_PT, LABEL_BACKGROUND, LABEL_PADDING_EM,
    SEMANTIC_REM_PX, SESSION_TEXT_MAX_LINES, TRANSCRIPT_BOX_GAP_EM, TRANSCRIPT_BOX_TEXT,
)
from whisperwriter.ui.widgets.colour import qcolor


def wrap_lines(text, font, width):
    """`text` broken into lines no wider than `width` px in `font`: a Han text anywhere, a Latin
    one between words, and Qt's line-breaking rules keep a closing mark (」，。) off the start of
    a line and an opening one (「) off its end. The lines joined are the text (#75)."""
    if not text:
        return []
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    lines = []
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        lines.append(text[line.textStart():line.textStart() + line.textLength()])
    layout.endLayout()
    return lines


class TranscriptBox(QWidget):
    def __init__(self, masked, opacity_source):
        """masked: the window is opaque and cut to the box's shape (X11 without a compositor, as
        the label decides it); opacity_source: a callable returning the fill's opacity, 0..1."""
        super().__init__(None)
        self.masked = masked
        self._opacity_source = opacity_source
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
        self.setAttribute(Qt.WA_TranslucentBackground, not masked)
        self.setFocusPolicy(Qt.NoFocus)
        self._text = ''
        self._lines = []
        self._wrap_width = 0
        self._wrapped = None        # ((text, font key, width), all the wrapped lines): kept

    # -- what it holds ---------------------------------------------------------------------------

    def text(self):
        return self._text

    def lines(self):
        """The lines drawn: the newest SESSION_TEXT_MAX_LINES of the wrapped text."""
        return list(self._lines)

    def text_color(self):
        return qcolor(TRANSCRIPT_BOX_TEXT)

    # -- geometry --------------------------------------------------------------------------------

    def _em(self):
        return QFontInfo(self.font()).pixelSize()

    def _padding(self):
        """(vertical, horizontal) padding in px: the label's, in em of the box's own font."""
        return tuple(round(e * self._em()) for e in LABEL_PADDING_EM)

    @staticmethod
    def screen_margin():
        """The gap kept to the screen's sides: the label's own margin to its edge."""
        return round(BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize())

    def _max_width(self, screen):
        return max(1, screen.width() - 2 * self.screen_margin())

    def wrap_width(self):
        """How wide a line of text may be: the whole width of the screen less the margins and the
        box's own padding (what it was last placed on)."""
        return self._wrap_width

    def corner_radius(self):
        """4 px at the 14 px rem, at the base font: the label's radius."""
        base = QFont()
        base.setPointSize(BASE_FONT_PT)
        return ABSOLUTE_RADIUS_PX * QFontInfo(base).pixelSize() / SEMANTIC_REM_PX

    # -- placing ---------------------------------------------------------------------------------

    def place(self, text, font, label_rect, above, screen):
        """Show `text` in `font` next to the label at `label_rect` (global px): above it when
        `above`, else below it, on `screen` (the available area of the label's screen). Nothing
        to show closes the box. The width is the text's until it fills a line, then the whole
        screen's less its margins, so a long text never makes the box jump as it grows."""
        if not text:
            self._text, self._lines = '', []
            self.hide()
            return
        if font != self.font():
            self.setFont(font)
        self._text = text
        pad_v, pad_h = self._padding()
        max_width = self._max_width(screen)
        self._wrap_width = max_width - 2 * pad_h
        key = (text, font.key(), self._wrap_width)
        if self._wrapped is None or self._wrapped[0] != key:
            self._wrapped = (key, wrap_lines(text, self.font(), self._wrap_width))
        wrapped = self._wrapped[1]
        self._lines = wrapped[-SESSION_TEXT_MAX_LINES:]
        metrics = QFontMetrics(self.font())
        if len(wrapped) > 1:
            width = max_width
        else:
            width = min(max_width, metrics.horizontalAdvance(self._lines[0]) + 2 * pad_h)
        height = len(self._lines) * metrics.height() + 2 * pad_v
        gap = round(TRANSCRIPT_BOX_GAP_EM * self._em())
        margin = self.screen_margin()
        left = min(max(label_rect.center().x() - width // 2, screen.left() + margin),
                   screen.left() + screen.width() - margin - width)
        top = label_rect.top() - gap - height if above else label_rect.bottom() + 1 + gap
        top = min(max(top, screen.top()), screen.top() + screen.height() - height)
        self.setGeometry(left, top, width, height)
        self.update()
        if not self.isVisible():
            self.show()
            self.raise_()

    # -- painting --------------------------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        fill = qcolor(LABEL_BACKGROUND)
        if not self.masked:     # without a compositor an alpha fill would just darken to black
            fill.setAlphaF(fill.alphaF() * self._opacity_source())
        painter.setBrush(fill)
        radius = self.corner_radius()
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        pad_v, pad_h = self._padding()
        painter.setPen(self.text_color())
        metrics = QFontMetricsF(self.font())
        dpr = self.devicePixelRatioF()
        for index, line in enumerate(self._lines):
            baseline = round((pad_v + index * QFontMetrics(self.font()).height() + metrics.ascent())
                             * dpr) / dpr
            painter.drawText(QPointF(pad_h, baseline), line)
        painter.end()

    def label_region(self):
        """The rounded box's shape as a QRegion (the mask when there is no compositor)."""
        path = QPainterPath()
        radius = self.corner_radius()
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        return QRegion(path.toFillPolygon().toPolygon())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.masked:
            self.setMask(self.label_region())
