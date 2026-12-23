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
from whisperwriter.transcripts import live_session as ls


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

    def test_the_longest_stall_that_leaves_no_silence(self):
        self.check(ls.HOLD_UP_S - 0.1, clock_thread=True)

    def test_a_longer_one_loses_nothing_and_the_next_pause_puts_the_times_right(self):
        session = self.session()
        tid = self.begin(session)
        self.play_value(1)
        self.at(session, 6.0)                                   # held up for 5 s ...
        for value in range(2, 7):
            self.capture.pcm(base.value_block(1.0, value))      # ... and all of it at once
        for value in range(1, 7):
            start, end = self.place(tid, value)
            self.assertAlmostEqual(end - start, 1.0)
            late = 0 if value == 1 else 5.0 - ls.HOLD_UP_S
            self.assertAlmostEqual(start - (value - 1), late, delta=0.01)
        self.at(session, 16.0)
        self.play_value(9, start=16.0)
        session.stop()
        self.assertAlmostEqual(self.place(tid, 9)[0], 16.0, delta=0.01)


class TheStateBefore(base.Case):
    """What is missing after a gap counts from how far the file was behind the clock before it."""

    def slow(self, session, count, step):
        """Blocks of 0.1 s, one every `step` seconds."""
        for i in range(1, count + 1):
            self.at(session, i * step)
            self.capture.pcm(base.value_block(0.1, 1))
        return count * step

    def silence(self, tid):
        return (self.sound(tid)[:, 0] == 0).sum() / base.RATE

    def test_late_sound_is_late_also_when_the_file_is_behind(self):
        session = self.session()
        tid = self.begin(session)
        now = self.slow(session, 45, 0.12)                      # 0.9 s behind
        self.at(session, now + 2.5)                             # held up
        for _ in range(25):
            self.capture.pcm(base.value_block(0.1, 1))
        session.stop()
        self.assertEqual(self.silence(tid), 0)

    def test_one_late_block_does_not_hide_a_pause(self):
        session = self.session()
        tid = self.begin(session)
        self.play_value(1)
        self.at(session, 1.5)
        self.capture.pcm(base.value_block(0.1, 1))              # due at 1.1 ...
        for _ in range(4):
            self.capture.pcm(base.value_block(0.1, 1))          # ... and what came meanwhile
        self.at(session, 2.1)
        self.capture.pcm(base.value_block(0.1, 5))              # after a pause of 0.5 s
        session.stop()
        self.assertAlmostEqual(self.place(tid, 5)[1], 2.1, delta=0.01)

    def test_a_slow_sound_card_is_never_far_behind(self):
        session = self.session()
        tid = self.begin(session)
        now = self.slow(session, 300, 0.12)                     # 6 s too little sound
        session.stop()
        self.assertAlmostEqual(len(self.sound(tid)) / base.RATE, now, delta=ls.MAX_BEHIND_S + 0.1)

    def test_a_block_that_is_held_when_the_computer_goes_to_sleep(self):
        session = self.session()
        tid = self.begin(session)
        self.play_value(1)
        self.at(session, 3.0)
        self.capture.pcm(base.value_block(0.1, 5))
        self.at(session, 3.2)
        self.clock.now += 3600
        session._sink.fill()
        self.assertAlmostEqual(self.place(tid, 5)[1], 3.0, delta=0.01)


class Pause(base.Case):
    def test_one_block_between_two_pauses_is_at_its_place(self):
        """Nothing comes after it: the clock thread ends the hold."""
        session = self.session()
        tid = self.begin(session)
        self.play_value(1)
        for due, value in ((2.6, 5), (4.1, 6), (45.0, 7)):
            self.at(session, due)
            self.capture.pcm(base.value_block(0.1, value))
        self.at(session, 47.0)
        for due, value in ((2.6, 5), (4.1, 6), (45.0, 7)):
            self.assertAlmostEqual(self.place(tid, value)[1], due, delta=0.01)

    def test_a_held_block_is_in_the_file_soon(self):
        """What a kill can lose: HOLD_S, and one look of the clock thread."""
        session = self.session()
        tid = self.begin(session)
        self.play_value(1)
        self.at(session, 3.0)
        self.capture.pcm(base.value_block(0.1, 5))
        self.assertFalse((self.sound(tid) == 5).any(), 'the control: it is held')
        self.at(session, 3.0 + ls.HOLD_S + ls.CLOCK_EVERY_S)
        self.assertEqual((self.sound(tid)[:, 0] == 5).sum(), base.RATE // 10)

    def test_random_pauses_and_stalls_lose_nothing_and_keep_the_order(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                rng = np.random.default_rng(seed)
                session = self.session()
                tid = self.begin(session)
                now, value, late = 0.0, 0, []
                for _ in range(300):
                    now += 0.1
                    if rng.random() < 0.04:             # the source pauses
                        now += rng.uniform(0.1, 6)
                    value += 1
                    late.append((now, value))
                    if rng.random() < 0.9 or len(late) > 25:
                        self.at(session, now)
                        for _due, held in late:
                            self.capture.pcm(base.value_block(0.1, held))
                        late.clear()
                for _due, held in late:
                    self.capture.pcm(base.value_block(0.1, held))
                session.stop()
                sound = self.sound(tid)[:, 0]
                np.testing.assert_array_equal(sound[sound != 0], np.repeat(
                    np.arange(1, value + 1), base.RATE // 10))
                self.assertAlmostEqual(len(sound) / base.RATE, now, delta=ls.MAX_BEHIND_S + 0.1)


class TheEndOfAHold(base.Case):
    """The recording ends while the first block after a pause is held."""

    def end(self, ending):
        session = self.session()
        tid = self.begin(session)
        self.play_value(1)
        self.at(session, 3.0)
        self.capture.pcm(base.value_block(0.1, 5))
        self.assertFalse((self.sound(tid) == 5).any(), 'the control: it is held')
        ending(session)
        self.until(lambda: self.ended or len(self.capture.runs) == 2, 'the end')
        return tid

    def assert_kept(self, tid):
        start, end = self.place(tid, 5)
        self.assertAlmostEqual(start, 2.9, delta=0.01)
        self.assertAlmostEqual(end, 3.0, delta=0.01)

    def test_a_stop_keeps_it(self):
        self.assert_kept(self.end(lambda session: session.stop()))

    def test_the_end_of_the_program_and_an_error_keep_it(self):
        for kind in (base.E.TARGET_EXITED, base.E.ERROR):
            with self.subTest(kind):
                del self.ended[:]
                self.capture = base.FakeCapture()
                self.assert_kept(self.end(lambda _session: self.capture.event(kind, 'x')))

    def test_a_violation_throws_it_away(self):
        tid = self.end(lambda _session: self.capture.event(base.E.VIOLATION, 'x'))
        self.assertFalse((self.sound(tid) == 5).any())
        self.assertAlmostEqual(self.place(tid, 1)[1], 1.0)


if __name__ == '__main__':
    unittest.main()
