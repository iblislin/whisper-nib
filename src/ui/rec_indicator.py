# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A small recording badge -- a Fomantic `ui label` with an icon -- that can never take focus,
not even on hover. Only the label shape is painted: the window itself is transparent, so no
rectangle shows around the rounded corners (user, 2026-12-05).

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
the recording dot is animated (a gentle pulse) and a stylesheet cannot animate.
"""
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QFont, QFontInfo, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QWidget

import icons
from ui.theme import BASE_FONT_PT, BUTTON_TEXT_INVERTED, SEMANTIC_REM_PX

# Fomantic UI colours the theme does not define yet (label.css 2.5.0, `.ui.red.label`):
RED = '#DB2828'
WHITE = BUTTON_TEXT_INVERTED    # label.css: a coloured label's text is #FFFFFF
# label.css 2.5.0, the default `.ui.label`: background-color #E8E8E8, color rgba(0,0,0,.6)
LABEL_BACKGROUND = '#E8E8E8'
LABEL_TEXT = 'rgba(0, 0, 0, 0.6)'
# Transcribing shows the logo's glyph (assets/logo/logo.svg, Thin, no blue square) engraved
# into the label: a white highlight one device px below, the glyph on top in ENGRAVE_INK laid
# over the label colour (user, 2026-12-06, the "letterpress" option). The user's starting shade
# #A9A9A9 (Semantic's disabled text rgba(0,0,0,.27) over #E8E8E8) was too faint for the ~1 px
# Thin strokes at scale 1.0; ENGRAVE_INK is Semantic's site @lightTextColor rgba(0,0,0,.4),
# #8B8B8B over the label, which reads clearly and still looks pressed in (compared 2026-12-06).
LOGO = 'logo'
ENGRAVE_INK = 'rgba(0, 0, 0, 0.4)'

# Recording shows a plain filled dot painted with QPainter (user, 2026-12-05: not a glyph and
# not Phosphor's Thin `record` ring), DOT_EM of the badge font across -- a WhisperWriter value,
# about the size the old '●' glyph had.
DOT = 'dot'
DOT_EM = 0.6

STYLES = {
    # status: (text, icon, icon colour, text colour, background)
    # user 2026-12-05: recording and error are a solid `ui red label` (as noticeable as the
    # old solid red badge); transcribing is the default `ui label` with the app logo
    'recording': ('REC', DOT, WHITE, WHITE, RED),
    'transcribing': ('轉寫中', LOGO, None, LABEL_TEXT, LABEL_BACKGROUND),
    'error': ('錯誤', 'warning-circle', WHITE, WHITE, RED),
}
# Twice the base font: the badge was doubled from 13 pt at the user's request, 2026-10-08.
FONT_SCALE = 2
# label.css: `.ui.label { padding: .5833em .833em }`, `> .icon { margin: 0 .75em 0 0 }`,
# in em of the label's own font.
LABEL_PADDING_EM = (0.5833, 0.833)
ICON_GAP_EM = 0.75
# site.variables: @absoluteBorderRadius 4px at the 14 px rem (user, 2026-12-05). Scaled with
# the BASE font like every rem length, not with the badge's doubled font.
ABSOLUTE_RADIUS_PX = 4
MARGIN_EM = 12 / 14    # below the screen's top edge: 12 px at Semantic's 14 px rem
# Recording: the dot fades to PULSE_MIN_OPACITY and back, once per PULSE_MS. Gentle
# on purpose -- it says "live" without pulling the eye from the text being dictated.
# (Fomantic has no label pulse; these are WhisperWriter values.)
PULSE_MS = 1600
PULSE_MIN_OPACITY = 0.35
ERROR_HIDE_MS = 3000  # an error is not always followed by 'idle', so hide it ourselves
NOTICE_HIDE_MS = 3500  # long enough to read why a correction was only pasted


def _rgba(css):
    """QColor from a theme token: '#rrggbb' or 'rgba(r, g, b, a)'."""
    css = css.strip()
    if css.startswith('rgba('):
        r, g, b, a = (p.strip() for p in css[5:-1].split(','))
        return QColor(int(r), int(g), int(b), round(float(a) * 255))
    return QColor(css)


def _over(fg_css, bg_css):
    """The opaque colour of a (translucent) fg token laid over an opaque bg token."""
    fg, bg = _rgba(fg_css), _rgba(bg_css)
    a = fg.alphaF()
    return QColor(*(round(f * a + b * (1 - a)) for f, b in
                    ((fg.red(), bg.red()), (fg.green(), bg.green()), (fg.blue(), bg.blue()))))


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
        self._icon_color = None
        self._text_color = LABEL_TEXT
        self._background = LABEL_BACKGROUND
        self.pulse = self._looping(1.0, 1.0, PULSE_MS)    # icon opacity
        self.pulse.setKeyValueAt(0.5, PULSE_MIN_OPACITY)
        self.pulse.setEasingCurve(QEasingCurve.InOutSine)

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
        if status == 'error':
            self._hide_timer.start(ERROR_HIDE_MS)

    def show_notice(self, text, color, hide_ms=NOTICE_HIDE_MS, icon=None):
        """Flash a one-off message in the badge (what a correction paste just did).

        Drawn as a solid coloured label (`ui <color> label`): `color` background, white text.
        """
        self._hide_timer.stop()
        self._present(text, icon, WHITE, WHITE, color)
        self._hide_timer.start(hide_ms)

    # -- geometry ------------------------------------------------------------------------

    def _em(self):
        return QFontInfo(self.font()).pixelSize()

    def corner_radius(self):
        """The label's corner radius in logical px: 4 px at the 14 px rem, at the base font."""
        base = QFont()
        base.setPointSize(BASE_FONT_PT)
        return ABSOLUTE_RADIUS_PX * QFontInfo(base).pixelSize() / SEMANTIC_REM_PX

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
        # The label shape is all that is painted (solid labels have no border); outside its
        # rounded corners the translucent window stays fully transparent.
        radius = self.corner_radius()
        painter.setPen(Qt.NoPen)
        painter.setBrush(_rgba(self._background))
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        x = pad_h
        if self._icon_name:
            size = self._icon_px()
            painter.save()
            if self.pulse.state() == QAbstractAnimation.Running:
                painter.setOpacity(self.pulse.currentValue())
            painter.translate(x + size / 2, self.height() / 2)    # the icon's centre
            if self._icon_name == DOT:
                radius = DOT_EM * em / 2
                painter.setPen(Qt.NoPen)
                painter.setBrush(_rgba(self._icon_color))
                painter.drawEllipse(QRectF(-radius, -radius, 2 * radius, 2 * radius))
            elif self._icon_name == LOGO:
                # as tall as the text's ideographs (user 2026-12-06), at its own proportions,
                # centred in the 1em icon slot
                text_h = QFontMetrics(self.font()).tightBoundingRect(self._text).height()
                dpr = self.devicePixelRatioF()
                pm = icons.engraved_logo_pixmap(text_h, dpr, _over(ENGRAVE_INK, self._background), WHITE)
                w, h = pm.width() / dpr, pm.height() / dpr
                painter.drawPixmap(QRectF(-w / 2, -text_h / 2, w, h), pm, QRectF(pm.rect()))
            else:
                pm = icons.pixmap(self._icon_name, size, _rgba(self._icon_color), self.devicePixelRatioF())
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

    def hideEvent(self, event):
        self._stop_motion()     # nothing keeps repainting a badge nobody can see
        super().hideEvent(event)

    def _present(self, text, icon_name, icon_color, text_color, background):
        self._stop_motion()
        self._background = background
        self._text = text
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._text_color = text_color
        self.resize(self.sizeHint())
        self.update()
        # The screen under the pointer is the one being looked at; primary may not be.
        screen = (QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
        # Horizontally centred, MARGIN_EM below the top edge (the user's choice, 2026-10-08).
        margin = round(MARGIN_EM * QFontInfo(QApplication.font()).pixelSize())
        self.move(screen.center().x() - self.width() // 2, screen.top() + margin)
        self.show()
        self.raise_()
