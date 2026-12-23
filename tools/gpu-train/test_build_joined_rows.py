#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests for build_joined_rows.py (#145) on made-up clips.

Run (needs numpy and soundfile):
    python -m unittest -v test_build_joined_rows        # from tools/gpu-train
"""
import contextlib
import hashlib
import io
import json
import os
import random
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import soundfile as sf

import build_joined_rows as b


class Parts(unittest.TestCase):
    def test_texts_are_joined_as_they_are_with_a_space_only_between_latin(self):
        self.assertEqual(b.join_texts(["今天天氣很好", "請打開檔案。", "用 git", "push 3", "次"]),
                         "今天天氣很好請打開檔案。用 git push 3次")

    def test_audio_keeps_every_clip_and_the_pause_is_at_the_quiet_level(self):
        t = np.arange(16000) / 16000
        loud = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        loud[-3200:] = 0.01 * np.sin(2 * np.pi * 440 * t[-3200:])
        y = b.join_audio([loud, loud], [0.0, 1.0], 1) / 32768
        self.assertEqual(len(y), 3 * 16000)
        np.testing.assert_allclose(y[200:15900], loud[200:15900], atol=1e-4)
        np.testing.assert_allclose(y[32200:47900], loud[200:15900], atol=1e-4)
        rms = float(np.sqrt((y[16000:32000] ** 2).mean()))
        self.assertAlmostEqual(rms, 0.01 / np.sqrt(2), delta=0.002)

    def test_pauses_cover_almost_nothing_to_three_seconds(self):
        rng = random.Random(0)
        p = [b.draw_pause(rng) for _ in range(8000)]
        self.assertAlmostEqual(sum(x <= 0.05 for x in p) / len(p), 0.25, delta=0.02)
        self.assertGreater(max(p), 2.5)
        self.assertLessEqual(max(p), 3.0)

    def test_the_lecture_is_the_group_of_an_ntuml_clip(self):
        row = {"src": "ntuml", "audio": "/x/12623_clips_week5_3-clips_547-week5_3.wav.wav"}
        self.assertEqual(b.group_of(row, {}), "week5_3")


class Build(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = tmp.name
        rng = np.random.default_rng(0)
        rows, tsv = [], ["client_id\tpath"]

        def clip(src, name, text, seconds):
            path = os.path.join(self.d, name)
            sf.write(path, rng.standard_normal(int(seconds * 16000)) * 0.05, 16000, subtype="PCM_16")
            rows.append({"audio": path, "text": text, "duration": seconds, "src": src})
        self.owner = {}
        for src in ("cv17", "cv25"):
            for i in range(24):
                name, who = f"common_voice_zh-TW_{src}{i:02d}", f"{src}-{i % 2}"
                clip(src, name + ".wav", f"〈{src}{i}〉", 3.0 + i % 3)
                tsv.append(f"{who}\t{name}.mp3")
                self.owner[f"〈{src}{i}〉"] = who
        for i in range(12):
            clip("ntuml", f"{i:05d}_clips_week1_{i % 2}-clips_{i}-week1_{i % 2}.wav.wav", f"〈n{i}〉", 4.0)
            self.owner[f"〈n{i}〉"] = f"week1_{i % 2}"
        for i in range(8):
            clip("user", f"u{i}.wav", f"〈u{i}〉", 5.0)
            self.owner[f"〈u{i}〉"] = "user"
        rows += [dict(r) for r in rows if r["src"] == "user"]
        rows.append({"audio": "/none.wav", "text": "", "duration": 2.0, "src": "nonspeech"})
        self.rows = rows
        self.mix = self.write("train_mix.jsonl", rows)
        with open(os.path.join(self.d, "GATES_OK"), "w") as f:
            f.write(hashlib.sha256(open(self.mix, "rb").read()).hexdigest() + "  train_mix.jsonl\n")
        with open(os.path.join(self.d, "validated.tsv"), "w", encoding="utf-8") as f:
            f.write("\n".join(tsv) + "\n")
        sf.write(os.path.join(self.d, "test0.wav"), rng.standard_normal(16000) * 0.05, 16000, subtype="PCM_16")
        self.held = self.write("held.jsonl", [{"audio": "test0.wav", "text": "x", "duration": 1.0}])

    def write(self, name, rows):
        path = os.path.join(self.d, name)
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        return path

    def run_it(self, held=None):
        out = os.path.join(self.d, "out.jsonl")
        with contextlib.redirect_stdout(io.StringIO()):
            b.main(["--mix", self.mix, "--gates", os.path.join(self.d, "GATES_OK"), "--cv-tsv-dir", self.d,
                    "--heldout", f"t={held or self.held}:{self.d}", "--rows", "50", "--workers", "1",
                    "--wav-dir", os.path.join(self.d, "wav"), "--out-mix", out,
                    "--out-summary", os.path.join(self.d, "summary.json")])
        with open(out, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def test_the_old_rows_stay_and_the_joins_are_long_and_of_one_speaker(self):
        got = self.run_it()
        self.assertEqual(got[:len(self.rows)], self.rows)
        joined = got[len(self.rows):]
        self.assertEqual(len(joined), 50)
        for r in joined:
            info = sf.info(r["audio"])
            self.assertAlmostEqual(info.duration, r["duration"], places=2)
            self.assertTrue(14.99 <= r["duration"] <= 29.1, r["duration"])
            pieces = [p + "〉" for p in r["text"].split("〉") if p]
            self.assertEqual(len(pieces), r["pieces"])
            self.assertEqual(len(set(pieces)), r["pieces"])            # no clip twice in one row
            self.assertEqual(len({self.owner[p] for p in pieces}), 1)
        self.assertEqual({r["joined_from"] for r in joined}, set(b.SHARES))

    def test_a_clip_that_is_also_held_out_stops_the_build(self):
        held = self.write("held2.jsonl", [{"audio": r["audio"], "text": "x"} for r in self.rows[:24]])
        with self.assertRaisesRegex(SystemExit, "held-out set"):
            self.run_it(held)
        self.assertFalse(os.path.exists(os.path.join(self.d, "out.jsonl")))

    def test_a_mix_that_did_not_pass_its_gates_is_refused(self):
        with open(self.mix, "a", encoding="utf-8") as f:
            f.write("\n")
        with self.assertRaisesRegex(SystemExit, "gates passed"):
            self.run_it()


if __name__ == "__main__":
    unittest.main()
