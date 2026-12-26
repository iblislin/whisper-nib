# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The round status label (#255): a disc with the logo in the middle, and what moves in and around it.

`RoundFace` only draws and keeps what is drawn: the ripples on their way and where the waveform's
write position is. `RecIndicator` owns the window, the states, the colours, the levels and the one
repaint timer; it pushes levels in, asks `tick()` which part of the window has changed, and calls
`paint()`.

While recording the disc shows the voice in one or both of two ways:

- the waveform runs around the logo: a write position goes round like a second hand (one turn is
  the level buffer, 3 s), the bars it leaves behind grow outward only and fade with their age;
- ripples leave the disc (`voice_ripples.py`): each starts at a stressed syllable. They are drawn
  outside the disc only, so the disc itself does not have to be painted again for them.

When neither can be shown, a LEVEL RING takes their place, a white circle around the logo that is
thicker the louder the voice: with ripples alone and no compositor (a masked window cannot fade to
nothing), or with both parts switched off. A label that shows nothing of the voice would look the
same with a dead microphone.

While transcribing, the ring around the logo is the progress: a groove carved into the disc like the
bar label's (#297, widgets/groove.py), grey where it is empty, coloured where it is filled. A take with
no progress to show (up to one Whisper window, or none reported yet) has a quarter arc that turns in
the groove: an empty track alone would read as 0 % for ever. An error and a notice have the whole
groove, and the logo, in their colour.

Less motion asked for: no ripples, no turning arc (the plain full track) and no turning waveform;
the level ring stands still and only changes between LEVEL_STEPS thicknesses, at most twice a second.

Lengths are shares of the disc's radius or diameter, from the maintainer's draft.
"""
import math
import random
from collections import namedtuple

from PySide6.QtCore import QLineF, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap, QRegion, QTransform

from whisperwriter import icons
from whisperwriter.ui.label_place import spot, text_on_left
from whisperwriter.ui.label_style import evened_bands
from whisperwriter.ui.voice_ripples import (
    MIN_GAP_S, Ripple, RippleTrigger, irregularity_of, reach,
)
from whisperwriter.ui.theme import (
    BUTTON_TEXT_INVERTED, PROGRESS_GROOVE_FLOOR, PROGRESS_GROOVE_RIM, PROGRESS_GROOVE_WALL, RED,
)
from whisperwriter.ui.widgets import groove
from whisperwriter.ui.widgets.colour import qcolor

DIAMETER_EM = 10                # of the base font: 170 px on the reference screen
LOGO_HEIGHT = 0.62              # shares of the diameter: the logo alone ...
LOGO_HEIGHT_IN_RING = 0.47      # ... and with something drawn around it
WAVE_BASE = 0.63                # shares of the radius: where the bars stand ...
WAVE_HEIGHT = 0.31              # ... and how far the tallest one reaches
WAVE_QUIET = 0.07               # a level below this has no bar
WAVE_PEN = 0.0125               # share of the diameter
WAVE_FRESH = 5                  # the newest bars are fully white, the oldest has WAVE_OLDEST left
WAVE_OLDEST = 0.2
SPECTRUM_PEN = 0.026            # share of the diameter
SPECTRUM_LEAST = 0.02           # a silent band's height: the ring is there before the first word
RING_RADIUS = 0.77             # the progress ring, and its width as a share of the diameter
RING_PEN = 0.05
ARC_SHARE = 0.25                # of the circle: the turning arc of a take with no progress
LEVEL_BASE = 0.73               # the level ring's inner edge; its width in shares of the radius
LEVEL_THIN, LEVEL_THICK = 0.03, 0.21
LEVEL_STEPS = 4
LEVEL_HOLD_S = 0.5
RIPPLE_FILL, RIPPLE_EDGE = 0.34, 0.75       # opacity at full strength
RIPPLE_PEN = 0.03               # share of the radius
RIPPLE_DIP = 0.9                # the waves of a new ripple dip under the disc's edge, never deeper
WHITE = BUTTON_TEXT_INVERTED


class RoundFace:
    def __init__(self, clock, rng=random):
        self._clock = clock
        self._rng = rng
        self.trigger = RippleTrigger()      # kept from take to take: it learns the voice
        self.style = None
        self.outward = False                # ripples are drawn
        self.still = False                  # less motion asked for
        self.ripples = []
        self._heard = 0                     # levels of this take: where the write position is
        self._dirty = False                 # levels came in since the last tick
        self._drawn_reach = 0.0             # how far the ripples of the last paint reached
        self._level = 0.0                   # what the level ring shows, 0..1
        self._loudest = 0.0                 # ... and what it will show at the next step
        self._stepped_at = None
        self._disc = None                   # (key, pixmap) of the disc and its logo
        self._raised = None                 # (key, pixmaps) of the raised logo and of the engraved
        self._engraved = None               # one: both kept from take to take
        self._take_logo = LOGO_HEIGHT_IN_RING       # the logo's height in the take on screen
        self._tones = None                  # (key, colours) of what is carved
        self._rings, self._rings_size = {}, None    # the carved rings by colour, all of one size
        self._turn = {}                     # bars -> their directions
        self._spectrum = None               # (what they were made from, the bars' lines)

    def configure(self, style, still, compositor, going=False):
        """What the label about to be shown is made of. `going`: the recording on screen fades into it, so
        its ripples stay."""
        self.style = style
        self.still = still
        self.outward = style.ripples and compositor and not still
        if not going:
            self.ripples = []

    def start_take(self):
        self.trigger.start_take()
        self._heard = 0
        self._take_logo = self._recording_logo()
        self._level = self._loudest = 0.0
        self._stepped_at = None
        self.ripples = []

    def shows_wave(self):
        return self.style.wave and not self.still

    def rippling(self):
        """Whether a ripple is on its way: its front moves by the clock, not with the levels (#407)."""
        return self.outward and bool(self.ripples)

    def shows_level_ring(self):
        return not self.shows_wave() and not self.outward

    def _recording_logo(self):
        """The logo's height while recording: larger with nothing drawn around it."""
        alone = not self.shows_wave() and not self.shows_level_ring()
        return LOGO_HEIGHT if alone else LOGO_HEIGHT_IN_RING

    def reach(self):
        """How much room the label needs around its centre, in disc radii."""
        if not self.outward:
            return 1.0
        return reach(self.style.irregularity) + RIPPLE_PEN / 2

    # -- the voice -----------------------------------------------------------------------------

    def push(self, height):
        """One level, as high as its bar is drawn (0..1)."""
        self._heard += 1
        self._dirty = self._dirty or not self.style.spectrum
        self._loudest = max(self._loudest, min(1.0, self.trigger.loudness(height)))
        start = self.trigger.push(height)
        if start is None or not self.outward:
            return
        now = self._clock()
        # levels that waited while the interface was busy arrive together: one ripple is enough
        if self.ripples and now - self.ripples[-1].born < MIN_GAP_S / 2:
            return
        irregularity = irregularity_of(start.loudness, self.style.irregularity,
                                       self.style.follows_voice)
        self.ripples.append(Ripple(start, irregularity, now, self._rng))

    def bands_moved(self):
        """The bars of the spectrum have new heights (RecIndicator.push_bands)."""
        self._dirty = True

    def ring_region(self, centre, radius):
        """All that a turn of the arc can change (a QRegion): the band the ring lies in."""
        outer = (RING_RADIUS + RING_PEN) * radius + 2
        inner = (RING_RADIUS - RING_PEN) * radius / math.sqrt(2) - 2
        return QRegion(_square(centre, outer)) - QRegion(_square(centre, inner))

    def tick(self, centre, radius):
        """One frame of the repaint timer: the part of the window that looks different now (a
        QRegion, empty for none)."""
        now = self._clock()
        self.ripples = [r for r in self.ripples if r.progress(now) < 1.0]
        changed = QRegion()
        if self.ripples or self._drawn_reach:
            far = max([self._drawn_reach] + [self._reach_of(r, now) for r in self.ripples])
            # the ripples lie outside the disc (but for RIPPLE_DIP): leave out the square inside
            changed = QRegion(_square(centre, far * radius + 2)) - QRegion(
                _square(centre, RIPPLE_DIP * radius / math.sqrt(2) - 2))
            if not self.ripples:
                self._drawn_reach = 0.0
        if self.shows_wave():
            if self._dirty:
                changed += QRegion(_square(centre, radius)) - QRegion(
                    _square(centre, radius * WAVE_BASE / math.sqrt(2) - 2))
        elif self.shows_level_ring() and self._step_level(now):
            changed += QRegion(_square(centre, radius))
        self._dirty = False
        return changed

    @staticmethod
    def _reach_of(ripple, now):
        waves = sum(z for _n, _p, _s, z in ripple.waves)
        return ripple.radius(now) * (1 + 0.1 * ripple.irregularity * waves) + RIPPLE_PEN / 2

    def _step_level(self, now):
        """Move the level ring; whether it looks different."""
        if self.still:
            if self._stepped_at is not None and now - self._stepped_at < LEVEL_HOLD_S:
                return False
            self._stepped_at = now
            level = math.ceil(self._loudest * LEVEL_STEPS - 0.5) / LEVEL_STEPS
        else:
            level = max(self._loudest, self._level * 0.8)       # up at once, down slowly
            level = 0.0 if level < 0.01 else level
        self._loudest = 0.0
        if level == self._level:
            return False
        self._level = level
        return True

    # -- painting ------------------------------------------------------------------------------

    def paint(self, painter, centre, radius, fill, settled=None, carved=1.0, shown=(), bands=(),
              progress=None, turn=None, accent=None):
        """The label around `centre`. `fill`: the disc's colour (with its opacity). `carved`: how far the
        label has gone from recording (0.0) to what follows (1.0), and `settled` the colour the disc has
        then. Of the recording, going with it: the logo that stands out of the disc, the ripples, and
        `shown`, the bars' heights, oldest first, or for a style with a spectrum `bands`, the heights of
        its bands from low to high. Of what follows, coming with it: the logo and the ring, both carved
        into the disc. The ring is the track of the progress with `progress` 0..1 of it filled, or with
        `turn` (0..1, how far round) the turning arc in it; with `accent` (an error, a notice) ring and
        logo are of that colour."""
        dpr = painter.device().devicePixelRatioF()
        painter.setRenderHint(QPainter.Antialiasing)
        voice = bool(shown) and carved < 1.0
        opacity = painter.opacity()
        if voice and self.outward:
            painter.setOpacity(opacity * (1.0 - carved))
            self._paint_ripples(painter, centre, radius)
            painter.setOpacity(opacity)
        tones = self._tones_of(settled or fill, accent)
        disc = self._disc_pixmap(radius, dpr, fill, carved, tones)
        half = disc.width() / dpr / 2
        painter.drawPixmap(QPointF(centre.x() - half, centre.y() - half), disc)
        if voice:
            painter.setOpacity(opacity * (1.0 - carved))
            self._paint_voice(painter, centre, radius, shown, bands)
        if carved > 0.0:
            painter.setOpacity(opacity * carved)
            if carved < 1.0:            # (then it is in the disc's picture)
                self._paint_groove(painter, centre, radius, dpr, tones)
            if accent is None:
                self._paint_filled(painter, centre, radius, dpr, progress, turn)
        painter.setOpacity(opacity)

    def _tones_of(self, disc, accent):
        """(floor, shadow) of what is carved into the disc."""
        key = (disc.rgb(), accent.rgb() if accent is not None else None)
        if self._tones is None or self._tones[0] != key:
            self._tones = (key, icons.round_engraved_tones(QColor(disc.rgb())) if accent is None
                           else icons.groove_tones(accent))
        return self._tones[1]

    def _paint_voice(self, painter, centre, radius, shown, bands):
        if self.shows_wave() and self.style.spectrum:
            self._paint_spectrum(painter, centre, radius, bands)
        elif self.shows_wave():
            self._paint_wave(painter, centre, radius, shown)
        elif self.shows_level_ring():
            width = radius * (LEVEL_THIN + (LEVEL_THICK - LEVEL_THIN) * self._level)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(qcolor(WHITE), width))
            r = radius * LEVEL_BASE + width / 2
            painter.drawEllipse(centre, r, r)

    def _paint_ripples(self, painter, centre, radius):
        now = self._clock()
        self._drawn_reach = 0.0
        painter.save()
        painter.translate(centre)
        for ripple in self.ripples:
            fade = ripple.fade(now)
            if fade <= 0.0:
                continue
            self._drawn_reach = max(self._drawn_reach, self._reach_of(ripple, now))
            path = QPainterPath()           # filled between the disc and the front (odd-even)
            xs, ys = ripple.outline(now, radius)
            if xs:
                path.moveTo(xs[0], ys[0])       # (as addPolygon does it, without 72 QPointF)
                for x, y in zip(xs[1:], ys[1:]):
                    path.lineTo(x, y)
                path.closeSubpath()
            else:
                r = ripple.radius(now) * radius
                path.addEllipse(QPointF(0, 0), r, r)
            edge = qcolor(WHITE)
            edge.setAlphaF(RIPPLE_EDGE * fade)
            colour = qcolor(RED)
            colour.setAlphaF(RIPPLE_FILL * fade)
            filled = QPainterPath(path)
            filled.addEllipse(QPointF(0, 0), radius - 1, radius - 1)
            painter.fillPath(filled, QBrush(colour))
            painter.strokePath(path, QPen(edge, RIPPLE_PEN * radius))
        painter.restore()

    def _paint_wave(self, painter, centre, radius, shown):
        count = len(shown)
        directions = self._directions(count)
        base, tall = WAVE_BASE * radius, WAVE_HEIGHT * radius
        head = self._heard % count
        pen = QPen(qcolor(WHITE), max(1.0, WAVE_PEN * 2 * radius))
        pen.setCapStyle(Qt.RoundCap)
        colour = qcolor(WHITE)
        for age in range(count):
            height = tall * (min(1.0, shown[-1 - age]) - WAVE_QUIET)
            if height <= 0.008 * radius:
                continue
            colour.setAlphaF(1.0 if age < WAVE_FRESH else 1.0 - age / count * (1 - WAVE_OLDEST))
            pen.setColor(colour)
            painter.setPen(pen)
            dx, dy = directions[(head - age) % count]
            painter.drawLine(self._bar(pen.widthF(), centre, dx, dy, base, base + height))

    def _paint_spectrum(self, painter, centre, radius, bands):
        """One bar per band on each side, low sounds at the top, high ones at the bottom, each
        lifted by the same fixed curve (label_style.evened_bands)."""
        width = max(2.0, SPECTRUM_PEN * 2 * radius)
        pen = QPen(qcolor(WHITE), width)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        # A ripple is drawn at the screen's pace, the bands change about 30 times a second: the lines are
        # kept in between (#407).
        key = (tuple(bands), centre.x(), centre.y(), radius)
        if self._spectrum is None or self._spectrum[0] != key:
            base, tall = WAVE_BASE * radius, WAVE_HEIGHT * radius
            lines = []
            for i, height in enumerate(evened_bands(bands)):
                angle = math.pi * (i + 0.5) / len(bands)
                far = base + tall * max(SPECTRUM_LEAST, height)
                for side in (1, -1):
                    dx, dy = side * math.sin(angle), -math.cos(angle)
                    lines.append(self._bar(width, centre, dx, dy, base, far))
            self._spectrum = (key, lines)
        painter.drawLines(self._spectrum[1])

    @staticmethod
    def _bar(width, centre, dx, dy, base, far):
        """One bar from `base` to `far` along (dx, dy), as the line of a pen `width` wide, its ends round as
        those of the rectangular label's bars (rec_indicator._paint_bands). The pen's round caps lie inside
        that length; a bar shorter than it is wide is a dot."""
        half = width / 2
        near, far = base + half, max(base + half + 0.01, far - half)    # (a line of no length may draw nothing)
        return QLineF(centre.x() + dx * near, centre.y() + dy * near,
                      centre.x() + dx * far, centre.y() + dy * far)

    def _directions(self, count):
        """The unit vectors of `count` places around the circle, from 12 o'clock, clockwise."""
        if count not in self._turn:
            self._turn[count] = [(math.sin(2 * math.pi * i / count), -math.cos(2 * math.pi * i / count))
                                 for i in range(count)]
        return self._turn[count]

    def _paint_groove(self, painter, centre, radius, dpr, tones):
        """The carved ring, in the logo's `tones`: the empty track, or an error's or a notice's ring."""
        ring = self._ring_pixmap(radius, dpr, *tones)
        half = ring.width() / dpr / 2
        painter.drawPixmap(QRectF(centre.x() - half, centre.y() - half, 2 * half, 2 * half), ring,
                           QRectF(ring.rect()))

    def _paint_filled(self, painter, centre, radius, dpr, progress, turn):
        """The part of the track that is filled, or the turning arc: the whole ring carved in the colours
        of the progress, a kept picture, seen through an arc with round ends."""
        start, share = (0.0, progress or 0.0) if turn is None else (turn, ARC_SHARE)
        if share <= 0.0:
            return
        ring = self._ring_pixmap(radius, dpr, PROGRESS_GROOVE_FLOOR, PROGRESS_GROOVE_WALL)
        half = ring.width() / dpr / 2
        filled = QBrush(ring)
        filled.setTransform(QTransform(1 / dpr, 0, 0, 1 / dpr, centre.x() - half, centre.y() - half))
        r = RING_RADIUS * radius
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(filled, RING_PEN * 2 * radius, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r),
                        90 * 16 - round(360 * 16 * start), -round(360 * 16 * share))

    def _ring_pixmap(self, radius, dpr, floor, wall):
        """The whole ring carved in one colour, in device pixels. Kept, one for each colour, for the size
        on screen."""
        if self._rings_size != (radius, dpr):
            self._rings, self._rings_size = {}, (radius, dpr)
        key = QColor(floor).rgba()
        if key not in self._rings:
            self._rings[key] = QPixmap.fromImage(groove.ring_groove_image(
                round(2 * (math.ceil(radius) + 1) * dpr), RING_RADIUS * radius * dpr,
                RING_PEN * 2 * radius * dpr, floor, wall, PROGRESS_GROOVE_RIM))
        return self._rings[key]

    def _disc_pixmap(self, radius, dpr, fill, carved, tones):
        """The disc with the logo in it, and the carved ring once all is carved: the same picture in
        nearly every frame, so it is kept."""
        carving = 'raised' if carved <= 0.0 else 'engraved' if carved >= 1.0 else carved
        key = (radius, dpr, fill.rgba(), self._take_logo, tones[0].rgba(), carving)
        if self._disc is None or self._disc[0] != key:
            if carving == 'raised':
                pixmap = self._disc_with(self._raised_logo(radius, dpr, self._take_logo), radius, dpr, fill)
            elif carving == 'engraved':
                pixmap = self._disc_with(self._engraved_logo(radius, dpr, tones), radius, dpr, fill)
                middle = pixmap.width() / dpr / 2
                painter = QPainter(pixmap)
                self._paint_groove(painter, QPointF(middle, middle), radius, dpr, tones)
                painter.end()
            else:
                pixmap = self._half_carved(radius, dpr, fill, carved, tones)
            self._disc = (key, pixmap)
        return self._disc[1]

    def _half_carved(self, radius, dpr, fill, carved, tones):
        """The disc on the way from the raised logo to the engraved one: a mix of the two pictures,
        both logos at the size in between, so that their lines lie on each other. Only kept pictures
        are scaled and mixed; nothing is drawn anew."""
        logo = self._take_logo
        size = logo + (LOGO_HEIGHT_IN_RING - logo) * carved
        pixmap = self._disc_with(self._raised_logo(radius, dpr, logo), radius, dpr, fill, size / logo)
        engraved = self._disc_with(self._engraved_logo(radius, dpr, tones), radius, dpr, fill,
                                   size / LOGO_HEIGHT_IN_RING)
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode_Source)     # with an opacity: a true mix, so
        painter.setOpacity(carved)                                      # the disc keeps its own alpha
        painter.drawPixmap(0, 0, engraved)
        painter.end()
        return pixmap

    @staticmethod
    def _disc_with(pictures, radius, dpr, fill, scale=1.0):
        """The disc with the logo's `pictures` in its middle, one over the other, `scale` times their
        size. The first of two is the raised logo's shadow."""
        half = math.ceil(radius) + 1
        pixmap = QPixmap(round(2 * half * dpr), round(2 * half * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        middle = pixmap.width() / dpr / 2
        painter.drawEllipse(QPointF(middle, middle), radius, radius)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, scale != 1.0)
        for glyph in pictures:
            width, height = glyph.width() / dpr, glyph.height() / dpr
            left = round((middle - width / 2) * dpr) / dpr
            top = round((middle - height / 2) * dpr) / dpr
            # the raised logo's shadow lies on the disc only and leaves its opacity alone
            painter.setCompositionMode(QPainter.CompositionMode_SourceAtop
                                       if len(pictures) > 1 and glyph is pictures[0]
                                       else QPainter.CompositionMode_SourceOver)
            if scale == 1.0:
                painter.drawPixmap(QPointF(left, top), glyph)
            else:       # about the glyph's own middle, where it is at its full size
                painter.drawPixmap(QRectF(left + width * (1 - scale) / 2, top + height * (1 - scale) / 2,
                                          width * scale, height * scale), glyph, QRectF(glyph.rect()))
        painter.end()
        return pixmap

    def _engraved_logo(self, radius, dpr, tones):
        """The engraved logo's picture, kept like the raised one's."""
        key = (radius, dpr, tones[0].rgb())
        if self._engraved is None or self._engraved[0] != key:
            self._engraved = (key, [icons.round_engraved_logo_pixmap(
                LOGO_HEIGHT_IN_RING * 2 * radius, dpr, tones, icons.ROUND_ENGRAVED_RIM * 2 * radius)])
        return self._engraved[1]

    def _raised_logo(self, radius, dpr, logo):
        """The raised logo's pictures. They take some ms to build and do not depend on the disc's
        colour, so they outlive the disc's picture: one build for all the takes on a screen."""
        key = (radius, dpr, logo)
        if self._raised is None or self._raised[0] != key:
            self._raised = (key, icons.round_raised_logo_pixmaps(logo * 2 * radius, dpr, 2 * radius))
        return self._raised[1]


Layout = namedtuple('Layout', 'window centre canvas text')


def centre_of(place, screen, margin, radius, reach):
    """Where the disc's centre goes on `screen` (its available area) for `place`
    (label_place.Place): the middle of a square that reaches `margin` beyond the disc, or as far
    as its ripples need, so that nothing is cut off at any place."""
    inset = inset_of(margin, radius, reach)
    return spot(screen, 0, place, QSize(2 * inset, 2 * inset)) + QPoint(inset, inset)


def inset_of(margin, radius, reach):
    """Half the side of that square."""
    return max(margin + math.ceil(radius), _canvas_half(radius, reach))


def text_room(place, screen, margin, centre, radius, gap):
    """How wide a notice beside the disc may be: on the side with more room."""
    edge = centre.x() + math.ceil(radius) + gap
    if not text_on_left(place):
        return screen.left() + screen.width() - margin - edge
    return 2 * centre.x() - edge - screen.left() - margin


def lay_out(place, screen, centre, radius, reach, gap, text_size=None):
    """Global rectangles: the window, the disc's centre, the square the disc and its ripples live in
    (the same in every state, so nothing beside it moves), and the notice or None."""
    half = _canvas_half(radius, reach)
    canvas = QRect(centre.x() - half, centre.y() - half, 2 * half, 2 * half)
    if text_size is None:
        return Layout(canvas, centre, canvas, None)
    width, height = text_size.width(), text_size.height()
    away = math.ceil(radius) + gap
    left = centre.x() - away - width if text_on_left(place) else centre.x() + away
    top = centre.y() - height // 2
    top = max(screen.top(), min(top, screen.top() + screen.height() - height))
    text = QRect(left, top, width, height)
    return Layout(canvas.united(text), centre, canvas, text)


def _canvas_half(radius, reach):
    return math.ceil(radius * reach) + 1


def _square(centre, half):
    """The whole pixels of a square around `centre` (none for a negative half side)."""
    if half <= 0:
        return QRect()
    left, top = math.floor(centre.x() - half), math.floor(centre.y() - half)
    return QRect(left, top, math.ceil(centre.x() + half) - left, math.ceil(centre.y() + half) - top)

