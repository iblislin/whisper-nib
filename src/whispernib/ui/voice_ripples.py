# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
When a ripple leaves the round status label, and what its front looks like (#255). No Qt here:
numbers in, numbers out.

`RippleTrigger` listens to the level meter, one value per 30 ms audio block, and answers with a
`Start` when a ripple begins. A ripple begins at a STRESSED PEAK: a local maximum of the smoothed
loudness that

- rises clearly above the last minimum (its prominence),
- is at least STRESS_SHARE of the running mean of the peaks, so it follows a quiet voice too,
- comes at least MIN_GAP_S after the last one.

In silence a weak one starts every CALM_S: the recording still runs.

Everything is relative to `usual`, the height the syllables of THIS speaker at THIS microphone
usually have. It adapts slowly, is kept from one take to the next, and learns only from peaks that
stand out of the background noise, so a noisy room does not count as a voice and one shout does not
make the next words quiet. The levels are the ones the bars are drawn with (the square root of the
block's peak), so a ripple starts together with the tall bar.

Time is counted in levels, not read from a clock: the result is the same however the levels are
bunched when the interface was busy.

`Ripple` is one of them on its way: `front()` gives its outline as a share of the disc's radius. The
outline is a circle with three sines on it (3, 5 and 8 periods), each with its own phase, speed and
direction, so no two ripples look alike or move together.
"""
import math
import random
from collections import namedtuple

import numpy as np

LEVEL_S = 0.03                  # one level per audio block (result_thread.FRAME_MS)
MIN_GAP_S = 0.36
CALM_S = 2.5
# The numbers of the maintainer's draft, made for a voice whose smoothed syllables are USUAL high.
# RISE and FLOOR are a little lower than there: the draft had no other guard against noise.
USUAL = 0.41
SMOOTHING = 0.55                # share of the newest level in the smoothed loudness
RISE = 0.07                     # least rise above the last minimum, at USUAL
FLOOR = 0.09                    # least height, at USUAL
STRESS_SHARE = 0.9
MEAN_STEP = 0.12                # how fast the mean of the peaks follows

LEARN_STEP = 0.03               # how fast `usual` follows: about ten seconds of speech
LEARN_FIRST = 4                 # the start value counts as this many syllables, no more
LEARN_CAP = 1.6                 # a shout counts as this many times the usual height at most
NOISE_RATIO = 1.8               # a peak this far above the background is a voice (5 dB)
LEAST_DIP = 0.2                 # ... and this share of it above the dip before it is a syllable
QUIETEST = 0.05               # below this height (-52 dBFS) nothing is a voice
NOISE_UP = 0.004                # share by which the background estimate rises per level

Start = namedtuple('Start', 'loudness strength')

CALM_START = Start(0.0, 0.3)


class RippleTrigger:
    def __init__(self):
        self.usual = USUAL
        self._learnt = LEARN_FIRST
        self.start_take()

    def start_take(self):
        """A new recording: silence so far. What was learnt about the voice stays."""
        self._before, self._last, self._now = 0.0, 0.0, 0.0     # the smoothed loudness
        self._low = 0.0                         # the last minimum
        self._noise = None                      # the background's height
        self._mean = self.usual * 0.85          # the running mean of the peaks
        self._since = self._gap_levels()        # levels since the last ripple
        self._calm = 0                          # ... and since anything was shown

    @staticmethod
    def _gap_levels():
        return round(MIN_GAP_S / LEVEL_S)

    def loudness(self, height):
        """`height` as the draft's loudness: USUAL for this speaker's usual syllable, 0..1."""
        return min(1.0, max(0.0, height * USUAL / self.usual))

    def push(self, level):
        """The next level, 0..1. Returns the Start of a ripple, or None."""
        self._since += 1
        self._calm += 1
        self._before, self._last = self._last, self._now
        self._now += (level - self._now) * SMOOTHING
        self._low = min(self._low, self._now)
        self._follow_noise()
        start = None
        if self._last > self._before and self._last >= self._now:
            start = self._peak(self._last)
        if start is None and self._calm >= round(CALM_S / LEVEL_S):
            start = CALM_START
            self._calm = 0
        return start

    def _follow_noise(self):
        if self._noise is None or self._now < self._noise:
            self._noise = self._now
        else:
            self._noise += (self._now - self._noise) * NOISE_UP

    def _peak(self, height):
        rise = height - self._low
        voice = (height > QUIETEST and height > NOISE_RATIO * self._noise
                 and rise > LEAST_DIP * height)
        if not voice:
            return None
        stressed = height >= STRESS_SHARE * self._mean
        self._learn(height)
        self._mean += (height - self._mean) * MEAN_STEP
        scale = self.usual / USUAL
        if rise <= RISE * scale or height <= FLOOR * scale:
            return None
        self._low = self._now
        if not stressed or self._since < self._gap_levels():
            return None
        self._since = self._calm = 0
        loudness = self.loudness(height)
        return Start(loudness, min(1.0, 0.35 + 0.75 * loudness))

    def _learn(self, height):
        self._learnt += 1
        step = max(LEARN_STEP, 1.0 / self._learnt)
        self.usual += (min(height, LEARN_CAP * self.usual) - self.usual) * step
        self.usual = max(QUIETEST, self.usual)


LIFE_S = 1.1                    # from the disc's edge until it has faded away
SINES = ((3, 1.0), (5, 0.7), (8, 0.4))      # periods around the circle, height
SPEEDS = (1.5, 5.5)             # radians in one life
WAVE_SHARE = 0.1                # the waves' height as a share of the front's radius, at 100 %
POINTS = 72                     # of an outline: nine for each period of the finest sine


def reach(irregularity):
    """How far a front gets, in disc radii, for an irregularity from 0 to `irregularity` (0..1): the
    window has to hold it. A wavy front turns round a little earlier than a plain circle."""
    grown = 1.5 - 0.08 * min(1.0, irregularity / 0.35)
    return max(1.5, grown * (1 + WAVE_SHARE * irregularity * sum(z for _n, z in SINES)))


class Ripple:
    def __init__(self, start, irregularity, born, rng=random):
        """irregularity: 0..1, kept for its whole life; born: clock seconds."""
        self.strength = start.strength
        self.irregularity = irregularity
        self.born = born
        self.waves = [(n, rng.uniform(0, 2 * math.pi), rng.choice((-1, 1)) * rng.uniform(*SPEEDS),
                       z * rng.uniform(0.7, 1.0)) for n, z in SINES] if irregularity > 0 else []
        self._sines = {}                # points -> what of the sines stays the same in every frame

    def progress(self, now):
        """0 at its start, 1 when it is over."""
        return min(1.0, max(0.0, (now - self.born) / LIFE_S))

    def fade(self, now):
        """How much of it is left to see: its strength, going to 0."""
        return self.strength * (1.0 - self.progress(now))

    def radius(self, now):
        """The mean radius in disc radii: fast at first, then slower."""
        grown = 1.0 - (1.0 - self.progress(now)) ** 2
        return 1.0 + (0.5 - 0.08 * min(1.0, self.irregularity / 0.35)) * grown

    def front(self, now, points=POINTS):
        """The outline as [(x, y)] in disc radii around the centre; [] for a plain circle."""
        return list(zip(*self.outline(now, 1.0, points)))

    def outline(self, now, scale, points=POINTS):
        """The same as (all x, all y), `scale` times as large. Drawn in each frame of the screen (#407),
        so all its points are worked out together."""
        if not self.waves:
            return [], []
        if points not in self._sines:
            angles = 2 * math.pi * np.arange(points) / points
            self._sines[points] = (np.cos(angles), np.sin(angles),
                                   [(n * angles + phase, speed, z) for n, phase, speed, z in self.waves])
        cos, sin, waves = self._sines[points]
        progress, radius = self.progress(now), self.radius(now)
        grown = 1.0 - (1.0 - progress) ** 2
        height = WAVE_SHARE * self.irregularity * (0.35 + 0.65 * grown)
        wave = sum(z * np.sin(at + speed * progress) for at, speed, z in waves)
        r = radius * (1 + height * wave)
        return (r * cos * scale).tolist(), (r * sin * scale).tolist()


def irregularity_of(loudness, most, follows_voice):
    """A ripple's irregularity, 0..1: `most` as it is, or from 0 for a quiet start to `most` for a
    loud one."""
    if not follows_voice:
        return most
    return most * min(1.0, max(0.0, (loudness - 0.15) / 0.6))
