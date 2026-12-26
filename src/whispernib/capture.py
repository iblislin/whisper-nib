# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The sound of one recording, from the microphone's blocks to 16 kHz frames (#247).

A recording that is kept in its original quality is captured at the device's own rate. Voice
detection, the live preview and the engine still get 30 ms frames of 16 kHz sound; the blocks as
they came from the device are kept next to them for the file. `Microphone` opens the stream, at
16 kHz when the other rate is refused, and `TakeSound` does the conversion. At 16 kHz `TakeSound` is
only a buffer: the frames are the device's samples, and there is no original beside them.

The resampler needs 4.6 ms of sound after a sample before it can give it. So that a frame is
complete with the block it came in, and not one block (30 ms) later, the frames run `lag` samples
(74, 4.6 ms) behind the sound: the first frame begins with that much silence. `finish_take()` takes
it out again, so the sound of a one-take recording is exactly what `audio_clip.read_model` gives for
its kept file.
"""
import collections
import logging
import math
from threading import Lock
from typing import NamedTuple

import numpy as np

from whisperwriter import audio_clip
from whisperwriter.config_models import SAMPLE_RATE

log = logging.getLogger('capture')

FRAME_MS = 30


class Original(NamedTuple):
    """What the microphone gave: 1-D int16 samples at `rate`."""
    samples: np.ndarray
    rate: int


class TakeSound:
    """`push()` from the audio callback, everything else from the one thread that records.

    It keeps every block until the loop takes it, in order (#71): when the process stalls, the
    device hands over the blocks it buffered meanwhile back to back, before the loop wakes."""

    def __init__(self, frame_len):
        self.frame_len = frame_len
        self._lock = Lock()
        self.start(SAMPLE_RATE)

    def start(self, rate):
        """Begin (again) with sound at `rate`; what came before is forgotten."""
        with self._lock:
            self.rate = rate
            self._blocks = collections.deque()  # from the callback, not converted yet
        self.lag = 0
        self._resampler = None                  # made with the first block: _design can take 50 ms
        self._ready = np.zeros(0, dtype=np.int16)   # 16 kHz samples that are not a frame yet
        self.handed_out = 0                     # 16 kHz samples taken so far
        self._kept = collections.deque()        # (first sample, block) as recorded, not at 16 kHz
        self._recorded = 0                      # samples at `rate` converted so far

    # -- in ------------------------------------------------------------------------------------

    def push(self, block):
        block = np.array(block, dtype=np.int16)     # a copy: the device uses its buffer again
        with self._lock:
            self._blocks.append(block)

    def _convert_next(self):
        with self._lock:
            if not self._blocks:
                return False
            block = self._blocks.popleft()
        if self.rate != SAMPLE_RATE:
            if self._resampler is None:
                self.lag = math.ceil(audio_clip.Resampler(self.rate).latency_s * SAMPLE_RATE)
                self._resampler = audio_clip.Resampler(self.rate, first_output=-self.lag)
            self._kept.append((self._recorded, block))
            self._recorded += len(block)
            block = self._resampler.push(block)
        self._ready = np.concatenate((self._ready, block)) if len(self._ready) else block
        return True

    # -- out -----------------------------------------------------------------------------------

    def take_frame(self):
        """The oldest whole frame, or None while less than a frame waits."""
        while len(self._ready) < self.frame_len:
            if not self._convert_next():
                return None
        frame, self._ready = self._ready[:self.frame_len], self._ready[self.frame_len:]
        self.handed_out += self.frame_len
        return frame

    def rest(self):
        """The samples after the last frame, when no more sound is wanted: less than a frame, and
        with a resampler the last few milliseconds it still held."""
        rest = self._ready
        if self._resampler is not None:
            rest = np.concatenate((rest, self._resampler.finish()))
            self._resampler = None
        self._ready = np.zeros(0, dtype=np.int16)
        self.handed_out += len(rest)
        return rest

    def finish_take(self, frames):
        """(sound for the model, Original or None) of a recording that is `frames`, all of them."""
        audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)
        if not self.lag:
            return audio, None
        audio = np.concatenate((audio[self.lag:], self.rest()[:self.lag]))
        return audio, Original(self._slice(0, len(audio)), self.rate)

    def original(self, count):
        """The Original of the last `count` samples handed out; None at 16 kHz."""
        if not self.lag:
            return None
        last = self.handed_out - self.lag
        return Original(self._slice(last - count, last), self.rate)

    def keep_last(self, count):
        """Forget the original of everything before the last `count` samples handed out."""
        first = self._at_rate(self.handed_out - self.lag - count)
        while self._kept and self._kept[0][0] + len(self._kept[0][1]) <= first:
            self._kept.popleft()

    def _at_rate(self, sample):
        """The position at `rate` of a 16 kHz sample (counted without the lag)."""
        return max(0, (sample * self.rate + SAMPLE_RATE // 2) // SAMPLE_RATE)

    def _slice(self, first, last):
        first, last = self._at_rate(first), self._at_rate(last)
        parts = [block[max(0, first - at):max(0, last - at)] for at, block in self._kept]
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)


class Microphone:
    """The open input stream of one recording, a context manager. It asks for `rate`, and when the
    device refuses that, for 16 kHz, the way every recording was made before #247. `sound` is told
    the rate before any block arrives."""

    def __init__(self, open_stream, sound, rate, device, callback):
        self._open_stream = open_stream
        self._sound = sound
        self._rate = rate
        self._device = device
        self._callback = callback
        self._stream = None

    def __enter__(self):
        if self._rate != SAMPLE_RATE:
            try:
                return self._open(self._rate)
            except Exception as error:
                log.warning('the microphone cannot be opened at %d Hz (%s); recording at %d Hz',
                            self._rate, error, SAMPLE_RATE)
        return self._open(SAMPLE_RATE)

    def _open(self, rate):
        self._sound.start(rate)
        stream = self._open_stream(samplerate=rate, channels=1, dtype='int16',
                                   blocksize=int(rate * FRAME_MS / 1000), device=self._device,
                                   callback=self._callback)
        try:
            stream.__enter__()
        except Exception:
            close = getattr(stream, 'close', None)      # made, but it would not start
            if close is not None:
                close()
            raise
        self._stream = stream
        return self

    def __exit__(self, *exc):
        return self._stream.__exit__(*exc)
