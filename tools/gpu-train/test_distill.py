#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests of distill.py (online logit distillation, #111) on tiny random Whisper models. The wiring
into the trainer (zero weight = the run without it, resume) is in test_train_main_cpu.py.

Run: python -m unittest -v test_distill     (from tools/gpu-train; needs torch, transformers, peft)
"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import torch
import torch.nn.functional as F
from peft import LoraConfig, get_peft_model
from transformers import WhisperConfig, WhisperForConditionalGeneration

import distill

V = 40


def logits(seed, n=2, length=5, v=V):
    return torch.randn(n, length, v, generator=torch.Generator().manual_seed(seed)) * 3


def tiny(seed, **over):
    torch.manual_seed(seed)
    cfg = dict(vocab_size=V, num_mel_bins=8, d_model=16, encoder_layers=1, decoder_layers=1,
               encoder_attention_heads=2, decoder_attention_heads=2, encoder_ffn_dim=16, decoder_ffn_dim=16,
               max_source_positions=20, max_target_positions=16, decoder_start_token_id=1, bos_token_id=1,
               eos_token_id=2, pad_token_id=2, dropout=0.1, suppress_tokens=[], begin_suppress_tokens=[])
    cfg.update(over)
    return WhisperForConditionalGeneration(WhisperConfig(**cfg))


def by_hand(student, teacher, labels, temperature):
    """T^2 * mean of KL(teacher || student) over the kept positions, one position at a time."""
    total, n = 0.0, 0
    for i in range(labels.shape[0]):
        for j in range(labels.shape[1]):
            if labels[i, j] == -100:
                continue
            p = torch.softmax(teacher[i, j].double() / temperature, -1)
            q = torch.softmax(student[i, j].double() / temperature, -1)
            total += float((p * (p.log() - q.log())).sum())
            n += 1
    return temperature ** 2 * total / n


class LossTests(unittest.TestCase):
    labels = torch.tensor([[-100, -100, 5, 6, 2], [7, 2, -100, -100, -100]])   # prompt / padding = -100

    def test_the_value_is_the_definition_at_several_temperatures(self):
        s, t = logits(1), logits(2)
        for temperature in (0.5, 1.0, 2.0, 4.0):
            got = float(distill.distill_loss(s, t, self.labels, temperature))
            self.assertAlmostEqual(got, by_hand(s, t, self.labels, temperature), places=4)

    def test_prompt_and_padding_positions_count_for_nothing(self):
        s, t = logits(1), logits(2)
        want = distill.distill_loss(s, t, self.labels, 2.0)
        ignored = self.labels == -100
        s2, t2 = s.clone(), t.clone()
        s2[ignored], t2[ignored] = 99.0, -99.0
        self.assertTrue(torch.equal(distill.distill_loss(s2, t2, self.labels, 2.0), want))
        s3 = s.clone()
        s3[0, 2, 0] += 5.0                                       # control: a kept position does count
        self.assertFalse(torch.equal(distill.distill_loss(s3, t, self.labels, 2.0), want))

    def test_ignored_positions_get_no_gradient_and_kept_ones_do(self):
        s = logits(1).requires_grad_()
        distill.distill_loss(s, logits(2), self.labels, 2.0).backward()
        kept = self.labels != -100
        self.assertEqual(float(s.grad[~kept].abs().sum()), 0.0)
        self.assertTrue(bool((s.grad[kept].abs().sum(-1) > 0).all()))

    def test_equal_models_give_zero_and_a_batch_without_labels_gives_zero_with_a_graph(self):
        s = logits(1)
        self.assertAlmostEqual(float(distill.distill_loss(s, s.clone(), self.labels, 2.0)), 0.0, places=6)
        s.requires_grad_()
        none = distill.distill_loss(s, logits(2), torch.full((2, 5), -100), 2.0)
        none.backward()
        self.assertEqual(float(none), 0.0)

    def test_t_squared_keeps_the_gradient_of_a_soft_target_in_the_same_range(self):
        """At a high temperature T^2 * KL tends to a fixed function of the logits: going from T = 50 to
        T = 100 changes the gradient by little, while without T^2 it would shrink to a quarter."""
        def grad(temperature):
            s = logits(1).requires_grad_()
            distill.distill_loss(s, logits(2), self.labels, temperature).backward()
            return float(s.grad.norm())
        self.assertAlmostEqual(grad(100.0) / grad(50.0), 1.0, delta=0.05)

    def test_bad_shapes_and_temperatures_are_refused(self):
        with self.assertRaises(ValueError):
            distill.distill_loss(logits(1), logits(2, v=V + 1), self.labels)
        with self.assertRaises(ValueError):
            distill.distill_loss(logits(1), logits(2), self.labels, 0.0)

    def test_the_ordinary_loss_stays_whole(self):
        ce, ctc, kd = torch.tensor(2.0), torch.tensor(3.0), torch.tensor(0.5)
        total, parts = distill.add_distill_loss(ce, ce, kd, 0.8)
        self.assertAlmostEqual(float(total), 2.0 + 0.8 * 0.5, places=6)
        self.assertEqual(set(parts), {"ce", "kd"})
        total, parts = distill.add_distill_loss((0.9 * ce + 0.1 * ctc, {"ce": ce, "ctc": ctc}), ce, kd, 0.8)
        self.assertAlmostEqual(float(total), 0.9 * 2.0 + 0.1 * 3.0 + 0.8 * 0.5, places=6)
        self.assertEqual(set(parts), {"ce", "ctc", "kd"})


class ModelTests(unittest.TestCase):
    def batch(self):
        feats = torch.randn(2, 8, 40, generator=torch.Generator().manual_seed(3))
        dec = torch.tensor([[3, 9, 1, 5, 6], [1, 7, 2, 2, 2]])
        return feats, dec, torch.tensor([[-100, -100, 5, 6, 2], [7, 2, -100, -100, -100]])

    def test_the_gradient_reaches_only_the_students_adapter(self):
        student = get_peft_model(tiny(1), LoraConfig(r=2, lora_alpha=4, target_modules=["q_proj", "fc1"]))
        teacher = distill.freeze(tiny(2, decoder_layers=2))          # a deeper decoder, as the real teacher
        before = {k: v.clone() for k, v in teacher.state_dict().items()}
        feats, dec, labels = self.batch()
        out = student(input_features=feats, decoder_input_ids=dec, labels=labels)
        t = distill.teacher_logits(teacher, feats, dec)
        self.assertFalse(t.requires_grad)
        distill.distill_loss(out.logits, t, labels, 2.0).backward()
        self.assertTrue(all(p.grad is None and not p.requires_grad for p in teacher.parameters()))
        got = {n for n, p in student.named_parameters() if p.grad is not None and float(p.grad.abs().sum()) > 0}
        self.assertTrue(got)
        self.assertTrue(all("lora_" in n for n in got), got)
        opt = torch.optim.AdamW([p for p in student.parameters() if p.requires_grad], lr=0.1)
        opt.step()
        self.assertTrue(all(torch.equal(v, before[k]) for k, v in teacher.state_dict().items()))

    def test_the_teacher_draws_nothing_from_the_global_rng(self):
        """Dropout is configured in the model; a teacher in train mode would shift the student's masks."""
        teacher = distill.freeze(tiny(2))
        feats, dec, _labels = self.batch()
        torch.manual_seed(5)
        before = torch.get_rng_state()
        a = distill.teacher_logits(teacher, feats, dec)
        self.assertTrue(torch.equal(before, torch.get_rng_state()))
        self.assertTrue(torch.equal(a, distill.teacher_logits(teacher, feats, dec)))

    def test_repeated_steps_bring_the_student_to_the_teacher(self):
        torch.manual_seed(0)
        student, teacher = tiny(1, dropout=0.0), distill.freeze(tiny(2, decoder_layers=2))
        feats, dec, labels = self.batch()
        opt = torch.optim.AdamW(student.parameters(), lr=1e-2)
        t = distill.teacher_logits(teacher, feats, dec)
        values = []
        for _ in range(60):
            kd = distill.distill_loss(student(input_features=feats, decoder_input_ids=dec).logits, t, labels, 2.0)
            opt.zero_grad()
            kd.backward()
            opt.step()
            values.append(float(kd))
        self.assertLess(values[-1], 0.1 * values[0])
        with torch.no_grad():
            mine = student(input_features=feats, decoder_input_ids=dec).logits
        keep = labels != -100
        self.assertTrue(torch.equal(mine[keep].argmax(-1), t[keep].argmax(-1)))

    def test_a_teacher_that_does_not_line_up_is_refused_and_a_saved_one_loads_frozen(self):
        student = tiny(1).config
        with tempfile.TemporaryDirectory() as d:
            tiny(2, decoder_layers=2).save_pretrained(d)
            teacher = distill.load_teacher(d, student, dtype=torch.float32)
            self.assertFalse(teacher.training)
            self.assertFalse(any(p.requires_grad for p in teacher.parameters()))
            digest = distill.teacher_digest(d)
            tiny(4, decoder_layers=2).save_pretrained(d)
            self.assertNotEqual(distill.teacher_digest(d), digest)
        for over in ({"vocab_size": V + 1}, {"num_mel_bins": 9}):
            with self.assertRaises(ValueError):
                distill.check_teacher(tiny(2, **over).config, student)
        with tempfile.TemporaryDirectory() as d, self.assertRaises(FileNotFoundError):
            distill.teacher_digest(d)


if __name__ == "__main__":
    unittest.main()
