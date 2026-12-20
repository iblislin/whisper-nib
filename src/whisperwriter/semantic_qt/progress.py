# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui primary progress` (Fomantic 2.9.4 progress.css): a rounded rgba(0,0,0,.1) track 1.75em
tall, a PRIMARY bar at least 2.5em wide once it has started, and below the track the label
(`.ui.progress > .label`, progress.css:95-108, 2.9.4) centred on the WHOLE track, 0.2em under it, in
regular weight (`PROGRESS_FONT_WEIGHT`, maintainer 2026-12-20). The label carries the percentage,
then the caller's text (「25% · 正在匯出」); no text is drawn inside the bar (issue #10, user decision
2026-12-06). A download is fomantic-qt's DownloadRow, not this (#143), and the transcripts queue
and the audio export row, which show the percentage in the bar, are `LabelledProgress`
(`ui/widgets/labelled_progress.py`, 2026-12-20): in the app this class is now the tiny bar only.
While running the `active`
sheen (a white overlay that grows from the left as it fades, 2 s, repeating); `success` turns
the bar #21BA45, `error` #DB2828 with the reason in the label.

Painted, because a stylesheet cannot draw the sheen.

`tiny=True` is `ui tiny progress`: a thin bar (0.5em of a 12/14 rem font) with no percentage and
no label, for a share column in a table (the status page's memory tree, 0.2.1 #8).
"""
from PySide6.QtCore import QRect, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import motion, tokens
from .form import qcolor

ACTIVE = 'active'
SUCCESS = 'success'
ERROR = 'error'


class Progress(QWidget):
    def __init__(self, animated=True, parent=None, tiny=False):
        super().__init__(parent)
        self.tiny = bool(tiny)
        self._percent = 0.0
        self._label = ''
        self._state = ACTIVE
        self._animated = animated
        self._sheen_t = 0.0
        self.sheen = QVariantAnimation(self)
        self.sheen.setStartValue(0.0)
        self.sheen.setEndValue(1.0)
        self.sheen.setDuration(tokens.PROGRESS_ACTIVE_MS)
        self.sheen.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE))     # CSS `ease`
        self.sheen.setLoopCount(-1)
        self.sheen.valueChanged.connect(self._on_sheen)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # values --------------------------------------------------------------------------------
    def set_percent(self, percent, label=None):
        """Running: the bar at percent (clamped to 0..100), with an optional label."""
        self._percent = max(0.0, min(100.0, float(percent)))
        if label is not None:
            self._label = label
        self._set_state(ACTIVE)

    def set_success(self, label=None):
        self._percent = 100.0
        if label is not None:
            self._label = label
        self._set_state(SUCCESS)

    def set_error(self, reason):
        """Failed: the bar stays where it stopped, red, with the reason as the label."""
        self._label = reason or ''
        self._set_state(ERROR)

    def percent(self):
        return round(self._percent)

    def percent_text(self):
        return f'{self.percent()}%'

    def label_text(self):
        return self._label

    def display_text(self):
        """The `.label` below the track: the percentage, then the caller's text if any."""
        return f'{self.percent_text()} · {self._label}' if self._label else self.percent_text()

    def state(self):
        return self._state

    def label_color(self):
        return qcolor({SUCCESS: tokens.PROGRESS_SUCCESS_TEXT, ERROR: tokens.PROGRESS_ERROR_TEXT}
                      .get(self._state, tokens.PROGRESS_LABEL_TEXT))

    def bar_color(self):
        return qcolor({SUCCESS: tokens.PROGRESS_SUCCESS, ERROR: tokens.PROGRESS_ERROR}
                      .get(self._state, tokens.PROGRESS_BAR))

    # state and sheen -----------------------------------------------------------------------
    def _set_state(self, state):
        self._state = state
        self._update_sheen()
        self.update()

    def sheen_running(self):
        return self.sheen.state() == QVariantAnimation.Running

    def _update_sheen(self):
        run = self._animated and self._state == ACTIVE and self.isVisible() and self._percent > 0
        if run and not self.sheen_running():
            self.sheen.start()
        elif not run and self.sheen_running():
            self.sheen.stop()
            self._sheen_t = 0.0

    def _on_sheen(self, value):
        self._sheen_t = float(value)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_sheen()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._update_sheen()

    # geometry ------------------------------------------------------------------------------
    def _base(self):
        base = max(1, self.fontInfo().pixelSize())
        if self.tiny:       # `.ui.tiny.progress { font-size: @tiny }`: every em below is this one
            return max(1, round(base * tokens.PROGRESS_TINY_FONT_EM))
        return base

    def _label_font(self):
        font = self.font()
        font.setBold(tokens.PROGRESS_FONT_WEIGHT == 'bold')    # regular, maintainer 2026-12-20
        return font

    def bar_rect(self):
        if self.tiny:
            # `.ui.tiny.progress .bar { height: 0.5em }` in the tiny font, which is 0.857rem and
            # is NOT rounded to a whole px first (a browser keeps the fraction and snaps the box
            # once): 0.5 * 0.857 * 17 = 7.29 -> 7 px, where rounding the font to 15 first gave 8
            # (the same value as fomantic-qt's tiny bar)
            em = tokens.PROGRESS_TINY_BAR_HEIGHT_EM * tokens.PROGRESS_TINY_FONT_EM
            return QRect(0, 0, self.width(), tokens.px(em, max(1, self.fontInfo().pixelSize())))
        return QRect(0, 0, self.width(), tokens.px(tokens.PROGRESS_BAR_HEIGHT_EM, self._base()))

    def filled_width(self):
        if self._percent <= 0:
            return 0
        # a tiny bar holds no text, so Fomantic's `.bar:not(:empty)` minimum does not apply
        minimum = 0 if self.tiny else tokens.px(tokens.PROGRESS_BAR_MIN_WIDTH_EM, self._base())
        return min(self.width(), max(minimum, round(self.width() * self._percent / 100)))

    def label_rect(self):
        """Where the `.label` text is drawn: centred on the whole track (progress.css:95-108
        `width: 100%; text-align: center`), `margin-top: .2em` under the track's bottom edge."""
        metrics = QFontMetrics(self._label_font())
        width = metrics.horizontalAdvance(self.display_text())
        top = self.bar_rect().bottom() + 1 + tokens.px(tokens.PROGRESS_LABEL_GAP_EM, self._base())
        return QRect((self.width() - width) // 2, top, width, metrics.height())

    def sizeHint(self):
        base = self._base()
        if self.tiny:
            return QSize(tokens.px(tokens.PROGRESS_TINY_WIDTH_EM, base), self.bar_rect().height())
        bar = tokens.px(tokens.PROGRESS_BAR_HEIGHT_EM, base)
        label = QFontMetrics(self._label_font()).height()
        return QSize(tokens.px(tokens.DROPDOWN_MIN_WIDTH_EM, base),
                     bar + tokens.px(tokens.PROGRESS_LABEL_GAP_EM, base) + label)

    def minimumSizeHint(self):
        if self.tiny:
            return QSize(tokens.px(tokens.PROGRESS_BAR_MIN_WIDTH_EM, self._base()),
                         self.sizeHint().height())
        return QSize(tokens.px(tokens.PROGRESS_BAR_MIN_WIDTH_EM * 2, self._base()), self.sizeHint().height())

    # painting ------------------------------------------------------------------------------
    def paintEvent(self, _event):
        base = self._base()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        radius = tokens.PROGRESS_RADIUS_PX
        track = QRectF(self.bar_rect())
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor(tokens.PROGRESS_TRACK))
        painter.drawRoundedRect(track, radius, radius)
        width = self.filled_width()
        if width:
            bar = QRectF(track.left(), track.top(), width, track.height())
            painter.setBrush(self.bar_color())
            painter.drawRoundedRect(bar, radius, radius)
            if self._state == ACTIVE and self.sheen_running():
                t = self._sheen_t
                clip = QPainterPath()
                clip.addRoundedRect(bar, radius, radius)
                painter.save()
                painter.setClipPath(clip)
                painter.setOpacity(tokens.PROGRESS_SHEEN_OPACITY * (1.0 - t))
                painter.setBrush(qcolor(tokens.PROGRESS_SHEEN))
                painter.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * t, bar.height()),
                                        radius, radius)
                painter.restore()
        if self.tiny:    # `ui tiny progress`: no percentage, no label
            return
        painter.setFont(self._label_font())
        painter.setPen(self.label_color())
        painter.drawText(self.label_rect(), Qt.AlignHCenter | Qt.AlignTop, self.display_text())
