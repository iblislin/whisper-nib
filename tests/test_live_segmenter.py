# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#217: the sentence cutter for sound that is still being recorded.

Every signal is synthetic: bursts of noise shaped like syllables stand for speech, even Gaussian
noise for the background. A steady tone is no stand-in for speech here: a level that does not move
for 2 s is background. No recording is read.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_live_segmenter
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter.transcripts import live_segmenter, segmenter  # noqa: E402
from whisperwriter.transcripts.live_segmenter import LiveSegmenter  # noqa: E402

RATE = 16000
FRAME = 480
BLOCK = 1600       # 100 ms


def gain(dbfs):
    return 10 ** (dbfs / 20) * 32768


class Sound:
    """Speech and pauses put together on a background, with the place of every burst."""

    def __init__(self, seed):
        self.rng = np.random.default_rng(seed)
        self.parts = []
        self.bursts = []           # [start, end) samples of each burst of speech
        self.length = 0

    def add(self, samples):
        self.parts.append(samples)
        self.length += len(samples)
        return self

    def speech(self, seconds, dbfs=-22.0):
        """Syllables of 90 to 240 ms, 10 dB apart at most, with gaps of 30 to 90 ms."""
        n = int(seconds * RATE)
        out = np.zeros(n)
        at = 0
        while at < n:
            m = min(int(self.rng.uniform(0.09, 0.24) * RATE), n - at)
            shape = np.sin(np.pi * (np.arange(m) + 0.5) / m) ** 0.5
            out[at:at + m] = (self.rng.standard_normal(m) * shape
                              * gain(dbfs + self.rng.uniform(-5, 5)))
            at += m + int(self.rng.uniform(0.03, 0.09) * RATE)
        self.bursts.append((self.length, self.length + n))
        return self.add(out)

    def pause(self, seconds):
        return self.add(np.zeros(int(seconds * RATE)))

    def on(self, *levels):
        """int16, with background noise: one level, or several for equal parts of the sound."""
        sound = np.concatenate(self.parts)
        steps = np.repeat([gain(v) for v in levels], -(-len(sound) // len(levels)))[:len(sound)]
        sound = sound + self.rng.standard_normal(len(sound)) * steps
        return np.clip(np.round(sound), -32768, 32767).astype(np.int16)


def talk(seed, count, longest=8.0):
    sound = Sound(seed).pause(1.0)
    for _ in range(count):
        sound.speech(sound.rng.uniform(1.0, longest)).pause(sound.rng.uniform(0.7, 2.0))
    return sound


def cut(samples, start_at=0, block=BLOCK):
    live = LiveSegmenter(start_at)
    spans = []
    for at in range(0, len(samples), block):
        spans += live.push(samples[at:at + block])
    return spans + live.finish()


def outside(spans, bursts):
    """Seconds of the bursts that no span holds."""
    left = 0
    for start, end in bursts:
        left += end - start - sum(max(0, min(end, s.end) - max(start, s.start)) for s in spans)
    return left / RATE


def seconds(spans):
    return sum(s.end - s.start for s in spans) / RATE


class TheContract(unittest.TestCase):
    def test_block_sizes_do_not_matter(self):
        # ten minutes: talk, a step in the noise, more than 10 s without a pause, a silent stretch
        sound = talk(1, 45, longest=14.0)
        samples = sound.on(-65, -45, -58)
        samples[200 * RATE:215 * RATE] = 0
        samples = np.tile(samples, -(-600 * RATE // len(samples)))[:600 * RATE + 77]
        expected = cut(samples)
        self.assertGreater(len(expected), 60)
        for block in (1, 7, 479, 480, 481, 10 * RATE, len(samples)):
            with self.subTest(block=block):
                part = samples if block >= 479 else samples[190 * RATE:220 * RATE]
                self.assertEqual(cut(part, block=block),
                                 expected if part is samples else cut(part))
        rng = np.random.default_rng(2)
        live, spans, at = LiveSegmenter(), [], 0
        while at < len(samples):
            size = int(10 ** rng.uniform(0, 5.2))
            spans += live.push(samples[at:at + size])
            at += size
        self.assertEqual(spans + live.finish(), expected)

    def test_spans_are_in_order_never_overlap_and_never_pass_the_cap(self):
        samples = talk(3, 40, longest=25.0).on(-60, -40)
        spans = cut(samples)
        self.assertGreater(len(spans), 40)
        for one, two in zip(spans, spans[1:]):
            self.assertLessEqual(one.end, two.start)
        for span in spans:
            self.assertLess(span.start, span.end)
            self.assertLessEqual(span.end - span.start, segmenter.MAX_SENTENCE_S * RATE)
        self.assertGreaterEqual(spans[0].start, 0)
        self.assertLessEqual(spans[-1].end, len(samples))

    def test_latency(self):
        # sentences below the cap: each comes at most 0.8 s of sound after its last speech
        sound = talk(4, 20)
        samples = sound.on(-65)
        live = LiveSegmenter()
        late = []
        for at in range(0, len(samples), BLOCK):
            for span in live.push(samples[at:at + BLOCK]):
                last_speech = span.end - segmenter.PAD_MS * RATE // 1000
                late.append((live.position - last_speech) / RATE)
        self.assertEqual(len(late), 20)
        self.assertLessEqual(max(late), 0.8)

    def test_start_at_gives_the_tail_of_the_full_run(self):
        samples = talk(5, 12, longest=14.0).on(-60)
        full = cut(samples)
        self.assertGreater(len(full), 12)
        for index in range(len(full)):
            self.assertEqual(cut(samples, start_at=full[index].end), full[index + 1:])
            self.assertEqual(cut(samples, start_at=full[index].end - 1), full[index:])

    def test_no_span_starts_before_settled(self):
        samples = talk(6, 25, longest=14.0).on(-60, -42)
        live = LiveSegmenter()
        before = 0
        found = 0
        for at in range(0, len(samples), 700):
            spans = live.push(samples[at:at + 700])
            if at + 700 >= len(samples):
                spans += live.finish()
            for span in spans:
                self.assertGreaterEqual(span.start, before)
                found += 1
            self.assertGreaterEqual(live.settled, before)
            before = live.settled
        self.assertGreater(found, 25)
        self.assertEqual(live.settled, len(samples))

    def test_settled_keeps_up_when_nobody_speaks(self):
        live = LiveSegmenter()
        for _ in range(600):
            live.push(np.zeros(BLOCK, dtype=np.int16))
            self.assertLessEqual(live.position - live.settled, 0.25 * RATE)

    def test_finish_returns_the_open_sentence_once(self):
        samples = Sound(7).pause(1.0).speech(2.0).on(-65)
        live = LiveSegmenter()
        self.assertEqual(live.push(samples[:-100]), [])
        self.assertEqual(live.push(samples[-100:]), [])
        spans = live.finish()
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].end, len(samples))
        self.assertEqual(live.finish(), [])
        with self.assertRaises(ValueError):
            live.push(samples)

    def test_nothing_at_all(self):
        self.assertEqual(LiveSegmenter().finish(), [])

    def test_memory_is_bounded(self):
        def held(value):
            if isinstance(value, np.ndarray):
                return value.nbytes
            if isinstance(value, (str, bytes)) or not hasattr(value, '__len__'):
                return sum(held(v) for v in vars(value).values()) if hasattr(value, '__dict__') else 8
            return 8 + sum(held(v) for v in value)

        # every frame stands for itself: 4 h of levels, without making 4 h of sound
        rng = np.random.default_rng(8)
        live = LiveSegmenter()
        sizes = []
        for index in range(4 * 3600 * 1000 // 30):
            talking = index % 1500 < 1200 and index % 7
            live._take_frame(rng.uniform(-35, -20) if talking else rng.uniform(-61, -59), [])
            if index % 20000 == 19999:
                sizes.append(held(live))
        self.assertGreater(sizes[0], 10000)          # the count does see the levels
        self.assertLess(max(sizes), 60000)


class AgainstTheOfflineCut(unittest.TestCase):
    def test_close_to_the_offline_cut(self):
        sound = talk(9, 30)
        samples = sound.on(-68)
        offline, live = segmenter.split_sentences(samples), cut(samples)
        self.assertEqual(len(offline), 30)
        self.assertEqual(len(live), 30)
        for one, two in zip(offline, live):
            self.assertLessEqual(abs(one.start - two.start), 0.09 * RATE)
            self.assertLessEqual(abs(one.end - two.end), 0.09 * RATE)

    def test_a_step_in_the_noise(self):
        for levels in ((-65, -42), (-42, -65)):
            with self.subTest(levels=levels):
                sound = talk(10, 40)
                samples = sound.on(*levels)
                live = cut(samples)
                print(f'\nnoise {levels} dBFS, 40 bursts: offline '
                      f'{len(segmenter.split_sentences(samples))} spans, live {len(live)}')
                for burst in sound.bursts:
                    self.assertLess(outside(live, [burst]), 0.1)
                # the new background is heard as pauses, not sent
                self.assertLess(seconds(live), sum(b - a for a, b in sound.bursts) / RATE
                                + 40 * 0.5 + 3)


class TheBackground(unittest.TestCase):
    def test_one_hour_of_digital_silence_gives_nothing(self):
        live = LiveSegmenter()
        block = np.zeros(10 * RATE, dtype=np.int16)
        self.assertEqual([live.push(block) for _ in range(360)], [[]] * 360)
        self.assertEqual(live.finish(), [])

    def test_even_noise_is_never_sent(self):
        # from the first sample, and for longer than the window of the floor
        for dbfs in (-70, -45, -25):
            with self.subTest(dbfs=dbfs):
                self.assertEqual(cut(Sound(11).pause(100).on(dbfs)), [])

    def test_noise_goes_on_for_minutes_after_speech(self):
        sound = Sound(12).speech(4).pause(150).speech(4).pause(2)
        spans = cut(sound.on(-45))
        self.assertEqual(len(spans), 2)
        self.assertLess(outside(spans, sound.bursts), 0.15)

    def test_noise_that_starts_in_a_sentence_ends_it(self):
        sound = Sound(13).pause(1).speech(3).pause(20)
        noise = np.concatenate([sound.on(-65)[:4 * RATE], Sound(14).pause(20).on(-38)])
        spans = cut(noise)
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual(spans[0].end / RATE, 4.2, delta=0.1)

    def test_a_short_click_gives_nothing(self):
        sound = Sound(15).pause(3).add(np.full(int(0.06 * RATE), 8000.0)).pause(3)
        self.assertEqual(cut(sound.on(-65)), [])
        # the control: the same thing for 0.4 s is a sentence
        sound = Sound(15).pause(3).add(np.full(int(0.4 * RATE), 8000.0)).pause(3)
        self.assertEqual(len(cut(sound.on(-65))), 1)

    def test_the_floor_does_not_climb_to_speech_without_a_pause(self):
        # quieter words after 90 s without a pause are as much speech as before
        sound = Sound(16).pause(3).speech(90).speech(6, dbfs=-37).pause(2)
        self.assertLess(outside(cut(sound.on(-65)), sound.bursts), 0.3)

    def test_quiet_speech_directly_after_a_loud_minute(self):
        sound = Sound(17).speech(60, dbfs=-12).speech(10, dbfs=-37).pause(1)
        self.assertLess(outside(cut(sound.on(-70)), sound.bursts), 1.0)

    def test_quiet_speech_directly_after_a_loud_background(self):
        loud = Sound(28).pause(20).on(-25)
        sound = Sound(29).speech(10, dbfs=-37).pause(1)
        spans = cut(np.concatenate([loud, sound.on(-65)]))
        bursts = [(a + len(loud), b + len(loud)) for a, b in sound.bursts]
        self.assertLess(outside(spans, bursts), 1.5)

    def test_speech_close_to_a_loud_background(self):
        sound = Sound(18).pause(3)
        for _ in range(8):
            sound.speech(4, dbfs=-22).pause(1.5)
        spans = cut(sound.on(-32))
        self.assertEqual(len(spans), 8)
        self.assertLess(outside(spans, sound.bursts), 3.0)

    def test_a_very_quiet_source(self):
        sound = Sound(19).pause(2)
        for _ in range(6):
            sound.speech(4, dbfs=-58).pause(1.5)
        samples = sound.on(-78)
        spans = cut(samples)
        self.assertEqual(len(spans), 6)
        self.assertLess(outside(spans, sound.bursts), 1.5)

    def test_what_was_heard_long_ago_changes_nothing(self):
        # the same minute after a loud one, after a quiet one, and with nothing before it
        # (what came before ends with a background of its own, louder or quieter than this one)
        tail = talk(20, 10).on(-40)
        gap = np.zeros(63 * RATE // FRAME * FRAME, dtype=np.int16)
        alone = cut(np.concatenate([gap, tail]))
        self.assertGreater(len(alone), 9)
        for level in (-8, -50):
            before = Sound(21).speech(60, dbfs=level).pause(3).on(level - 25)
            shift = len(before) // FRAME * FRAME
            spans = cut(np.concatenate([before[:shift], gap, tail]), start_at=shift + 8000)
            self.assertEqual([(s.start - shift, s.end - shift) for s in spans],
                             [tuple(s) for s in alone])

    def test_a_source_that_comes_back(self):
        # digital silence for 20 s between two stretches of a call
        one, two = talk(22, 6), talk(23, 6)
        first, second = one.on(-50), two.on(-50)
        gap = np.zeros(20 * RATE, dtype=np.int16)
        spans = cut(np.concatenate([first, gap, second]))
        self.assertEqual(len(spans), 12)
        shift = len(first) + len(gap)
        bursts = one.bursts + [(a + shift, b + shift) for a, b in two.bursts]
        self.assertLess(outside(spans, bursts), 0.2)


class TheLongestSentence(unittest.TestCase):
    def test_thirty_seconds_without_a_pause_are_cut_at_10_s(self):
        sound = Sound(24).pause(1).speech(30).pause(1)
        spans = cut(sound.on(-65))
        self.assertIn(len(spans), (4, 5, 6))
        self.assertLess(outside(spans, sound.bursts), 0.3)

    def test_sound_without_any_quiet_frame_is_cut_every_10_s(self):
        # a level that moves by 8 dB, too much for a background, without one frame of pause
        swing = 10 ** (np.repeat(np.tile([0.0, -8.0], 500), 4800)[:25 * RATE] / 20)
        samples = np.round(np.random.default_rng(25).standard_normal(25 * RATE)
                           * swing * gain(-20)).astype(np.int16)
        spans = cut(samples)
        self.assertEqual([round((s.end - s.start) / RATE, 1) for s in spans], [10.0, 10.0, 5.0])
        self.assertEqual((spans[0].start, spans[-1].end), (0, len(samples)))

    def test_the_cut_is_in_the_longest_pause(self):
        sound = Sound(26).pause(1).speech(3).pause(0.25).speech(3).pause(0.4).speech(7).pause(1)
        spans = cut(sound.on(-65))
        self.assertEqual(len(spans), 2)
        self.assertAlmostEqual(spans[0].end / RATE, 7.45, delta=0.12)
        self.assertLessEqual(spans[0].end, spans[1].start)

    def test_a_short_rest_after_the_cut_is_kept(self):
        swing = 10 ** (np.repeat(np.tile([0.0, -8.0], 500), 4800)[:10 * RATE + 2000] / 20)
        samples = np.round(np.random.default_rng(27).standard_normal(len(swing))
                           * swing * gain(-20)).astype(np.int16)
        spans = cut(np.concatenate([samples, np.zeros(RATE, dtype=np.int16)]))
        self.assertEqual(len(spans), 2)
        self.assertGreaterEqual(spans[1].end, len(samples))


class TheConstants(unittest.TestCase):
    def test_the_shared_ones_come_from_the_offline_cutter(self):
        self.assertEqual(live_segmenter._MAX_FRAMES, 333)
        self.assertEqual(live_segmenter._PAUSE_FRAMES, 17)
        self.assertEqual(live_segmenter._MIN_FRAMES, 9)


if __name__ == '__main__':
    unittest.main()
