# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Checks of the block-wise encoder on a tiny random Whisper (CPU, seconds): what a block may and may not
depend on. The audio after the allowed look-ahead is changed; the block's output must not move, and the same
change inside the look-ahead must move it.  python3 -m unittest test_chunk_whisper
"""
import os
import sys
import unittest

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chunk_whisper as cw  # noqa: E402
import leak_check  # noqa: E402


class Tiny(cw.ChunkWhisper):
    def __init__(self):
        from transformers import WhisperConfig, WhisperForConditionalGeneration
        torch.manual_seed(0)
        cfg = WhisperConfig(d_model=32, encoder_layers=4, decoder_layers=1, encoder_attention_heads=2,
                            decoder_attention_heads=2, encoder_ffn_dim=64, decoder_ffn_dim=64, num_mel_bins=8)
        # double precision: a random model passes little through two layers, less than float32 noise
        self.model = WhisperForConditionalGeneration(cfg).eval().double()
        self.encoder, self.device, self.dtype = self.model.model.encoder, "cpu", torch.float64


class BlockEncoder(unittest.TestCase):
    T, C = 200, 25

    def setUp(self):
        self.m = Tiny()
        torch.manual_seed(1)
        self.mel = torch.randn(1, 8, 3000, dtype=torch.float64)

    def moved(self, at_frame, until_frame=None, **kw):
        """Frames of the output that change when the input changes in [at_frame, until_frame)."""
        mel2 = self.mel.clone()
        end = None if until_frame is None else 2 * until_frame
        mel2[..., 2 * at_frame:end] += 1.0
        layout = cw.block_layout(self.T, **kw)
        a, b = (self.m.encode(x, self.T, [layout])[0] for x in (self.mel, mel2))
        return (a - b).abs().amax(-1) > 1e-12

    def test_full_is_the_stock_encoder(self):
        ours = self.m.encode(self.mel, 1500, [cw.block_layout(1500, 0)])
        with torch.inference_mode():
            stock = self.m.encoder(self.mel).last_hidden_state
        self.assertTrue(torch.allclose(ours, stock, atol=1e-5))

    def test_no_look_ahead_is_causal(self):
        # +2: the convolutions see one encoder frame further
        moved = self.moved(102, chunk=self.C)
        self.assertFalse(moved[:100].any())
        self.assertTrue(moved[100:].all())

    def test_the_mask_holds_when_the_decoder_returns_attentions(self):
        cw.eager_cross_attention(self.m.model.model.decoder)
        self.assertFalse(self.moved(102, chunk=self.C)[:100].any())
        memory = self.m.encode(self.mel, self.T, [cw.block_layout(self.T, self.C)])
        with torch.inference_mode():
            r = self.m.model.model.decoder(input_ids=torch.tensor([[1, 2, 3]]), encoder_hidden_states=memory, output_attentions=True)
        self.assertEqual(tuple(r.cross_attentions[0].shape), (1, 2, 3, self.T))
        self.assertTrue(torch.allclose(r.cross_attentions[0].sum(-1), torch.ones(1, 2, 3, dtype=torch.float64)))

    def test_a_shared_eager_config_is_refused(self):
        self.m.model.model.decoder.config._attn_implementation = "eager"      # what the code did before
        with self.assertRaises(RuntimeError):
            self.m.encode(self.mel, self.T, [cw.block_layout(self.T, self.C)])

    def test_look_ahead_reaches_exactly_its_length(self):
        k = dict(chunk=self.C, look=self.C)
        self.assertFalse(self.moved(102, **k)[:75].any())        # blocks 0-2 see up to frame 100 at most
        self.assertTrue(self.moved(90, 95, **k)[50:75].all())    # block 2 does see frames 75-100

    def test_naive_look_ahead_leaks(self):
        self.assertTrue(self.moved(102, chunk=self.C, look=self.C, naive_look=True)[:75].any())

    def test_left_context_is_limited_in_one_layer(self):
        _, mask = cw.block_layout(self.T, self.C, self.C, 50)
        row = mask[110, :self.T]     # block 4 = 100..125, left 50
        self.assertEqual((int(row.nonzero().min()), int(row.nonzero().max())), (50, 124))

    def test_batch_equals_single(self):
        a, b = cw.block_layout(self.T, 25), cw.block_layout(self.T, 50)
        both = self.m.encode(self.mel, self.T, [a, b])
        self.assertTrue(torch.allclose(both[1], self.m.encode(self.mel, self.T, [b])[0], atol=1e-5))


class LeakCheck(unittest.TestCase):
    BLOCKS = [("c", 25, 0, None), ("c-l", 25, 25, None), ("c-l-left", 25, 25, 50)]

    def setUp(self):
        self.m = Tiny()
        self.mel = torch.randn(2, 8, 3000, dtype=torch.float64)

    def test_the_real_function_passes(self):
        line = leak_check.forward(lambda m, f, lay: cw.encoder_forward(self.m.encoder, m, f, [lay], checkpointing=True),
                                  self.mel, 200, self.BLOCKS)
        self.assertEqual(line, "leak test passed: c, c-l, c-l-left")

    def test_the_fault_of_2026_12_16_is_found(self):
        def mask_added_not_applied(m, f, lay):           # the future is only a little less attended to
            idx, mask = lay
            soft = torch.where(mask, 1.0, 0.0).double()[None, None]
            h = torch.nn.functional.gelu(self.m.encoder.conv1(m))
            h = torch.nn.functional.gelu(self.m.encoder.conv2(h)).permute(0, 2, 1)[:, idx]
            for layer in self.m.encoder.layers:
                h = layer(h, attention_mask=soft, layer_head_mask=None)[0]
            return self.m.encoder.layer_norm(h)[:, :f]
        with self.assertRaisesRegex(leak_check.Leak, "LEAK FOUND: c: states change"):
            leak_check.forward(mask_added_not_applied, self.mel, 200, self.BLOCKS)

    def test_a_plain_look_ahead_mask_is_found(self):
        def naive(m, f, lay):
            return cw.encoder_forward(self.m.encoder, m, f, [cw.block_layout(f, 25, 25, naive_look=True) if len(lay[0]) > f else lay])
        with self.assertRaisesRegex(leak_check.Leak, "c-l: states change"):
            leak_check.forward(naive, self.mel, 200, self.BLOCKS)

    def test_a_blind_test_is_an_error(self):
        with self.assertRaisesRegex(leak_check.Leak, "blind"):
            leak_check.forward(lambda m, f, lay: torch.zeros(2, f, 4), self.mel, 200, self.BLOCKS)


class LoopGuard(unittest.TestCase):
    def test_periods(self):
        self.assertEqual(cw.loop_period([9, 1, 2, 3] + [1, 2, 3] * 3), 3)
        self.assertEqual(cw.loop_period([9, 1, 2, 3] + [1, 2, 3] * 2), 0)
        self.assertEqual(cw.loop_period([5] * 7), 0)
        self.assertEqual(cw.loop_period([1] + [5] * 8), 1)
        self.assertEqual(cw.loop_period([]), 0)


if __name__ == "__main__":
    unittest.main()
