#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Merging from the best-dev adapter (`merge_adapter.py --best-dev`, `merge_and_convert.sh --best-dev`).

Run: python -m unittest -v test_merge_best_dev     (from tools/gpu-train; needs torch, peft, transformers)
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import torch
from safetensors.torch import load_file

import merge_adapter
import test_resumable_train as trt


def merged_tensors(model_dir):
    return load_file(os.path.join(model_dir, "model.safetensors"))


class MergeBestDevTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="merge-best-dev-")
        cls.base = trt.make_base(cls.tmp)
        cls.ckpt = os.path.join(cls.tmp, "run")
        trt.run_leg(cls.base, cls.ckpt, max_steps=4, checkpoint_every=2, keep_last=2)
        cls.early = os.path.join(cls.ckpt, "ckpt-2", "adapter")     # the "best" one
        cls.final = os.path.join(cls.ckpt, "ckpt-4", "adapter")     # what a plain merge would take
        best = os.path.join(cls.ckpt, "best-dev")
        shutil.copytree(cls.early, best)
        with open(os.path.join(best, "best.json"), "w") as f:
            json.dump({"step": 2, "metric": "dev_loss", "value": 0.19}, f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def merge(self, name, adapter, **kw):
        out = os.path.join(self.tmp, name)
        merge_adapter.merge_adapter(adapter, out, self.base, dtype=torch.float32,
                                    save_processor=False, **kw)
        return merged_tensors(out)

    def test_the_two_adapters_really_merge_to_different_models(self):
        # the control: without it "best-dev was used" could not be told from "the final was used"
        a, b = self.merge("early", self.early), self.merge("final", self.final)
        self.assertTrue(any(not torch.equal(a[k], b[k]) for k in a))

    def test_resolve_adapter_dir(self):
        self.assertEqual(merge_adapter.resolve_adapter_dir(self.final, best_dev=False), self.final)
        self.assertEqual(merge_adapter.resolve_adapter_dir(self.ckpt, best_dev=True),
                         os.path.join(self.ckpt, "best-dev"))

    def test_best_dev_merges_the_best_adapter_not_the_final_one(self):
        want = self.merge("early2", self.early)
        got = self.merge("viabest", self.ckpt, best_dev=True)
        for k in want:
            self.assertTrue(torch.equal(want[k], got[k]), k)
        final = self.merge("final2", self.final)
        self.assertTrue(any(not torch.equal(final[k], got[k]) for k in got))

    def test_the_default_is_unchanged_a_checkpoint_dir_is_not_an_adapter(self):
        with self.assertRaises(Exception):
            self.merge("wrong", self.ckpt)               # no --best-dev: the path must be an adapter dir

    def test_best_dev_without_a_best_dev_directory_is_an_error_not_a_silent_fallback(self):
        empty = os.path.join(self.tmp, "no-best")
        os.makedirs(os.path.join(empty, "ckpt-4"))
        with self.assertRaises(FileNotFoundError) as cm:
            merge_adapter.resolve_adapter_dir(empty, best_dev=True)
        self.assertIn("best-dev", str(cm.exception))

    def test_cli_flag_is_parsed_and_the_old_usage_still_works(self):
        calls = []
        real = merge_adapter.merge_adapter
        merge_adapter.merge_adapter = lambda a, m, b, **k: calls.append((a, m, b, k)) or ["k"]
        try:
            self.assertEqual(merge_adapter.main(["x", self.final, "/m", "BASE"]), 0)
            self.assertEqual(merge_adapter.main(["x", "--best-dev", self.ckpt, "/m"]), 0)
            self.assertEqual(merge_adapter.main(["x", "--best-dev"]), 2)
        finally:
            merge_adapter.merge_adapter = real
        self.assertEqual(calls[0][:3], (self.final, "/m", "BASE"))
        self.assertFalse(calls[0][3].get("best_dev"))
        self.assertEqual(calls[1][:3], (self.ckpt, "/m", merge_adapter.DEFAULT_BASE))
        self.assertTrue(calls[1][3]["best_dev"])
        self.assertEqual(len(calls), 2)


class ShellWrapperTests(unittest.TestCase):
    """merge_and_convert.sh with the real python3 / converter replaced by recording stubs."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="merge-sh-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp, "calls.txt")
        for name in ("python3", "ct2-transformers-converter"):
            path = os.path.join(self.bin, name)
            with open(path, "w") as f:
                f.write(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n')
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def run_sh(self, *args):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"])
        subprocess.run(["bash", os.path.join(HERE, "merge_and_convert.sh"), *args], env=env, check=True,
                       stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        with open(self.log) as f:
            return [l.strip() for l in f]

    def test_default_usage_calls_merge_adapter_exactly_as_before(self):
        calls = self.run_sh("/ad", "/merged", "/ct2", "some/base")
        merge = [c for c in calls if "merge_adapter.py" in c]
        self.assertEqual(len(merge), 1)
        self.assertTrue(merge[0].endswith("merge_adapter.py /ad /merged some/base"), merge[0])
        self.assertNotIn("--best-dev", merge[0])
        self.assertTrue(any("--model /merged --output_dir /ct2" in c for c in calls))

    def test_best_dev_flag_is_passed_through_before_the_positionals(self):
        calls = self.run_sh("--best-dev", "/ckptdir", "/merged", "/ct2")
        merge = [c for c in calls if "merge_adapter.py" in c]
        self.assertTrue(merge[0].endswith(
            "merge_adapter.py --best-dev /ckptdir /merged openai/whisper-large-v3-turbo"), merge[0])
        self.assertTrue(any("--model /merged --output_dir /ct2" in c for c in calls))

    def test_the_script_parses(self):
        subprocess.run(["bash", "-n", os.path.join(HERE, "merge_and_convert.sh")], check=True)


if __name__ == "__main__":
    unittest.main()
