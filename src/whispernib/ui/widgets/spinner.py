# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The spinner the transcript box draws after its last character while a segment is recognised (#108).

A spinner is a painter: `paint(painter, rect, phase)` draws one frame into the square `rect`, `phase`
being how far through its turn it is (0..1, already eased by `ease()`), and `period_ms` is how long
one cycle takes. The box owns the clock and the timer; a painter owns only how a frame looks and how
its cycle is paced, so the look can be replaced without touching the box's layout or timing.

`NibSpinnerPainter` (the maintainer's choice, 2026-12-14) is the app logo's glyph, microphone and
pen nib, letterpressed exactly as the REC label's Transcribing logo is (`icons.letterpress_image`):
`ENGRAVE_INK` over the box's fill, a white highlight below the strokes that fades where it has room
(from a screen scale of 1.5 on, two device px), composited in device pixels by `icons.engraved_glyph_image`. Not the progress groove (#108). The nib makes the
status page logo's turn (`icons._paint_nib_turn`, `LOGO_SPIN_MS`, `EASE_IN_OUT`) while the
microphone stays, then rests `LOGO_SPIN_PAUSE_MS` before the next turn.
"""
from PySide6.QtGui import QColor

from whisperwriter import icons
from whisperwriter.ui import motion
from whisperwriter.ui.tokens import (
    BUTTON_TEXT_INVERTED, EASE_IN_OUT, ENGRAVE_INK, LABEL_BACKGROUND, LOGO_SPIN_MS,
    LOGO_SPIN_PAUSE_MS,
)
from whisperwriter.ui.widgets.colour import qcolor


class SpinnerPainter:
    """What the box needs of a spinner. Subclasses set `period_ms` and implement `paint`."""

    period_ms = 1000

    def ease(self, fraction):
        """The phase for `fraction` (0..1) of the cycle: `linear` unless a painter says otherwise."""
        return fraction

    def paint(self, painter, rect, phase):
        raise NotImplementedError


def over(foreground_css, background_css):
    """The opaque colour of a translucent foreground token laid over an opaque background token."""
    fg, bg = qcolor(foreground_css), qcolor(background_css)
    a = fg.alphaF()
    return QColor(*(round(f * a + b * (1 - a)) for f, b in
                    ((fg.red(), bg.red()), (fg.green(), bg.green()), (fg.blue(), bg.blue()))))


class NibSpinnerPainter(SpinnerPainter):
    """The logo glyph engraved into the box, its nib turning (see the module docstring)."""

    period_ms = LOGO_SPIN_MS + LOGO_SPIN_PAUSE_MS

    def __init__(self, ink=None):
        # the Transcribing logo's engraving colour, opaque, over the label colour; the highlight is white
        self.ink = over(ENGRAVE_INK, LABEL_BACKGROUND) if ink is None else QColor(ink)
        self.highlight = qcolor(BUTTON_TEXT_INVERTED)
        self._curve = motion.cubic_bezier_curve(*EASE_IN_OUT)
        self._rest = {}         # (physical px, offset) -> the image at rest (drawn on every pause frame)

    def ease(self, fraction):
        """The nib's turn as a fraction 0..1 of a full turn: `EASE_IN_OUT` over the first
        LOGO_SPIN_MS of the cycle, then 0 (at rest) for the pause."""
        elapsed = fraction * self.period_ms
        if elapsed >= LOGO_SPIN_MS:
            return 0.0
        return self._curve.valueForProgress(elapsed / LOGO_SPIN_MS)

    def image(self, physical, offset, phase):
        """The frame as device pixels, its highlight `offset` px below the ink;
        the resting one is kept."""
        angle = 360.0 * phase
        key = (physical, offset)
        if angle % 360.0 == 0.0:
            if key not in self._rest:
                self._rest[key] = self._draw(physical, offset, 0.0)
            return self._rest[key]
        return self._draw(physical, offset, angle)

    def _draw(self, physical, offset, angle):
        return icons.engraved_glyph_image(physical, offset, angle, self.ink, self.highlight)

    def paint(self, painter, rect, phase):
        dpr = painter.device().devicePixelRatioF()
        physical = max(1, round(rect.height() * dpr))
        image = self.image(physical, max(1, round(dpr)), phase)
        image.setDevicePixelRatio(dpr)
        painter.drawImage(rect.topLeft(), image)
