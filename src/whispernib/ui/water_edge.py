# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The water-like edge between the transcript box and the REC label (#192, variant E).

While the box is shown, REC's shared edge fades from the box's colour into REC's own. #93 made that
a straight fade; here the fade's boundary b(x, t) drifts along the edge like a water surface: the
mean of three slow sines with incommensurate wavelengths (tokens.WATER_*). Per column, with d the
distance from the shared edge,

    alpha(d) = 1 - smoothstep((d / (b + s)) ** p),     p = ln 2 / ln((b + s) / b)

so the box colour is whole on the edge itself (no seam against the box), half mixed at the
boundary, and REC's colour from `s` past it. All lengths are fractions of REC's height
(tokens.WATER_BAND_FRACTION, WATER_SWING_FRACTION, WATER_RUNON_FRACTION).

`WaterEdge.brush()` returns the label's brush for one instant `t`: a label-sized image in the
label's colour with the band drawn into it, built column by column from cached profiles (the
boundary is quantised to 1/8 device px, so a few hundred profiles cover every frame) and handed to
Qt as one block, turned a quarter by Qt: per frame the Python work is one multiply-add per column
and wave and one join, no per-pixel work (0.25 ms at 1x, 0.35 ms at 1.5x on the 489 x 82 label).
It owns no timer; RecIndicator decides when to ask for a frame (rec_indicator.water_animating).
"""
import math

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QBrush, QImage, QPainter, QTransform

from whisperwriter.ui.tokens import (
    WATER_BAND_FRACTION, WATER_PERIODS_S, WATER_PHASES, WATER_RUNON_FRACTION, WATER_SWING_FRACTION,
    WATER_WAVELENGTHS,
)

BOUNDARY_STEPS_PER_PX = 8       # the boundary is quantised to 1/8 device px for the profile cache


def smoothstep(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def alpha_at(d, boundary, run_on):
    """How much of the box's colour is left at distance `d` from the shared edge (1 on the edge,
    1/2 at `boundary`, 0 from `boundary + run_on`); all in the same unit."""
    end = boundary + run_on
    if d >= end:
        return 0.0
    power = math.log(2) / math.log(end / boundary)
    return 1.0 - smoothstep((d / end) ** power)


def wave(x_fraction, t):
    """The three summed sines at `x_fraction` (x over the label's width) and time `t` seconds,
    scaled to -1..1 (their mean)."""
    total = 0.0
    for wavelength, period, phase in zip(WATER_WAVELENGTHS, WATER_PERIODS_S, WATER_PHASES):
        total += math.sin(2 * math.pi * (x_fraction / wavelength - t / period) + phase)
    return total / len(WATER_WAVELENGTHS)


class Geometry:
    """The edge's lengths in device px for a label `height` logical px tall at `dpr`."""

    def __init__(self, height, dpr):
        self.band = max(1.0, round(WATER_BAND_FRACTION * height * dpr))
        self.half_swing = self.band * WATER_SWING_FRACTION / 2
        self.run_on = WATER_RUNON_FRACTION * height * dpr
        # rows the image has to cover: the lowest the fade can still be above REC's colour
        self.rows = math.ceil(self.band / 2 + self.half_swing + self.run_on) + 1

    def boundary(self, x_fraction, t):
        """b(x, t) in device px: the band's centre plus the wave."""
        return self.band / 2 + self.half_swing * wave(x_fraction, t)

    def key(self):
        return (self.band, self.run_on, self.rows)


def band_rect(width, height, dpr, edge):
    """The part of a `width` x `height` label (logical px, its own coordinates) the water edge can
    change on `edge` ('top' or 'bottom'): the rows the fade covers, never more than the label."""
    rows = min(height, math.ceil(Geometry(height, dpr).rows / dpr) + 1)
    return QRect(0, 0 if edge == 'top' else height - rows, width, rows)


class WaterEdge:
    """Builds the label's brush with the water-like edge at an instant. Holds only caches."""

    def __init__(self):
        self._geometry_key = None
        self._alphas = {}           # boundary step -> bytes of alpha 0..255, one per row
        self._colours = None
        self._table = None          # alpha 0..255 -> one premultiplied BGRA pixel
        self._pixels = {}           # boundary step -> list of pixels, for the current colours
        self._columns_key = None
        self._columns = None        # per wave: sin and cos of each column's phase at t = 0

    def _prepare(self, geometry, box, label):
        key = geometry.key()
        if key != self._geometry_key:
            self._geometry_key = key
            self._alphas = {}
            self._pixels = {}
            self._colours = None
        colours = (box.rgba(), label.rgba())
        if colours != self._colours:        # the label's colour moves during its morph
            self._colours = colours
            self._pixels = {}
            self._table = [self._pixel(box, label, a / 255) for a in range(256)]

    @staticmethod
    def _pixel(box, label, a):
        """One ARGB32_Premultiplied pixel (B, G, R, A in memory) of the mix `a` box + (1 - a) label."""
        alpha = box.alphaF() * a + label.alphaF() * (1 - a)
        red = box.redF() * box.alphaF() * a + label.redF() * label.alphaF() * (1 - a)
        green = box.greenF() * box.alphaF() * a + label.greenF() * label.alphaF() * (1 - a)
        blue = box.blueF() * box.alphaF() * a + label.blueF() * label.alphaF() * (1 - a)
        return bytes((round(blue * 255), round(green * 255), round(red * 255), round(alpha * 255)))

    def _profile(self, step, geometry):
        pixels = self._pixels.get(step)
        if pixels is None:
            alphas = self._alphas.get(step)
            if alphas is None:
                boundary = step / BOUNDARY_STEPS_PER_PX
                alphas = bytes(round(255 * alpha_at(i + 0.5, boundary, geometry.run_on))
                               for i in range(geometry.rows))
                self._alphas[step] = alphas
            table = self._table
            pixels = self._pixels[step] = b''.join([table[a] for a in alphas])
        return pixels

    def _boundary_steps(self, t, width, w_dev, dpr, geometry):
        """b(x, t) of every device column, as a whole number of 1/8 px. The sines are of x only
        once per label size: sin(a - w t) = sin a cos(w t) - cos a sin(w t), so a frame costs
        multiplications, not sin() calls (the same value as `wave()`)."""
        key = (w_dev, width, dpr)
        if key != self._columns_key:
            assert len(WATER_WAVELENGTHS) == len(WATER_PERIODS_S) == len(WATER_PHASES) == 3
            self._columns_key = key
            columns = [[(x + 0.5) / dpr / width for x in range(w_dev)]] * len(WATER_WAVELENGTHS)
            self._columns = [
                ([math.sin(2 * math.pi * f / wavelength + phase) for f in fractions],
                 [math.cos(2 * math.pi * f / wavelength + phase) for f in fractions])
                for fractions, wavelength, phase in zip(columns, WATER_WAVELENGTHS, WATER_PHASES)]
        # the three waves in one pass over the columns (a pass per wave costs half as much again)
        (s1, c1), (s2, c2), (s3, c3) = self._columns
        k1, k2, k3 = (2 * math.pi * t / period for period in WATER_PERIODS_S)
        cos1, sin1, cos2, sin2, cos3, sin3 = (math.cos(k1), math.sin(k1), math.cos(k2), math.sin(k2),
                                              math.cos(k3), math.sin(k3))
        centre = geometry.band / 2 * BOUNDARY_STEPS_PER_PX
        scale = geometry.half_swing * BOUNDARY_STEPS_PER_PX / len(WATER_WAVELENGTHS)
        return [round(centre + scale * (a1 * cos1 - b1 * sin1 + a2 * cos2 - b2 * sin2
                                        + a3 * cos3 - b3 * sin3))
                for a1, b1, a2, b2, a3, b3 in zip(s1, c1, s2, c2, s3, c3)]

    def band_image(self, t, width, height, dpr, edge, box, label):
        """The band alone: a QImage `width` x (rows the fade needs) device px, row 0 on the shared
        edge for 'top' and the last row on it for 'bottom'."""
        geometry = Geometry(height, dpr)
        self._prepare(geometry, box, label)
        w_dev = round(width * dpr)
        rows = min(geometry.rows, round(height * dpr))
        known = self._pixels            # a profile is built the first time its boundary is asked for
        profiles = [known.get(step) or self._profile(step, geometry)
                    for step in self._boundary_steps(t, width, w_dev, dpr, geometry)]
        if rows < geometry.rows:        # a label shorter than the fade: only what fits
            profiles = [profile[:rows * 4] for profile in profiles]
        # The profiles are columns, an image is rows: build the image on its side (one column of
        # the band = one row of the image, a single join) and turn it a quarter, which Qt does
        # without resampling. Turned -90 degrees the first pixel of a profile is the bottom one.
        data = b''.join(profiles)
        side = QImage(data, rows, w_dev, rows * 4, QImage.Format_ARGB32_Premultiplied)
        turned = side.transformed(QTransform().rotate(-90))
        return turned if edge == 'bottom' else turned.flipped(Qt.Vertical)

    def brush(self, t, width, height, dpr, edge, box, label):
        """The label's brush at time `t`: `label`'s colour, with the water edge on `edge`."""
        band = self.band_image(t, width, height, dpr, edge, box, label)
        w_dev, h_dev = round(width * dpr), round(height * dpr)
        full = QImage(w_dev, h_dev, QImage.Format_ARGB32_Premultiplied)
        full.setDevicePixelRatio(1)
        full.fill(label)
        painter = QPainter(full)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(0, 0 if edge == 'top' else h_dev - band.height(), band)
        painter.end()
        full.setDevicePixelRatio(dpr)
        return QBrush(full)
