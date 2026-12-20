#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Tests of noise_mix.py (#177 r7): SNR, determinism, the empty-row guard, the non-speech rows. No torch.

Run: python -m unittest -v test_noise_mix     (from tools/gpu-train; numpy, soundfile)
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import soundfile as sf

import noise_mix as nm


def tone(n, amp=0.1, f=220.0):
    return (amp * np.sin(2 * np.pi * f * np.arange(n) / nm.SR)).astype(np.float32)


class Pool:
    """A small pool directory: clips of different lengths and levels."""

    def __init__(self, test, lengths=(16000, 4000, 48000), rate=nm.SR):
        self.dir = tempfile.mkdtemp(prefix="r7-pool-")
        test.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        os.makedirs(os.path.join(self.dir, "wav"))
        rng = np.random.default_rng(3)
        self.manifest = os.path.join(self.dir, "manifest.jsonl")
        with open(self.manifest, "w", encoding="utf-8") as f:
            for i, n in enumerate(lengths):
                x = (rng.standard_normal(n) * 0.05 * (i + 1)).astype(np.float32)
                sf.write(os.path.join(self.dir, "wav", f"n{i}.wav"), x, rate, subtype="PCM_16")
                f.write(json.dumps({"file": f"wav/n{i}.wav", "sha256": f"sha{i}", "dur_s": n / rate}) + "\n")


class MixAtSnr(unittest.TestCase):
    def test_the_measured_snr_is_the_requested_one(self):
        rng = np.random.default_rng(0)
        speech = tone(32000)
        noise = (rng.standard_normal(9000) * 0.3).astype(np.float32)
        for snr in (0.0, 7.5, 15.0, 30.0):
            out, added = nm.mix_at_snr(speech, noise, snr, 0.3)
            self.assertEqual(len(out), len(speech))
            self.assertAlmostEqual(nm.snr_db(speech, added), snr, places=3)
            np.testing.assert_allclose(out - speech, added, atol=1e-6)

    def test_the_snr_is_kept_when_the_peak_guard_scales_the_clip_down(self):
        speech = tone(16000, amp=0.9)
        noise = np.ones(100, dtype=np.float32)
        out, added = nm.mix_at_snr(speech, noise, 0.0, 0.0)
        self.assertLessEqual(float(np.max(np.abs(out))), nm.PEAK + 1e-6)
        speech_part = out - added
        self.assertAlmostEqual(nm.snr_db(speech_part, added), 0.0, places=3)
        self.assertLess(float(np.max(np.abs(speech_part))), 0.9)       # scaled, not clipped

    def test_a_short_noise_is_looped_from_its_offset(self):
        noise = np.arange(10, dtype=np.float32)
        np.testing.assert_array_equal(nm.looped(noise, 25, 0.35),
                                      np.concatenate([np.arange(3, 10), np.arange(10), np.arange(8)]))

    def test_silent_speech_or_silent_noise_is_returned_unchanged(self):
        out, added = nm.mix_at_snr(np.zeros(100, np.float32), np.ones(10, np.float32), 10.0, 0.0)
        self.assertIsNone(added)
        self.assertFalse(out.any())
        speech = tone(100)
        out, added = nm.mix_at_snr(speech, np.zeros(10, np.float32), 10.0, 0.0)
        self.assertIsNone(added)
        np.testing.assert_array_equal(out, speech)


class Decide(unittest.TestCase):
    def test_same_seed_key_and_pass_give_the_same_plan_and_others_differ(self):
        a = [nm.decide(0, f"{i}|x.wav", 0, 0.5, 0, 30, 100) for i in range(200)]
        self.assertEqual(a, [nm.decide(0, f"{i}|x.wav", 0, 0.5, 0, 30, 100) for i in range(200)])
        self.assertNotEqual(a, [nm.decide(1, f"{i}|x.wav", 0, 0.5, 0, 30, 100) for i in range(200)])
        self.assertNotEqual(a, [nm.decide(0, f"{i}|x.wav", 1, 0.5, 0, 30, 100) for i in range(200)])

    def test_the_share_and_the_snr_range_follow_the_settings(self):
        plans = [nm.decide(0, str(i), 0, 0.5, 0.0, 30.0, 7) for i in range(20000)]
        mixed = [p for p in plans if p is not None]
        self.assertAlmostEqual(len(mixed) / len(plans), 0.5, delta=0.02)
        snrs = np.array([p[0] for p in mixed])
        self.assertGreaterEqual(snrs.min(), 0.0)
        self.assertLessEqual(snrs.max(), 30.0)
        self.assertAlmostEqual(float(snrs.mean()), 15.0, delta=0.5)       # uniform in dB
        self.assertAlmostEqual(float(np.mean(snrs < 10.0)), 1 / 3, delta=0.02)
        self.assertEqual({p[1] for p in mixed}, set(range(7)))
        self.assertTrue(all(0.0 <= p[2] < 1.0 for p in mixed))

    def test_each_pass_draws_its_own_coin_and_its_own_snr(self):
        keys = [f"{i}|x.wav" for i in range(400)]
        p0 = {k: nm.decide(0, k, 0, 0.5, 0, 30, 5) for k in keys}
        p1 = {k: nm.decide(0, k, 1, 0.5, 0, 30, 5) for k in keys}
        mixed0 = {k for k, p in p0.items() if p}
        mixed1 = {k for k, p in p1.items() if p}
        self.assertNotEqual(mixed0, mixed1)
        both = mixed0 & mixed1
        self.assertGreater(len(both), 50)
        self.assertGreater(sum(p0[k][0] != p1[k][0] for k in both), 0.9 * len(both))

    def test_probability_one_mixes_every_row(self):
        self.assertTrue(all(nm.decide(5, str(i), 2, 1.0, 0, 30, 3) is not None for i in range(500)))


class Mixer(unittest.TestCase):
    def test_deterministic_by_seed_key_and_pass(self):
        pool = Pool(self)
        speech = tone(40000)
        a = nm.NoiseMixer(pool.manifest, seed=0, prob=1.0)
        b = nm.NoiseMixer(pool.manifest, seed=0, prob=1.0)
        np.testing.assert_array_equal(a(speech, "3|u.wav", 0, "字"), b(speech, "3|u.wav", 0, "字"))
        self.assertFalse(np.array_equal(a(speech, "3|u.wav", 0, "字"), a(speech, "3|u.wav", 1, "字")))
        c = nm.NoiseMixer(pool.manifest, seed=1, prob=1.0)
        self.assertFalse(np.array_equal(a(speech, "3|u.wav", 0, "字"), c(speech, "3|u.wav", 0, "字")))

    def test_the_mix_has_the_planned_snr(self):
        pool = Pool(self)
        mixer = nm.NoiseMixer(pool.manifest, seed=0, prob=1.0, snr_min=5.0, snr_max=25.0)
        speech = tone(40000)
        for key in ("a", "b", "c", "d"):
            snr, _idx, _off = mixer.plan(key, 0, "字")
            out = mixer(speech, key, 0, "字")
            self.assertAlmostEqual(nm.snr_db(speech, out - speech), snr, places=2)

    def test_an_empty_text_row_is_never_mixed(self):
        pool = Pool(self)
        mixer = nm.NoiseMixer(pool.manifest, seed=0, prob=1.0)
        quiet = tone(16000, amp=0.001)
        for text in ("", "  ", None):
            for epoch in range(3):
                self.assertIs(mixer(quiet, f"{epoch}|ns.wav", epoch, text), quiet)
                self.assertIsNone(mixer.plan(f"{epoch}|ns.wav", epoch, text))
        self.assertEqual(mixer.counts, {"mixed": 0, "clean": 0, "empty_text": 9})
        self.assertIsNot(mixer(quiet, "x", 0, "有字"), quiet)

    def test_the_fingerprint_names_the_pool_and_the_settings(self):
        pool = Pool(self)
        fp = nm.NoiseMixer(pool.manifest, seed=0, prob=0.5).fingerprint()
        self.assertEqual(fp["clips"], 3)
        self.assertEqual(fp["snr_db"], [0.0, 30.0])
        self.assertEqual(len(fp["pool_sha256"]), 64)

    def test_bad_settings_and_bad_pools_are_refused(self):
        pool = Pool(self)
        with self.assertRaises(ValueError):
            nm.NoiseMixer(pool.manifest, seed=0, prob=0.0)
        with self.assertRaises(ValueError):
            nm.NoiseMixer(pool.manifest, seed=0, snr_min=10, snr_max=5)
        empty = os.path.join(pool.dir, "empty.jsonl")
        open(empty, "w").close()
        with self.assertRaises(ValueError):
            nm.NoiseMixer(empty, seed=0)
        wrong = Pool(self, rate=8000)
        mixer = nm.NoiseMixer(wrong.manifest, seed=0, prob=1.0)
        with self.assertRaises(ValueError):
            mixer(tone(1000), "k", 0, "字")


class NonSpeechRows(unittest.TestCase):
    def test_rows_are_empty_text_deterministic_and_within_bounds(self):
        pool = Pool(self, lengths=(16000 * 12, 16000 * 31, 16000 * 2))
        out1 = tempfile.mkdtemp(prefix="r7-ns-")
        out2 = tempfile.mkdtemp(prefix="r7-ns-")
        for d in (out1, out2):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        rows = nm.make_nonspeech_rows(pool.manifest, out1, 60, seed=4, log=lambda *_: None)
        again = nm.make_nonspeech_rows(pool.manifest, out2, 60, seed=4, log=lambda *_: None)
        self.assertEqual(len(rows), 60)
        self.assertTrue(all(r["text"] == "" and r["src"] == "nonspeech" for r in rows))
        for a, b in zip(rows, again):
            self.assertEqual({k: v for k, v in a.items() if k != "audio"},
                             {k: v for k, v in b.items() if k != "audio"})
            x, _ = sf.read(a["audio"], dtype="int16")
            y, rate = sf.read(b["audio"], dtype="int16")
            np.testing.assert_array_equal(x, y)
            self.assertEqual(rate, nm.SR)
            self.assertLessEqual(a["duration"], 30.0)
            self.assertGreater(a["duration"], 0.0)
            self.assertLessEqual(float(np.max(np.abs(x))) / 32768.0, nm.PEAK + 1e-3)
        kinds = {r["kind"] for r in rows}
        self.assertIn("pool", kinds)
        self.assertTrue(kinds & set(nm.SYNTH_KINDS))

    def test_a_full_scale_pool_clip_is_scaled_under_the_peak(self):
        pool = Pool(self, lengths=(16000 * 5,))
        x = np.sign(np.sin(np.arange(16000 * 5) / 7.0)).astype(np.float32) * 0.9999
        sf.write(os.path.join(pool.dir, "wav", "n0.wav"), x, nm.SR, subtype="PCM_16")
        out = tempfile.mkdtemp(prefix="r7-ns-")
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        with mock.patch.object(nm, "GAIN_DB", (-0.05, 0.0)):        # a full-scale clip kept at ~0 dB
            rows = nm.make_nonspeech_rows(pool.manifest, out, 40, seed=2, log=lambda *_: None)
        loud = 0
        for r in rows:
            y, _ = sf.read(r["audio"], dtype="float32")
            self.assertLessEqual(float(np.max(np.abs(y))), nm.PEAK + 1e-3)
            loud += r["kind"] == "pool" and float(np.max(np.abs(y))) > 0.9
        self.assertGreater(loud, 0)          # some gains are near 0 dB: the guard had work to do

    def test_synthetic_levels(self):
        rng = np.random.default_rng(0)
        for kind in ("white", "pink"):
            x = nm.synthetic(kind, 48000, -40.0, rng)
            self.assertAlmostEqual(20 * np.log10(nm.rms(x)), -40.0, places=1)
        self.assertFalse(nm.synthetic("silence", 100, -40.0, rng).any())
        self.assertLessEqual(float(np.max(np.abs(nm.synthetic("dither", 1000, -40.0, rng)))), 1 / 32768 + 1e-9)


if __name__ == "__main__":
    unittest.main()
