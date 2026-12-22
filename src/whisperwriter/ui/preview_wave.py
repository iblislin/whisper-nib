# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A simulated speech waveform for the settings window's preview of the status label (0.2.1 #45).

The preview feeds the floating label made-up levels instead of microphone peaks, so the wave
moves while the preview is on. Only the preview imports this module: the real recording path
(main.py, result_thread.py) never does.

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

SYLLABLE_HZ = 4.5
PHRASE_HZ = 0.5
AMPLITUDE = 0.5         # speech peaks sit well below full scale on the microphone's 0..1 scale
JITTER = 0.03           # half-width of the random offset; a pause stays under 0.1 with it
DEFAULT_BLOCK_S = 0.03  # the recorder's 30 ms block (result_thread.FRAME_MS)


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


def speech_like_levels(n, seed=0, block_s=DEFAULT_BLOCK_S):
    """The first n levels of speech_like_stream(seed, block_s)."""
    return list(islice(speech_like_stream(seed, block_s), n))
