# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A simulated speech waveform for the settings window's preview of the status label (0.2.1 #45).

The preview feeds the floating label made-up levels instead of microphone peaks, so the wave
moves while the preview is on. Only the previews import this module (the 3 s one, the pictures of
the styles, and the samples of #254): the real recording path (main.py, result_thread.py) never does.

The shape follows speech rhythm rather than a sine (too regular) or noise (reads as hiss):
    syllables  about 4.5 Hz humps: |sin|, one burst per syllable
    phrases    about 0.5 Hz envelope: speech for half of each 2 s cycle, then a pause near 0
    jitter     a small random offset drawn from a seeded generator, so a seed always gives the
               same waveform

Levels are 0..1 peaks, one per block of `block_s` seconds: the same unit as the recorder's
`levelSignal`, whose block is 30 ms (result_thread.FRAME_MS).
"""
import math
import random
from itertools import islice

from PySide6.QtCore import QTimer

from whisperwriter.ui.label_style import SPECTRUM_BANDS, USUAL_BANDS
from whisperwriter.ui.rec_indicator import WAVE_PEAK_MS, WAVE_PEAKS

SYLLABLE_HZ = 4.5
PHRASE_HZ = 0.5
AMPLITUDE = 0.5         # speech peaks sit well below full scale on the microphone's 0..1 scale
JITTER = 0.03           # half-width of the random offset; a pause stays under 0.1 with it
DEFAULT_BLOCK_S = 0.03  # the recorder's 30 ms block (result_thread.FRAME_MS)

# How InventedBands takes the shape of real speech: each height is multiplied by the band's usual
# height against the strongest one (label_style.USUAL_BANDS), to these powers. An s gets the smaller
# one, or it would hardly be seen.
VOWEL_SHAPE = 1.5
S_SHAPE = 0.45
S_SHARE = 0.18          # how many of the sounds are an s
FLOOR = 0.2             # every band has at least this much of its usual height


def speech_like_stream(seed=0, block_s=DEFAULT_BLOCK_S):
    """An endless stream of 0..1 levels, one per block_s seconds, the same for the same seed."""
    rng = random.Random(seed)
    index = 0
    while True:
        t = index * block_s
        syllable = abs(math.sin(math.pi * SYLLABLE_HZ * t))
        phrase = max(0.0, math.sin(2 * math.pi * PHRASE_HZ * t))
        level = AMPLITUDE * syllable * phrase + rng.uniform(-JITTER, JITTER)
        yield min(1.0, max(0.0, level))
        index += 1


def stressed_speech_stream(seed=0):
    """An endless stream of 0..1 peaks, one per 30 ms block, for the pictures of the label's styles
    (#255): phrases of 4 to 10 syllables, about one in three stressed, that lose a little breath
    towards the end, with pauses between them. The ripples need stresses to follow, which the even
    humps of speech_like_stream do not have. From the maintainer's draft; the draft's numbers are
    heights of bars, so each is squared into a peak."""
    rng = random.Random(seed)
    while True:
        for _ in range(rng.randint(1, 2)):
            syllables = rng.randint(4, 10)
            for index in range(syllables):
                height = rng.uniform(0.8, 1.0) if rng.random() < 0.35 else rng.uniform(0.35, 0.65)
                height *= 0.75 * (1 - 0.25 * index / syllables)
                blocks = rng.randint(6, 9)
                for block in range(blocks):
                    hump = math.sin(math.pi * (block + 0.5) / blocks) ** 0.8
                    yield min(1.0, 0.04 + height * hump * rng.uniform(0.88, 1.12)) ** 2
        for _ in range(rng.randint(14, 40)):
            yield rng.uniform(0.03, 0.05) ** 2


class InventedBands:
    """The spectrum that goes with an invented level (#255): humps where the vowels have theirs,
    and now and then one high up for an s. Every few blocks another sound begins. From the
    maintainer's draft, weighed by the usual heights of real speech, so that the label lays these
    bands out as it does real ones: the bar highest in the middle, the ring a little more above
    than below."""

    def __init__(self, bands, seed=0):
        self._bands = bands
        self._rng = random.Random(seed)
        self._left = 0
        self._humps = []            # (middle, width, height) in bands
        self._power = VOWEL_SHAPE   # of the usual shape, for the sound at hand
        top = max(USUAL_BANDS)
        self._usual = [USUAL_BANDS[band * len(USUAL_BANDS) // bands] / top for band in range(bands)]

    def next(self, level):
        """The heights (0..1) of the bands for a block whose peak is `level`."""
        rng = self._rng
        self._left -= 1
        if self._left <= 0:
            self._left = rng.randint(5, 9)
            if rng.random() < S_SHARE:
                self._power = S_SHAPE
                self._humps = [(rng.uniform(19, 24), 4, 0.95), (10, 5, 0.25)]
            else:
                self._power = VOWEL_SHAPE
                self._humps = [(rng.uniform(0.5, 2.0), 1.6, 1.0), (rng.uniform(4, 8), 1.7, 0.85),
                               (rng.uniform(11, 17), 2.2, 0.8), (rng.uniform(19, 22), 2.6, 0.45)]
        shape = [max([FLOOR * usual] + [height * math.exp(-((band - middle) / width) ** 2 / 2)
                                        * usual ** self._power
                                        for middle, width, height in self._humps])
                 for band, usual in enumerate(self._usual)]
        return tuple(min(1.0, 1.15 * level ** 0.5 * part * rng.uniform(0.7, 1.3)) for part in shape)


def speech_like_levels(n, seed=0, block_s=DEFAULT_BLOCK_S):
    """The first n levels of speech_like_stream(seed, block_s)."""
    return list(islice(speech_like_stream(seed, block_s), n))


class SpeechFeed:
    """Lets a shown status label (a RecIndicator) hear invented speech: one level per recorder block,
    through the same push_level and push_bands as the real voice. A fixed seed, so every label shows
    the same wave. The timer is a child of the label and goes with it."""

    def __init__(self, label, seed=0):
        self._label, self._seed = label, seed
        self._bands = InventedBands(SPECTRUM_BANDS, seed)
        self._levels = None                 # the invented levels; None when stopped
        self.timer = QTimer(label)
        self.timer.setInterval(WAVE_PEAK_MS)
        self.timer.timeout.connect(self.push_next)

    def start(self, moving=True):
        """From the first level again: the label's whole buffer at once, then one level per block, or
        with `moving` False none (a still picture)."""
        # a round style's ripples follow the stresses of a voice, which the bar's even wave has not
        self._levels = (stressed_speech_stream(self._seed) if self._label.style().round
                        else speech_like_stream(self._seed, WAVE_PEAK_MS / 1000))
        for _ in range(WAVE_PEAKS):
            self.push_next()
        if moving:
            self.timer.start()
        else:
            self.timer.stop()

    def push_next(self):
        if self._levels is None:
            return
        level = next(self._levels)
        self._label.push_level(level)
        if self._label.style().spectrum:
            self._label.push_bands(self._bands.next(level))

    def stop(self):
        self.timer.stop()
        self._levels = None
