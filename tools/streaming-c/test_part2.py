# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Checks of part 2's data and label handling (CPU, seconds).  python3 -m unittest test_part2"""
import os
import random
import sys
import unittest

import numpy as np
import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chunk_whisper as cw  # noqa: E402
import part2_train as p2  # noqa: E402
from test_chunk_whisper import Tiny  # noqa: E402


class Data(unittest.TestCase):
    def test_windows_keep_every_row_once(self):
        rows = [dict(duration=d, n=i) for i, d in enumerate([3.0, 5.0, 2.0, 29.0, 4.0] * 20)]
        out = p2.windows(rows, random.Random(1))
        self.assertEqual(sorted(r["n"] for w in out for r in w), list(range(100)))
        self.assertTrue(all(len(w) == 1 or sum(r["duration"] + 0.3 for r in w) <= 28.0 for w in out))

    def test_labels_line_up_with_the_next_token(self):
        item = lambda toks: (np.zeros((8, 3000), np.float32), 5.0, [1, 2, 3, 4] + toks + [9])
        _, seconds, inputs, labels = p2.collate([item([11, 12]), item([13])], pad=9)
        self.assertEqual(inputs.tolist(), [[1, 2, 3, 4, 11, 12], [1, 2, 3, 4, 13, 9]])
        self.assertEqual(labels.tolist(), [[-100, -100, -100, 11, 12, 9], [-100, -100, -100, 13, 9, -100]])


class Plan(unittest.TestCase):
    def test_two_misses_in_a_row_end_the_long_run(self):
        self.assertFalse(p2.no_gain_twice([30.0], 0.3))
        self.assertFalse(p2.no_gain_twice([30.0, 30.1], 0.3))
        self.assertTrue(p2.no_gain_twice([30.0, 30.1, 29.9], 0.3))
        self.assertFalse(p2.no_gain_twice([30.0, 30.1, 29.0], 0.3))
        self.assertFalse(p2.no_gain_twice([30.0, 30.1, 29.0, 29.0], 0.3))
        self.assertTrue(p2.no_gain_twice([30.0, 29.0, 28.9, 28.8], 0.3))

    def test_rate(self):
        self.assertAlmostEqual(p2.rate("probe", 0, 2400, 0, 125), 0.01)
        self.assertAlmostEqual(p2.rate("probe", 1200, 2400, 0, 125), 0.5)
        self.assertLess(p2.rate("probe", 300, 2400, 124.9, 125), 1e-3)       # time runs out first
        self.assertAlmostEqual(p2.rate("long", 0, 0, 500, 1000), 0.02 * 0.55)
        self.assertAlmostEqual(p2.rate("long", 99, 0, 1000, 1000), 0.1)


class Adapter(unittest.TestCase):
    def test_teacher_is_the_stock_encoder_and_the_merge_is_the_student(self):
        from peft import LoraConfig, inject_adapter_in_model
        m = Tiny()
        mel = torch.randn(2, 8, 3000, dtype=torch.float64)
        layout = cw.block_layout(200, 25, 25)
        stock = m.encode(mel, 200, [layout])
        m.encoder.requires_grad_(False)
        inject_adapter_in_model(LoraConfig(r=2, target_modules=["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"]), m.encoder)
        m.encoder.double()
        for n, p in m.encoder.named_parameters():
            if "lora_B" in n:
                torch.nn.init.normal_(p)
        p2.set_lora(m.encoder, False)
        self.assertTrue(torch.allclose(m.encode(mel, 200, [layout]), stock))
        p2.set_lora(m.encoder, True)
        student = cw.encoder_forward(m.encoder, mel, 200, [layout], checkpointing=True)
        self.assertGreater(float((student - stock).abs().max()), 1e-3)
        student.sum().backward()
        self.assertTrue(all(p.grad is not None for p in m.encoder.parameters() if p.requires_grad))
        again = Tiny()
        got = again.encoder.load_state_dict({k: v.double() for k, v in p2.merged_changes(m.encoder).items()}, strict=False)
        self.assertEqual(got.unexpected_keys, [])
        # float16 weights, hence the tolerance
        self.assertLess(float((again.encode(mel, 200, [layout]) - student).abs().max()), 2e-2)


if __name__ == "__main__":
    unittest.main()
