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

While recording, a scrolling waveform of the last 3 s follows the REC text on the same line
(rc.5 item 24): the label is wider, never taller, and the bars use the label's full inner
height. The peaks arrive through `push_level` (the recorder's `levelSignal`).

When Recording turns into Transcribing the label does not jump (rc.6 item 3): its width shrinks to
the new width and its background fades from the REC red to the label grey, both from one progress
value over DURATION_FAST_MS with an in-out easing, and so does the text colour (white to the
label's dark grey, #38); with `misc.playful_status_text` on (default) the Transcribing text is one
random phrase of ui/status_phrases.py, picked on entering the state and kept until it ends (#70),
and the width morph runs to that phrase's width; the text and icon switch at once (the engraved logo's ink is
recomputed from the blended background on every frame), and the window mask (without a compositor) is re-cut on every frame because every frame is a resize. The
label has no border (a solid Fomantic label draws none), so there is no border colour to fade.

A round label (#255) shows the progress as a ring around its logo, which stands out of the disc
while recording and is engraved while transcribing (icons.round_raised_logo_pixmaps,
icons.round_engraved_logo_pixmap); between the two it goes with the disc's colour, on the same
progress, as the voice fades out and the ring in, or all changes at once with less motion asked for. With no progress value while
transcribing it shows a turning arc (one turn in LOGO_SPIN_MS, repainted from the repaint timer,
only the ring's band); a take that has shown a value and ends successfully fills the ring to 100 %
(DURATION_FAST_MS) and keeps the full ring for CLOSE_DWELL_MS (the transcript box's dwell) before
the label goes, and anything that comes next ends that at once.

The repaint timer has two paces (#297, ui/widgets/screen_beat.py): WAVE_FPS, and the pace of the label's
screen while something moves by itself (`_moves`): the arc, a fill, a ripple, a round label's change of
colour. Each of them is placed by the clock, never by counting ticks. The bar
label's own change of width and colour is an animation of its own.

A transcription of a recording longer than one Whisper window (30 s) shows a progress bar along the
label's bottom edge (0.3.0): the groove and its rim are painted INSIDE the bottom padding, so the
label's height is the same with and without it. The bar is NOT Fomantic's `ui progress` (windows
keep that one) but is carved into the label like the logo (#60, ui/widgets/groove.py): a groove
lit from above, the filled part in the logo's floor colour with the dark upper wall, the unfilled
track in the label's own engraved grey (ENGRAVE_INK over the label, like the Transcribing logo
glyph), a white rim under both, offset by a quarter of the groove's height, rounded up, all
composited in device pixels so it is crisp at any device pixel ratio. The value (0..1, or None
for no bar) is computed
off the GUI thread (transcribe_progress.py) and only stored by `set_progress`; the fill eases to it
on the repaint timer's tick like the fade under the pointer (PROGRESS_GLIDE_MS, `ease`; at once with
less motion asked for), with no timer of its own, and the bar is part of the label's paint, so the background
opacity setting and the fade under the pointer apply to it as to everything else.

While `misc.playful_status_text` is on the label is set in the WhisperNib Label font (#71): the
Iansui-derived Light font (SIL OFL 1.1, assets/fonts/, built by tools/subset_label_font.py; the
whole font since #89, it was a subset before) at normal weight; with it off the label is exactly
what it always was, the system font in bold 700. The font is registered and applied when the label
is made (#89: the first label after an update was drawn in the system font) and chosen again every
time a label is shown, so a changed setting applies to the next label without a restart. The
label's height always comes from the plain font's metrics, so it is the same in both modes.

A continuous session's text so far is NOT drawn in the label (#75 did, #89 moved it): it is shown
in a transcript box of its own beside the label (ui/transcript_box.py), below it, or above it when
the label is in the lower half of the screen. This class owns the box: it hands it the text, the font
(`misc.transcript_font`) and where the label is; it stays while the label changes state and closes
on `end_session_text()`, after the session's one paste.

While the box is shown it touches the label with no gap, and the two meet as one shape (#93): the
corners on the shared edge are square where they join (ui/joined_shape.py), and REC's shared edge
fades from the box's colour into REC's red along a slowly drifting, water-like edge (#192,
ui/water_edge.py). The edge is repainted from the label's own repaint timer, only while the box is
shown and the label visible, and stands still when less motion is asked for.
Closing the box gives REC its four rounded corners back.

From 20 to 30 December (local date, #82, seasonal.py) the REC label's blinking `record` icon is
a snowflake or a Santa hat, half of the takes each, drawn once when a take starts and kept until
it ends (a continuous session's error and return to REC keep it); blinking, colours and
everything else are unchanged.

The label is as large as its screen asks for (#253, ui/label_scale.py): one factor, 1 on a screen
1440 logical px high, multiplies the font's size, and everything in em of that font follows. The
few lengths taken from the BASE font instead (the corner radius, the gap to the screen's edge, the
progress groove) are multiplied by the same factor, so the label is the same drawing at every
size. The factor is taken together with the place, at every presentation, from the screen the
label has kept since it appeared (#72); the transcript box gets it with each `place()`.
"""
import logging
import math
import os
import random
import time
import weakref
from collections import deque, namedtuple

from PySide6.QtCore import (
    QAbstractAnimation, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal, Slot,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontDatabase, QFontInfo, QFontMetrics, QFontMetricsF,
    QGuiApplication, QImage, QPainter, QRegion,
)
from PySide6.QtWidgets import QApplication
import shiboken6

from whispernib import app_paths
from whispernib import gui_thread
from whispernib import icons
from whispernib import pace_watch
from whispernib import seasonal
from whispernib import streaming_partials
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui import motion
from whispernib.ui.joined_shape import EDGE_CORNERS, rounded_path, rounded_region
from whispernib.ui.label_place import (
    CUSTOM, DEFAULT_PLACE, box_above, place_for, read_place, small_label_below, spot,
)
from whispernib.ui.label_scale import SIZE_DEFAULT, label_scale, size_percent
from whispernib.ui.label_style import (BAR, SPECTRUM_BANDS as BANDS, configured_style,
                                        mirrored_bands)
from whispernib.ui.round_label import (
    DIAMETER_EM, RoundFace, centre_of, lay_out, text_room,
)
from whispernib.ui.tokens import (
    DURATION_FAST_MS, EASE, EASE_IN_OUT, LOGO_SPIN_MS, TYPING_CHAR_MS, WATER_FPS, px, scaled,
)
from whispernib.ui.widgets import groove
from whispernib.ui.widgets.live_animation import live_animation, while_alive
from whispernib.ui.widgets.own_font import OwnFontWidget
from whispernib.ui.widgets.screen_beat import ScreenBeat
from whispernib.ui.widgets.waveform import LevelEnvelope, paint_peak_bars
from whispernib.ui import status_phrases
from whispernib.ui.transcript_box import (  # noqa: F401 (wrap_lines is re-exported)
    CLOSE_DWELL_MS, TranscriptBox, wrap_lines,
)
from whispernib.ui.water_edge import WaterEdge, band_rect
from whispernib.ui.theme import (
    ABSOLUTE_RADIUS_PX, BADGE_BACKGROUND_OPACITY_DEFAULT_PCT, BADGE_MARGIN_EM, BASE_FONT_PT,
    BUTTON_TEXT_INVERTED, ENGRAVE_INK, LABEL_BACKGROUND,
    LABEL_HOVER_OPACITY, LABEL_ICON_GAP_EM, LABEL_PADDING_EM, LABEL_TEXT, PARTIAL_MAX_CHARS,
    PARTIAL_TEXT_OPACITY, PROGRESS_GLIDE_MS, PROGRESS_GROOVE_FLOOR, PROGRESS_GROOVE_RIM,
    LABEL_TEXT_SCALE_MIN, PROGRESS_GROOVE_TRACK_INK, PROGRESS_GROOVE_WALL, PROGRESS_RADIUS_PX, PROGRESS_TINY_BAR_HEIGHT_EM,
    PROGRESS_TINY_FONT_EM, PULSE_MIN_OPACITY, PULSE_MS, RED, REC_WAVE_BAR_EM, REC_WAVE_GAP_EM,
    REC_WAVE_INSET_EM, SEMANTIC_REM_PX, TEXT,
)

# Colours and lengths are theme tokens (ui/tokens.py, docs/ui-theme.md): RED is
# Fomantic's `.ui.red.label`; LABEL_BACKGROUND / LABEL_TEXT the default `.ui.label`;
# LABEL_PADDING_EM and LABEL_ICON_GAP_EM label.css' padding and icon margin, in em of the
# label's own font; ABSOLUTE_RADIUS_PX @absoluteBorderRadius at the 14 px rem, scaled with the
# BASE font (not the badge's doubled one; user, 2026-12-05); BADGE_MARGIN_EM the gap below the
# screen's top edge. WhisperWriter's own values: the label fill's opacity, the setting
# `misc.status_opacity` (default BADGE_BACKGROUND_OPACITY_DEFAULT_PCT = 80 %, so the desktop shows
# faintly through; text, icons and waveform stay opaque, so this is NOT window opacity; user,
# 2026-12-06, made a setting 2026-12-09, #10) and PULSE_MS / PULSE_MIN_OPACITY (Recording's white Phosphor
# `record` fades to .35 and back every 1.6 s: it says "live" without pulling the eye from the
# text being dictated; Fomantic has no label pulse).

# #234: how long a preview held with no segment in flight waits for the recorder's cut to arrive
# (it comes from another thread, a few ms apart) before it is taken for one whose text is already
# in. WhisperNib's own choice: the scale's shortest step, far above the measured gap.
HELD_CHECK_MS = DURATION_FAST_MS
WHITE = BUTTON_TEXT_INVERTED    # label.css: a coloured label's text is #FFFFFF
# Transcribing shows the logo's glyph (assets/logo/logo.svg, Thin, no blue square) engraved
# into the label: a white highlight one device px below, the glyph on top in ENGRAVE_INK laid
# over the label colour (user, 2026-12-06, the "letterpress" option). The user's starting shade
# #A9A9A9 (Semantic's disabled text rgba(0,0,0,.27) over #E8E8E8) was too faint for the ~1 px
# Thin strokes at scale 1.0; ENGRAVE_INK is Semantic's site @lightTextColor rgba(0,0,0,.4),
# #8B8B8B over the label, which reads clearly and still looks pressed in (compared 2026-12-06).
LOGO = 'logo'
# The Transcribing logo is this many times the height of the text's ideographs (user, 2026-12-07:
# "a little bigger, 1.1 or 1.2 times"; 1.2 chosen), centred on the text's ink box (#32).
LOGO_HEIGHT_FACTOR = 1.2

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
# The text of a notice beside a round label (#255), as a share of the label's font.
ROUND_NOTICE_FONT = 30 / 35
# The playful mode's font (#71): the font's file under assets/fonts/ and the family name it
# carries (tools/subset_label_font.py sets both; tests/test_label_font.py pins them).
LABEL_FONT_FILE = 'WhisperNibLabel-Light.ttf'
LABEL_FONT_FAMILY = 'WhisperNib Label'
log = logging.getLogger('rec_indicator')
_label_font_state = {'tried': False, 'family': None}


def label_font_path():
    return os.path.join(app_paths.bundle_dir(), 'assets', 'fonts', LABEL_FONT_FILE)


def label_font_family():
    """The family of the bundled label font, loaded into Qt on the first call; None when it cannot
    be loaded (one log line, then the plain font is used for good: the answer is kept)."""
    state = _label_font_state
    if not state['tried']:
        state['tried'] = True
        path = label_font_path()
        font_id = QFontDatabase.addApplicationFont(path)
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        if LABEL_FONT_FAMILY in families:
            state['family'] = LABEL_FONT_FAMILY
        else:
            log.warning('the label font %s could not be loaded; using the system font', path)
    return state['family']


def plain_label_font(scale=1.0):
    """Today's label font: the system font at twice the base size, bold (label.css: 700);
    `scale` is the label's size on its screen (ui/label_scale.py)."""
    font = QFont()
    font.setPointSizeF(BASE_FONT_PT * FONT_SCALE * scale)
    font.setBold(True)
    return font


def playful_label_font(scale=1.0):
    """The playful mode's font: WhisperNib Label at the same size, normal weight; the plain font
    when the bundled one is unavailable."""
    family = label_font_family()
    if family is None:
        return plain_label_font(scale)
    font = QFont(family)
    font.setPointSizeF(BASE_FONT_PT * FONT_SCALE * scale)
    font.setBold(False)
    return font


TRANSCRIPT_FONTS = ('label', 'interface')
DEFAULT_TRANSCRIPT_FONT = 'label'


def transcript_font(choice, point_size=BASE_FONT_PT * FONT_SCALE):
    """The transcript box's font for `misc.transcript_font` (#89): `label`, the default and what
    any other value means, is WhisperNib Label; `interface` the application's own font. Both at
    the label's size (or `point_size`) and normal weight (a paragraph reads badly in bold); the
    label font falls back to the interface font when the bundled file cannot be loaded."""
    family = label_font_family() if choice != 'interface' else None
    font = QFont(family) if family else QFont()
    font.setPointSizeF(point_size)
    font.setBold(False)
    return font


# The fade of REC's shared edge into the transcript box (#93, water-like since #192): the box's
# colour at that edge, REC's own colour (`label`) where the fade ends, on `edge` ('top' or 'bottom').
JoinEdge = namedtuple('JoinEdge', 'edge box label')

# The live waveform (rc.5 item 24): one bar per 30 ms peak from the recorder's `levelSignal`,
# the last 3 s (100 peaks), newest at the right. Repaints are coalesced to WAVE_FPS however fast
# the levels arrive. Mic peaks of speech sit low on the 0..1 scale, so the bar height is the
# square root of the level (a display curve only; the buffer keeps the raw peaks). A bar rises
# at once to a louder level and falls by an ease-out curve over DURATION_FAST_MS (#1,
# ui.widgets.waveform.LevelEnvelope, stepped by the feed itself: no timer of its own).
WAVE_PEAK_MS = 30
WAVE_PEAKS = 100
WAVE_FPS = 30
# Below this many device px for a bar and its gap, the bars are drawn on whole pixels (see
# wave_bar). At the reference size they take 2.8, so only smaller labels are concerned.
WAVE_MIN_PITCH_PX = 2.5


def wave_bar(em, dpr):
    """(bar px, gap px) of the waveform of a label whose font has `em` px. A level moves by one bar
    and one gap in WAVE_PEAK_MS: that is the wave's speed, for the recording block too (#544)."""
    # Fractional px on purpose: rounding each bar to whole pixels makes the label's width
    # jump between font sizes (1.8x for a 2x font); the bars are antialiased.
    bar, gap = REC_WAVE_BAR_EM * em, REC_WAVE_GAP_EM * em
    if (bar + gap) * dpr >= WAVE_MIN_PITCH_PX:
        return bar, gap
    # A small label (#253): so narrow, antialiased bars beat against the pixel grid (bands of
    # bright and pale bars). One device px each for the bar and the gap is sharp.
    return 1 / dpr, 1 / dpr


# The spectrum (#255): how far a bar goes towards a louder value and what is left of it otherwise,
# per 30 ms frame, and a bar's share of its place. From the maintainer's draft.
SPECTRUM_RISE, SPECTRUM_FALL = 0.7, 0.8
SPECTRUM_BAR_SHARE = 0.6
ERROR_HIDE_MS = 3000  # an error is not always followed by 'idle', so hide it ourselves
NOTICE_HIDE_MS = 3500  # long enough to read why a correction was only pasted
# REC -> Transcribing: width, background and text colour, DURATION_FAST_MS (Fomantic has no such
# animation, so WhisperWriter's own step), eased in and out: the default EASE_IN_OUT.
MORPH_EASING = motion.cubic_bezier_curve(*EASE_IN_OUT)
METERS_PER_INCH = 0.0254  # QImage stores its resolution in dots per metre
# The progress bar's fill glides to each value in PROGRESS_GLIDE_MS (#297; Fomantic's `.bar` takes .1s:
# whisper.cpp reports once a window, a quarter of the bar at a time, which was a jump). It stays `ease` where the program's other animations are EASE_IN_OUT, for the reason of
# `progress.width` in theme.configure_fomantic: it follows real progress, and each new value starts
# the curve again, so one that starts slowly would fall behind.
PROGRESS_EASING = motion.cubic_bezier_curve(*EASE)
# Where the label sits (rc.8 item 4, `misc.status_position`): an edge of the screen's available
# area, centred along it; or CUSTOM (#254), at the place of `misc.status_place`. All five are
# places of ui/label_place.py, which has the arithmetic.
POSITIONS = ('top', 'bottom', 'left', 'right')
DEFAULT_POSITION = 'top'


def _rgba(css):
    """QColor from a theme token: '#rrggbb' or 'rgba(r, g, b, a)' (a QColor passes through)."""
    if isinstance(css, QColor):
        return QColor(css)
    css = css.strip()
    if css.startswith('rgba('):
        r, g, b, a = (p.strip() for p in css[5:-1].split(','))
        return QColor(int(r), int(g), int(b), round(float(a) * 255))
    return QColor(css)


def _blend(start, end, t):
    """The colour a fraction t of the way from `start` to `end` (QColors, alpha included)."""
    return QColor(*(round(a + (b - a) * t) for a, b in
                    ((start.red(), end.red()), (start.green(), end.green()),
                     (start.blue(), end.blue()))), round(start.alpha() + (end.alpha() - start.alpha()) * t))


def _over(fg_css, bg_css):
    """The opaque colour of a (translucent) fg token laid over an opaque bg (token or QColor)."""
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


def composited():
    """Whether a label shown now can fade to nothing at its edges, as the ripples need (#255)."""
    platform = QGuiApplication.platformName()
    return not needs_mask(platform, x11_compositor_running() if platform == 'xcb' else True)


def _collapsed_preview(final, provisional):
    """(final, provisional) with whitespace collapsed as in the session text, keeping one space
    where the two meet when either side had one there."""
    final, provisional = final or '', provisional or ''
    f, p = ' '.join(final.split()), ' '.join(provisional.split())
    if f and p and (final[-1:].isspace() or provisional[:1].isspace()):
        p = ' ' + p
    return f, p


def _delete_later(widget):
    """`widget.deleteLater()` through PySide, when the widget is still there. PySide then knows
    that Qt deletes it. A signal connected to `widget.deleteLater` itself is a C++ connection
    PySide never hears of: the wrapper still counts as the owner, and when a worker thread's
    garbage-collector pass frees it before Qt's deletion, the widget is deleted twice (#131, core
    642844: SIGSEGV in Shiboken::BindingManager::runDeletionInMainThread)."""
    if widget is not None and shiboken6.isValid(widget):
        widget.deleteLater()


class RecIndicator(OwnFontWidget):
    placed = Signal()       # it has appeared, taken another place or size, or gone (#376)
    company_placed = Signal()       # the same of the small label of a window's recording (set_company)

    def __init__(self, platform_name=None, compositor_probe=x11_compositor_running,
                 position_source=None, playful_source=None, phrase_chooser=None,
                 opacity_source=None, cursor_source=None, clock=None, today_source=None,
                 random_source=None, transcript_font_source=None, transcript_typing_source=None,
                 style_source=None, box_width_source=None, place_source=None, size_source=None):
        """platform_name: Qt's platform plugin (default: the running one); compositor_probe:
        asked once, only on xcb (tests pass fakes for both); position_source: a callable
        returning the wanted POSITIONS value (default: the `misc.status_position` setting);
        playful_source: a callable returning whether Transcribing shows a playful phrase
        (default: the `misc.playful_status_text` setting); phrase_chooser: picks one item of a
        list (default: random.choice; tests pass a deterministic one); opacity_source: a callable
        returning the label background's opacity in percent (default: the `misc.status_opacity`
        setting; the settings window's preview passes the slider's value); cursor_source: a
        callable returning the pointer's global position (default: QCursor.pos) and clock: one
        returning seconds (default: time.monotonic), both for the fade under the pointer (#11),
        which tests drive by hand; today_source: a callable returning today's local date (default:
        seasonal.today) and random_source: one returning a float in [0, 1) (default: random.random),
        the two inputs of the seasonal REC icon (#82), which tests pin; transcript_font_source:
        a callable returning TRANSCRIPT_FONTS' choice for the transcript box (default: the
        `misc.transcript_font` setting); transcript_typing_source: a callable returning the box's
        typing step in ms per character (default: the `misc.transcript_typing_ms` setting);
        style_source: a callable returning the LabelStyle (ui/label_style.py) of the next label shown
        (default: the `misc.status_style` setting and its parts); box_width_source: a callable
        returning how wide the transcript box may get, in percent of the screen's width (default:
        the `misc.transcript_box_width` setting, #254); place_source: a callable returning the
        {x, y} where the label sits while the position is CUSTOM (default: the `misc.status_place`
        setting, #254; anything that is no such pair is the top centre); size_source: a callable
        returning the user's size of the label in percent (default: the `misc.status_size` setting,
        #487)."""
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
        self._scale = 1.0           # the label's size on its screen (#253), set by _present
        self._style = BAR           # what the label shown is made of (#255), set by _present
        self._layout = None         # a round label's place: round_label.Layout, global px
        self._ring_band = QRegion()     # ... and the part of the window its ring moves in
        self._accent = None         # a round label's notice: the colour the bar would have
        self._notice_lines = []     # ... and its text, wrapped
        self._plain_font = plain_label_font()
        self.setFont(self._plain_font)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._of_take = False                       # the label belongs to a take (#433, show_notice)
        self._message = None                        # the label of the messages during a take (#434)
        self._held_check = QTimer(self)             # see set_preview (#234)
        self._held_check.setSingleShot(True)
        self._held_check.timeout.connect(self._check_held)
        self._text = ''
        self._status = None                          # what updateStatus last showed
        self._error_reason = None                    # the short reason the next error label says (#69)
        self._icon_name = None
        self._icon_color = None
        self._text_color = LABEL_TEXT
        self._background = LABEL_BACKGROUND
        self.pulse = self._looping(1.0, 1.0, PULSE_MS)    # icon opacity
        self.pulse.setKeyValueAt(0.5, PULSE_MIN_OPACITY)
        self.pulse.setEasingCurve(MORPH_EASING)      # the same down as up: the curve is symmetric
        self.morph = live_animation(self)            # REC -> Transcribing, progress 0..1
        self.morph.setStartValue(0.0)
        self.morph.setEndValue(1.0)
        self.morph.setDuration(DURATION_FAST_MS)
        self.morph.setEasingCurve(MORPH_EASING)
        self.morph.valueChanged.connect(while_alive(self, self._morph_frame))
        self._morph_from = (0, QColor(), QColor())   # (width px, background, text colour) it started from
        self._morph_progress = 0.0
        self._place_now = DEFAULT_PLACE              # where the label shown sits (label_place.Place)
        self._company = None                         # says whether another label stands below (set_company)
        self._company_label = None                   # a weak reference to that label
        self._box_up = False                         # the box opens above although the label is at a side
        self._screen = None                          # the QScreen chosen when the label appeared (#72)
        self._screen_rect = None                     # its available area, kept for the transcript box
        self._position_source = position_source or self._configured_position
        self._place_source = place_source or self._configured_place
        self._playful_source = playful_source or self._configured_playful
        self._opacity_source = opacity_source or self._configured_opacity
        self._size_source = size_source or self._configured_size
        self._opacity_seen = None       # the opacity the last _tick_opacity saw
        self._cursor_source = cursor_source or QCursor.pos
        self._clock = clock or time.monotonic
        self._style_source = style_source or configured_style
        self._face = RoundFace(self._clock)     # draws the round styles; keeps the voice it learnt
        self._today_source = today_source or seasonal.today
        self._random_source = random_source or random.random
        self._take_icon = None                       # the REC icon drawn for the take in progress (#82)
        self._hover = 0.0                            # 0: as shown, 1: faded to LABEL_HOVER_OPACITY (#11)
        self._hover_from = 0.0                       # where the running fade started ...
        self._hover_to = 0.0                         # ... where it is going ...
        self._hover_started = None                   # ... and when (clock seconds); None: at rest
        self._progress = None                        # a long transcription's progress 0..1; None: no bar
        self._progress_shown = 0.0                   # where the fill is drawn: it eases towards _progress
        self._progress_from = 0.0
        self._progress_started = None                # clock seconds the running fill transition began ...
        self._progress_ms = PROGRESS_GLIDE_MS        # ... and how long it takes
        self._still = False                          # less motion asked for, as the label was shown
        self._leaving = ((), ())                     # (bar heights, bands) that fade while a round label morphs
        self._morph_started = 0.0                    # clock seconds a round label's morph began
        self._transcribing_since = 0.0               # clock seconds: a round label's arc turns from here
        self._transcribed = False                    # a round label's transcription has ended
        self._closing = False                        # a round label fills its ring, then hides
        self._full_since = 0.0                       # clock seconds that ring became full
        self._phrase_chooser = phrase_chooser
        self._phrase = None                          # the playful phrase of the current Transcribing
        self._last_phrase = None                     # the one before it: never picked twice in a row
        self._wave = False                           # the waveform is part of the label
        self._partial = ''                           # streaming partial text after the wave (#66)
        self._session_text = ''                      # what the continuous session has said so far (#75)
        self._preview = ('', '')                     # the live Whisper preview: (final, provisional) (#71)
        self._held = []                              # previews of cut segments awaiting their text (#234)
        self._handover = False                       # a take ended: its preview awaits the result (#234)
        self._finishing = False                      # the box shows the final text, then closes (#234)
        self._result = ''                            # a one-take's final text while it settles (#234)
        self._recognising = False                    # a segment is being recognised: a spinner (#108)
        self._transcript_font_source = transcript_font_source or self._configured_transcript_font
        self._transcript_typing_source = transcript_typing_source or self._configured_transcript_typing
        self._box_width_source = box_width_source or self._configured_box_width
        self._rec_width = 0                          # REC's width on its screen: the box's least (#254)
        self._box = self._make_box()
        # The box goes with the label. Through Python, not `connect(self._box.deleteLater)`: see
        # _delete_later. Weakly, or the connection would keep the box, and so the label, for good.
        box = weakref.ref(self._box)
        self.destroyed.connect(lambda *_: _delete_later(box()))
        self._levels = deque([0.0] * WAVE_PEAKS, maxlen=WAVE_PEAKS)
        self._shown = deque([0.0] * WAVE_PEAKS, maxlen=WAVE_PEAKS)     # the bar heights drawn
        self._envelope = LevelEnvelope(DURATION_FAST_MS, WAVE_PEAK_MS)
        self._bands = [0.0] * BANDS                  # the spectrum's bars (#255), as drawn
        self._levels_dirty = False
        self._level_timer = ScreenBeat(self, round(1000 / WAVE_FPS))   # the one repaint a tick
        pace_watch.follow('label', self, self._level_timer.animation)
        self._level_timer.timeout.connect(self._repaint_levels)
        self._water = WaterEdge()                    # the drifting join edge (#192): caches only
        self._water_origin = None                    # clock seconds the box was shown; None: no box
        self._water_brush = None                     # (key, brush) of the last frame, see _join_brush
        self._water_tick = None                      # the frame the last band repaint asked for
        self._logo_cache = None                      # (key, pixmap) of the engraved logo, see _paint_label
        self._icon_cache = None                      # (key, pixmap) of the Phosphor icon, the same
        # The font is registered and applied now, before any label or box can be shown, so the very
        # first one already has it (#89: the first take after an update was drawn in the system font).
        self._apply_font()
        self._box.setFont(transcript_font(self._transcript_font_source()))

    def _make_box(self):
        """The transcript box beside this label (a sample of the label has its own kind, #254)."""
        return TranscriptBox(self.masked, self.background_opacity)

    def _looping(self, start, end, ms):
        """An endless animation from start to end in ms that repaints the badge's icon."""
        animation = live_animation(self)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setDuration(ms)
        animation.setLoopCount(-1)
        animation.valueChanged.connect(while_alive(self, self._breathe))
        return animation

    def text(self):
        return self._text

    def icon_name(self):
        """The Phosphor icon shown, or None."""
        return self._icon_name

    def updateStatus(self, status):
        gui_thread.assert_gui_thread('RecIndicator.updateStatus')
        gives_way = None if self._of_take or status == 'error' else self._message_shown()
        self._hide_timer.stop()
        self._end_closing()
        if status not in STYLES:
            fill_first = status == 'idle' and self._ring_to_fill()
            self._of_take = False
            self._status = None
            self._error_reason = None
            self._take_icon = None
            self._wave = False
            if fill_first:
                self._fill_ring_then_hide()
            else:
                self.hide()
            return
        text, *style = STYLES[status]
        recording = status == 'recording'
        if status != 'error':       # (an error is of whatever the label showed: the take, or nothing)
            self._of_take = True
        elif not self._of_take:
            self._end_message()     # one message at a time
        if recording:
            if self._take_icon is None:     # a take starts: draw once, keep it until it ends (#82)
                self._take_icon = seasonal.take_icon(self._today_source(), self._random_source)
            style[0] = self._take_icon
        elif status == 'transcribing':
            self._take_icon = None
            if self._status != 'transcribing':
                self._transcribing_since = self._clock()
        text = self._status_text(status, text)
        if status == 'error' and self._error_reason:
            text = self._error_reason       # #69: the short reason, not the bare word
        self._error_reason = None           # one error's, whatever status comes next
        # only the visible label turning from REC into Transcribing is animated
        morph = status == 'transcribing' and self._status == 'recording' and self.isVisible()
        # #234 round 3: the end of a take is one more update. The preview on screen stays (held)
        # while the full pass runs, with the spinner after it, and becomes the final text.
        handover = []
        if status == 'transcribing' and self._status == 'recording':
            handover = self._held + ([self._preview] if self._preview != ('', '') else [])
        self._status = status
        if handover:
            self._held, self._preview = handover, ('', '')
            self._handover, self._recognising = True, True
        self._present(text, *style, wave=recording, morph=morph, keep_held=bool(handover))
        if recording and not self._style.round:     # a round label moves with the voice instead
            self.pulse.start()
        if status == 'error':
            self._hide_timer.start(ERROR_HIDE_MS)
        if gives_way is not None:   # the take has the label already
            self._messages().say(*gives_way, comes_out=True)

    def set_error_reason(self, reason):
        """What the error label says instead of the word 'Error' (#69): a few words naming the
        failure ('GPU 錯誤'), from error_log.category_label. It belongs to the one error that is
        (or is about to be) shown: the next 'error' status uses it and any other status drops it,
        so a reason that nobody asked for never labels a later, unrelated error. When the error
        is already on screen (the reason arrived second) the label is redrawn with it."""
        gui_thread.assert_gui_thread('RecIndicator.set_error_reason')
        if self._status == 'error' and self.isVisible():
            self._error_reason = None
            self._hide_timer.stop()
            _text, *style = STYLES['error']
            self._present(reason, *style)
            self._hide_timer.start(ERROR_HIDE_MS)
            return
        self._error_reason = reason or None

    def _apply_font(self):
        """The label's font for the label about to be shown: the playful font while
        `misc.playful_status_text` is on, else the plain one (#71). Read at every presentation,
        so the setting applies live. A round label has text only in its notices (#255)."""
        if self._style.round:
            # (at the smallest size on a small screen that share would be under 9 pt, #487)
            wanted = plain_label_font(max(self._scale * ROUND_NOTICE_FONT, min(self._scale, LABEL_TEXT_SCALE_MIN)))
            if wanted != self.font():
                self.setFont(wanted)
            return
        wanted =playful_label_font(self._scale) if self._playful_source() else self._plain_font
        if wanted != self.font():
            self.setFont(wanted)

    def _status_text(self, status, source_text):
        """What the label says for `status`: the translated plain text, except that Transcribing
        shows one playful phrase (issue #70) while `misc.playful_status_text` is on.

        The phrase is picked when the label ENTERS Transcribing and kept for as long as it stays
        there (a repeated 'transcribing' update does not change it: no flicker); the next
        transcription never repeats it."""
        if status != 'transcribing' or not self._playful_source() or self._style_source().round:
            self._phrase = None
            return translate('rec_indicator', source_text)
        if self._status == 'transcribing' and self.isVisible() and self._phrase is not None:
            return self._phrase
        self._phrase = status_phrases.pick(previous=self._last_phrase,
                                           chooser=self._phrase_chooser)
        self._last_phrase = self._phrase
        return self._phrase

    def show_notice(self, text, color, hide_ms=NOTICE_HIDE_MS, icon=None):
        """Flash a one-off message in the badge (what a correction paste just did).

        Drawn as a solid coloured label (`ui <color> label`): `color` background, white text.

        What the microphone does goes first (#433): from 'recording' until 'idle', or until the error
        of the take has had its time, the label is the take's, and a message changes nothing on it. It
        stands beside it then (#434, message_label.py), with its short sentence if it has one (a
        notice.Notice).
        """
        gui_thread.assert_gui_thread('RecIndicator.show_notice')
        if self._of_take:
            self._messages().say(text, color, icon, hide_ms)
            return
        self._end_message()         # one message at a time
        self._hide_timer.stop()
        self._end_closing()
        self._status = None
        self._present(text, icon, WHITE, WHITE, color)
        self._hide_timer.start(hide_ms)

    def _message_shown(self):
        """What MessageLabel.say() needs of the message on this label now: a notice, or a failure that is
        not of a take. None when there is none, or its time is over."""
        rest = self._hide_timer.remainingTime()
        if not self.isVisible() or self._status not in (None, 'error') or self._closing or rest <= 0:
            return None
        return self._text, self._accent or self._background, self._icon_name, rest

    def _messages(self):
        """The label of the messages, made with the first one."""
        if self._message is None:
            from whispernib.ui.message_label import MessageLabel     # (it imports this module)
            self._message = MessageLabel(self)
            message = weakref.ref(self._message)        # it goes with this label, as the box does
            self.destroyed.connect(lambda *_: _delete_later(message()))
        return self._message

    def _end_message(self):
        if self._message is not None:
            self._message.hide()

    def message_label(self):
        """The label of the messages during a take (#434); None before the first one."""
        return self._message

    def message_shows(self):
        """Whether a message stands beside this label, or where it was."""
        return self._message is not None and self._message.isVisible()

    # -- live waveform -------------------------------------------------------------------

    def waveform_visible(self):
        return self._wave

    def levels(self):
        """The buffered peaks (0..1), oldest first: always the last WAVE_PEAKS of them."""
        return list(self._levels)

    def shown_levels(self):
        """The bar heights (0..1) drawn, oldest first: the square-root display curve through
        the rise-at-once / ease-out-fall envelope; one per buffered peak."""
        return list(self._shown)

    @Slot(float)
    def push_level(self, level):
        """One 30 ms peak from the recorder's `levelSignal`. Only buffered here; the repaint
        is the timer's, so a fast feed costs one paint per tick. Ignored unless recording."""
        if not self._wave:
            return
        level = min(1.0, max(0.0, float(level)))
        self._levels.append(level)
        self._shown.append(self._envelope.push(level ** 0.5))
        self._levels_dirty = self._levels_dirty or not self._style.spectrum     # else push_bands says
        if self._style.round:
            self._face.push(level ** 0.5)

    @Slot(object)
    def push_bands(self, heights):
        """How loud each band of the voice is now (voice_spectrum.BandMeter, from the recorder's
        `bandsSignal`), for a style that shows the spectrum: fast up, slowly down. Like the levels
        only stored; the timer repaints."""
        if not self._wave or not self._style.spectrum:
            return
        self._bands = [old + (new - old) * SPECTRUM_RISE if new > old else max(new, old * SPECTRUM_FALL)
                       for old, new in zip(self._bands, heights)]
        self._levels_dirty = True
        self._face.bands_moved()

    def bands(self):
        """The heights (0..1) of the spectrum's bands, from low to high: the data. Where each one stands
        on the screen is the painters' choice (label_style.mirrored_bands, evened_bands)."""
        return list(self._bands)

    # -- streaming partial text (#66 option B, M0) -----------------------------------------

    def partial_text(self):
        """The partial text drawn after the waveform ('' when none): the newest
        PARTIAL_MAX_CHARS characters of what the recorder's `partialSignal` last said."""
        return self._partial

    @Slot(int, str)
    def set_partial(self, take, text):
        """What the streaming model has heard so far (the recorder's `partialSignal`), drawn after
        the waveform in the label's text colour at PARTIAL_TEXT_OPACITY. Ignored unless recording,
        and ignored when `take` is not the newest take's id (a late emit of an older take's
        worker, queued before the next take began); every new label (any status) starts without
        it. The label widens, never grows taller."""
        if not self._wave or take != streaming_partials.current_take():
            return
        text = ' '.join((text or '').split())[-PARTIAL_MAX_CHARS:]
        if text == self._partial or self._style.round:      # (no line of text to follow there)
            return
        self._partial = text
        if self.morph.state() == QAbstractAnimation.Stopped:
            self._place(self.sizeHint().width())
            self.placed.emit()
        self.update()

    # -- the live Whisper preview (#71) ------------------------------------------------------

    def preview(self):
        """The live preview shown in the transcript box: (final, provisional), ('', '') when none."""
        return self._preview

    @Slot(int, str, str)
    def set_preview(self, take, final, provisional):
        """What the streaming Whisper model has heard so far (the recorder's `previewSignal`):
        `final` no longer changes and is drawn in the transcript box's normal colour, `provisional`
        may still change and follows it in grey. It is shown in the transcript box beside the label
        (after a continuous session's text so far), only while recording, and only for the newest
        take (`streaming_partials.current_take()`); every new label (any status) drops it.

        An empty preview never takes text off the screen (#234). The worker sends one when the
        continuous recorder cuts a segment (or when it gives up): the preview shown until then is
        HELD, still drawn where it was, until that segment's own text arrives in the session text
        (`set_session_text` lets the oldest held preview go as the text grows, and the box then only
        changes what differs) or no segment is in flight any more (`set_recognising(False)`). The
        recorder's cut (the spinner's count) and the worker's empty preview come from two threads, in
        either order: a preview held while the session has text and nothing is in flight is checked
        again HELD_CHECK_MS later and let go unless a segment is in flight by then (otherwise its text
        had already arrived). Without session text (one take) a held preview stays until the take
        ends, which drops it."""
        gui_thread.assert_gui_thread('RecIndicator.set_preview')
        if not self._wave or take != streaming_partials.current_take():
            return
        preview = _collapsed_preview(final, provisional)
        if preview == self._preview:
            return
        if preview == ('', ''):
            self._held.append(self._preview)
            if self._session_text and not self._recognising:
                self._held_check.start(HELD_CHECK_MS)
        self._preview = preview
        self._sync_box()

    def _check_held(self):
        """HELD_CHECK_MS after a preview was held with nothing in flight (#234): still nothing in
        flight means its segment's text was already in, so the held preview goes."""
        if self._held and self._session_text and not self._recognising:
            self._held = []
            self._sync_box()

    # -- a continuous session's text so far (#75, #89) --------------------------------------

    def session_text(self):
        """The text of the session so far, whitespace collapsed ('' when none)."""
        return self._session_text

    def transcript_box(self):
        """The window that shows the session's text beside the label (ui/transcript_box.py)."""
        return self._box

    def set_session_text(self, text):
        """What the continuous session has said so far (main.py's SessionBuffer), shown in the
        transcript box beside the label: below it, or above it when the label is at the bottom of
        the screen. The label itself never changes. The text belongs to one session: it stays
        across the label's states (a mid-session error, Transcribing while the last segment is
        made, the label hiding) until `end_session_text()` or an empty text closes the box."""
        gui_thread.assert_gui_thread('RecIndicator.set_session_text')
        text = ' '.join((text or '').split())
        if text == self._session_text:
            return
        if not text:
            self._held = []
        elif self._held and len(text) > len(self._session_text):
            self._held.pop(0)       # the oldest cut segment's text is in: its preview goes (#234)
        self._session_text = text
        self._sync_box()

    def end_session_text(self):
        """The session is over (its text has been pasted): drop the text and close the box, once
        the box has finished turning what it shows into the final text (#234 round 3: the end of a
        take is one more update; `transcript_box.close_when_done`)."""
        gui_thread.assert_gui_thread('RecIndicator.end_session_text')
        self._recognising = False
        self._held = []
        self._handover = False
        if self._session_text and self._screen_rect is not None:
            # the session is over at once (session_text() is ''); what it said stays in the box
            # as its final text until the last step is taken
            self._result, self._session_text = self._session_text, ''
            self._finish()
            return
        self._session_text = ''
        self._result = ''
        self._finishing = False
        self._sync_box()

    def take_result(self, text):
        """One take's final text (main.py's result of a ResultThread; '' after a failure), #234
        round 3. When the take ended with its preview on screen, the preview turns into this text
        with the box's replace and insert steps and settles to the normal colour, then the box
        closes. A take that showed no preview leaves the box closed, as before."""
        gui_thread.assert_gui_thread('RecIndicator.take_result')
        if not self._handover:
            return
        self._handover = False
        self._held, self._preview, self._recognising = [], ('', ''), False
        self._result = ' '.join((text or '').split())
        if not self._result:
            self._finishing = False
            self._sync_box()
            return
        self._finish()

    def _finish(self):
        """Show the final text (the spinner gone), then close the box when it is done."""
        self._finishing = True
        self._sync_box()
        self._box.close_when_done(self._finished)

    def _finished(self):
        """The box closed after its last step: the text it showed is over."""
        self._finishing = False
        self._session_text, self._result = '', ''
        self._held, self._preview = [], ('', '')
        self._refresh_shape()       # the label's corners follow the box (#93): round again

    def finishing(self):
        """Whether the box is showing a take's final text until its animation is done (#234)."""
        return self._finishing

    def recognising(self):
        """Whether a segment is being recognised (the box shows its spinner, #108)."""
        return self._recognising

    def set_recognising(self, recognising):
        """Whether a segment of the continuous session is being recognised, as main.py counts them
        (#108): the transcript box then shows a spinner after the last character. While the session
        has said nothing yet the box stays closed, so a segment in flight shows nothing until its
        text arrives. One spinner however many segments are in flight."""
        gui_thread.assert_gui_thread('RecIndicator.set_recognising')
        recognising = bool(recognising)
        if recognising == self._recognising:
            return
        self._recognising = recognising
        if not recognising:
            self._held = []         # every segment's text is in: no held preview is waiting (#234)
        self._sync_box()

    def _sync_box(self):
        """Show the session text, and after it the live preview (#71), in the box next to where
        the label is, or close the box when there is neither. Waits for the first presentation of
        the label: before it there is no screen and no place to be next to (the box is placed when
        the label is). The label's own corners follow the box (joined while it is shown, #93)."""
        if self._screen_rect is None:
            return
        font = transcript_font(self._transcript_font_source(), BASE_FONT_PT * FONT_SCALE * self._scale)
        text, grey = self._session_text + self._result, []
        for final, provisional in self._held + [self._preview]:    # held previews first (#234)
            text += final
            if provisional:
                grey.append((len(text), len(text) + len(provisional)))
                text += provisional
        self._box.place(text, font, self.room_taken(), self.box_is_above(), self._screen_rect,
                        typing_ms=self._transcript_typing_source(),
                        recognising=self._recognising, grey=grey, scale=self._scale,
                        joined=not self._style.round, width_percent=self.box_width_percent(),
                        least=self._rec_width)
        self._refresh_shape()

    def set_company(self, source, label=None):
        """`source()` says whether the small label of a window's recording shows (#376); None: there is
        none. Where it stands below this label (label_place.small_label_below), the transcript box opens
        above this one. Asked when a dictation begins, so the box keeps its side until it is over.
        `label` is that small label: a message stands beyond it (#434)."""
        old = self.company()
        if old is not None and old is not label:
            old.placed.disconnect(self.company_placed)
        if label is not None and old is not label:
            label.placed.connect(self.company_placed)
        self._company = source
        self._company_label = None if label is None else weakref.ref(label)

    def company(self):
        """The small label of a window's recording, or None."""
        label = None if self._company_label is None else self._company_label()
        return label if label is not None and shiboken6.isValid(label) else None

    def company_stands(self):
        """The QRect that label stands at or is on its way to; None while it does not show."""
        label = self.company()
        return None if label is None else label.stands()

    def box_width_percent(self):
        """How wide the transcript box may get, in percent of the screen's width, 20 to 100: the
        box width source (#254). A value that is not a number in that range is 100."""
        value = self._box_width_source()
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 20 <= value <= 100:
            value = 100
        return value

    def box_is_above(self):
        """Whether the transcript box stands above the label, or would."""
        return box_above(self._place_now) or self._box_up and small_label_below(self._place_now)

    def stands_at(self):
        """Where the label stands on its screen: a label_place.Place."""
        return self._place_now

    def stands_on(self):
        """The QScreen the label is on; None before the first one, or when it is gone."""
        return self._live_screen()

    def area(self):
        """The free area (QRect) of that screen, as it was when the label was shown last; None before."""
        return self._screen_rect

    def middle(self):
        """The middle of the bar or of the disc, in global px."""
        if self._style.round and self._layout is not None:
            return QPointF(self._layout.centre).toPoint()
        return self.geometry().center()

    def room_taken(self):
        """What the transcript box stands beside: the label, or a round label with the room of its
        ripples (#255), which is the same in every state, so the box does not move with them."""
        if not self._style.round or self._layout is None:
            return self.geometry()
        window, canvas = self._layout.window, QRect(self._layout.canvas)
        if self._face.reach() == 1.0:       # no ripples: only the disc's own margin
            gap = self._edge_margin()
            canvas.adjust(0, -gap, 0, gap)
        canvas.setTop(min(canvas.top(), window.top()))
        canvas.setBottom(max(canvas.bottom(), window.bottom()))
        return canvas

    def room_ahead(self):
        """All that the label takes, with the words of an error beside a round one, and what a bar will
        take at the end of the change of width that it is in."""
        room = self.room_taken().united(self.geometry())
        if not self._style.round and self.morph.state() != QAbstractAnimation.Stopped:
            size = self.sizeHint()
            room = room.united(QRect(spot(self._screen_rect, self._edge_margin(), self._place_now, size), size))
        return room

    def playful(self):
        """Whether the texts are set in the playful font (`misc.playful_status_text`)."""
        return bool(self._playful_source())

    def held_previews(self):
        """The previews of cut segments still shown while their text is awaited (#234)."""
        return list(self._held)

    @staticmethod
    def _configured_transcript_font():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'transcript_font')
        except RuntimeError:        # no configuration loaded (a bare widget in a test): the default
            return DEFAULT_TRANSCRIPT_FONT

    @staticmethod
    def _configured_box_width():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'transcript_box_width')
        except RuntimeError:        # no configuration loaded (a bare widget in a test): the default
            return 100

    @staticmethod
    def _configured_transcript_typing():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'transcript_typing_ms')
        except RuntimeError:        # no configuration loaded (a bare widget in a test): the default
            return TYPING_CHAR_MS

    def _partial_x(self, x_after_icon, em):
        """Where the partial text starts: after the text and the waveform."""
        text_w = QFontMetrics(self.font()).horizontalAdvance(self._text)
        gap = round(LABEL_ICON_GAP_EM * em)
        return x_after_icon + text_w + gap + self._wave_metrics()[2] + gap

    def _repaint_levels(self):
        """The one repaint timer's tick: a repaint when levels arrived, and the pointer check of
        the fade under it (#11), the progress fill's step (0.3.0) and a round label's change of
        colour (#297), which need no timer of their own."""
        self._tick_hover()
        self._tick_opacity()
        self._tick_progress()
        self._tick_morph()
        self._set_pace()
        self._repaint_moved()

    def _tick_opacity(self):
        """A new opacity setting repaints all of the label and its box (#356). Each paint reads the
        setting, but a label at rest asks for none, and a step of the icon's breath paints only
        the icon."""
        percent = self.opacity_percent()
        if percent != self._opacity_seen:
            self._opacity_seen = percent
            self.update()
            self._box.update()

    def _moves(self):
        """Whether something moves that the eye follows, so that the timer keeps the screen's pace:
        the turning arc, a fill on its way, a ripple, or a round label's change of colour. (Not the fade
        under the pointer: 0.3 s of opacity, without an edge that moves.)"""
        return (self._arc_shows() or self._progress_started is not None or self._style.round
                and (self._wave and self._face.rippling()
                     or self.morph.state() == QAbstractAnimation.Paused))

    def _set_pace(self):
        """The repaint timer runs at the screen's pace while something _moves, and at WAVE_FPS otherwise:
        levels come no faster, and the pointer's check needs no more."""
        self._level_timer.set_moving(self._moves())

    def _tick_morph(self):
        """A round label's change of colour, moved on by the clock: its animation is held (_present),
        so that it is not painted once by Qt's animation timer and once by this one."""
        if self._style.round and self.morph.state() == QAbstractAnimation.Paused:
            elapsed_ms = round((self._clock() - self._morph_started) * 1000)
            self.morph.setCurrentTime(min(elapsed_ms, self.morph.duration()))   # (ends at the last)

    def _repaint_moved(self):
        if self._style.round:
            self._levels_dirty = False
            if self._wave:
                changed = self._face.tick(self._disc_centre(), self._disc_radius())
                if not changed.isEmpty():
                    self.update(changed)
            elif self._arc_shows():
                self.update(self._ring_band)
            return
        if self.water_animating() and not self._levels_dirty:
            # the drifting join edge (#192): a frame of WATER_FPS, repainting only the band it
            # lives in, from this timer (no timer of its own); new levels repaint the whole label
            # anyway and that paint carries it
            frame = math.floor(self.water_time() * WATER_FPS)
            if frame != self._water_tick:
                self._water_tick = frame
                self.update(self.water_band_rect())
        if self._levels_dirty:
            self._levels_dirty = False
            self.update()

    # -- transcription progress bar (0.3.0) ------------------------------------------------

    def progress(self):
        """The progress the bar is heading for (0..1), None when there is no bar."""
        return self._progress

    def progress_shown(self):
        """The progress the bar is drawn at now: the value, or on its way to it."""
        return self._progress_shown

    @Slot(object)
    def set_progress(self, value):
        """Store the transcription's progress: a number 0..1 shows the bar, None takes it away.
        Nothing is computed here (the worker side does that); a value that arrives when the label is
        not transcribing (a late one after the result) is dropped. A round label keeps its ring on
        None: the transcription has ended, and 'idle' or 'error' follows."""
        if self._closing:
            return
        if value is None and self._style.round and self._status == 'transcribing' \
                and self._progress is not None:
            self._transcribed = True
            return
        if value is None or self._status != 'transcribing':
            if self._progress is not None:      # nothing to take away: nothing to repaint
                self._progress = None
                self._progress_started = None
                self.update()
            return
        value = min(1.0, max(0.0, float(value)))
        if self._progress is None:      # the bar appears; later the timer's tick shows what moved
            self._progress_shown = 0.0
            self.update()
        else:
            self._step_progress()       # from where the fill is now, not at the last frame
        if self._still:
            self._progress = self._progress_shown = value
            self._progress_started = None
            self.update()
        elif value != self._progress:
            self._fill_towards(value, PROGRESS_GLIDE_MS)

    def _fill_towards(self, value, ms):
        self._progress_from, self._progress = self._progress_shown, value
        self._progress_started, self._progress_ms = self._clock(), ms
        self._set_pace()

    def _tick_progress(self):
        """Advance the fill one step, or hide the label whose ring has been full long enough."""
        if self._closing and self._progress_started is None:
            if round((self._clock() - self._full_since) * 1000, 6) >= CLOSE_DWELL_MS:
                self.hide()         # the full ring has been seen
            return
        before = self._progress_shown
        self._step_progress()
        if self._progress_shown == before or self._progress is None:
            return
        if self._style.round:
            self.update(self._ring_band)
        else:
            self.update(self.progress_rect().toAlignedRect().adjusted(-1, -1, 1, 1))

    def _step_progress(self):
        """Put the fill where it is by the clock, on its way to the value along CSS `ease`."""
        if self._progress is None or self._progress_started is None:
            return
        elapsed_ms = round((self._clock() - self._progress_started) * 1000, 6)
        progress = min(1.0, max(0.0, elapsed_ms / self._progress_ms))
        self._progress_shown = self._progress_from + (self._progress - self._progress_from) * \
            PROGRESS_EASING.valueForProgress(progress)
        if progress >= 1.0:
            self._progress_shown = self._progress
            self._progress_started = None
            self._full_since = self._clock()

    def _arc_shows(self):
        """Whether a round label shows the turning arc: transcribing, with no progress value to show and
        no less motion asked for."""
        return (self._style.round and self._status == 'transcribing' and self._progress is None
                and not self._face.still)

    def _arc_turn(self):
        """How far round (0..1) a round label's turning arc is now, by the clock: each turn begins and
        ends slowly at the top (EASE_IN_OUT, the logo's spin). None where there is no arc."""
        if not self._arc_shows():
            return None
        return MORPH_EASING.valueForProgress(
            (self._clock() - self._transcribing_since) * 1000 / LOGO_SPIN_MS % 1.0)

    def _ring_to_fill(self):
        """Whether 'idle' ends a take whose ring is on screen and whose transcription has ended (a
        cancel comes with it still running), with motion to show the last of it."""
        return (self._transcribed and self._progress is not None and self._status == 'transcribing'
                and self.isVisible() and not self._face.still)

    def _fill_ring_then_hide(self):
        """Run the ring to 100 %, from where it is and faster than to a value; the repaint timer's tick
        hides the label CLOSE_DWELL_MS after it is full. Nothing waits for it."""
        self._closing = True
        self._step_progress()
        self._fill_towards(1.0, DURATION_FAST_MS)

    def _end_closing(self):
        """Whatever comes next takes a label that is filling its ring off the screen first."""
        if self._closing:
            self.hide()

    def progress_rect(self):
        """The bar's groove as a QRectF in logical px, or None when there is no bar: the groove
        of the engraving (0.3.0 #60), 0.5em of a `ui tiny progress`'s 12/14 font (both of the BASE
        font times the label's scale, like the corner radius) tall, as wide as the label's inside.
        It is placed on whole DEVICE pixels, so the engraving is composited without resampling at
        any ratio; its rim (below it, groove.extent_for) is not part of this rectangle,
        but the groove and its rim together are centred in the bottom padding, so the label's height
        does not change."""
        if self._progress is None:
            return None
        tiny_em = max(1, round(self._base_px() * PROGRESS_TINY_FONT_EM))
        pad_v, pad_h = (round(e * self._em()) for e in LABEL_PADDING_EM)
        dpr = self.devicePixelRatioF()
        pad_dev = pad_v * dpr
        height = max(1, round(px(PROGRESS_TINY_BAR_HEIGHT_EM, tiny_em) * dpr))
        while height > 1 and groove.extent_for(height) > pad_dev:   # groove + rim fit
            height -= 1
        extent = groove.extent_for(height)
        top = round((self.height() - pad_v) * dpr + (pad_dev - extent) / 2)
        left = round(pad_h * dpr)
        width = max(0, round((self.width() - 2 * pad_h) * dpr))
        return QRectF(left / dpr, top / dpr, width / dpr, height / dpr)

    def _paint_progress(self, painter):
        """The engraved groove (ui/widgets/groove.py): the filled part in the logo's floor and
        upper-wall colours, the unfilled track in the label's own engraved grey over the label
        (as the Transcribing logo glyph is) and its shade, a white rim under both."""
        track = self.progress_rect()
        if track is None or track.width() <= 0:
            return
        dpr = self.devicePixelRatioF()
        width, height = round(track.width() * dpr), round(track.height() * dpr)
        radius = min(scaled(PROGRESS_RADIUS_PX, self._base_px()) * dpr, height / 2)
        ink = _over(PROGRESS_GROOVE_TRACK_INK, self.background_color())
        image = groove.groove_image(
            width, height, radius, round(width * self._progress_shown),
            (PROGRESS_GROOVE_FLOOR, PROGRESS_GROOVE_WALL), icons.groove_tones(ink), PROGRESS_GROOVE_RIM)
        image.setDevicePixelRatio(dpr)
        painter.drawImage(track.topLeft(), image)

    def _base_px(self):
        """The base font's size in px on the label's scale: what the lengths that do not follow
        the label's own (doubled) font are taken from."""
        base = QFont()
        base.setPointSize(BASE_FONT_PT)
        return QFontInfo(base).pixelSize() * self._scale

    # -- fade under the pointer (#11) ------------------------------------------------------

    def hover_opacity(self):
        """The opacity of the WHOLE label now: 1.0 at rest, LABEL_HOVER_OPACITY when faded,
        in between while it fades."""
        return 1.0 - self._hover * (1.0 - LABEL_HOVER_OPACITY)

    def _fades_under_pointer(self):
        """Whether the label fades under the pointer at all: not when its background is already
        below LABEL_HOVER_OPACITY (fading would make it brighter than it is), and not without a
        compositor (the window is opaque and masked there, so nothing shows through)."""
        return not self.masked and self.opacity_percent() / 100 >= LABEL_HOVER_OPACITY

    def _live_screen(self):
        """The screen chosen for this label, or None once it is gone (a monitor unplugged while
        the label is up): the cached QScreen's C++ object is deleted and touching it raises, which
        in the repaint timer's slot meant no repaint at all, every tick, until the label hid. The
        next presentation picks a screen again (_screen_for_label)."""
        screen = self._screen
        if screen is not None and not shiboken6.isValid(screen):
            self._screen = screen = None
        return screen

    def _pointer_over_label(self):
        """Whether the pointer is inside the label's rectangle, on the screen the label sits on
        (#72: the global position is checked against that screen's geometry too)."""
        pos = self._cursor_source()
        screen = self._live_screen()
        if screen is not None and not screen.geometry().contains(pos):
            return False
        if self._style.round:       # not the clear corners, nor the room of the ripples
            return (self.isVisible() and self.geometry().contains(pos)
                    and self.label_region().contains(self.mapFromGlobal(pos)))
        return self.isVisible() and self.geometry().contains(pos)

    def _tick_hover(self):
        """Advance the fade one step: where the pointer is decides the target, the clock how far
        the fade under way has got. No QTimer, no QVariantAnimation: the repaint timer calls it."""
        now = self._clock()
        target = 1.0 if self._fades_under_pointer() and self._pointer_over_label() else 0.0
        if target != self._hover_to:
            self._hover_from, self._hover_to, self._hover_started = self._hover, target, now
        if self._hover_started is None:
            return
        elapsed_ms = round((now - self._hover_started) * 1000, 6)     # no float dust at the end
        progress = min(1.0, max(0.0, elapsed_ms / DURATION_FAST_MS))
        before = self._hover
        self._hover = self._hover_from + (self._hover_to - self._hover_from) * \
            MORPH_EASING.valueForProgress(progress)
        if progress >= 1.0:
            self._hover = self._hover_to
            self._hover_started = None
        if self._hover != before:
            self.update()

    def _reset_hover(self):
        self._hover = self._hover_from = self._hover_to = 0.0
        self._hover_started = None

    def _wave_metrics(self):
        """(bar px, gap px, label-inner width px) of the waveform at this font."""
        em = self._em()
        bar, gap = wave_bar(em, self.devicePixelRatioF())
        # The newest peaks that fit in the width of the em lengths are drawn: a small label never gets
        # wider for its bars of whole pixels.
        width = WAVE_PEAKS * (REC_WAVE_BAR_EM + REC_WAVE_GAP_EM) * em - REC_WAVE_GAP_EM * em
        count = min(WAVE_PEAKS, int((width + gap) / (bar + gap) + 1e-6))
        return bar, gap, count * (bar + gap) - gap

    # -- geometry ------------------------------------------------------------------------

    def _em(self):
        return QFontInfo(self.font()).pixelSize()

    def corner_radius(self):
        """The label's corner radius in logical px: 4 px at the 14 px rem, at the base font,
        times the label's scale."""
        return ABSOLUTE_RADIUS_PX * self._base_px() / SEMANTIC_REM_PX

    def scale(self):
        """The label's size on its screen (#253): 1.0 on one 1440 logical px high."""
        return self._scale

    def _set_scale(self, scale):
        if scale != self._scale:
            self._scale = scale
            self._plain_font = plain_label_font(scale)

    def background_color(self):
        """The label colour being drawn: the status colour, or its blend while it morphs."""
        end = _rgba(self._background)
        if self.morph.state() == QAbstractAnimation.Stopped:
            return end
        return _blend(self._morph_from[1], end, self._morph_progress)

    def text_color(self):
        """The text colour being drawn: the status colour, or its blend while it morphs, on the
        same progress value as the background (#38)."""
        end = _rgba(self._text_color)
        if self.morph.state() == QAbstractAnimation.Stopped:
            return end
        return _blend(self._morph_from[2], end, self._morph_progress)

    def _icon_px(self):
        return self._em()    # label.css: an icon inside a label is 1em

    def _text_ink_height(self, font=None):
        """Height of the text's ink box (the ideographs'), logical px, in `font` (the label's
        current one by default)."""
        return QFontMetricsF(font or self.font()).tightBoundingRect(self._text).height()

    def _logo_size(self, font=None):
        """(width, height) of the engraved logo's pixmap in logical px: the glyph is
        LOGO_HEIGHT_FACTOR times the text's ink height, plus the highlight row under it."""
        width, height, offset = icons.engraved_logo_size(
            LOGO_HEIGHT_FACTOR * self._text_ink_height(font), self.devicePixelRatioF())
        return width, height + offset

    def _icon_slot(self, font=None):
        """(width, height) of what the icon takes before the text."""
        if self._icon_name == LOGO:
            return self._logo_size(font)
        return self._icon_px(), self._icon_px()

    def sizeHint(self):
        if self._style.round and self._layout is not None:
            return self._layout.window.size()
        em = self._em()
        metrics = QFontMetrics(self.font())
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        width = 2 * pad_h + metrics.horizontalAdvance(self._text)
        icon_h = 0
        if self._icon_name:
            icon_w, icon_h = self._icon_slot()
            width += round(icon_w) + round(LABEL_ICON_GAP_EM * em)
        if self._wave:      # wider only: the bars use the height the label already has
            width += round(LABEL_ICON_GAP_EM * em + self._wave_metrics()[2])
            if self._partial:   # and the partial text after them (#66), on the same line
                width += round(LABEL_ICON_GAP_EM * em) + metrics.horizontalAdvance(self._partial)
        # the height is the plain font's line, whatever font the text is set in (#71); the logo
        # counts at the size it has in the plain font too (#50: with the Lato-based font the logo is taller than
        # the plain line, so a logo sized from the playful font's ink made that mode shorter)
        height = 2 * pad_v + QFontMetrics(self._plain_font).height()
        if self._icon_name:
            taller = self._icon_excess(self._plain_font)
            if taller and self._scale != 1.0:
                # Rounding of a small font's ink made Transcribing up to 3 px taller than REC,
                # a visible jump (#253): no more than it is at the reference size, scaled.
                taller = min(taller, round(self._icon_excess(plain_label_font()) * self._scale))
            height += taller
        return QSize(width, height)

    def _icon_excess(self, font):
        """How many px the icon is taller than a line of `font`, at the size it has in it."""
        return max(0, round(self._icon_slot(font)[1]) - QFontMetrics(font).height())

    def _text_baseline(self):
        """Where the text sits: the baseline's y in logical px, snapped to a device pixel, with
        the line (ascent + descent) centred in the label's height as AlignVCenter would."""
        metrics = QFontMetricsF(self.font())
        dpr = self.devicePixelRatioF()
        return round(((self.height() - metrics.height()) / 2 + metrics.ascent()) * dpr) / dpr

    def text_ink_center_y(self):
        """The vertical centre of the text's ink box -- the centre the text visibly has, which is
        not the label's centre (the line also holds the ascender / descender space)."""
        ink = QFontMetricsF(self.font()).tightBoundingRect(self._text)
        return self._text_baseline() + ink.center().y()

    def logo_rect(self):
        """Where the Transcribing logo's pixmap is drawn (its own height, centred on the text's
        ink box), as a QRectF in logical px; None when the label has no logo."""
        if self._icon_name != LOGO:
            return None
        width, height = self._logo_size()
        pad_h = round(LABEL_PADDING_EM[1] * self._em())
        dpr = self.devicePixelRatioF()
        # the pixmap is a whole number of device px: put its top on a device px too, so it is
        # drawn as rendered (not resampled) and sits within half a device px of the ink centre
        top = round((self.text_ink_center_y() - height / 2) * dpr) / dpr
        return QRectF(pad_h, top, width, height)

    # -- painting ------------------------------------------------------------------------

    def icon_area(self):
        """The whole pixels around the Phosphor icon: all that one step of its breath changes."""
        size, left = self._icon_px(), round(LABEL_PADDING_EM[1] * self._em())
        area = QRectF(left, (self.height() - size) / 2, size, size)
        return area.adjusted(-1, -1, 1, 1).toAlignedRect()

    def _breathe(self, *_):
        """One step of the icon's breath, about 60 a second. Only the icon is painted again (#260):
        the whole label, with its 100 bars, cost twice what the waveform itself does."""
        self.update(self.icon_area())

    def paintEvent(self, event):
        only_icon = (self.pulse.state() == QAbstractAnimation.Running
                     and self.icon_area().contains(event.region().boundingRect()))
        if self._hover <= 0.0:
            painter = QPainter(self)
            self._paint_label(painter, only_icon)
            painter.end()
            return
        # Under the pointer (#11) the WHOLE label fades as one group, like CSS `opacity`: drawn
        # into a layer first, so the text over the fill is not faded twice (each at 25 % would
        # add up to 44 % where they overlap), then laid over the translucent window.
        layer = self._hover_layer()
        group = QPainter(layer)
        self._paint_label(group, only_icon)
        group.end()
        painter = QPainter(self)
        painter.setOpacity(self.hover_opacity())
        painter.drawImage(0, 0, layer)
        painter.end()

    def _hover_layer(self):
        """A transparent image to paint the whole label into, matching this window pixel for
        pixel: its size and device pixel ratio, and its logical DPI. A QImage is 96 dpi by
        default and fonts are sized in points, so on a screen of any other DPI the text drawn
        into it came out a different size from the text drawn straight onto the window."""
        dpr = self.devicePixelRatioF()
        layer = QImage(self.size() * dpr, QImage.Format_ARGB32_Premultiplied)
        layer.setDevicePixelRatio(dpr)
        layer.setDotsPerMeterX(round(self.logicalDpiX() / METERS_PER_INCH))
        layer.setDotsPerMeterY(round(self.logicalDpiY() / METERS_PER_INCH))
        layer.fill(Qt.transparent)
        return layer

    def _label_fill(self):
        """The label's fill as painted: its colour, at the background opacity (not the text's)
        unless the window is masked (without a compositor an alpha fill would darken to black)."""
        fill = self.background_color()
        if not self.masked:
            fill.setAlphaF(fill.alphaF() * self.background_opacity())
        return fill

    def _join_brush(self, join, only_icon=False):
        """The label's brush while the box is shown: the box's colour on the shared edge, fading
        into the label's own colour along the drifting edge of ui/water_edge.py (#93, #192), as it
        is at `water_time()`, taken down to a whole frame of WATER_FPS. The label is repainted more
        often than that, and the edge moves a fraction of a pixel between two frames, so a paint
        inside the same frame reuses the last brush. So does a paint of the icon alone (`only_icon`),
        whatever the frame: the edge reaches the icon, and one part of it must not run ahead."""
        tick = math.floor(self.water_time() * WATER_FPS)
        key = (tick, self.width(), self.height(), self.devicePixelRatioF(), join.edge,
               join.box.rgba(), join.label.rgba())
        if only_icon and self._water_brush is not None and self._water_brush[0][1:] == key[1:]:
            return self._water_brush[1]
        if self._water_brush is None or self._water_brush[0] != key:
            brush = self._water.brush(tick / WATER_FPS, self.width(), self.height(),
                                      self.devicePixelRatioF(), join.edge, join.box, join.label)
            self._water_brush = (key, brush)
        return self._water_brush[1]

    def water_animating(self):
        """Whether the join edge is drifting now (#192): the box is shown, the label is visible and
        less motion has not been asked for. Only then does the repaint timer repaint for it."""
        return self.isVisible() and self.shared_edge() is not None and not motion.motion_reduced()

    def water_band_rect(self):
        """The rows of the label the water edge can change (logical px, the label's own
        coordinates): the strip along the shared edge that the fade lives in."""
        return band_rect(self.width(), self.height(), self.devicePixelRatioF(),
                         self.shared_edge() or 'top')

    def water_time(self):
        """The time, in seconds, the join edge is drawn at: how long the box has been shown, 0 (a
        still edge) when less motion is asked for or no box is shown."""
        if self._water_origin is None or motion.motion_reduced():
            return 0.0
        return self._clock() - self._water_origin

    def _engraved_logo(self, dpr):
        """The engraved logo for the label's current size and colour, kept from one paint to the
        next: building it takes about half a millisecond, and the water edge repaints the label."""
        height = LOGO_HEIGHT_FACTOR * self._text_ink_height()
        ink = _over(ENGRAVE_INK, self.background_color())
        key = (round(height, 4), dpr, ink.rgba())
        if self._logo_cache is None or self._logo_cache[0] != key:
            self._logo_cache = (key, icons.engraved_logo_pixmap(height, dpr, ink, WHITE))
        return self._logo_cache[1]

    def _phosphor_icon(self, size, dpr):
        """The label's Phosphor icon, kept from one paint to the next: it is read from a file."""
        key = (self._icon_name, size, dpr, _rgba(self._icon_color).rgba())
        if self._icon_cache is None or self._icon_cache[0] != key:
            self._icon_cache = (key, icons.pixmap(self._icon_name, size, _rgba(self._icon_color), dpr))
        return self._icon_cache[1]

    def _paint_label(self, painter, only_icon=False):
        """The label: fill, icon, text and waveform, at their own opacities (not the fade).
        `only_icon`: nothing but the icon's area is painted again (its breath), so what lies right
        of the icon is left out. A round label has no such icon: its own parts are clipped by the
        region that RoundFace.tick asked for."""
        if self._style.round:
            self._paint_round(painter)
            return
        em = self._em()
        # A painter on the window starts with the window's font, but one on the hover layer (an
        # image) starts with the application's default font, half the label's size: set it here
        # so the text is the same size in both.
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.Antialiasing)
        # The label shape is all that is painted (solid labels have no border); outside its
        # rounded corners the translucent window stays fully transparent.
        painter.setPen(Qt.NoPen)
        join = self.join_edge()
        painter.setBrush(self._label_fill() if join is None else self._join_brush(join, only_icon))
        painter.drawPath(rounded_path(QRectF(self.rect()), self.corner_radius(),
                                      self.square_corners()))
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        x = pad_h
        if self._icon_name:
            painter.save()
            if self.pulse.state() == QAbstractAnimation.Running:
                painter.setOpacity(self.pulse.currentValue())
            if self._icon_name == LOGO:
                # LOGO_HEIGHT_FACTOR x the text's ideograph height, at its own proportions,
                # centred (by the pixmap's own height) on the text's ink box (#32)
                dpr = self.devicePixelRatioF()
                pm = self._engraved_logo(dpr)
                painter.drawPixmap(self.logo_rect(), pm, QRectF(pm.rect()))
            else:
                size = self._icon_px()
                painter.translate(x + size / 2, self.height() / 2)    # the icon's centre
                pm = self._phosphor_icon(size, self.devicePixelRatioF())
                painter.drawPixmap(QRectF(-size / 2, -size / 2, size, size), pm, QRectF(pm.rect()))
            painter.restore()
            if only_icon:
                return
            x += self._icon_slot()[0] + round(LABEL_ICON_GAP_EM * em)
        text_color = self.text_color()
        painter.setPen(text_color)
        painter.drawText(QPointF(x, self._text_baseline()), self._text)
        if self._wave:
            bar, gap, wave_w = self._wave_metrics()
            text_w = QFontMetrics(self.font()).horizontalAdvance(self._text)
            inset = px(REC_WAVE_INSET_EM, em)
            left = x + text_w + round(LABEL_ICON_GAP_EM * em)
            dpr = self.devicePixelRatioF()
            if (bar + gap) * dpr < WAVE_MIN_PITCH_PX:       # bars of one device px start on one
                left = round(left * dpr) / dpr
            rect = QRectF(left, inset, wave_w,
                          self.height() - 2 * inset)
            if self._style.spectrum:
                self._paint_bands(painter, rect, text_color)
            else:
                paint_peak_bars(painter, rect, list(self._shown), bar, gap, text_color)
            if self._partial:
                muted = QColor(text_color)
                muted.setAlphaF(muted.alphaF() * PARTIAL_TEXT_OPACITY)
                painter.setPen(muted)
                painter.drawText(QPointF(self._partial_x(x, em), self._text_baseline()),
                                 self._partial)
        self._paint_progress(painter)

    def _paint_bands(self, painter, rect, color):
        """The spectrum in the bar's waveform area (#255): as many bars as bands, the low sounds in
        the middle and both sides the same (label_style.mirrored_bands), growing up and down from
        the middle line, on whole device pixels."""
        dpr = self.devicePixelRatioF()
        pitch = max(2, int(rect.width() * dpr / len(self._bands)))
        thick = max(1, round(pitch * SPECTRUM_BAR_SHARE)) / dpr
        left = round((rect.left() + (rect.width() - pitch * len(self._bands) / dpr) / 2) * dpr) / dpr
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for i, level in enumerate(mirrored_bands(self._bands)):
            height = max(thick, level * rect.height())
            painter.drawRoundedRect(QRectF(left + i * pitch / dpr, rect.center().y() - height / 2,
                                           thick, height), thick / 2, thick / 2)

    # -- the round styles (#255) ----------------------------------------------------------

    def style(self):
        """The LabelStyle of the label shown."""
        return self._style

    def face(self):
        """What draws the round styles (round_label.RoundFace)."""
        return self._face

    def _disc_radius(self):
        return DIAMETER_EM * self._base_px() / 2

    def _disc_centre(self):
        return QPointF(self._layout.centre - self._layout.window.topLeft())

    def _edge_margin(self):
        """The gap between the label and the edge of the screen it stands at."""
        return round(BADGE_MARGIN_EM * QFontInfo(QApplication.font()).pixelSize() * self._scale)

    def _notice_size(self, room):
        """Wrap the notice into `room` px and return the size of its box: the label's padding, its
        icon and gap, and the lines."""
        em = self._em()
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        around = 2 * pad_h + self._notice_icon_width()
        self._notice_lines = wrap_lines(self._text, self.font(), max(1, room - around))
        metrics = QFontMetrics(self.font())
        # (one px more than measured: a line exactly as wide as its box may lose its last edge)
        wide = max(metrics.horizontalAdvance(line) for line in self._notice_lines) + 1
        return QSize(around + wide, len(self._notice_lines) * metrics.height() + 2 * pad_v)

    def _notice_icon_width(self):
        return self._icon_px() + round(LABEL_ICON_GAP_EM * self._em()) if self._icon_name else 0

    def _place_round(self):
        """Put a round label's window where its disc belongs: the disc never moves between the
        states; a notice widens the window on the side away from the screen's edge."""
        place, screen, margin = self._place_now, self._screen_rect, self._edge_margin()
        radius, reach = self._disc_radius(), self._face.reach()
        centre = centre_of(place, screen, margin, radius, reach)
        size = None
        if self._accent is not None:
            size = self._notice_size(text_room(place, screen, margin, centre, radius, margin))
        self._layout = lay_out(place, screen, centre, radius, reach, margin, size)
        self._ring_band = self._face.ring_region(self._disc_centre(), radius)
        self.setGeometry(self._layout.window)
        self._sync_box()

    def _carved(self):
        """How far a round label has gone from recording (0.0) to what follows (1.0): with the disc's
        colour while it morphs."""
        if self._wave:
            return 0.0
        return 1.0 if self.morph.state() == QAbstractAnimation.Stopped else self._morph_progress

    def _paint_round(self, painter):
        radius, centre = self._disc_radius(), self._disc_centre()
        if self._accent is None:
            progress = None if self._progress is None else self._progress_shown
            shown, bands = (self._shown, self._bands) if self._wave else self._leaving
            self._face.paint(painter, centre, radius, self._label_fill(), _rgba(self._background),
                             self._carved(), shown, bands, progress, self._arc_turn())
            return
        accent = _rgba(self._accent)
        self._face.paint(painter, centre, radius, self._label_fill(), accent=accent)
        text = QRectF(self._notice_rect())
        em = self._em()
        pad_v, pad_h = (round(e * em) for e in LABEL_PADDING_EM)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._label_fill())
        painter.drawPath(rounded_path(text, self.corner_radius()))
        if self._icon_name:
            size = self._icon_px()
            pm = icons.pixmap(self._icon_name, size, accent, self.devicePixelRatioF())
            painter.drawPixmap(QRectF(text.left() + pad_h, text.center().y() - size / 2, size, size),
                               pm, QRectF(pm.rect()))
        metrics = QFontMetricsF(self.font())
        painter.setFont(self.font())
        painter.setPen(_rgba(TEXT))
        for index, line in enumerate(self._notice_lines):
            y = text.top() + pad_v + index * QFontMetrics(self.font()).height() + metrics.ascent()
            painter.drawText(QPointF(text.left() + pad_h + self._notice_icon_width(), y), line)

    def _notice_rect(self):
        return self._layout.text.translated(-self._layout.window.topLeft())

    def shared_edge(self):
        """The edge of REC the transcript box touches (#93): the top while the box is above REC
        (REC in the lower half of the screen), the bottom while it is below. None while no box is
        shown."""
        if not self._box.isVisible() or self._style.round:
            return None
        return 'top' if self.box_is_above() else 'bottom'

    def square_corners(self):
        """The corners drawn square: both corners of the shared edge while the box is shown (#93),
        else none, so REC has four rounded corners."""
        edge = self.shared_edge()
        return set(EDGE_CORNERS[edge]) if edge else set()

    def join_edge(self):
        """The fade of REC's shared edge into the box (#93, item 4): a JoinEdge while the
        transcript box is shown, else None. The label colour is the one it is painted in now, so
        while Transcribing the fade runs from the transcribing label's own grey."""
        edge = self.shared_edge()
        if edge is None:
            return None
        return JoinEdge(edge, self._box.fill_color(), self._label_fill())

    def label_region(self):
        """The rounded label's shape as a QRegion (the mask when there is no compositor). A round
        label's is its disc, without the ripples, and its notice."""
        if self._style.round:
            half = math.ceil(self._disc_radius())
            centre = self._disc_centre().toPoint()
            region = QRegion(centre.x() - half, centre.y() - half, 2 * half, 2 * half, QRegion.Ellipse)
            if self._layout.text is not None:
                region += rounded_region(self._notice_rect(), self.corner_radius())
            return region
        return rounded_region(self.rect(), self.corner_radius(), self.square_corners())

    def _refresh_shape(self):
        """Repaint, and re-cut the window to the current shape when there is no compositor."""
        if self.masked:
            self.setMask(self.label_region())
        if self.shared_edge() is None:
            self._water_origin = None           # the next box starts its edge from t = 0
        elif self._water_origin is None:
            self._water_origin = self._clock()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.masked:
            self.setMask(self.label_region())

    # -- showing -------------------------------------------------------------------------

    def _stop_motion(self):
        self.morph.stop()
        self.pulse.stop()
        self._level_timer.stop()

    def hideEvent(self, event):
        self._stop_motion()     # nothing keeps repainting a badge nobody can see
        self._wave = False      # and levels arriving for it are dropped
        self._partial = ''      # and so is its partial text (#66)
        # and the live preview, out of the box too (#71), unless the take that ended hands it over to
        # its final text, which arrives right after the label goes (#234 round 3)
        if (self._preview != ('', '') or self._held) and not (self._handover or self._finishing):
            self._preview = ('', '')
            self._held = []
            self._sync_box()
        self._take_icon = None  # and the take's seasonal icon: the next take draws again (#82)
        self._reset_hover()    # the next label starts unfaded, wherever the pointer is
        self._progress = None   # and without the last transcription's bar
        self._progress_started = None
        self._transcribed = self._closing = False
        self._face.ripples = []
        self._screen = None     # the next dictation picks its screen again (#72)
        self._of_take = False   # also after the error of a take, which no 'idle' follows (#433)
        super().hideEvent(event)
        self.placed.emit()

    def _morph_frame(self, progress):
        """One frame of REC -> Transcribing: resize around the anchor (every resize re-cuts the
        mask, see resizeEvent) and repaint with the blended colour."""
        self._morph_progress = float(progress)
        if self._style.round:       # the same disc: only its colour changes
            if progress == 0.0:
                self._place_round()
            elif progress >= 1.0:
                self._face.ripples = []
            self.update()
            return
        start_width = self._morph_from[0]
        width = round(start_width + (self.sizeHint().width() - start_width) * self._morph_progress)
        self._place(width)
        if progress >= 1.0:
            self.placed.emit()
        self.update()

    def _place(self, width, size=None):
        """Put the label, `width` wide, at its place; `size`: its sizeHint(), when the caller has it. The place is a share of the free room, so
        while the width morphs the label grows to both sides by those shares (at the left or right
        edge that edge stays still, at the centre the centre) and is inside in every frame.
        A label never shown has no screen and no place yet."""
        if self._screen_rect is None:
            return
        if self._style.round:
            self._place_round()
            return
        size = QSize(width, (size or self.sizeHint()).height())
        self.setGeometry(QRect(spot(self._screen_rect, self._edge_margin(), self._place_now, size),
                               size))
        self._sync_box()

    def position(self):
        """Where the label sits: one of POSITIONS or CUSTOM, read from `misc.status_position`
        every time a label is shown (so a changed setting applies to the next one), 'top' when it
        is unset."""
        value = self._position_source()
        return value if value in POSITIONS or value == CUSTOM else DEFAULT_POSITION

    @staticmethod
    def _configured_place():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'status_place')
        except RuntimeError:        # no configuration loaded (a bare widget in a test)
            return None

    @staticmethod
    def _configured_position():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'status_position')
        except RuntimeError:        # no configuration loaded (a bare widget in a test)
            return DEFAULT_POSITION

    def opacity_percent(self):
        """The label background's opacity in percent, 1 to 100: the opacity source, read at every
        paint so a changed setting applies to the label already on screen (#10). A value that is
        not a number in 1..100 falls back to the default, never to invisible."""
        value = self._opacity_source()
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 100:
            value = BADGE_BACKGROUND_OPACITY_DEFAULT_PCT
        return value

    def background_opacity(self):
        """How opaque the label's fill is, 0.01 to 1.0 (opacity_percent as a fraction)."""
        return self.opacity_percent() / 100

    @staticmethod
    def _configured_opacity():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'status_opacity')
        except RuntimeError:        # no configuration loaded (a bare widget in a test): the default
            return BADGE_BACKGROUND_OPACITY_DEFAULT_PCT

    @staticmethod
    def _configured_playful():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return bool(ConfigManager.get_config_value('misc', 'playful_status_text'))
        except RuntimeError:        # no configuration loaded (a bare widget in a test): plain text
            return False

    def _screen_for_label(self):
        """The screen the label sits on, chosen once per appearance (#72).

        The screen under the pointer when the label first shows (the one being looked at; primary
        may not be) is kept for every later state (Transcribing, Error, notices, the morph) until
        the label hides, so moving the pointer to another monitor before stopping does not make
        the label jump. A screen that was removed meanwhile is dropped: the pointer's screen is
        asked again, else the primary one."""
        if self._live_screen() is None or self._screen not in QGuiApplication.screens():
            self._screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        return self._screen

    def _present(self, text, icon_name, icon_color, text_color, background, wave=False, morph=False,
                 keep_held=False):
        style = self._style_source()
        self._still = still = motion.motion_reduced()
        # (no way from a bar to a disc; a disc with less motion asked for changes at once)
        morph = morph and style.round == self._style.round and not (style.round and still)
        if morph:
            self._morph_from = (self.width(), self.background_color(), self.text_color())
        self._stop_motion()
        chosen = self._screen_for_label()
        # the size goes with the place: both are read from the label's screen at every presentation,
        # so a screen that changed its resolution or was removed meanwhile gives a matching pair
        self._set_scale(self._size_on(chosen))
        # what a round label showed of the voice, which fades while it morphs
        self._leaving = ((tuple(self._shown), tuple(self._bands)) if morph and style == self._style
                         else ((), ()))
        self._style = style
        self._accent = None
        if style.round:
            if self._status not in ('recording', 'transcribing'):   # an error or a notice (#255):
                self._accent = background           # a grey disc, a ring in its colour, and its
                background = LABEL_BACKGROUND       # text in a box beside it
            self._face.configure(style, still, not self.masked, going=morph)
            if wave:
                self._face.start_take()
        self.setAccessibleName(text if style.round else '')     # (the bar shows its text)
        self._apply_font()
        self._wave = wave
        self._partial = ''          # partial text belongs to one recording (#66)
        self._preview = ('', '')    # and so does the live preview (#71); placing the label syncs the box
        if not keep_held:           # with the previews it held (#234), unless a take is handing over
            if self._finishing:     # a final text still settling belongs to the take before
                self._session_text, self._result = '', ''
            self._held = []
            self._handover = self._finishing = False
        self._progress = None       # a bar belongs to one transcription; the next value shows it again
        self._progress_started = None
        self._transcribed = False
        self._levels.extend([0.0] * WAVE_PEAKS)     # every label starts from silence
        self._shown.extend([0.0] * WAVE_PEAKS)
        self._envelope.reset()
        self._levels_dirty = False
        self._bands = [0.0] * BANDS
        self._background = background
        self._text = text
        self._icon_name = icon_name
        self._icon_color = icon_color
        self._text_color = text_color
        if style.round:             # a disc sets the transcript box no least width (#254) ...
            self._rec_width = 0
        elif wave:                  # ... a bar is REC's: the box is never narrower than it
            self._rec_width = self.sizeHint().width()
        screen = chosen.availableGeometry()
        self._screen_rect = screen      # the transcript box is placed on the same screen
        # BADGE_MARGIN_EM in from the chosen edge; centred along it. Top, horizontally centred, is
        # the user's choice of 2026-10-08 and the default; rc.8 item 4 added the other edges, #254
        # any place.
        self._place_now = place_for(self.position(), read_place(self._place_source()))
        if not wave and not style.round:
            self._fit_the_line(chosen)
        if not self.isVisible() and not self._box.isVisible():
            self._box_up = self._company is not None and bool(self._company())
        self._morph_progress = 0.0
        if morph:
            self.morph.start()      # its first frame sets the old width and colour again
            self._morph_started = self._clock()
            if style.round:
                self.morph.pause()      # moved by _tick_morph
            self._morph_frame(0.0)
        else:
            self._place(self.sizeHint().width())
            self.update()
        self._appear()

    def _size_on(self, screen):
        """The label's scale on `screen` (#253), at the user's size (#487). The pictures of the settings
        window have their own."""
        return label_scale(screen.geometry(), self.size_percent())

    def size_percent(self):
        """The user's size of the label in percent, read at every presentation."""
        return size_percent(self._size_source())

    @staticmethod
    def _configured_size():
        from whispernib.utils import ConfigManager     # not at import time: the model layer is heavy
        try:
            return ConfigManager.get_config_value('misc', 'status_size')
        except RuntimeError:        # no configuration loaded (a bare widget in a test): the default
            return SIZE_DEFAULT

    def resize_label(self):
        """Take the size the user asks for now, on the label that is shown (the sample of the view
        「調整位置」, #487): the font, the place, the box. The text, the states and the motion go on as
        they are, and each is laid out once."""
        if self._screen_rect is None:       # never shown: no screen and no size yet
            return
        self._set_scale(self._size_on(self._screen_for_label()))
        self._apply_font()
        size = None
        if not self._style.round:
            size = self.sizeHint()
            if self._wave:
                self._rec_width = size.width()     # the box's least (#254)
        self._place(self.width() if size is None else size.width(), size)
        self.update()
        self.placed.emit()

    def _fit_the_line(self, screen):
        """A message is one line. Where the user's larger size (#487) would take it past the sides of
        the screen, it gets as large as fits, never smaller than at 100 %."""
        usual = label_scale(screen.geometry())
        for _ in range(3):      # (the width follows the font's size only nearly)
            room = self._screen_rect.width() - 2 * self._edge_margin()
            width = self.sizeHint().width()
            if width <= room or self._scale <= usual:
                return
            self._set_scale(max(usual, self._scale * room / width * 0.99))
            self._apply_font()

    def _appear(self):
        self.show()
        self.raise_()
        self._tick_opacity()        # the box may be up already
        self._set_pace()
        self._level_timer.start()   # the pointer check of every state needs the tick, not only the wave's
        self.placed.emit()
