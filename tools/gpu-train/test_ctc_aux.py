#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests for ctc_aux.py (issue #91, phase 1): the tolerant CTC loss, the character set and the
loss combination. The training / resume / export behaviour is in test_resumable_train.py and
test_ctc_export.py.

Run (needs torch only):
    python -m unittest -v test_ctc_aux        # from tools/gpu-train
"""
import itertools
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import torch
import torch.nn.functional as F

import ctc_aux


def random_log_probs(T, N, C, seed, dtype=torch.float32, requires_grad=False):
    g = torch.Generator().manual_seed(seed)
    logits = torch.randn(T, N, C, generator=g, dtype=dtype, requires_grad=requires_grad)
    return logits, logits.log_softmax(-1)


def brute_force_nll(log_probs, target_sets, blank=0):
    """-log of the summed probability of every frame alignment of `target_sets`, one sample.

    log_probs: (T, C). An alignment gives every frame either blank or a target position; each
    position must fill ONE run of consecutive frames, in order, all positions present. Two
    neighbouring positions may touch without a blank between them unless their sets are equal (the
    CTC rule for a repeated label). A frame on a position with set S has probability
    sum(p[s] for s in S). Written without any reference to virtual classes."""
    T = log_probs.shape[0]
    p = log_probs.double().exp()
    sets = [frozenset(s) for s in target_sets]
    U = len(sets)
    total = 0.0
    for frames in itertools.product(range(U + 1), repeat=T):     # 0 = blank, k = position k (1-based)
        runs = []                                                # [position, first frame, last frame]
        for t, k in enumerate(frames):
            if k == 0:
                continue
            if runs and runs[-1][0] == k and runs[-1][2] == t - 1:
                runs[-1][2] = t
            else:
                runs.append([k, t, t])
        if [r[0] for r in runs] != list(range(1, U + 1)):
            continue
        if any(runs[i][2] + 1 == runs[i + 1][1] and sets[runs[i][0] - 1] == sets[runs[i + 1][0] - 1]
               for i in range(U - 1)):
            continue
        prob = 1.0
        for t, k in enumerate(frames):
            prob *= float(p[t, blank]) if k == 0 else sum(float(p[t, s]) for s in sets[k - 1])
        total += prob
    return -math.log(total) if total > 0 else math.inf


class SingleSymbolSetsEqualStockCTC(unittest.TestCase):
    def check(self, T, N, C, target_lens, input_lens, seed):
        _, lp = random_log_probs(T, N, C, seed)
        g = torch.Generator().manual_seed(seed + 100)
        targets = [torch.randint(1, C, (n,), generator=g).tolist() for n in target_lens]
        flat = torch.tensor([i for t in targets for i in t], dtype=torch.long)
        sets = [[{i} for i in t] for t in targets]
        for reduction in ("none", "mean", "sum"):
            expected = F.ctc_loss(lp, flat, torch.tensor(input_lens), torch.tensor(target_lens),
                                  blank=0, reduction=reduction, zero_infinity=True)
            got = ctc_aux.tolerant_ctc_loss(lp, sets, torch.tensor(input_lens), blank=0,
                                            reduction=reduction, zero_infinity=True)
            torch.testing.assert_close(got, expected, rtol=0, atol=1e-6)

    def test_random_batches_of_different_lengths(self):
        cases = [(12, 1, 6, [3], [12]), (20, 4, 9, [5, 2, 7, 1], [20, 17, 20, 9]),
                 (30, 3, 40, [10, 10, 4], [30, 30, 25]), (9, 2, 5, [4, 0], [9, 9])]
        for i, (T, N, C, tl, il) in enumerate(cases):
            with self.subTest(T=T, N=N, C=C):
                self.check(T, N, C, tl, il, seed=i)


class MatchesBruteForcePathEnumeration(unittest.TestCase):
    def nll(self, lp, sets):
        return ctc_aux.tolerant_ctc_loss(lp, [sets], torch.tensor([lp.shape[0]]), reduction="none").item()

    def test_brute_force_reference_agrees_with_stock_ctc_on_single_symbols(self):
        # Validates the reference itself, so a matching tolerant loss means something.
        _, lp = random_log_probs(6, 1, 5, seed=3, dtype=torch.float64)
        for seq in ([1], [1, 2], [2, 2], [1, 2, 1], [3, 3, 4]):
            stock = F.ctc_loss(lp, torch.tensor([seq]), torch.tensor([6]), torch.tensor([len(seq)]),
                               reduction="sum")
            self.assertAlmostEqual(brute_force_nll(lp[:, 0], [{s} for s in seq]), stock.item(), places=9)

    def test_alternative_symbols_match_the_sum_over_all_alignments(self):
        cases = [[{1, 2}], [{1, 2}, {3}], [{3}, {2, 4}, {1}], [{1, 2}, {1, 2}], [{1, 2, 3}, {3, 4}],
                 [{1}, {1, 2}], [{2, 4}, {2, 4}, {2, 4}]]
        for seed, sets in enumerate(cases):
            with self.subTest(sets=sets):
                _, lp = random_log_probs(7, 1, 5, seed=seed + 10, dtype=torch.float64)
                self.assertAlmostEqual(self.nll(lp, sets), brute_force_nll(lp[:, 0], sets), places=9)

    def test_batch_of_samples_with_different_sets_and_lengths(self):
        _, lp = random_log_probs(6, 2, 5, seed=21, dtype=torch.float64)
        sets = [[{1, 2}, {3}], [{2, 4}]]
        got = ctc_aux.tolerant_ctc_loss(lp, sets, torch.tensor([6, 5]), reduction="none")
        want = [brute_force_nll(lp[:6, 0], sets[0]), brute_force_nll(lp[:5, 1], sets[1])]
        for g, w in zip(got.tolist(), want):
            self.assertAlmostEqual(g, w, places=9)

    def test_an_alternative_set_is_never_worse_than_either_member(self):
        _, lp = random_log_probs(7, 1, 5, seed=5, dtype=torch.float64)
        both = self.nll(lp, [{1, 2}, {3}])
        self.assertLess(both, self.nll(lp, [{1}, {3}]))
        self.assertLess(both, self.nll(lp, [{2}, {3}]))


class Gradients(unittest.TestCase):
    def test_every_member_gets_a_pull_and_everything_else_a_push(self):
        # One frame, target = one position accepting {1, 2}: the loss is -log(p1 + p2), so the
        # gradient on the logits of BOTH members is negative (raise them), and on every other class
        # (including blank) positive (lower them).
        logits = torch.tensor([[[0.3, 1.0, -0.5, 0.2, 0.1]]], requires_grad=True)
        lp = logits.log_softmax(-1)
        loss = ctc_aux.tolerant_ctc_loss(lp, [[{1, 2}]], torch.tensor([1]), reduction="sum")
        loss.backward()
        g = logits.grad[0, 0]
        self.assertLess(g[1].item(), 0)
        self.assertLess(g[2].item(), 0)
        for outside in (0, 3, 4):
            self.assertGreater(g[outside].item(), 0)

    def test_the_weaker_member_is_not_starved_over_several_frames(self):
        logits = torch.randn(6, 1, 5, generator=torch.Generator().manual_seed(2), requires_grad=True)
        loss = ctc_aux.tolerant_ctc_loss(logits.log_softmax(-1), [[{1, 2}, {3}]], torch.tensor([6]),
                                         reduction="sum")
        loss.backward()
        for member in (1, 2):
            self.assertGreater(logits.grad[:, 0, member].abs().min().item(), 0)


class ArgumentChecks(unittest.TestCase):
    def test_blank_or_out_of_range_or_empty_sets_are_refused(self):
        _, lp = random_log_probs(5, 1, 4, seed=0)
        for bad in ([{0, 1}], [{9}], [set()]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ctc_aux.tolerant_ctc_loss(lp, [bad], torch.tensor([5]))

    def test_plain_ints_are_one_symbol_sets(self):
        _, lp = random_log_probs(8, 1, 5, seed=4)
        a = ctc_aux.tolerant_ctc_loss(lp, [[1, 2, 3]], torch.tensor([8]))
        b = ctc_aux.tolerant_ctc_loss(lp, [[{1}, {2}, {3}]], torch.tensor([8]))
        self.assertTrue(torch.equal(a, b))


class Charset(unittest.TestCase):
    def test_keeps_cjk_letters_digits_and_punctuation_only(self):
        cs = ctc_aux.Charset.build(["今天ABC天氣, 好 123。😀", "Hello!"])
        self.assertEqual(cs.chars, sorted(set("今天abc氣,好123。hello!") - {" "}))
        self.assertEqual(cs.num_classes, len(cs.chars) + 1)
        for ch in " 😀ABC":
            self.assertNotIn(ch, cs.chars)

    def test_encode_skips_characters_outside_the_set_and_never_uses_blank(self):
        cs = ctc_aux.Charset.build(["今天好"])
        ids = cs.encode("今A天 好x")
        self.assertEqual([cs.chars[i - 1] for i in ids], ["今", "天", "好"])
        self.assertTrue(all(i >= 1 for i in ids))

    def test_same_texts_in_any_order_give_the_same_charset_and_digest(self):
        a = ctc_aux.Charset.build(["今天", "好天氣"])
        b = ctc_aux.Charset.build(["好天氣", "今天"])
        self.assertEqual((a.chars, a.sha256()), (b.chars, b.sha256()))
        self.assertNotEqual(a.sha256(), ctc_aux.Charset.build(["今天"]).sha256())


class CombinedLoss(unittest.TestCase):
    class Out:
        def __init__(self, loss, enc):
            self.loss, self.encoder_last_hidden_state = loss, enc

    def test_no_head_returns_the_plain_loss_object(self):
        ce = torch.tensor(1.5)
        self.assertIs(ctc_aux.loss_from_output(self.Out(ce, None), {}, None, 0.0), ce)

    def test_weighted_total_and_parts(self):
        torch.manual_seed(0)
        head = torch.nn.Linear(4, 6)
        enc = torch.randn(2, 9, 4)
        batch = {"ctc_targets": torch.tensor([[1, 2, 3], [4, -1, -1]]), "ctc_lengths": torch.tensor([3, 1])}
        ce = torch.tensor(2.0)
        total, parts = ctc_aux.loss_from_output(self.Out(ce, enc), batch, head, 0.3)
        lp = head(enc).float().log_softmax(-1).transpose(0, 1)
        want = ctc_aux.tolerant_ctc_loss(lp, [[1, 2, 3], [4]], torch.tensor([9, 9]), zero_infinity=True)
        self.assertAlmostEqual(parts["ctc"].item(), want.item(), places=6)
        self.assertEqual(parts["ce"].item(), 2.0)
        self.assertAlmostEqual(total.item(), 0.7 * 2.0 + 0.3 * want.item(), places=6)


class CtcNorm(unittest.TestCase):
    """--ctc-norm: `target` (default) is the stock reduction="mean" (per-sample sum divided by the
    target length); `frames` divides each sample's sum by its number of input frames instead."""

    def setUp(self):
        torch.manual_seed(0)
        self.head = torch.nn.Linear(4, 7)
        self.enc = torch.randn(3, 20, 4)
        self.targets = torch.tensor([[1, 2, 3, 4], [5, 6, -1, -1], [1, -1, -1, -1]])
        self.lengths = torch.tensor([4, 2, 1])
        self.seqs = [[1, 2, 3, 4], [5, 6], [1]]

    def per_sample_sums(self):
        lp = self.head(self.enc).float().log_softmax(-1).transpose(0, 1)
        return ctc_aux.tolerant_ctc_loss(lp, self.seqs, torch.full((3,), 20), reduction="none",
                                         zero_infinity=True)

    def test_target_is_the_stock_mean_and_the_default(self):
        sums = self.per_sample_sums()
        want = (sums / self.lengths).mean()
        for kwargs in ({}, {"norm": "target"}):
            got = ctc_aux.ctc_loss_of_batch(self.head, self.enc, self.targets, self.lengths, **kwargs)
            self.assertAlmostEqual(got.item(), want.item(), places=6)

    def test_frames_divides_each_sample_by_the_number_of_input_frames_then_means(self):
        sums = self.per_sample_sums()
        got = ctc_aux.ctc_loss_of_batch(self.head, self.enc, self.targets, self.lengths, norm="frames")
        self.assertAlmostEqual(got.item(), (sums / 20).mean().item(), places=6)

    def test_the_two_norms_differ_by_exactly_target_length_over_frames_for_one_sample(self):
        one = dict(ctc_targets=self.targets[:1], ctc_lengths=self.lengths[:1])
        a = ctc_aux.ctc_loss_of_batch(self.head, self.enc[:1], one["ctc_targets"], one["ctc_lengths"])
        b = ctc_aux.ctc_loss_of_batch(self.head, self.enc[:1], one["ctc_targets"], one["ctc_lengths"],
                                      norm="frames")
        self.assertAlmostEqual(b.item(), a.item() * 4 / 20, places=5)

    def test_a_random_head_starts_near_log_classes_per_frame_not_hundreds(self):
        # the point of `frames`: initially about ln(C) (the cost of one frame), not T/U times that
        head = torch.nn.Linear(16, 3000)
        enc = torch.randn(4, 1500, 16)
        targets = torch.randint(1, 3000, (4, 25))
        lengths = torch.full((4,), 25)
        frames = ctc_aux.ctc_loss_of_batch(head, enc, targets, lengths, norm="frames").item()
        target = ctc_aux.ctc_loss_of_batch(head, enc, targets, lengths).item()
        self.assertTrue(0.5 * math.log(3000) < frames < 2 * math.log(3000), frames)
        self.assertGreater(target, 50 * frames)

    def test_a_text_longer_than_the_frames_gives_no_loss_in_either_norm(self):
        enc = torch.randn(1, 3, 4)
        for norm in ("target", "frames"):
            got = ctc_aux.ctc_loss_of_batch(self.head, enc, torch.tensor([[1, 2, 3, 4, 5, 6]]),
                                            torch.tensor([6]), norm=norm)
            self.assertEqual(got.item(), 0.0)

    def test_an_unknown_norm_is_refused(self):
        with self.assertRaises(ValueError):
            ctc_aux.ctc_loss_of_batch(self.head, self.enc, self.targets, self.lengths, norm="mean")

    def test_loss_from_output_passes_the_norm_on(self):
        out = CombinedLoss.Out(torch.tensor(2.0), self.enc)
        batch = {"ctc_targets": self.targets, "ctc_lengths": self.lengths}
        _t, parts_t = ctc_aux.loss_from_output(out, batch, self.head, 0.3)
        _f, parts_f = ctc_aux.loss_from_output(out, batch, self.head, 0.3, norm="frames")
        self.assertNotAlmostEqual(parts_t["ctc"].item(), parts_f["ctc"].item(), places=3)
        want = ctc_aux.ctc_loss_of_batch(self.head, self.enc, self.targets, self.lengths, norm="frames")
        self.assertAlmostEqual(parts_f["ctc"].item(), want.item(), places=6)


class CtcWeightRamp(unittest.TestCase):
    def test_no_warmup_is_the_constant_weight(self):
        self.assertEqual([ctc_aux.ctc_weight_at(k, 0.1, 0) for k in (1, 5, 1000)], [0.1, 0.1, 0.1])

    def test_a_linear_ramp_over_the_first_n_steps_like_the_lr_warmup(self):
        got = [ctc_aux.ctc_weight_at(k, 0.1, 4) for k in range(1, 8)]
        want = [0.025, 0.05, 0.075, 0.1, 0.1, 0.1, 0.1]
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=12)

    def test_the_ramp_never_overshoots_and_never_starts_at_zero(self):
        self.assertTrue(all(0 < ctc_aux.ctc_weight_at(k, 0.3, 300) <= 0.3 for k in range(1, 700)))


if __name__ == "__main__":
    unittest.main()
