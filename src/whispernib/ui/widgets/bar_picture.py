# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`BarPicture`: the bars of `waveform.paint_peak_bars` as one picture, for a wave as wide as a page
that is painted 30 times a second for hours (#544).

The bars stand still and only their heights change. So what each column of pixels has of its bar is
computed once, and a frame is a few numpy steps over all the pixels. A page wide has 230 bars and more: one
drawRoundedRect each took 10 % of a processor core at 60 frames a second.
"""
import numpy as np
from PySide6.QtGui import QImage


class BarPicture:
    """`width`, `height`, `bar`, `gap`: device px, the first two whole. The newest bar ends at the right edge."""

    def __init__(self, width, height, bar, gap, color):
        self.shape = width, height, bar, gap, color.rgba()
        self.count = max(0, int((width + gap) / (bar + gap) + 1e-6))
        radius = bar / 2
        self._least = radius            # half the height of a bar without sound: a dot
        self._row = np.abs(np.arange(height, dtype=np.float32) + 0.5 - height / 2)[:, None]
        # A column can touch two bars where the gap is less than a pixel. For each of the two: the bar's
        # number, the share of the column that it covers, and how much lower its round end is there.
        column = np.arange(width)
        first = width - self.count * (bar + gap) + gap          # where the oldest bar begins
        touched = np.floor((column - first) / (bar + gap)).astype(int)
        self._layers = []
        for number in (touched, touched + 1):
            begin = first + number * (bar + gap)
            left, right = np.maximum(column, begin), np.minimum(column + 1, begin + bar)
            share = np.where((number >= 0) & (number < self.count), np.clip(right - left, 0, 1), 0)
            aside = np.clip(np.abs((left + right) / 2 - begin - radius), 0, radius)
            columns = np.flatnonzero(share > 0)
            lower = radius - np.sqrt(radius ** 2 - aside ** 2)
            self._layers.append((columns, number[columns], share[columns].astype(np.float32),
                                 lower[columns].astype(np.float32)))
        parts = [color.blue(), color.green(), color.red(), 255]     # ARGB32, premultiplied, as bytes
        strength = np.arange(256)[:, None] * color.alpha() / 255
        self._ink = np.rint(strength * parts / 255).astype(np.uint8).view(np.uint32).ravel()

    def image(self, heights):
        """The QImage of `heights` (0..1), one for each of the `count` bars, oldest first."""
        width, height = self.shape[:2]
        half = np.maximum(np.clip(np.asarray(heights, np.float32), 0, 1) * (height / 2), self._least)
        cover = np.zeros((height, width), np.float32)
        for columns, number, share, lower in self._layers:
            cover[:, columns] += np.clip(half[number] - lower + 0.5 - self._row, 0, 1) * share
        pixels = self._ink[np.minimum(cover * 255 + 0.5, 255).astype(np.uint8)]
        # (a copy: the picture must not outlive the memory of the array)
        return QImage(pixels.tobytes(), width, height, width * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
