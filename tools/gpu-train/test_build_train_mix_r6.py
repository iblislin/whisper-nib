#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Tests of build_train_mix_r6.py on a small synthetic data tree. No torch.

Run: python -m unittest -v test_build_train_mix_r6     (from tools/gpu-train; numpy, soundfile)
"""
import contextlib
import io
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

import build_train_mix_r6 as b


class MixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="r6-mix-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.speakers = {}
        ntuml = [self.clip(f"ntuml2021/n{i}.wav", f"英文 MR 第{i}句", 100 + i) for i in range(2)]
        # cv17: c0 is clean, c1 has a test sentence under other punctuation, c2 has a test speaker
        cv17 = [self.clip("cv-real/wav/c0.flac", "乾淨的句子", 110, speaker="s0"),
                self.clip("cv-real/wav/c1.flac", "測試，句子。", 111, speaker="s1"),
                self.clip("cv-real/wav/c2.flac", "另一句", 112, speaker="test-speaker")]
        old_user = [self.clip("old-user/u.wav", "舊的", 120)]
        self.write("base_mix.jsonl", ntuml + cv17 + old_user)
        self.write("dev.jsonl", [self.clip("cv-real/dev/d0.flac", "開發集句子", 130, speaker="s0")])
        self.agreed = []
        self.cv25("k0", "新的句子！", 140)                                # kept, label normalised
        self.cv25("k1", "說話者重疊", 141, speaker="test-speaker")
        self.cv25("k2", "標註不同", 142, ref="測試句子")                   # its own reference is a test sentence
        self.cv25("k3", "聲音相同", 900)                                 # the test clip's samples, another name
        self.cv25("k4", "開發集句子。", 144)                              # a dev sentence
        self.cv25("c0", "乾淨的句子", 110)                               # already in cv17
        self.cv25("k5", "自己的測試集", 145, split="test")
        self.cv25("k6", "評估集聲音", 901)                               # the own evaluation clip's samples
        self.write("cv25/agreed.jsonl", self.agreed)
        test = self.clip("cvtest/wav/t0.wav", "測試句子", 900, speaker="test-speaker")
        self.write("cvtest/manifest.jsonl", [dict(test, audio="wav/t0.wav")])
        own = self.clip("own/wav/o0.wav", "我的評估句", 901)
        self.write("own/records.jsonl", [dict(own, audio="o0.wav")])
        os.makedirs(self.p("tsv"))
        with open(self.p("tsv", "validated.tsv"), "w", encoding="utf-8") as f:
            f.write("client_id\tpath\n" + "".join(f"{s}\t{i}.mp3\n" for i, s in self.speakers.items()))
        self.user("user", ["甲", "乙"], 150)
        self.user("extra", ["丙"], 160)

    def p(self, *parts):
        return os.path.join(self.tmp, *parts)

    def write(self, name, rows):
        os.makedirs(os.path.dirname(self.p(name)), exist_ok=True)
        with open(self.p(name), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)

    def clip(self, name, text, seed, speaker=None):
        path = self.p(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = (np.random.RandomState(seed).randn(1600) * 3000).astype("int16")
        sf.write(path, data, 16000, subtype="PCM_16")
        if speaker:
            self.speakers[b.clip_id(name)] = speaker
        return {"audio": path, "text": text, "duration": 0.1}

    def cv25(self, name, text, seed, speaker=None, ref=None, split="none"):
        row = self.clip(f"cv25/wav/{name}.wav", text, seed, speaker or self.speakers.get(name) or f"sp-{name}")
        self.agreed.append(dict(row, audio=f"wav/{name}.wav", id=name, cv25_split=split, cv_ref_text=ref or text))

    def user(self, name, texts, seed):
        rows = [dict(self.clip(f"{name}/wav/{name}{i}.wav", t, seed + i), audio=f"{name}{i}.wav")
                for i, t in enumerate(texts)]
        self.write(f"{name}/user_set.jsonl", rows)

    def build(self, *extra, out="out", user_dirs=("user",)):
        argv = ["--base-mix", self.p("base_mix.jsonl"), "--dev", self.p("dev.jsonl"),
                "--cv25-agreed", self.p("cv25/agreed.jsonl"), "--cv25-root", self.p("cv25"),
                "--cv25-tsv-dir", self.p("tsv"), "--heldout-cv", self.p("cvtest/manifest.jsonl"),
                "--heldout", self.p("own/records.jsonl"), self.p("own/wav"), "--workers", "1",
                "--out-mix", self.p(out, "mix.jsonl"), "--out-dev", self.p(out, "dev.jsonl"),
                "--out-steps", self.p(out, "steps.txt"), "--out-summary", self.p(out, "summary.json"), *extra]
        for d in user_dirs:
            argv += ["--user-dir", self.p(d)]
        with contextlib.redirect_stdout(io.StringIO()) as said:
            b.main(argv)
        with open(self.p(out, "mix.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        with open(self.p(out, "summary.json"), encoding="utf-8") as f:
            return rows, json.load(f), said.getvalue()

    def test_only_clean_rows_stay_and_every_rule_is_counted(self):
        rows, summary, said = self.build()
        names = [b.clip_id(r["audio"]) for r in rows]
        self.assertEqual(names, ["n0", "n1", "c0", "k0"] + ["user0", "user1"] * 4)
        self.assertEqual(summary["sources"]["cv17"]["hits_by_rule"], {"sentence": 1, "speaker": 1})
        self.assertEqual(summary["sources"]["cv25"]["hits_by_rule"],
                         {"speaker": 1, "sentence": 1, "audio": 2, "dev_sentence": 1})
        self.assertEqual(summary["cv25_not_candidates"], {"already_in_cv17": 1, "cv25_own_dev_or_test": 1})
        self.assertEqual(summary["hits_in_the_finished_mix"], 0)
        self.assertEqual(summary["base_mix_user_rows_replaced"], 1)
        self.assertEqual(rows[3]["text"], "新的句子。")
        self.assertEqual(summary["max_steps"], round(1.5 * 12 / 32))
        for text in ("新的句子", "甲", "test-speaker", "user0"):
            self.assertNotIn(text, said)

    def test_a_second_user_set_is_appended_and_changes_no_other_row(self):
        plain, _s, _ = self.build()
        more, summary, _ = self.build(out="more", user_dirs=("user", "extra"))
        self.assertEqual(more[:len(plain)], plain)
        self.assertEqual([b.clip_id(r["audio"]) for r in more[len(plain):]], ["extra0"] * 4)
        self.assertEqual(summary["user_sets"], [2, 1])

    def test_a_check_that_finds_nothing_stops_the_build(self):
        real = b.HeldOut.hits
        for rule in ("id", "sentence", "speaker", "audio"):
            def blind(this, *a, _rule=rule, **k):
                return real(this, *a, **k) - {_rule}
            with self.subTest(rule), mock.patch.object(b.HeldOut, "hits", blind), \
                    self.assertRaisesRegex(SystemExit, f"positive control FAILED: the {rule} check"):
                self.build()

    def test_a_user_clip_of_the_evaluation_set_stops_the_build(self):
        shutil.copy(self.p("own/wav/o0.wav"), self.p("user/wav/user0.wav"))
        with self.assertRaisesRegex(SystemExit, "1 user clips have the audio of an evaluation"):
            self.build()

    def test_a_user_clip_that_says_a_held_out_sentence_is_dropped_in_every_copy(self):
        self.user("said", ["甲", "測試，句子！"], 170)
        rows, summary, _ = self.build(user_dirs=("said",))
        self.assertEqual([b.clip_id(r["audio"]) for r in rows if r["src"] == "user"], ["said0"] * 4)
        self.assertEqual(summary["sources"]["user"]["hits_by_rule"], {"sentence": 1})

    def test_an_unknown_speaker_and_an_unreadable_held_out_clip_are_errors_not_passes(self):
        with open(self.p("tsv", "validated.tsv"), encoding="utf-8") as f:
            lines = f.readlines()
        with open(self.p("tsv", "validated.tsv"), "w", encoding="utf-8") as f:
            f.writelines(line for line in lines if "\tk0.mp3" not in line)
        with self.assertRaisesRegex(SystemExit, "no speaker"):
            self.build()
        with open(self.p("tsv", "validated.tsv"), "w", encoding="utf-8") as f:
            f.writelines(lines)
        with open(self.p("own/wav/o0.wav"), "wb") as f:
            f.write(b"broken")
        with self.assertRaisesRegex(SystemExit, "audio check would be incomplete"):
            self.build()


if __name__ == "__main__":
    unittest.main()
