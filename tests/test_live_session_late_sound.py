# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.live_session: sound that comes late is not a pause (#216).

Found with a real engine on a busy computer: the thread that hands over the sound did not run for
0.6 s and for 1.7 s, then sent everything it had. The session had taken the wait for a pause of the
source: it wrote silence into the middle of a sentence, and all that followed was late by as much.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_live_session_late_sound -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

import numpy as np

import test_live_session as base


class LateSound(base.Case):
    def record(self, stall_s, clock_thread):
        """10 s of sound in blocks of 0.1 s. The capture's thread stands still for `stall_s` after 5 s;
        then it hands over at once what has come meanwhile. Returns (what was sent, what is in the file)."""
        step = base.RATE // 10
        sent = np.repeat(np.arange(1, 101, dtype='<i2'), step)[:, None].repeat(base.CHANNELS, axis=1)
        session = self.session()
        tid = self.begin(session)
        for first in range(0, len(sent), step):
            due = (first + step) / base.RATE
            if 5.0 < due < 5.0 + stall_s:
                due = 5.0 + stall_s
            if clock_thread:
                self.at(session, due)
            self.clock.now = self.began + due
            self.capture.pcm(sent[first:first + step].tobytes())
        session.stop()
        return sent, self.sound(tid)

    def check(self, stall_s, clock_thread):
        sent, kept = self.record(stall_s, clock_thread)
        silence = int((kept[:, 0] == 0).sum()) / base.RATE
        self.assertEqual((silence, len(kept) / base.RATE), (0.0, len(sent) / base.RATE),
                         'seconds of silence in the file, and its length')
        self.assertTrue(np.array_equal(kept, sent))

    def test_a_short_stall_is_no_pause(self):
        self.check(0.4, clock_thread=False)

    def test_only_the_thread_of_the_capture_stood_still(self):
        self.check(1.7, clock_thread=True)

    def test_the_whole_program_stood_still(self):
        self.check(1.7, clock_thread=False)


if __name__ == '__main__':
    unittest.main()
