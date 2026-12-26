# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An invented `live_session.Capture` for dev mode (`--fake-capture`): programs that do not exist, each of
which does one thing that a real one can do, in real time. It records nothing of this computer.
"""
import threading
import time

import numpy as np

from whisperwriter.transcripts.live_session import AudioFormat, AudioSource, CaptureEvents

FORMAT = AudioFormat(48000, 2)
BLOCK_S = 0.1
AFTER_S = 8.0                   # when the ones that do something do it
TONE_HZ, BURSTS_HZ = 220.0, 0.7

TALKS, PAUSES, ENDS, FAILS, WRONG = 'talks', 'pauses', 'ends', 'fails', 'wrong'
SOURCES = (AudioSource(TALKS, 'Fake: plays all the time', True),
           AudioSource(PAUSES, 'Fake: silent after a while', True),
           AudioSource(ENDS, 'Fake: ends after a while', True),
           AudioSource(FAILS, 'Fake: fails after a while, each time', True),
           AudioSource(WRONG, 'Fake: another program is heard', False))


def block(index):
    """One block of a tone that comes and goes like sentences."""
    count = round(BLOCK_S * FORMAT.rate)
    t = (index * count + np.arange(count)) / FORMAT.rate
    loud = np.clip(np.sin(2 * np.pi * BURSTS_HZ * t) + 0.4, 0, 1)
    mono = 6000 * loud * np.sin(2 * np.pi * TONE_HZ * t)
    return np.repeat(mono.astype('<i2')[:, None], FORMAT.channels, axis=1).tobytes()


class FakeCapture:
    def __init__(self, after_s=AFTER_S):
        self._after_s = after_s
        self._stopped = None            # the threading.Event of the run
        self._thread = None

    def list_sources(self):
        return list(SOURCES)

    def start(self, source, on_pcm, on_event):
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=_play, name='fake-capture', daemon=True,
                                        args=(source, on_pcm, on_event, self._stopped, self._after_s))
        self._thread.start()

    def stop(self):
        if self._thread is not None:
            self._stopped.set()
            self._thread.join()
            self._thread = None


def _play(source, on_pcm, on_event, stopped, after_s):
    on_event(CaptureEvents.STARTED, FORMAT)
    began, index = time.monotonic(), 0
    while not stopped.wait(max(0.0, began + (index + 1) * BLOCK_S - time.monotonic())):
        if (index + 1) * BLOCK_S > after_s and source != TALKS:
            what = {PAUSES: (CaptureEvents.SOURCE_GONE,), ENDS: (CaptureEvents.TARGET_EXITED,),
                    FAILS: (CaptureEvents.ERROR, 'fake'), WRONG: (CaptureEvents.VIOLATION, 'fake')}
            on_event(*what[source])
            return                      # (the session writes the silence)
        on_pcm(block(index))
        index += 1
