# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Sentence cutter for sound that is still being recorded (#217, app audio design 5 and 8.2).

``segmenter.split_sentences`` hears the whole file before it chooses its threshold. Here every
30 ms frame is decided when it arrives, from the last minute of sound only, and a sentence is
returned as soon as the pause after it is long enough.

The background. Speech never keeps one level: over 2 s its level moves by 7 dB or more, while
hiss or room tone moves by less than 3 dB. So a stretch of STEADY_S whose level stays within
STEADY_SPREAD_DB is background, whatever its loudness, and its level is the noise floor. The
stretch itself is taken back from the open sentence, so background that starts suddenly is not
sent. Without such a stretch in the last FLOOR_WINDOW_S the floor is a low percentile of that
window. In both cases a lower level in the last FALL_WINDOW_S wins at once: the floor falls fast,
and does not climb to speech that goes on without a pause.

A sentence that would pass MAX_SENTENCE_S is cut when the frame that is too much arrives, at the
longest pause inside it (the later of two equal ones), and without any pause at MAX_SENTENCE_S. The
offline cutter does the same with the whole sentence, so it may find a longer pause further on.
"""
import math
from bisect import bisect_left, insort
from collections import deque

import numpy as np

from whisperwriter.transcripts import segmenter

# provisional, all of them: chosen on synthetic noise and read speech, not on real meetings
FLOOR_WINDOW_S = 60.0        # the noise floor comes from this much recent sound
FLOOR_PERCENTILE = 5         # of that window, when it holds no steady stretch
FALL_WINDOW_S = 3.0          # a floor that fell is seen in this much sound ...
FALL_PERCENTILE = 10         # ... at this percentile
STEADY_S = 2.0               # background: this long ...
STEADY_SPREAD_DB = 4.0       # ... within this range (90th minus 10th percentile)
ABOVE_STEADY_DB = 6.0        # speech close to a loud background: at least this far above it
QUIET_RANGE_DB = 20.0        # a quiet source with this much range between floor and peak is not
QUIET_BELOW_PEAK_DB = 30.0   # held to ABSOLUTE_FLOOR_DBFS, but to this far below its peak

_FRAME = segmenter.SAMPLE_RATE * segmenter.FRAME_MS // 1000
_FULL_SCALE = 32768.0 * 32768.0


def _frames(seconds):
    """Whole 30 ms frames in that time."""
    return int(seconds * segmenter.SAMPLE_RATE) // _FRAME


# the pause that ends a sentence and the shortest sentence, rounded up as split_sentences does
_PAUSE_FRAMES = -(-segmenter.SILENCE_MS * segmenter.SAMPLE_RATE // 1000 // _FRAME)
_MIN_FRAMES = -(-segmenter.MIN_SPEECH_MS * segmenter.SAMPLE_RATE // 1000 // _FRAME)
_MAX_FRAMES = _frames(segmenter.MAX_SENTENCE_S)


def _level(samples):
    """dBFS (RMS) of one frame. The sum is exact, so it cannot depend on the block it came in."""
    wide = samples.astype(np.int64)
    power = int(np.dot(wide, wide)) / len(wide)
    return 10.0 * math.log10(power / _FULL_SCALE) if power else -math.inf


class _Recent:
    """The levels of the last ``size`` frames, kept sorted. Digital silence (None) takes up its
    time in the window but says nothing about the levels."""

    def __init__(self, size):
        self._size = size
        self._sorted = []
        self.order = deque()

    def push(self, level):
        self.order.append(level)
        if level is not None:
            insort(self._sorted, level)
        if len(self.order) > self._size:
            old = self.order.popleft()
            if old is not None:
                del self._sorted[bisect_left(self._sorted, old)]

    def percentile(self, percent):
        return self._sorted[(len(self._sorted) - 1) * percent // 100]

    @property
    def full(self):
        """The window is as long as it gets, with no digital silence in it."""
        return len(self._sorted) == self._size


class _Threshold:
    """The level above which a frame is speech, from the last FLOOR_WINDOW_S of frames."""

    def __init__(self):
        self._window = _Recent(_frames(FLOOR_WINDOW_S))
        self._fall = _Recent(_frames(FALL_WINDOW_S))
        self.stretch = _Recent(_frames(STEADY_S))
        self._background = None      # the level of the last steady stretch ...
        self._background_age = 0     # ... and the frames since it ended
        self.steady = False          # the frames of ``stretch`` are all background

    def push(self, level):
        """Take one frame (None: digital silence) and return the threshold for it."""
        for recent in (self._window, self._fall, self.stretch):
            recent.push(level)
        self._background_age += 1
        if self._background_age >= _frames(FLOOR_WINDOW_S):
            self._background = None
        self.steady = (self.stretch.full and self.stretch.percentile(90)
                       - self.stretch.percentile(10) <= STEADY_SPREAD_DB)
        if self.steady:
            self._background = self.stretch.percentile(50)
            self._background_age = 0
        if level is None:
            return math.inf

        peak = self._window.percentile(segmenter.PEAK_PERCENTILE)
        # sound without any pause has no floor to see: as in segmenter, stay below its peak
        highest = peak - segmenter.ABOVE_FLOOR_DB
        lowest = segmenter.ABSOLUTE_FLOOR_DBFS
        floor = self._fall.percentile(FALL_PERCENTILE)
        if self._background is None:
            floor = min(floor, self._window.percentile(FLOOR_PERCENTILE))
        else:
            floor = min(floor, self._background)
            highest = max(highest, floor + ABOVE_STEADY_DB)
        if peak - floor >= QUIET_RANGE_DB:
            lowest = min(lowest, peak - QUIET_BELOW_PEAK_DB)
        return max(min(floor + segmenter.ABOVE_FLOOR_DB, highest), lowest)


class LiveSegmenter:
    """Give it the 16 kHz mono int16 sound in blocks of any size, from sample 0.

    It returns ``segmenter.Span`` (absolute sample indexes), in order and never overlapping. The
    spans do not depend on the block sizes. It keeps levels, not samples.
    """

    def __init__(self, start_at=0):
        self.position = 0               # samples taken so far
        self._start_at = start_at       # spans that end at or before it are not returned
        self._partial = np.empty(_FRAME, dtype=np.int16)
        self._held = 0                  # samples in _partial
        self._threshold = _Threshold()
        self._frame = 0                 # frames decided
        self._flags = []                # speech or not, since the open sentence began; or empty
        self._first = 0                 # the first frame of the open sentence
        self._last_speech = 0           # ... and its last speech frame
        self._after_cut = False         # it goes on after a cut at the longest length
        self._prev_end = None           # where the sentence before ended, without its padding
        self._finished = False

    @property
    def settled(self):
        """No later span starts before this sample."""
        if self._finished:
            return self.position
        start = (self._first if self._flags else self._frame) * _FRAME
        return segmenter.padded(start, start, self._prev_end, None, start)[0]

    def push(self, samples):
        """Take a block and return the spans that became certain."""
        if self._finished:
            raise ValueError('the segmenter is finished')
        samples = np.asarray(samples, dtype=np.int16)
        self.position += len(samples)
        spans = []
        at = 0
        while at < len(samples):
            if not self._held and len(samples) - at >= _FRAME:
                frame = samples[at:at + _FRAME]
                at += _FRAME
            else:
                part = samples[at:at + _FRAME - self._held]
                self._partial[self._held:self._held + len(part)] = part
                self._held += len(part)
                at += len(part)
                if self._held < _FRAME:
                    break
                frame = self._partial
                self._held = 0
            self._take_frame(_level(frame), spans)
        return spans

    def finish(self):
        """The sound ended: return the open sentence at once. A second call returns nothing."""
        if self._finished:
            return []
        spans = []
        if self._held:
            self._take_frame(_level(self._partial[:self._held]), spans)
        if self._flags:
            self._end_sentence(spans)
        self._finished = True
        return spans

    def _take_frame(self, level, spans):
        if level <= segmenter.DIGITAL_SILENCE_DBFS:
            level = None
        threshold = self._threshold.push(level)
        self._add(level is not None and level > threshold, spans)
        if self._threshold.steady and self._flags:
            self._take_back(threshold, spans)

    def _take_back(self, threshold, spans):
        """The last STEADY_S turned out to be background: take it out of the open sentence."""
        levels = list(self._threshold.stretch.order)[-len(self._flags):]
        before = len(self._flags) - len(levels)
        flags = self._flags[:before] + [flag and level > threshold for flag, level
                                        in zip(self._flags[before:], levels)]
        if flags == self._flags:
            return
        self._frame = self._first
        self._flags = []
        self._after_cut = self._after_cut and flags[0]
        for flag in flags:
            self._add(flag, spans)

    def _add(self, speech, spans):
        """Decide the next frame."""
        frame = self._frame
        self._frame += 1
        if speech:
            if self._flags and frame - self._first >= _MAX_FRAMES:
                self._cut(spans)
            if not self._flags:
                self._first = frame
            self._flags.append(True)
            self._last_speech = frame
        elif self._flags:
            self._flags.append(False)
            if frame - self._last_speech >= _PAUSE_FRAMES:
                self._end_sentence(spans)

    def _cut(self, spans):
        """The open sentence is as long as it may be and goes on: return its first part."""
        pauses = segmenter._runs(~np.array(self._flags))
        if pauses:
            end, go_on = max(pauses, key=lambda run: (run[1] - run[0], run[0]))
        else:
            end = go_on = len(self._flags)
        self._return(self._first, self._first + end, (self._first + go_on) * _FRAME, spans)
        self._first += go_on
        self._flags = self._flags[go_on:]
        self._after_cut = True

    def _end_sentence(self, spans):
        # as in split_sentences, a short piece is dropped only when it stands alone
        if self._after_cut or self._last_speech + 1 - self._first >= _MIN_FRAMES:
            # The next sentence starts at least one pause later, so the padding on the right,
            # shorter than half a pause, cannot reach it.
            self._return(self._first, self._last_speech + 1, None, spans)
        self._flags = []
        self._after_cut = False

    def _return(self, first, end, next_start, spans):
        start, end = first * _FRAME, min(end * _FRAME, self.position)
        span = segmenter.Span(*segmenter.padded(start, end, self._prev_end, next_start,
                                                self.position))
        self._prev_end = end
        if span.end > self._start_at:
            spans.append(span)
