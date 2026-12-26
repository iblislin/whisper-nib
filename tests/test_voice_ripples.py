# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#255: when a ripple leaves the round status label (ui/voice_ripples.py), with invented level curves at
the rate the recorder sends them: one level per 30 ms block.

- a ripple starts at a stressed syllable, about once a second, never twice within 0.36 s;
- the gain of the microphone makes no difference; a quiet voice gets its ripples too;
- background noise starts none, silence gives a weak one every 2.5 s;
- one shout does not make the words after it quiet.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_voice_ripples
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import random
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import result_thread  # noqa: E402
from whisperwriter.ui import voice_ripples  # noqa: E402
from whisperwriter.ui.voice_ripples import (  # noqa: E402
    CALM_S, CALM_START, LEVEL_S, LIFE_S, MIN_GAP_S, POINTS, WAVE_SHARE, Ripple, RippleTrigger, Start,
    irregularity_of, reach,
)

MINUTE = round(60 / LEVEL_S)


def syllable(height, blocks=7):
    return [height * math.sin(math.pi * (i + 0.5) / blocks) ** 0.8 for i in range(blocks)]


def speech(blocks, gain=1.0, seed=1):
    """Phrases of syllables, one in three stressed, with pauses between them."""
    rng = random.Random(seed)
    levels = []
    while len(levels) < blocks:
        for _ in range(rng.randint(4, 10)):
            height = rng.uniform(0.6, 0.75) if rng.random() < 0.35 else rng.uniform(0.25, 0.5)
            levels += [0.03 + v for v in syllable(height, rng.randint(6, 9))]
        levels += [0.03] * rng.randint(14, 40)
    return [min(1.0, gain * v) for v in levels[:blocks]]


def starts(trigger, levels):
    """[(index, Start)] of what `levels` started."""
    found = ((i, trigger.push(level)) for i, level in enumerate(levels))
    return [(i, start) for i, start in found if start is not None]


def voiced(found):
    return [(i, start) for i, start in found if start is not CALM_START]


class TheTrigger(unittest.TestCase):
    def test_the_rate_is_the_recorders(self):
        self.assertEqual(LEVEL_S * 1000, result_thread.FRAME_MS)

    def test_speech_starts_about_one_a_second_and_never_two_at_once(self):
        found = voiced(starts(RippleTrigger(), speech(2 * MINUTE)))
        self.assertTrue(0.8 < len(found) / 120 < 1.6, len(found) / 120)
        gaps = [b - a for (a, _), (b, _) in zip(found, found[1:])]
        self.assertGreaterEqual(min(gaps) * LEVEL_S, MIN_GAP_S - 1e-9)

    def test_it_starts_right_after_the_peak_of_the_stressed_syllable(self):
        trigger = RippleTrigger()
        starts(trigger, speech(MINUTE))
        weak, strong = syllable(0.2), syllable(0.7)
        levels = [0.03] * 20 + weak + strong + weak
        found = voiced(starts(trigger, levels))
        self.assertEqual(len(found), 1)
        peak = 20 + len(weak) + 3
        self.assertTrue(peak <= found[0][0] <= peak + 3, found)     # at most 90 ms later

    def test_the_gain_of_the_microphone_makes_no_difference(self):
        loud, quiet = (voiced(starts(RippleTrigger(), speech(2 * MINUTE, gain)))
                       for gain in (1.0, 0.2))
        self.assertAlmostEqual(len(loud), len(quiet), delta=0.1 * len(loud))
        # and so does the strength of the ripples, once it knows the voice
        late = [[start.loudness for i, start in found if i > MINUTE] for found in (loud, quiet)]
        means = [sum(values) / len(values) for values in late]
        self.assertAlmostEqual(means[0], means[1], delta=0.05)

    def test_a_louder_stress_gives_a_stronger_ripple(self):
        trigger = RippleTrigger()
        starts(trigger, speech(MINUTE))
        got = []
        for height in (0.55, 0.9):
            trigger.start_take()
            got.append(voiced(starts(trigger, [0.03] * 5 + syllable(height) + [0.03] * 5))[0][1])
        self.assertLess(got[0].loudness, got[1].loudness)
        self.assertLess(got[0].strength, got[1].strength)

    def test_someone_who_lowers_the_voice_still_gets_ripples_soon(self):
        trigger = RippleTrigger()
        starts(trigger, speech(MINUTE))
        found = voiced(starts(trigger, speech(round(8 / LEVEL_S), 0.4, seed=2)))
        self.assertGreaterEqual(len(found), 3)

    def test_noise_starts_none(self):
        rng = random.Random(4)
        for floor, swing in ((0.03, 0.02), (0.1, 0.03), (0.3, 0.05)):
            levels = [floor + rng.uniform(-swing, swing) for _ in range(2 * MINUTE)]
            self.assertLessEqual(len(voiced(starts(RippleTrigger(), levels))), 1, floor)

    def test_a_noisy_room_does_not_hide_the_voice(self):
        rng = random.Random(4)
        levels = [max(level, 0.15 + rng.uniform(-0.03, 0.03)) for level in speech(MINUTE)]
        self.assertGreater(len(voiced(starts(RippleTrigger(), levels))), 40)

    def test_silence_gives_a_weak_one_every_two_and_a_half_seconds(self):
        found = starts(RippleTrigger(), [0.0] * MINUTE)
        self.assertTrue(all(start is CALM_START for _, start in found))
        gaps = {b - a for (a, _), (b, _) in zip(found, found[1:])}
        self.assertEqual(gaps, {round(CALM_S / LEVEL_S)})
        self.assertLess(CALM_START.strength, 0.35)

    def test_a_shout_does_not_make_the_words_after_it_quiet(self):
        calm, shaken = RippleTrigger(), RippleTrigger()
        for trigger in (calm, shaken):
            starts(trigger, speech(MINUTE, 0.4))
        shout = starts(shaken, [0.012] * 20 + syllable(1.0, 12) + [0.012] * 10)
        self.assertEqual(shout[0][1].loudness, 1.0)
        self.assertAlmostEqual(shaken.usual, calm.usual, delta=0.05 * calm.usual)

    def test_a_new_take_keeps_the_voice_and_forgets_the_rest(self):
        trigger = RippleTrigger()
        starts(trigger, speech(MINUTE, 0.3))
        usual = trigger.usual
        self.assertLess(usual, 0.7 * voice_ripples.USUAL)
        trigger.start_take()
        self.assertEqual(trigger.usual, usual)
        self.assertEqual(starts(trigger, [0.0] * 10), [])


class TheFront(unittest.TestCase):
    def ripple(self, irregularity, seed=1):
        return Ripple(Start(0.8, 1.0), irregularity, 10.0, random.Random(seed))

    def test_it_grows_and_fades_and_is_over_after_its_life(self):
        ripple = self.ripple(0.0)
        times = [10.0 + LIFE_S * i / 10 for i in range(11)]
        radii, fades = [ripple.radius(t) for t in times], [ripple.fade(t) for t in times]
        self.assertEqual((radii[0], fades[0]), (1.0, 1.0))
        self.assertAlmostEqual(fades[-1], 0.0)
        self.assertEqual(radii, sorted(radii))
        self.assertEqual(fades, sorted(fades, reverse=True))
        self.assertAlmostEqual(radii[-1], 1.5)

    def test_no_irregularity_is_a_plain_circle(self):
        self.assertEqual(self.ripple(0.0).front(10.5), [])

    def test_an_irregular_front_waves_more_the_more_irregular_and_stays_in_the_window(self):
        spreads = []
        for irregularity in (0.1, 0.4, 0.7, 1.0):
            most = 0.0
            for seed in range(20):
                ripple = self.ripple(irregularity, seed)
                for step in range(11):
                    radii = [math.hypot(x, y) for x, y in ripple.front(10.0 + LIFE_S * step / 10)]
                    most = max(most, max(radii) - min(radii))
                    self.assertLessEqual(max(radii), reach(irregularity) + 1e-9)
            spreads.append(most)
        self.assertEqual(spreads, sorted(spreads))

    def test_the_front_is_its_formula(self):
        """All points are worked out together (#407); here one by one."""
        for seed in range(5):
            ripple = self.ripple(0.7, seed)
            for step in range(12):
                now = 10.0 + LIFE_S * step / 11
                progress = ripple.progress(now)
                height = WAVE_SHARE * 0.7 * (0.35 + 0.65 * (1 - (1 - progress) ** 2))
                xs, ys = ripple.outline(now, 47.0)
                self.assertEqual((len(xs), len(ys)), (POINTS, POINTS))
                for i in range(POINTS):
                    a = 2 * math.pi * i / POINTS
                    wave = sum(z * math.sin(n * a + phase + speed * progress)
                               for n, phase, speed, z in ripple.waves)
                    r = 47.0 * ripple.radius(now) * (1 + height * wave)
                    self.assertAlmostEqual(xs[i], r * math.cos(a), 9)
                    self.assertAlmostEqual(ys[i], r * math.sin(a), 9)

    def test_no_two_look_alike(self):
        self.assertNotEqual(self.ripple(0.7, 1).front(10.5), self.ripple(0.7, 2).front(10.5))

    def test_the_irregularity_follows_the_voice_or_stays(self):
        self.assertEqual([irregularity_of(x, 0.7, False) for x in (0.0, 1.0)], [0.7, 0.7])
        followed = [irregularity_of(x, 0.7, True) for x in (0.0, 0.3, 0.6, 1.0)]
        self.assertEqual((followed[0], followed[-1]), (0.0, 0.7))
        self.assertEqual(followed, sorted(followed))


if __name__ == '__main__':
    unittest.main()
