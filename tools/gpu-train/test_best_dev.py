#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Tests of best_dev.py, the keeper of the lowest-dev-loss adapter (`--keep-best-dev`).

Run: python -m unittest -v test_best_dev     (from tools/gpu-train; standard library only)
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import best_dev


def writer(tag):
    """A `save(dir)` callback that writes one file whose content says which save made it, plus a
    file named after the tag (so a stale file of an older save would show up)."""
    def save(path):
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, "adapter_model.bin"), "w") as f:
            f.write(tag)
        with open(os.path.join(path, f"only-in-{tag}"), "w") as f:
            f.write("x")
    return save


class BestDevTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="best-dev-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.dir = os.path.join(self.root, "best-dev")

    def content(self):
        with open(os.path.join(self.dir, "adapter_model.bin")) as f:
            return f.read()

    def record(self):
        with open(os.path.join(self.dir, "best.json")) as f:
            return json.load(f)

    def test_the_first_evaluation_is_always_saved(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        self.assertIsNone(keeper.best)
        self.assertTrue(keeper.consider(250, 0.9, writer("s250")))
        self.assertEqual(self.content(), "s250")
        self.assertEqual((keeper.best["step"], keeper.best["value"]), (250, 0.9))

    def test_it_is_saved_at_the_true_minimum_of_a_series_that_goes_down_and_up(self):
        # shaped like v3t: falls, a minimum in the middle, then rises (overfit) with a late dip
        series = [(250, 0.213), (500, 0.200), (1000, 0.196), (1500, 0.1905), (1750, 0.1895),
                  (2000, 0.193), (2500, 0.194), (3500, 0.191), (4250, 0.202)]
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        saves = []
        for step, loss in series:
            if keeper.consider(step, loss, writer(f"s{step}")):
                saves.append(step)
        self.assertEqual(saves, [250, 500, 1000, 1500, 1750])
        self.assertEqual(self.content(), "s1750")
        rec = self.record()
        self.assertEqual((rec["step"], rec["value"], rec["metric"]), (1750, 0.1895, "dev_loss"))
        self.assertEqual(min(l for _s, l in series), rec["value"])

    def test_a_tie_or_a_worse_value_does_not_save_and_does_not_call_save(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        keeper.consider(250, 0.3, writer("a"))
        calls = []
        for step, loss in ((500, 0.3), (750, 0.31)):
            self.assertFalse(keeper.consider(step, loss, lambda p: calls.append(p)))
        self.assertEqual(calls, [])
        self.assertEqual(self.content(), "a")

    def test_a_new_best_replaces_the_whole_directory_no_stale_files(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        keeper.consider(250, 0.3, writer("a"))
        keeper.consider(500, 0.2, writer("b"))
        self.assertEqual(sorted(os.listdir(self.dir)), ["adapter_model.bin", "best.json", "only-in-b"])
        self.assertEqual(sorted(os.listdir(self.root)), ["best-dev"])       # no .tmp / .old left over

    def test_best_json_carries_the_other_numbers_given(self):
        keeper = best_dev.BestDev(self.root, metric="dev_ce")
        keeper.consider(750, 0.25, writer("a"), extra={"dev_loss": 0.31, "dev_ctc": 0.9})
        rec = self.record()
        self.assertEqual((rec["step"], rec["metric"], rec["value"]), (750, "dev_ce", 0.25))
        self.assertEqual((rec["dev_loss"], rec["dev_ctc"]), (0.31, 0.9))
        self.assertIn("saved_at", rec)

    def test_a_restarted_process_restores_the_best_and_only_beats_it_strictly(self):
        best_dev.BestDev(self.root, metric="dev_loss").consider(1750, 0.1895, writer("old"))
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        self.assertIsNone(keeper.best)                       # nothing is assumed until load()
        keeper.load()
        self.assertEqual((keeper.best["step"], keeper.best["value"]), (1750, 0.1895))
        self.assertFalse(keeper.consider(2000, 0.1895, writer("tie")))
        self.assertFalse(keeper.consider(2000, 0.193, writer("worse")))
        self.assertEqual(self.content(), "old")
        self.assertTrue(keeper.consider(3500, 0.191 - 0.01, writer("better")))
        self.assertEqual(self.content(), "better")

    def test_load_with_nothing_saved_yields_no_best(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        keeper.load()
        self.assertIsNone(keeper.best)

    def test_a_different_metric_than_the_saved_one_is_refused_on_load(self):
        best_dev.BestDev(self.root, metric="dev_ce").consider(250, 0.3, writer("a"))
        with self.assertRaises(ValueError) as cm:
            best_dev.BestDev(self.root, metric="dev_loss").load()
        self.assertIn("dev_ce", str(cm.exception))

    def test_a_failing_save_keeps_the_previous_best_and_leaves_no_partial_directory(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        keeper.consider(250, 0.3, writer("good"))

        def failing(path):
            os.makedirs(path)
            with open(os.path.join(path, "half"), "w") as f:
                f.write("x")
            raise OSError(28, "No space left on device")
        with self.assertRaises(OSError):
            keeper.consider(500, 0.2, failing)
        self.assertEqual(self.content(), "good")
        self.assertEqual((keeper.best["step"], keeper.best["value"]), (250, 0.3))   # not advanced
        self.assertEqual(sorted(os.listdir(self.root)), ["best-dev"])
        # and the next improvement is still taken
        self.assertTrue(keeper.consider(750, 0.25, writer("later")))
        self.assertEqual(self.content(), "later")

    def test_a_crash_between_the_two_renames_is_recovered_on_load(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        keeper.consider(250, 0.3, writer("kept"))
        os.rename(self.dir, self.dir + ".old")               # the instant a crash would leave
        os.makedirs(self.dir + ".tmp")                       # and the new one half-written
        again = best_dev.BestDev(self.root, metric="dev_loss")
        again.load()
        self.assertEqual(self.content(), "kept")
        self.assertEqual(again.best["step"], 250)
        self.assertEqual(sorted(os.listdir(self.root)), ["best-dev"])

    def test_a_leftover_old_directory_next_to_a_good_one_is_removed_on_load(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        keeper.consider(250, 0.3, writer("new"))
        os.makedirs(self.dir + ".old")
        best_dev.BestDev(self.root, metric="dev_loss").load()
        self.assertEqual(sorted(os.listdir(self.root)), ["best-dev"])
        self.assertEqual(self.content(), "new")

    def test_a_nan_or_infinite_loss_is_never_the_best(self):
        keeper = best_dev.BestDev(self.root, metric="dev_loss")
        for bad in (float("nan"), float("inf")):
            self.assertFalse(keeper.consider(250, bad, writer("bad")))
        self.assertIsNone(keeper.best)
        self.assertFalse(os.path.exists(self.dir))
        keeper.consider(500, 0.4, writer("ok"))
        self.assertFalse(keeper.consider(750, float("nan"), writer("bad")))
        self.assertEqual(self.content(), "ok")


if __name__ == "__main__":
    unittest.main()
