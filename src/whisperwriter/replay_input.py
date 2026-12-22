# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A microphone stand-in that plays a recording into the real audio callback (rc.8 item 7).

`ReplayInputStream` mimics what PortAudio does for `sounddevice.InputStream`: from its own
thread it calls the application's callback with one 30 ms block of 16 kHz mono int16 audio at
a time, in real time, and it models the device's ring buffer. A block the callback did not
collect within `ring_s` of becoming available has been overwritten by the driver: it is
counted as dropped and the next callback carries the `input_overflow` flag, which is how
PortAudio's host buffer reports a callback that came too late.

Two users: `debug_trace` (the `--replay <wav>` debug flag, which drives the real
`ContinuousRecorder` / `ResultThread` from a file) and `tools/stall_probe.py` (the Linux
measurement probe, which feeds a synthetic signal). Nothing here runs unless one of them
builds a `Feed`.
"""
import threading
import time

import numpy as np

SAMPLE_RATE = 16000
BLOCK = 480                      # 30 ms, the recorder's frame
PERIOD_S = BLOCK / SAMPLE_RATE
DEFAULT_RING_MS = 100


def load_wav(path, rate=SAMPLE_RATE):
    """A WAV or FLAC file as 16 kHz mono int16, padded with silence to whole blocks.

    Any sample rate or channel count is accepted (`audio_clip.read_model`). With the file's own
    `rate` its first channel is returned as it is: a microphone that gives that rate (#247).
    """
    from whisperwriter import audio_clip
    audio = audio_clip.read_model(path) if rate == SAMPLE_RATE \
        else audio_clip.read_original(path).samples[:, 0]
    if audio.size == 0:
        raise ValueError(f'{path} contains no audio')
    short = -audio.size % block_size(rate)
    if short:
        audio = np.concatenate((audio, np.zeros(short, dtype=np.int16)))
    return audio


def block_size(rate):
    """The samples of one 30 ms block at `rate`, as the recorder asks for them."""
    return int(rate * BLOCK / SAMPLE_RATE)


class Feed:
    """What the fake input stream did: schedule, lateness, ring-buffer drops, flags sent.
    The stand-in is a device that gives `rate` and refuses every other one."""

    def __init__(self, signal, ring_s=DEFAULT_RING_MS / 1000, inject_overflow_at=(),
                 rate=SAMPLE_RATE):
        self.signal = signal
        self.rate = rate
        self.inject_overflow_at = set(inject_overflow_at)   # block indices flagged on purpose
        self.total_blocks = len(signal) // block_size(rate)
        self.ring_s = ring_s
        self.delivered = 0
        self.dropped = 0
        self.flags_sent = 0
        self.lateness_s = []
        self.finished = threading.Event()


def make_input_stream(feed):
    """A `sounddevice.InputStream` stand-in bound to `feed`."""
    import sounddevice as sd
    block = block_size(feed.rate)

    class ReplayInputStream:
        def __init__(self, samplerate=SAMPLE_RATE, channels=1, dtype='int16', blocksize=block,
                     device=None, callback=None, **_):
            if samplerate != feed.rate:
                raise ValueError(f'this input gives {feed.rate} Hz, not {samplerate}')
            assert blocksize == block and channels == 1 and dtype == 'int16'
            self.callback = callback
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, daemon=True, name='fake-portaudio')

        def __enter__(self):
            self._thread.start()
            return self

        def __exit__(self, *exc):
            self._stop.set()
            self._thread.join(timeout=5)
            return False

        def _run(self):
            buffer = np.zeros((block, 1), dtype=np.int16)     # reused, like PortAudio's
            start = time.perf_counter()
            index = 0
            overflow = False
            try:
                while index < feed.total_blocks and not self._stop.is_set():
                    due = start + (index + 1) * PERIOD_S           # block `index` is complete now
                    wait = due - time.perf_counter()
                    if wait > 0:
                        time.sleep(wait)
                    now = time.perf_counter()
                    # the device ring holds ring_s: older blocks were overwritten before we came
                    while now - (start + (index + 1) * PERIOD_S) > feed.ring_s \
                            and index < feed.total_blocks - 1:
                        index += 1
                        feed.dropped += 1
                        overflow = True
                    due = start + (index + 1) * PERIOD_S
                    feed.lateness_s.append(max(0.0, now - due))
                    buffer[:, 0] = feed.signal[index * block:(index + 1) * block]
                    status = sd.CallbackFlags()
                    overflow = overflow or index in feed.inject_overflow_at
                    if overflow:
                        status.input_overflow = True
                        feed.flags_sent += 1
                        overflow = False
                    feed.delivered += 1
                    self.callback(buffer, block, None, status)
                    index += 1
            finally:
                feed.finished.set()

    return ReplayInputStream
