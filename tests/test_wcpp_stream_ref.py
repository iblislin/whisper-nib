# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#169 M2: tools/streaming-d/wcpp_stream_ref.py drives the PyTorch reference for whisper.cpp's
streaming encoder with `schedule()`. The reference is only as good as that schedule, so it is
pinned here against the app itself: over 80 s of sound with quiet spots, `schedule()` calls the
same steps, with the same sound, at the same cuts, as PreviewWorker._steps (whisper_stream.py) with
a fake engine. Torch is never imported.

Run:  $PY -m unittest tests.test_wcpp_stream_ref -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import whisper_stream as ws  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'wcpp_stream_ref', os.path.join(REPO, 'tools', 'streaming-d', 'wcpp_stream_ref.py'))
ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ref)

FRAME = 480
SR = ws.SAMPLE_RATE


def take(seconds=80.0, seed=7):
    """int16 noise whose loudness changes every 100 ms, so every cut has one quietest spot."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    level = np.repeat(rng.uniform(200, 8000, n // (SR // 10) + 1), SR // 10)[:n]
    return (rng.standard_normal(n) * level).clip(-32768, 32767).astype(np.int16)


class AppEngine:
    """What PreviewWorker hands its engine: every step as (piece, k, samples, last)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls, self.pieces = [], 0

    def new_piece(self):
        engine, number = self, self.pieces
        self.pieces += 1

        class Piece:
            def step(self, x, k, last, cancelled):
                with engine.lock:
                    engine.calls.append((number, k, len(x), last, float(np.sum(x[-100:], dtype=np.float64))))
                return '', ''
        return Piece()

    def snapshot(self):
        with self.lock:
            return list(self.calls)


class RefEngine:
    def __init__(self):
        self.calls, self.piece = [], -1

    def new_piece(self):
        self.piece += 1

    def step(self, x, k):
        self.calls.append((self.piece, k, len(x), False, float(np.sum(x[-100:], dtype=np.float64))))

    def last(self, x, k, end_of_take):
        self.calls.append((self.piece, k, len(x), True, float(np.sum(x[-100:], dtype=np.float64))))


class ScheduleIsTheApps(unittest.TestCase):
    def test_same_steps_same_sound_same_cuts(self):
        pcm16 = take()
        mine = RefEngine()
        ref.schedule(pcm16.astype(np.float32) / 32768.0, mine, chunk=FRAME, finish=False)
        cuts = [c for c in mine.calls if c[3]]
        self.assertGreaterEqual(len(cuts), 2)          # the take crosses at least two cuts

        app = AppEngine()
        worker = ws.PreviewWorker(lambda: app, lambda final, provisional: None)
        self.addCleanup(worker.close, 5.0)
        for at in range(0, len(pcm16), FRAME):
            worker.feed(pcm16[at:at + FRAME])
        assert_within(self, lambda: len(app.snapshot()) >= len(mine.calls),
                      'the app has run every step', pump=sleep_pump)
        self.assertFalse(worker.failed)
        self.assertEqual(app.snapshot(), mine.calls)

    def test_the_end_of_the_take_reads_the_rest_of_the_last_piece(self):
        pcm = take(31.0).astype(np.float32) / 32768.0
        mine = RefEngine()
        ref.schedule(pcm, mine, chunk=FRAME, finish=True)
        piece, k, n, last, _ = mine.calls[-1]
        cut = [c for c in mine.calls if c[3]][0]
        self.assertEqual((piece, last), (1, True))
        self.assertEqual(n, len(pcm) - cut[2])         # all the sound after the cut


if __name__ == '__main__':
    unittest.main()
