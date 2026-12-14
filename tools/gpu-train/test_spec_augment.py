#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests of spec_augment.py (SpecAugment on the log-mel input of the trainer, #91 recipe).

Run: python -m unittest -v test_spec_augment     (from tools/gpu-train; needs only torch)
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import torch

import spec_augment as sa

B, M, T = 4, 128, 300          # batch, mel bins, frames (a real window is 3000; shorter is the same code)


def feats(seed=0):
    g = torch.Generator()
    g.manual_seed(seed)
    return torch.randn(B, M, T, generator=g) + 5.0     # +5: no accidental zeros, masked cells stand out


def bands(mask_1d):
    """[(start, length)] of the runs of True in a 1-D bool tensor."""
    out, start = [], None
    for i, v in enumerate(mask_1d.tolist() + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i - start))
            start = None
    return out


class SpecAugmentTests(unittest.TestCase):
    def test_nothing_requested_returns_the_input_values_untouched(self):
        x = feats()
        for kw in ({}, dict(num_freq_masks=0, num_time_masks=0),
                   dict(freq_mask_param=0, time_mask_param=0, num_freq_masks=2, num_time_masks=2)):
            with self.subTest(kw):
                self.assertTrue(torch.equal(sa.spec_augment(x, **kw), x))

    def test_nothing_requested_does_not_touch_the_rng(self):
        torch.manual_seed(3)
        before = torch.get_rng_state()
        sa.spec_augment(feats())
        self.assertTrue(torch.equal(before, torch.get_rng_state()))

    def test_masked_cells_are_zero_and_every_other_cell_is_unchanged(self):
        x = feats()
        torch.manual_seed(1)
        y = sa.spec_augment(x, freq_mask_param=20, time_mask_param=40, num_freq_masks=2,
                            num_time_masks=2)
        zero = y == 0
        self.assertTrue(zero.any())
        self.assertTrue(torch.equal(y[~zero], x[~zero]))
        self.assertEqual(y.shape, x.shape)

    def test_the_input_tensor_is_not_modified_in_place(self):
        x = feats()
        keep = x.clone()
        torch.manual_seed(1)
        sa.spec_augment(x, freq_mask_param=20, time_mask_param=40, num_freq_masks=2, num_time_masks=2)
        self.assertTrue(torch.equal(x, keep))

    def test_frequency_masks_are_whole_bands_within_the_limits(self):
        x = feats()
        torch.manual_seed(2)
        y = sa.spec_augment(x, freq_mask_param=15, num_freq_masks=2)
        for i in range(B):
            rows = (y[i] == 0).all(dim=1)               # a row of zeros across every frame
            self.assertTrue(rows.any(), f"sample {i} has no masked band")
            self.assertTrue(torch.equal((y[i] == 0), rows[:, None].expand(M, T)), "not whole rows")
            runs = bands(rows)
            self.assertLessEqual(sum(n for _s, n in runs), 2 * 15)
            self.assertTrue(all(n <= 2 * 15 for _s, n in runs))     # two adjacent bands may merge

    def test_time_masks_are_whole_bands_within_the_limits(self):
        x = feats()
        torch.manual_seed(2)
        y = sa.spec_augment(x, time_mask_param=30, num_time_masks=3)
        for i in range(B):
            cols = (y[i] == 0).all(dim=0)
            self.assertTrue(cols.any())
            self.assertTrue(torch.equal((y[i] == 0), cols[None, :].expand(M, T)), "not whole columns")
            self.assertLessEqual(int(cols.sum()), 3 * 30)

    def test_width_covers_zero_to_param_inclusive_and_masks_stay_inside(self):
        torch.manual_seed(5)
        widths = set()
        for _ in range(400):
            y = sa.spec_augment(torch.ones(1, 8, 20), time_mask_param=3, num_time_masks=1)
            n = int((y[0, 0] == 0).sum())
            widths.add(n)
            self.assertEqual(y.shape, (1, 8, 20))
        self.assertEqual(widths, {0, 1, 2, 3})

    def test_a_mask_can_reach_the_last_row_and_the_last_frame(self):
        torch.manual_seed(5)
        last_row = last_col = False
        for _ in range(600):
            y = sa.spec_augment(torch.ones(1, 6, 9), freq_mask_param=2, time_mask_param=2,
                                num_freq_masks=1, num_time_masks=1)
            last_row |= bool((y[0, -1] == 0).all())
            last_col |= bool((y[0, :, -1] == 0).all())
        self.assertTrue(last_row and last_col)

    def test_samples_of_a_batch_get_different_masks(self):
        torch.manual_seed(4)
        y = sa.spec_augment(torch.ones(6, 64, 64), freq_mask_param=20, time_mask_param=20,
                            num_freq_masks=1, num_time_masks=1)
        patterns = {tuple((y[i] == 0).flatten().nonzero().flatten().tolist()) for i in range(6)}
        self.assertGreater(len(patterns), 3)

    def test_same_seed_same_masks_and_the_next_call_differs(self):
        x = feats()
        kw = dict(freq_mask_param=20, time_mask_param=40, num_freq_masks=2, num_time_masks=2)
        torch.manual_seed(11)
        a, a2 = sa.spec_augment(x, **kw), sa.spec_augment(x, **kw)
        torch.manual_seed(11)
        b = sa.spec_augment(x, **kw)
        self.assertTrue(torch.equal(a, b))
        self.assertFalse(torch.equal(a, a2))

    def test_the_number_of_random_draws_does_not_depend_on_the_drawn_widths(self):
        # a resume replays the RNG, so the stream position after a call must be a function of the
        # shapes and settings only
        from unittest import mock
        kw = dict(freq_mask_param=20, time_mask_param=40, num_freq_masks=2, num_time_masks=2)
        real_rand = torch.rand
        counts = set()
        for seed in range(30):
            drawn = [0]

            def counting_rand(*size, **k):
                out = real_rand(*size, **k)
                drawn[0] += out.numel()
                return out
            torch.manual_seed(seed)
            with mock.patch.object(torch, "rand", counting_rand):
                sa.spec_augment(feats(), **kw)
            counts.add(drawn[0])
        self.assertEqual(counts, {B * (2 + 2) * 2})       # (width, start) per mask per sample

    def test_time_masks_stay_inside_the_valid_frames_of_each_sample(self):
        # Whisper pads every clip to 30 s: a mask drawn over the padding would do nothing
        valid = torch.tensor([20, 100, 300, 1])
        torch.manual_seed(8)
        for _ in range(50):
            y = sa.spec_augment(torch.ones(B, M, T), time_mask_param=60, num_time_masks=3,
                                valid_frames=valid)
            for i in range(B):
                cols = (y[i] == 0).all(dim=0)
                self.assertFalse(bool(cols[int(valid[i]):].any()), f"sample {i} masked its padding")

    def test_a_time_mask_wider_than_the_clip_is_clipped_to_the_clip(self):
        torch.manual_seed(8)
        hit_whole_clip = False
        for _ in range(300):
            y = sa.spec_augment(torch.ones(1, 4, 50), time_mask_param=40, num_time_masks=1,
                                valid_frames=torch.tensor([5]))
            cols = (y[0] == 0).all(dim=0)
            self.assertFalse(bool(cols[5:].any()))
            hit_whole_clip |= bool(cols[:5].all())
        self.assertTrue(hit_whole_clip)

    def test_valid_frames_do_not_change_how_many_random_numbers_are_drawn(self):
        kw = dict(freq_mask_param=20, time_mask_param=40, num_freq_masks=2, num_time_masks=2)
        torch.manual_seed(5)
        sa.spec_augment(feats(), **kw)
        a = torch.get_rng_state()
        torch.manual_seed(5)
        sa.spec_augment(feats(), valid_frames=torch.tensor([10, 20, 30, 40]), **kw)
        self.assertTrue(torch.equal(a, torch.get_rng_state()))

    def test_frequency_masks_ignore_valid_frames(self):
        torch.manual_seed(2)
        y = sa.spec_augment(feats(), freq_mask_param=15, num_freq_masks=1,
                            valid_frames=torch.tensor([10, 10, 10, 10]))
        rows = (y[0] == 0).all(dim=1)
        self.assertTrue(torch.equal((y[0] == 0), rows[:, None].expand(M, T)))

    def test_bad_settings_are_refused(self):
        x = feats()
        for kw in (dict(freq_mask_param=-1), dict(time_mask_param=-1), dict(num_freq_masks=-1),
                   dict(freq_mask_param=M + 1, num_freq_masks=1),
                   dict(time_mask_param=T + 1, num_time_masks=1)):
            with self.subTest(kw), self.assertRaises(ValueError):
                sa.spec_augment(x, **kw)

    def test_works_on_the_device_of_the_features_and_keeps_dtype(self):
        x = feats().to(torch.float16)
        torch.manual_seed(1)
        y = sa.spec_augment(x, freq_mask_param=10, time_mask_param=10, num_freq_masks=1,
                            num_time_masks=1)
        self.assertEqual((y.dtype, y.device), (torch.float16, x.device))


class EnabledTests(unittest.TestCase):
    def test_enabled_only_when_a_mask_can_actually_remove_something(self):
        self.assertFalse(sa.is_enabled(0, 0, 0, 0))
        self.assertFalse(sa.is_enabled(27, 100, 0, 0))        # no masks requested
        self.assertFalse(sa.is_enabled(0, 0, 2, 2))           # width 0 everywhere
        self.assertTrue(sa.is_enabled(27, 0, 2, 0))
        self.assertTrue(sa.is_enabled(0, 40, 0, 2))


if __name__ == "__main__":
    unittest.main()
