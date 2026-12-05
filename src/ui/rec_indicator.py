# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A small recording badge -- a Fomantic `ui basic label` with a Phosphor icon -- that can never
take focus, not even on hover.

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

The badge paints itself (rounded label, icon, text) rather than using a stylesheet, because
the icon is animated: the record dot pulses while recording, the notch spins while
transcribing.
"""
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QFont, QFontInfo, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

import icons
from ui.theme import BASE_FONT_PT, BORDER, PAGE_BACKGROUND, TEXT

# Fomantic UI colours the theme does not define yet (label.css 2.5.0, `.ui.red.label`):
RED = '#DB2828'

STYLES = {
    # status: (text, icon, icon colour, text colour, border colour)
    # recording / transcribing: `ui basic label`; error: `ui red basic label`
    'recording': ('REC', 'record', RED, TEXT, BORDER),
    'transcribing': ('轉寫中', 'circle-notch', TEXT, TEXT, BORDER),
    'error': ('錯誤', 'warning-circle', RED, RED, RED),
}
# Twice the base font: the badge was doubled from 13 pt at the user's request, 2026-10-08.
FONT_SCALE = 2
# label.css: `.ui.label { padding: .5833em .833em }`, `> .icon { margin: 0 .75em 0 0 }`,
# `border-radius: .28571429rem`; all in em of the label's own font.
LABEL_PADDING_EM = (0.5833, 0.833)
ICON_GAP_EM = 0.75
LABEL_RADIUS_EM = 0.28571429
MARGIN_EM = 12 / 14    # below the screen's top edge: 12 px at Semantic's 14 px rem
# Recording: the record icon fades to PULSE_MIN_OPACITY and back, once per PULSE_MS. Gentle
# on purpose -- it says "live" without pulling the eye from the text being dictated.
# (Fomantic has no label pulse; these are WhisperWriter values.)
PULSE_MS = 1600
PULSE_MIN_OPACITY = 0.35
# Transcribing: the notch turns once per SPIN_MS (icon.css: `i.loading.icon` 2s linear infinite).
SPIN_MS = 2000
ERROR_HIDE_MS = 3000  # an error is not always followed by 'idle', so hide it ourselves
NOTICE_HIDE_MS = 3500  # long enough to read why a correction was only pasted


def _rgba(css):
    """QColor from a theme token: '#rrggbb' or 'rgba(r, g, b, a)'."""
    css = css.strip()
    if css.startswith('rgba('):
        r, g, b, a = (p.strip() for p in css[5:-1].split(','))
        return QColor(int(r), int(g), int(b), round(float(a) * 255))
    return QColor(css)


class RecIndicator(QWidget):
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
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        font = QFont()
        font.setPointSize(BASE_FONT_PT * FONT_SCALE)
        font.setBold(True)    # label.css: font-weight 700
        self.setFont(font)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._text = ''
        self._icon_name = None
        self._icon_color = TEXT
        self._text_color = TEXT
        self._border_color = BORDER
        self.pulse = self._looping(1.0, 1.0, PULSE_MS)    # icon opacity
        self.pulse.setKeyValueAt(0.5, PULSE_MIN_OPACITY)
        self.pulse.setEasingCurve(QEasingCurve.InOutSine)
        self.spin = self._looping(0.0, 360.0, SPIN_MS)    # icon rotation, degrees

    def _looping(self, start, end, ms):
        """An endless animation from start to end in ms that repaints the badge."""
        animation = QVariantAnimation(self)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setDuration(ms)
        animation.setLoopCount(-1)
        animation.valueChanged.connect(self.update)
        return animation

    def text(self):
        return self._text

    def icon_name(self):
        """The Phosphor icon shown, or None."""
        return self._icon_name

    def updateStatus(self, status):
        self._hide_timer.stop()
        if status not in STYLES:
            self.hide()
            return
        self._present(*STYLES[status])
        if status == 'recording':
            self.pulse.start()
        if status == 'transcribing':
            self.spin.start()
        if status == 'error':
            self._hide_timer.start(ERROR_HIDE_MS)

    def show_notice(self, text, color, hide_ms=NOTICE_HIDE_MS, icon=None):
        """Flash a one-off message in the badge (what a correction paste just did).

        Drawn as a coloured basic label: text and border in `color`.
        """
        self._hide_timer.stop()
        self._present(text, icon, color, color, color)
        self._hide_timer.start(hide_ms)

    # -- geometry ------------------------------------------------------------------------

    def _em(self):
        return QFontInfo(self.font()).pixelSize()

    def _icon_px(self):
        return self._em()    # label.css: an icon inside a label is 1em

    def sizeHint(self):
        em = self._em()
        metrics = QFontMetrics(self.font())
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        width = 2 * pad_h + metrics.horizontalAdvance(self._text)
        if self._icon_name:
            width += self._icon_px() + round(ICON_GAP_EM * em)
        height = 2 * pad_v + max(metrics.height(), self._icon_px())
        return QSize(width, height)

    # -- painting ------------------------------------------------------------------------

    def paintEvent(self, event):
        em = self._em()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # label.css: 1px border (basic label); drawn on the half-pixel so it stays crisp
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = LABEL_RADIUS_EM * em
        painter.setPen(QPen(_rgba(self._border_color), 1))
        painter.setBrush(_rgba(PAGE_BACKGROUND))
        painter.drawRoundedRect(rect, radius, radius)
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        x = pad_h
        if self._icon_name:
            size = self._icon_px()
            pm = icons.pixmap(self._icon_name, size, _rgba(self._icon_color), self.devicePixelRatioF())
            painter.save()
            if self.pulse.state() == QAbstractAnimation.Running:
                painter.setOpacity(self.pulse.currentValue())
            # rotate about the icon's centre (the identity unless spinning)
            centre_x, centre_y = x + size / 2, self.height() / 2
            painter.translate(centre_x, centre_y)
            if self.spin.state() == QAbstractAnimation.Running:
                painter.rotate(self.spin.currentValue())
            painter.drawPixmap(QRectF(-size / 2, -size / 2, size, size), pm, QRectF(pm.rect()))
            painter.restore()
            x += size + round(ICON_GAP_EM * em)
        painter.setPen(_rgba(self._text_color))
        painter.drawText(QRectF(x, 0, self.width() - x - pad_h, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self._text)
        painter.end()

    # -- showing -------------------------------------------------------------------------

    def _stop_motion(self):
        self.pulse.stop()
        self.spin.stop()

    def hideEvent(self, event):
        self._stop_motion()     # nothing keeps repainting a badge nobody can see
        super().hideEvent(event)

    def _present(self, text, icon_name, icon_color, text_color, border_color):
        self._stop_motion()
        self._text = text
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._text_color = text_color
        self._border_color = border_color
        self.resize(self.sizeHint())
        self.update()
        # The screen under the pointer is the one being looked at; primary may not be.
        screen = (QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
        # Horizontally centred, MARGIN_EM below the top edge (the user's choice, 2026-10-08).
        margin = round(MARGIN_EM * QFontInfo(QApplication.font()).pixelSize())
        self.move(screen.center().x() - self.width() // 2, screen.top() + margin)
        self.show()
        self.raise_()
