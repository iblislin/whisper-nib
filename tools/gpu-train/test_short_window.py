#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests for short_window.py (#145) on a tiny random Whisper: a clip inside a batch of different
windows gets the states and the logits it gets when it is cut alone. The trainer wiring is in
test_train_main_cpu.py.

Run (needs torch and transformers):
    python -m unittest -v test_short_window        # from tools/gpu-train
"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import torch
import torch.nn.functional as F
from transformers import WhisperConfig, WhisperForConditionalGeneration

import ctc_aux
import short_window as sw

torch.set_num_threads(1)
CTX = [60, 200, 131]


def tiny(dropout=0.0):
    torch.manual_seed(3)
    cfg = WhisperConfig(vocab_size=50, num_mel_bins=8, d_model=16, encoder_layers=2, decoder_layers=2,
                        encoder_attention_heads=2, decoder_attention_heads=2, encoder_ffn_dim=32,
                        decoder_ffn_dim=32, max_source_positions=1500, max_target_positions=32, dropout=dropout,
                        pad_token_id=0, bos_token_id=1, eos_token_id=2, decoder_start_token_id=1,
                        suppress_tokens=[], begin_suppress_tokens=[], attn_implementation="sdpa")
    return WhisperForConditionalGeneration(cfg).eval()


def cut_alone(encoder, features, ctx):
    """What a runtime does with audio_ctx: the mel cut to 2 * ctx frames, the first ctx positions."""
    x = F.gelu(encoder.conv1(features[None, :, :2 * ctx]))
    x = F.gelu(encoder.conv2(x)).permute(0, 2, 1) + encoder.embed_positions.weight[:ctx]
    for layer in encoder.layers:
        x = layer(x, None, None)[0]
    return encoder.layer_norm(x)


class Windows(unittest.TestCase):
    def setUp(self):
        self.model = tiny()
        g = torch.Generator().manual_seed(1)
        self.mel = torch.randn(3, 8, 3000, generator=g)
        self.ids = torch.randint(3, 50, (3, 7), generator=g)

    def test_each_clip_gets_the_states_it_gets_when_cut_alone(self):
        with torch.no_grad():
            got = sw.encode(self.model.model.encoder, self.mel, torch.tensor(CTX))
            self.assertEqual(got.shape[1], max(CTX))
            for i, c in enumerate(CTX):
                want = cut_alone(self.model.model.encoder, self.mel[i], c)[0]
                torch.testing.assert_close(got[i, :c], want, atol=1e-5, rtol=1e-5)

    def test_the_decoder_reads_only_the_clips_own_window(self):
        plain = copy.deepcopy(self.model)
        switch = sw.ShortWindow(self.model.model)
        switch.set(torch.tensor(CTX))
        with torch.no_grad():
            got = self.model(input_features=self.mel, decoder_input_ids=self.ids).logits
            for i, c in enumerate(CTX):
                states = cut_alone(plain.model.encoder, self.mel[i], c)
                want = plain(encoder_outputs=(states,), decoder_input_ids=self.ids[i:i + 1]).logits[0]
                torch.testing.assert_close(got[i], want, atol=1e-5, rtol=1e-5)

    def test_switched_off_it_is_the_stock_model(self):
        plain = copy.deepcopy(self.model)
        switch = sw.ShortWindow(self.model.model)
        switch.set(torch.tensor(CTX))
        switch.set(None)
        with torch.no_grad():
            a = self.model(input_features=self.mel, decoder_input_ids=self.ids).logits
            b = plain(input_features=self.mel, decoder_input_ids=self.ids).logits
        self.assertTrue(torch.equal(a, b))

    def test_the_full_window_through_encode_is_the_stock_encoder(self):
        with torch.no_grad():
            a = sw.encode(self.model.model.encoder, self.mel, torch.tensor([1500] * 3))
            b = self.model.model.encoder(self.mel).last_hidden_state
        self.assertTrue(torch.equal(a, b))

    def test_the_global_rng_moves_as_in_the_stock_encoder(self):
        model = tiny().train()
        after = []
        for run in (lambda e: e(self.mel), lambda e: sw.encode(e, self.mel, torch.tensor(CTX))):
            torch.manual_seed(5)
            run(model.model.encoder)
            after.append(torch.rand(1).item())
        self.assertEqual(*after)

    def test_gradients_with_checkpointing_are_those_without(self):
        grads = []
        for checkpointing in (False, True):
            model = tiny().train()
            if checkpointing:
                model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
                model.config.use_cache = False
            sw.ShortWindow(model.model).set(torch.tensor(CTX))
            model(input_features=self.mel, decoder_input_ids=self.ids, labels=self.ids).loss.backward()
            grads.append(model.model.encoder.layers[0].fc1.weight.grad.clone())
        self.assertGreater(float(grads[0].abs().max()), 0)
        torch.testing.assert_close(*grads)


class Drawing(unittest.TestCase):
    def test_window(self):
        self.assertEqual(sw.window(2.0, 1.0), 150)
        self.assertEqual(sw.window(2.0, 1.0, 5.0), 250)
        self.assertEqual(sw.window(2.001, 1.0), 151)          # rounded up: never cuts sound
        self.assertEqual(sw.window(29.5, 2.0), 1500)
        self.assertEqual(sw.window(0.1, 0.0), sw.MIN_CTX)

    def test_drawn_windows_hold_the_clip_and_are_repeatable(self):
        got = [sw.draw_window(4.0, 0, f"{i}|a.wav", 0) for i in range(4000)]
        self.assertEqual(got, [sw.draw_window(4.0, 0, f"{i}|a.wav", 0) for i in range(4000)])
        self.assertGreaterEqual(min(got), 200)
        self.assertLessEqual(max(got), 1500)
        near = sum(g <= 200 + 250 for g in got) / len(got)     # 3/4 + 1/4 * 5/26
        self.assertAlmostEqual(near, 0.75 + 0.25 * 5 / 26, delta=0.03)
        self.assertNotEqual(got, [sw.draw_window(4.0, 0, f"{i}|a.wav", 1) for i in range(4000)])


class CtcOnWindows(unittest.TestCase):
    def test_frames_beyond_the_window_do_not_count_and_the_divisor_stays_30_s(self):
        torch.manual_seed(0)
        head, enc = torch.nn.Linear(6, 5), torch.randn(2, 40, 6)
        targets, lengths = torch.tensor([[1, 2, 3], [4, 1, -1]]), torch.tensor([3, 2])
        windows = torch.tensor([20, 40])
        got = ctc_aux.ctc_loss_of_batch(head, enc, targets, lengths, "frames", windows=windows)
        changed = enc.clone()
        changed[0, 20:] += 9.0
        self.assertEqual(got.item(), ctc_aux.ctc_loss_of_batch(head, changed, targets, lengths, "frames",
                                                               windows=windows).item())
        alone = [ctc_aux.ctc_loss_of_batch(head, enc[i:i + 1, :w], targets[i:i + 1], lengths[i:i + 1],
                                           "frames").item() * w for i, w in enumerate([20, 40])]
        self.assertAlmostEqual(got.item(), sum(alone) / 2 / 1500, places=6)


if __name__ == "__main__":
    unittest.main()
