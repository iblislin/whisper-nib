# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
mic_clicks (#150): the detector for a regular train of clicks in one take.

Synthetic sound only (white noise, noise with bursts at chosen times, tones): the real recordings
the detector was measured on are private and never part of the repository. The detector's scores
were compared with the prototype it was ported from on 200 real recordings, outside the suite.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_mic_clicks
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import mic_clicks  # noqa: E402

RATE = 16000


def noise(seconds, sigma=300, seed=0):
    return np.random.default_rng(seed).normal(0, sigma, int(seconds * RATE))


def with_clicks(signal, times, amplitude, seed=1):
    """`signal` with a 3 ms broadband burst (Hann-shaped noise) at each time, in seconds."""
    rng = np.random.default_rng(seed)
    out = signal.copy()
    length = int(0.003 * RATE)
    for t in times:
        start = int(t * RATE)
        burst = rng.normal(0, amplitude, length) * np.hanning(length)
        out[start:start + length] += burst[:len(out) - start]
    return out


def as_int16(signal):
    return np.clip(signal, -32768, 32767).astype(np.int16)


def click_train(seconds, rate, amplitude, sigma=300, seed=0):
    return as_int16(with_clicks(noise(seconds, sigma, seed),
                                np.arange(0.1, seconds - 0.05, 1 / rate), amplitude))


class FindsARegularTrain(unittest.TestCase):
    def test_a_train_is_found_at_rates_across_the_range_and_at_several_levels(self):
        for rate in (5.5, 6.0, 10.69, 15.0, 20.0, 24.0):
            for amplitude in (3000, 8000, 20000):
                with self.subTest(rate=rate, amplitude=amplitude):
                    report = mic_clicks.analyse(click_train(6, rate, amplitude), RATE)
                    self.assertTrue(report.noisy, report)
                    self.assertGreater(report.score, 2 * mic_clicks.NOISY_SCORE)
                    self.assertAlmostEqual(report.rate_hz, rate, delta=0.1)

    def test_the_report_carries_the_take_s_whole_length_and_the_click_height(self):
        report = mic_clicks.analyse(click_train(6, 10, 8000), RATE)
        self.assertAlmostEqual(report.seconds, 6.0, places=3)
        self.assertGreater(report.height_db, 10)

    def test_a_train_under_speech_level_noise_is_still_found(self):
        report = mic_clicks.analyse(click_train(6, 10.69, 8000, sigma=3000), RATE)
        self.assertTrue(report.noisy, report)


class LeavesOtherSoundAlone(unittest.TestCase):
    def assertQuiet(self, samples):
        report = mic_clicks.analyse(as_int16(samples), RATE)
        self.assertFalse(report.noisy, report)
        return report

    def test_clean_noise(self):
        self.assertQuiet(noise(6))

    def test_speech_like_modulated_noise(self):
        t = np.arange(6 * RATE) / RATE
        envelope = (0.5 + 0.5 * np.sin(2 * np.pi * 4 * t)) ** 2     # a syllable rate
        self.assertQuiet(noise(6, 3000) * envelope)

    def test_a_steady_tone_low_and_in_the_click_band(self):
        t = np.arange(6 * RATE) / RATE
        for frequency in (1000, 6000):
            with self.subTest(frequency=frequency):
                self.assertQuiet(8000 * np.sin(2 * np.pi * frequency * t) + noise(6))

    def test_clicks_at_random_times(self):
        for seed in range(3):
            with self.subTest(seed=seed):
                times = np.sort(np.random.default_rng(seed).uniform(0.1, 5.9, 64))
                self.assertQuiet(with_clicks(noise(6), times, 8000))

    def test_typing_like_bursts(self):
        for seed in range(2):
            with self.subTest(seed=seed):
                rng = np.random.default_rng(seed)
                times, t = [], 0.3
                while t < 5.8:
                    for _ in range(rng.integers(3, 7)):      # a few keys, then a pause
                        times.append(t)
                        t += rng.uniform(0.05, 0.2)
                    t += rng.uniform(0.3, 0.9)
                self.assertQuiet(with_clicks(noise(6), np.array(times), 8000))

    def test_silence_scores_zero(self):
        report = mic_clicks.analyse(np.zeros(6 * RATE, np.int16), RATE)
        self.assertEqual(report.score, 0.0)
        self.assertFalse(report.noisy)


class WhichTakesAreChecked(unittest.TestCase):
    def test_a_take_under_the_minimum_length_is_not_checked(self):
        self.assertIsNone(mic_clicks.analyse(click_train(2.4, 10, 8000), RATE))
        self.assertIsNone(mic_clicks.analyse(np.zeros(0, np.int16), RATE))

    def test_a_take_of_exactly_the_minimum_length_is_checked(self):
        samples = click_train(mic_clicks.MIN_SECONDS, 10, 8000)
        self.assertEqual(len(samples), int(mic_clicks.MIN_SECONDS * RATE))
        self.assertTrue(mic_clicks.analyse(samples, RATE).noisy)

    def test_only_the_first_forty_seconds_are_looked_at(self):
        # clean for 40 s, then a train: the train is never seen, though the length is reported
        head = noise(mic_clicks.MAX_SECONDS)
        tail = click_train(10, 10, 8000)
        report = mic_clicks.analyse(np.concatenate([as_int16(head), tail]), RATE)
        self.assertFalse(report.noisy, report)
        self.assertAlmostEqual(report.seconds, 50.0, places=3)
        # and the first forty seconds are: a train that ends at 40 s is found in a longer take
        train = click_train(mic_clicks.MAX_SECONDS, 10, 8000)
        report = mic_clicks.analyse(np.concatenate([train, as_int16(noise(10, seed=3))]), RATE)
        self.assertTrue(report.noisy, report)

    def test_the_take_is_not_changed(self):
        samples = click_train(6, 10, 8000)
        before = samples.copy()
        mic_clicks.analyse(samples, RATE)
        np.testing.assert_array_equal(samples, before)
        self.assertEqual(samples.dtype, np.int16)


if __name__ == '__main__':
    unittest.main()
