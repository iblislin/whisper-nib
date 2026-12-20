#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Tests of build_train_mix_r7.py on a small synthetic r6 mix. No torch.

Run: python -m unittest -v test_build_train_mix_r7     (from tools/gpu-train; numpy, soundfile)
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import soundfile as sf

import build_train_mix_r7 as b
from build_train_mix_r6 import audio_digest


class MixR7(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="r7-mix-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        rows = []
        for i, src in enumerate(["ntuml"] * 4 + ["cv17"] * 3 + ["user"] * 2):
            rows.append(self.clip(f"{src}/c{i}.wav", f"第{i}句", 100 + i, src))
        rows.append(dict(rows[-1]))                     # a user copy, as r6 has four
        self.rows = rows
        self.mix = self.write("r6/train_mix.jsonl", rows)
        self.dev = self.write("r6/dev.jsonl", [self.clip("dev/d.wav", "開發", 9, "dev")])
        self.gates()
        os.makedirs(os.path.join(self.tmp, "pool", "wav"))
        with open(os.path.join(self.tmp, "pool", "manifest.jsonl"), "w", encoding="utf-8") as f:
            for i in range(3):
                x = (np.random.default_rng(i).standard_normal(16000 * 3) * 0.1).astype(np.float32)
                sf.write(os.path.join(self.tmp, "pool", "wav", f"p{i}.wav"), x, 16000, subtype="PCM_16")
                f.write(json.dumps({"file": f"wav/p{i}.wav", "sha256": f"p{i}", "dur_s": 3.0}) + "\n")

    def clip(self, rel, text, seed, src):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        x = (np.random.default_rng(seed).standard_normal(8000) * 0.1).astype(np.float32)
        sf.write(path, x, 16000, subtype="PCM_16")
        return {"audio": path, "text": text, "duration": 0.5, "src": src}

    def write(self, rel, rows):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return path

    def gates(self):
        with open(self.mix, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(self.tmp, "r6", "GATES_OK"), "w") as f:
            f.write(f"{sha}  train_mix.jsonl\nabc  dev.jsonl\n")

    def shas(self, *idx):
        path = os.path.join(self.tmp, "drop.txt")
        with open(path, "w") as f:
            for i in idx:
                f.write(audio_digest(self.rows[i]["audio"]) + "\n")
        return path

    def run_build(self, *extra):
        out = os.path.join(self.tmp, "out")
        argv = ["--r6-mix", self.mix, "--r6-dev", self.dev, "--r6-gates", os.path.join(self.tmp, "r6", "GATES_OK"),
                "--workers", "1", "--out-mix", os.path.join(out, "train_mix.jsonl"),
                "--out-dev", os.path.join(out, "dev.jsonl"), "--out-steps", os.path.join(out, "steps.txt"),
                "--out-summary", os.path.join(out, "summary.json"), *extra]
        os.makedirs(out, exist_ok=True)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            b.main(argv)
        with open(os.path.join(out, "train_mix.jsonl"), encoding="utf-8") as f:
            mix = [json.loads(line) for line in f]
        with open(os.path.join(out, "summary.json"), encoding="utf-8") as f:
            return mix, json.load(f)

    def test_noaug_drops_exactly_the_listed_rows_and_keeps_the_order(self):
        mix, s = self.run_build("--drop-audio-sha", self.shas(1, 3))
        self.assertEqual(mix, [r for i, r in enumerate(self.rows) if i not in (1, 3)])
        self.assertEqual(s["dropped"]["rows"], 2)
        self.assertEqual(s["nonspeech"]["rows"], 0)
        self.assertEqual(s["max_steps"], round(1.5 * 8 / 32))

    def test_r7_appends_empty_text_rows_after_the_speech_rows(self):
        mix, s = self.run_build("--drop-audio-sha", self.shas(0), "--nonspeech-rows", "5",
                                "--nonspeech-pool", os.path.join(self.tmp, "pool", "manifest.jsonl"),
                                "--nonspeech-dir", os.path.join(self.tmp, "ns"))
        self.assertEqual(mix[:9], self.rows[1:])
        self.assertEqual([r["text"] for r in mix[9:]], [""] * 5)
        self.assertTrue(all(os.path.isfile(r["audio"]) for r in mix[9:]))
        self.assertEqual(s["mix"]["nonspeech"]["rows"], 5)
        self.assertEqual(s["max_steps"], round(1.5 * 14 / 32))

    def test_a_hash_that_is_not_in_the_mix_or_not_in_the_drop_source_stops_the_build(self):
        missing = os.path.join(self.tmp, "missing.txt")
        with open(missing, "w") as f:
            f.write("0" * 64 + "\n")
        with self.assertRaises(SystemExit):
            self.run_build("--drop-audio-sha", missing)
        with self.assertRaises(SystemExit):                    # row 5 is cv17, not ntuml
            self.run_build("--drop-audio-sha", self.shas(5))

    def test_a_hash_found_twice_stops_the_build(self):
        with self.assertRaises(SystemExit):                    # rows 7..9 share audio, but are user
            self.run_build("--drop-audio-sha", self.shas(8), "--drop-src", "user")

    def test_a_mix_changed_after_its_gates_is_refused(self):
        with open(self.mix, "a", encoding="utf-8") as f:
            f.write(json.dumps(self.rows[0]) + "\n")
        with self.assertRaises(SystemExit):
            self.run_build()

    def test_an_r6_mix_with_an_empty_text_is_refused(self):
        rows = [dict(self.rows[0], text="")] + self.rows[1:]
        self.write("r6/train_mix.jsonl", rows)
        self.gates()
        with self.assertRaises(SystemExit):
            self.run_build()


if __name__ == "__main__":
    unittest.main()
