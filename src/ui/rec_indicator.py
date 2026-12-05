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
the recording icon is animated (a gentle pulse) and a stylesheet cannot animate.
"""
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontInfo, QFontMetrics, QGuiApplication, QPainter, QPainterPath,
    QRegion,
)
from PySide6.QtWidgets import QApplication, QWidget

import icons
from i18n import QT_TRANSLATE_NOOP, translate
from ui.theme import (
    ABSOLUTE_RADIUS_PX, BADGE_BACKGROUND_OPACITY, BADGE_MARGIN_EM, BASE_FONT_PT,
    BUTTON_TEXT_INVERTED, ENGRAVE_INK, LABEL_BACKGROUND, LABEL_ICON_GAP_EM, LABEL_PADDING_EM,
    LABEL_TEXT, PULSE_MIN_OPACITY, PULSE_MS, RED, SEMANTIC_REM_PX,
)

# Colours and lengths are theme tokens (semantic_qt/tokens.py, docs/ui-theme.md): RED is
# Fomantic's `.ui.red.label`; LABEL_BACKGROUND / LABEL_TEXT the default `.ui.label`;
# LABEL_PADDING_EM and LABEL_ICON_GAP_EM label.css' padding and icon margin, in em of the
# label's own font; ABSOLUTE_RADIUS_PX @absoluteBorderRadius at the 14 px rem, scaled with the
# BASE font (not the badge's doubled one; user, 2026-12-05); BADGE_MARGIN_EM the gap below the
# screen's top edge. WhisperWriter's own values: BADGE_BACKGROUND_OPACITY (the label fill is
# drawn at .8 so the desktop shows faintly through; text and icons stay opaque, so this is NOT
# window opacity; user, 2026-12-06) and PULSE_MS / PULSE_MIN_OPACITY (Recording's white Phosphor
# `record` fades to .35 and back every 1.6 s: it says "live" without pulling the eye from the
# text being dictated; Fomantic has no label pulse).
WHITE = BUTTON_TEXT_INVERTED    # label.css: a coloured label's text is #FFFFFF
# Transcribing shows the logo's glyph (assets/logo/logo.svg, Thin, no blue square) engraved
# into the label: a white highlight one device px below, the glyph on top in ENGRAVE_INK laid
# over the label colour (user, 2026-12-06, the "letterpress" option). The user's starting shade
# #A9A9A9 (Semantic's disabled text rgba(0,0,0,.27) over #E8E8E8) was too faint for the ~1 px
# Thin strokes at scale 1.0; ENGRAVE_INK is Semantic's site @lightTextColor rgba(0,0,0,.4),
# #8B8B8B over the label, which reads clearly and still looks pressed in (compared 2026-12-06).
LOGO = 'logo'

STYLES = {
    # status: (text, icon, icon colour, text colour, background)
    # user 2026-12-05: recording and error are a solid `ui red label` (as noticeable as the
    # old solid red badge); transcribing is the default `ui label` with the app logo
    # (the text is an English source, translated when shown; REC stays REC in every language)
    'recording': ('REC', 'record', WHITE, WHITE, RED),
    'transcribing': (QT_TRANSLATE_NOOP('rec_indicator', 'Transcribing'), LOGO, None, LABEL_TEXT,
                     LABEL_BACKGROUND),
    'error': (QT_TRANSLATE_NOOP('rec_indicator', 'Error'), 'warning-circle', WHITE, WHITE, RED),
}
# Twice the base font: the badge was doubled from 13 pt at the user's request, 2026-10-08.
FONT_SCALE = 2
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


def needs_mask(platform_name, compositor):
    """True when per-pixel translucency cannot work: X11 (xcb) with no compositing manager.
    The rounded corners would then show black, so the window is cut to the label's shape with
    a mask instead. Wayland and Windows always composite."""
    return platform_name == 'xcb' and not compositor


def x11_compositor_running():
    """Whether an X11 compositing manager owns the `_NET_WM_CM_S<screen>` selection (EWMH).
    Asked through libX11 with ctypes (no extra package); True when it cannot be asked, which
    keeps the translucent behaviour."""
    import ctypes
    import ctypes.util
    try:
        x11 = ctypes.CDLL(ctypes.util.find_library('X11') or 'libX11.so.6')
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XGetSelectionOwner.restype = ctypes.c_ulong
        x11.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        display = x11.XOpenDisplay(None)
        if not display:
            return True
        try:
            name = b'_NET_WM_CM_S%d' % x11.XDefaultScreen(display)
            return x11.XGetSelectionOwner(display, x11.XInternAtom(display, name, 0)) != 0
        finally:
            x11.XCloseDisplay(display)
    except (OSError, AttributeError):
        return True


class RecIndicator(QWidget):
    def __init__(self, platform_name=None, compositor_probe=x11_compositor_running):
        """platform_name: Qt's platform plugin (default: the running one); compositor_probe:
        asked once, only on xcb (tests pass fakes for both)."""
        super().__init__(None)
        platform_name = platform_name or QGuiApplication.platformName()
        self.masked = needs_mask(platform_name, compositor_probe() if platform_name == 'xcb' else True)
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
        # With a compositor the window is translucent and only the label is painted; without
        # one (masked) it is opaque and cut to the label's rounded shape (resizeEvent).
        self.setAttribute(Qt.WA_TranslucentBackground, not self.masked)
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
        text, *style = STYLES[status]
        self._present(translate('rec_indicator', text), *style)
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
            width += self._icon_px() + round(LABEL_ICON_GAP_EM * em)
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
        fill = _rgba(self._background)
        if not self.masked:    # without a compositor an alpha fill would just darken to black
            fill.setAlphaF(fill.alphaF() * BADGE_BACKGROUND_OPACITY)   # the fill only, not the text
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        x = pad_h
        if self._icon_name:
            size = self._icon_px()
            painter.save()
            if self.pulse.state() == QAbstractAnimation.Running:
                painter.setOpacity(self.pulse.currentValue())
            painter.translate(x + size / 2, self.height() / 2)    # the icon's centre
            if self._icon_name == LOGO:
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
            x += size + round(LABEL_ICON_GAP_EM * em)
        painter.setPen(_rgba(self._text_color))
        painter.drawText(QRectF(x, 0, self.width() - x - pad_h, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self._text)
        painter.end()

    def label_region(self):
        """The rounded label's shape as a QRegion (the mask when there is no compositor)."""
        path = QPainterPath()
        radius = self.corner_radius()
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        return QRegion(path.toFillPolygon().toPolygon())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.masked:
            self.setMask(self.label_region())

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
        # Horizontally centred, BADGE_MARGIN_EM below the top edge (the user's choice, 2026-10-08).
        margin = round(BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize())
        self.move(screen.center().x() - self.width() // 2, screen.top() + margin)
        self.show()
        self.raise_()
