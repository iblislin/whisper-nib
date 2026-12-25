#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests for list_weight.py and list_weight_round.py (#293) on a tiny random Whisper.

Run (needs torch and transformers):
    python -m unittest -v test_list_weight        # from tools/gpu-train
"""
import collections
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import torch
from transformers import WhisperConfig, WhisperForConditionalGeneration

import list_weight as lw
import list_weight_round as lwr

torch.set_num_threads(2)
STAMPS = 1501
# 0..39 text, 40 end, 41 start, 42 language, 43 task, 44 prev, 45 no speech, 46 no time stamps, 47.. time stamps
T = lw.Tokens(prev=44, start=(41, 42, 43), eot=40, blank=7, no_speech=45, stamp=47, never=(3, *range(41, 47)))
LIST, BEFORE = (10, 11, 12, 13, 14, 15), (20, 21, 22)


def tiny(seed=3, scale=1.0):
    torch.manual_seed(seed)
    cfg = WhisperConfig(vocab_size=47 + STAMPS, num_mel_bins=8, d_model=32, encoder_layers=1, decoder_layers=3, encoder_attention_heads=2,
                        decoder_attention_heads=4, encoder_ffn_dim=32, decoder_ffn_dim=64, max_source_positions=1500, max_target_positions=448,
                        pad_token_id=0, bos_token_id=1, eos_token_id=40, decoder_start_token_id=41, suppress_tokens=[], begin_suppress_tokens=[],
                        dropout=0.0, attn_implementation='sdpa')
    model = WhisperForConditionalGeneration(cfg).eval()
    with torch.no_grad():                                # a random model hardly looks at anything: make its scores differ
        for p in model.parameters():
            if p.dim() > 1:
                p.mul_(scale)
        model.model.decoder.embed_positions.weight.normal_(0, 0.02)
    return model


@torch.inference_mode()
def by_hand(model, memory, row, c=0.0, columns=(), rows_from=0):
    """The decoder computed here from its weights, with `c` taken off the scores of `columns` for the rows from `rows_from` on."""
    d, n = model.model.decoder, len(row)
    x = d.embed_tokens(torch.tensor([row])) + d.embed_positions.weight[:n]
    for layer in d.layers:
        a, y = layer.self_attn, layer.self_attn_layer_norm(x)
        q, k, v = (f(y).view(n, a.num_heads, a.head_dim).transpose(0, 1) for f in (a.q_proj, a.k_proj, a.v_proj))
        s = q @ k.transpose(1, 2) / math.sqrt(a.head_dim)
        for i in range(n):
            for j in range(n):
                if j > i:
                    s[:, i, j] = -math.inf
                elif i >= rows_from and j in columns:
                    s[:, i, j] -= c
        x = x + a.out_proj((torch.softmax(s, -1) @ v).transpose(0, 1).reshape(1, n, -1))
        y, a = layer.encoder_attn_layer_norm(x), layer.encoder_attn
        q = a.q_proj(y).view(n, a.num_heads, a.head_dim).transpose(0, 1)
        k, v = (f(memory).view(-1, a.num_heads, a.head_dim).transpose(0, 1) for f in (a.k_proj, a.v_proj))
        x = x + a.out_proj((torch.softmax(q @ k.transpose(1, 2) / math.sqrt(a.head_dim), -1) @ v).transpose(0, 1).reshape(1, n, -1))
        y = layer.final_layer_norm(x)
        x = x + layer.fc2(layer.activation_fn(layer.fc1(y)))
    return model.proj_out(d.layer_norm(x))[0]


class ThePrompt(unittest.TestCase):
    def test_places(self):
        p = lw.Prompt(LIST, BEFORE)
        row = p.row(T)
        self.assertEqual(row, [44, *LIST, *BEFORE, 41, 42, 43])
        a, b = p.list_at()
        self.assertEqual(tuple(row[a:b]), LIST)
        self.assertEqual(row[p.start_at()], 41)
        self.assertEqual(p.without_list().row(T), [44, *BEFORE, 41, 42, 43])
        self.assertEqual(lw.Prompt(LIST).without_list().row(T), [41, 42, 43])
        self.assertEqual((lw.Prompt().list_at(), lw.Prompt().start_at()), ((0, 0), 0))

    def test_arms(self):
        self.assertEqual(lw.Arm.of('bias0.5'), lw.Arm('bias', 0.5))
        self.assertEqual(lw.Arm.of('guide0.85'), lw.Arm('guide', 0.85))
        self.assertEqual(lw.Arm.of('plain'), lw.Arm())
        for wrong in ('bias', 'bias-1', 'plain1', 'guide1x'):
            with self.assertRaises(ValueError):
                lw.Arm.of(wrong)


@torch.inference_mode()
def steps(model, memory, prompt, arm, ids=(5, 6, 8)):
    """The logits of the start rows, and of single tokens for two beams that change places."""
    m = lw.Mixed(model, memory, prompt, T, arm)
    out = [m.first]
    for x in ids:
        out.append(m.step([0, 0] if len(out) == 1 else [1, 0], [x, x + 1]))
    return out


class TheBias(unittest.TestCase):
    def setUp(self):
        self.model = tiny(scale=6.0)
        self.memory = torch.randn(1, 1500, 32, generator=torch.Generator().manual_seed(1))

    def same(self, a, b):
        self.assertTrue(all(torch.equal(x, y) for x, y in zip(a, b)))

    def test_exactly_the_list_seen_from_start_on(self):
        """Against the decoder computed by hand, token by token, with a text before and without."""
        for prompt in (lw.Prompt(LIST, BEFORE), lw.Prompt(LIST)):
            row, columns = prompt.row(T) + [5, 7, 9], set(range(1, 7))
            wanted = by_hand(self.model, self.memory, row, 1.0, columns, prompt.start_at())
            with torch.inference_mode():
                p = lw.Pass(self.model, self.memory, prompt, T, 1.0)
                got = [p.first[0], *(p.step([0], [x]) for x in (5, 7, 9))]
            self.assertLess((torch.cat(got) - wanted).abs().max(), 1e-3)
            # controls: one column more or fewer, one row earlier, and no bias are all seen by this very check
            n = prompt.start_at()
            for name, other in {'prev too': (columns | {0}, n), 'one less': (columns - {6}, n), 'rows of the list too': (columns, 1),
                                'start left out': (columns, n + 1), 'none': (set(), n)}.items():
                with self.subTest(name):
                    self.assertGreater((torch.cat(got) - by_hand(self.model, self.memory, row, 1.0, *other)).abs().max(), 1e-2)

    def test_zero_is_bit_for_bit_the_plain_decoder(self):
        prompt = lw.Prompt(LIST, BEFORE)
        plain = steps(self.model, self.memory, prompt, lw.Arm())
        self.same(plain, steps(self.model, self.memory, prompt, lw.Arm('bias', 0.0)))
        self.assertFalse(torch.equal(plain[-1], steps(self.model, self.memory, prompt, lw.Arm('bias', 0.5))[-1]))
        # and the plain one is transformers' own decoder
        with torch.inference_mode():
            row = torch.tensor([prompt.row(T)])
            own = self.model.proj_out(self.model.model.decoder(input_ids=row, encoder_hidden_states=self.memory).last_hidden_state)
        self.assertLess((own[0, -3:] - plain[0]).abs().max(), 1e-4)

    def test_no_list_is_bit_for_bit_the_plain_decoder(self):
        for prompt in (lw.Prompt(), lw.Prompt((), BEFORE)):
            plain = steps(self.model, self.memory, prompt, lw.Arm())
            for arm in ('bias0.5', 'bias1', 'bias2', 'guide0.5', 'guide0.7', 'guide0.85'):
                with self.subTest(arm):
                    self.same(plain, steps(self.model, self.memory, prompt, lw.Arm.of(arm)))

    def test_a_large_bias_comes_near_the_answer_without_the_list(self):
        """Not equal: the positions stay moved. In a model whose positions say nothing it is nearly equal."""
        def far(model, c):
            a, b = (steps(model, self.memory, p, arm)[0][-1] for p, arm in ((lw.Prompt(LIST), lw.Arm('bias', c)), (lw.Prompt(), lw.Arm())))
            return float((a - b).abs().max())
        self.assertLess(far(self.model, 50.0), far(self.model, 0.0))
        with torch.no_grad():
            self.model.model.decoder.embed_positions.weight.zero_()
            self.model.model.decoder.embed_tokens.weight[T.prev] = 0          # <|startofprev|> itself stays in sight
        self.assertGreater(far(self.model, 0.0), 0.1)
        one, two = far(self.model, 2.0), far(self.model, 50.0)
        self.assertLess(two, one)
        self.assertLess(two, 0.75 * far(self.model, 0.0))

    def test_guidance(self):
        prompt = lw.Prompt(LIST, BEFORE)
        hi, lo = (steps(self.model, self.memory, p, lw.Arm()) for p in (prompt, prompt.without_list()))
        for got, a, b in zip(steps(self.model, self.memory, prompt, lw.Arm('guide', 0.7)), hi, lo):
            torch.testing.assert_close(got, b + 0.7 * (a - b))
        self.assertGreater((hi[-1] - lo[-1]).abs().max(), 1e-2)

    def test_a_beam_takes_its_past_with_it(self):
        with torch.inference_mode():
            p = lw.Pass(self.model, self.memory, lw.Prompt(LIST), T, 1.0)
            p.step([0, 0, 0], [5, 6, 8])
            got = p.step([2, 0], [9, 9])
            q = lw.Pass(self.model, self.memory, lw.Prompt(LIST), T, 1.0)
            q.step([0], [8])
            torch.testing.assert_close(got[:1], q.step([0], [9]), atol=1e-4, rtol=1e-4)
        self.assertGreater((got[0] - got[1]).abs().max(), 1e-3)


# five generators, 20 draws each, of std::discrete_distribution; the numbers below are what it wrote with g++ 7.5 (libstdc++)
CPP = r'''
#include <cstdio>
#include <random>
#include <vector>
int main() {
    std::vector<double> w; for (int i = 0; i < 1000; ++i) w.push_back(1 + i % 7);
    for (int seed = 0; seed < 5; ++seed) { std::mt19937 r(seed); for (int n = 0; n < 4; ++n) { std::discrete_distribution<> d(w.begin(), w.end()); for (int k = 0; k < 5; ++k) printf("%d ", d(r)); } }
}'''
DRAWN = [int(x) for x in (
    '593 844 858 846 623 384 298 57 272 478 811 480 393 836 338 648 369 957 140 870 997 933 129 999 236 397 389 670 936 846 '
    '313 524 444 230 535 914 458 431 939 779 186 930 948 485 321 155 699 121 486 633 818 683 499 587 719 258 545 408 178 970 '
    '71 839 122 570 438 19 41 249 94 695 146 453 216 354 493 914 766 972 403 552 901 173 856 608 598 142 225 698 902 633 '
    '5 572 362 605 391 811 613 267 643 811 ').split()]


class TheDraws(unittest.TestCase):
    def test_first_numbers_of_the_generator(self):
        """std::mt19937 with its standard seed 5489: the 10,000th number is 4123659995 (the C++ standard)."""
        d = lw.Draws(5489)
        self.assertEqual(int(d.bits.random_raw(10000)[-1]), 4123659995)

    def test_as_the_engine_draws(self):
        logp = torch.tensor([1 + i % 7 for i in range(1000)]).double().log().float()[None] - 3
        got = []
        for seed in range(5):
            d = lw.Draws(seed)
            for _ in range(4):
                got += lw.Search.draw(logp, [d])[0][0]
        self.assertEqual(got, DRAWN)

    def test_what_can_not_be_drawn(self):
        logp = torch.full((1, 100), -torch.inf)
        logp[0, [20, 70]] = math.log(0.5)
        d = lw.Draws(1)
        seen = collections.Counter(x for _ in range(200) for x in lw.Search.draw(logp, [d])[0][0])
        self.assertEqual(set(seen), {20, 70})
        self.assertAlmostEqual(seen[20] / 1000, 0.5, delta=0.06)


class TheFilters(unittest.TestCase):
    def setUp(self):
        self.s = lw.Search(tiny(), T, lw.Arm())
        self.flat = torch.zeros(1, 47 + STAMPS)

    def may(self, logits, **beam):
        got = self.s.filtered(logits, [lw.Beam(**beam)])[0]
        return set(torch.nonzero(got > -torch.inf)[:, 0].tolist())

    def test_the_beginning(self):
        words = self.flat.clone()
        words[0, :47] = 9.0
        may = self.may(words)
        self.assertTrue({0, 5, 39, 47, 47 + 50} <= may)
        self.assertFalse({T.blank, T.eot, 3, 41, 44, 46, 47 + 51} & may)

    def test_stamps_win_together(self):
        """No stamp is likelier than a word, but all of them together are."""
        self.assertEqual(min(self.may(self.flat)), 47)

    def test_stamps_stand_in_pairs(self):
        words = self.flat.clone()
        words[0, :47] = 20.0
        self.assertEqual(max(self.may(words, ids=(47,))), 40)                            # behind the first stamp: words or the end
        self.assertEqual(min(self.may(words, ids=(47, 5, 60), window=26, stamped=True)), 40)      # behind a closing stamp: no words
        self.assertEqual(self.may(words, ids=(47, 5, 60), window=26, stamped=True) - {40}, set(range(47 + 13, 47 + STAMPS)))

    def test_the_end_of_a_beam(self):
        def state(ids, seek_end, **b):
            beam = lw.Beam(ids=ids, **b)
            self.s.update(beam, len(ids) - 1, 0, seek_end)
            return beam.state, beam.length, beam.window
        self.assertEqual(state((47, 5, 40), 300), ('done', 3, 3000))                     # the end without a stamp: all of it counts
        self.assertEqual(state((47, 5, 47 + 145), 300), ('done', 3, 290))                # a stamp at the end of the sound
        self.assertEqual(state((47, 5, 47 + 100), 300), ('', 3, 200))
        self.assertEqual(state((47, 5, 47 + 100, 40), 300, stamped=True, window=200, length=3), ('done', 3, 200))
        self.assertEqual(state((47, 5, 60, 60, 6, 50), 300, stamped=True, window=26, length=4), ('failed', 4, 26))
        self.assertEqual(state((47, 5, 40), 9000), ('failed', 0, 3000))


class TheWindows(unittest.TestCase):
    """The moving window, with logits that are written here instead of a model's."""

    def run_with(self, plans, frames, prompt=lw.Prompt()):
        asked, seen = [], []

        class Fake:
            def __init__(self, model, memory, prompt, tokens, arm):
                seen.append((memory, prompt))
                self.plan, self.past = plans[len(seen) - 1], [()]
                self.first = torch.stack([self.logits(None)] * 2 + [self.logits(self.plan[0])])

            def logits(self, token):
                row = torch.zeros(47 + STAMPS)
                if token is not None:
                    row[token] = 40.0
                return row

            def step(self, parents, ids):
                self.past = [(*self.past[p], x) for p, x in zip(parents, ids)]
                return torch.stack([self.logits(self.plan[len(p)]) for p in self.past])
        real, lw.Mixed = lw.Mixed, Fake
        try:
            got = lw.Search(tiny(), T, lw.Arm()).run(lambda seek: asked.append(seek) or torch.zeros(1), frames, prompt)
        finally:
            lw.Mixed = real
        return got, asked, [p for _, p in seen]

    def test_one_window(self):
        got, asked, _ = self.run_with([[47, 5, 6, 47 + 195, 40]], 400)
        self.assertEqual((got['parts'], got['windows'], got['fallback'], asked), ([[5, 6]], 1, 0, [0]))

    def test_the_rest_is_heard_too_and_a_short_rest_has_no_prompt(self):
        """Two stamps in a row: the window goes on from the second."""
        plan = [47, 5, 47 + 100, 47 + 100, 40]
        got, asked, prompts = self.run_with([plan, [47, 6, 47 + 290, 40]], 800, lw.Prompt(LIST))
        self.assertEqual((got['parts'], asked), ([[5], [6]], [0, 200]))
        self.assertEqual(prompts, [lw.Prompt(LIST), lw.Prompt(LIST)])                    # 600 frames are left
        got, asked, prompts = self.run_with([plan, [47, 6, 47 + 190, 40]], 600, lw.Prompt(LIST))
        self.assertEqual((got['parts'], prompts), ([[5], [6]], [lw.Prompt(LIST), lw.Prompt()]))

    def test_a_single_stamp_ends_the_window(self):
        got, asked, _ = self.run_with([[47, 5, 47 + 50, 40]], 800)
        self.assertEqual((got['parts'], asked), ([[5]], [0]))

    def test_a_loop_is_counted(self):
        got, *_ = self.run_with([[47, *([5, 6] * 40), 40]], 400)
        self.assertEqual(got['fallback'], 1)

    def test_nothing(self):
        self.assertEqual(self.run_with([], 9)[0]['windows'], 0)


class TheSearch(unittest.TestCase):
    def test_arms_without_a_list_write_the_same_and_twice_the_same(self):
        model, sound = tiny(scale=6.0), np.random.default_rng(0).normal(0, 0.1, 40000).astype(np.float32)
        ear = lw.Listener(model, np.abs(np.random.default_rng(1).normal(size=(201, 8))), T)
        heard = ear.hear(sound)
        plain = ear.write(heard, lw.Prompt(), lw.Arm())
        self.assertGreater(plain['windows'], 0)
        for arm in ('plain', 'bias2', 'guide0.5'):
            self.assertEqual(ear.write(heard, lw.Prompt(), lw.Arm.of(arm)), plain)
        with_list = ear.write(heard, lw.Prompt(LIST), lw.Arm())
        for arm in ('bias2', 'guide0.5'):                     # control: with a list each arm writes something else
            self.assertNotEqual(ear.write(heard, lw.Prompt(LIST), lw.Arm.of(arm)), with_list)

    def test_mel(self):
        """As transformers makes it for a clip that is filled up to 30 s."""
        from transformers import WhisperFeatureExtractor
        fe = WhisperFeatureExtractor(feature_size=128)
        x = np.random.default_rng(0).normal(0, 0.1, 50000).astype(np.float32)
        logs, frames = lw.Listener(tiny(), fe.mel_filters, T).mel(x)
        theirs = torch.tensor(fe(x, sampling_rate=16000, return_tensors='np').input_features[0])
        self.assertEqual((frames, logs.shape[1]), (1 + (50000 - 200) // 160, 3312))
        self.assertLess((logs[:, :3000] - theirs).abs().max(), 1e-3)


class TheRound(unittest.TestCase):
    def test_what_the_voice_detection_keeps(self):
        self.assertEqual(lwr.ranges([(0.0, 100.0)], 16001), [[0, 16000]])
        self.assertEqual(lwr.ranges([(10.0, 50.0), (100.0, 200.0)], 32000), [[1600, 9600], [16000, 31999]])
        x = np.arange(1, 32001, dtype=np.int32)
        got = lwr.kept(x, [[1600, 9600], [16000, 31999]])
        self.assertEqual((len(got), got[0], got[7999], got[8000], got[9599], got[9600]), (8000 + 1600 + 15999, 1601, 9600, 0, 0, 16001))
        self.assertEqual(len(lwr.kept(x, [])), 0)

    def test_fit(self):
        self.assertEqual(lwr.fit(str.split, ['a', 'b', 'c d', 'e'], 4), ['a', 'b', 'c d'])

    def test_a_job(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'job.json')

            def job(**more):
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump({'sets': {}, 'outputs': [{'file': 'a', 'set': 's', 'list': None, **more}]}, f)
                return lwr.Job(path)
            job()
            with self.assertRaises(ValueError):
                job(window=[4, 15])


if __name__ == '__main__':
    unittest.main()
