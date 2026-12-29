#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#145 `--windows` (fixed_windows.py): the layout of a pass, and on a tiny CPU model the wiring in
train_lora_r32.py (as test_train_main_cpu.py does it, with its stand-ins).

Run (needs what test_train_main_cpu needs): python -m unittest -v test_fixed_windows   # from tools/gpu-train
"""
import collections
import copy
import json
import os
import random
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import soundfile as sf
import torch

import ctc_aux
import fixed_windows as fw
import resumable_train as rt
import short_window as sw
import spec_augment
import test_short_window
import test_train_main_cpu as base

SPEC = "30:0.5,10:0.25,15:0.125,20:0.125"
PARSED = fw.parse(SPEC)


def durations(n, seed=0):
    """Mostly short rows, some of every class, as in a real list."""
    rng = random.Random(seed)
    return [rng.choices([rng.uniform(1, 9), rng.uniform(9, 10), rng.uniform(12, 15), rng.uniform(16, 20),
                         rng.uniform(21, 29)], [80, 4, 5, 5, 6])[0] for _ in range(n)]


def rows_of(lengths):
    return [{"duration": d} for d in lengths]


class Layout(unittest.TestCase):
    def test_parse_and_its_refusals(self):
        self.assertEqual(PARSED, [(10.0, 0.25), (15.0, 0.125), (20.0, 0.125), (30.0, 0.5)])
        for bad in ("10:0.5", "10:0.5,30:0.6", "10:0.5,10:0.5", "31:1", "0.5:1", "10.01:1", "x:1", "10:0,30:1"):
            with self.subTest(bad), self.assertRaises(ValueError):
                fw.parse(bad)

    def test_the_schedule_has_the_shares_in_every_block(self):
        order = fw.schedule(PARSED, 800, random.Random(1))
        self.assertEqual(collections.Counter(order), {0: 200, 1: 100, 2: 100, 3: 400})
        for at in range(0, 800, fw.BLOCK):
            self.assertEqual(collections.Counter(order[at:at + fw.BLOCK]), {0: 2, 1: 1, 2: 1, 3: 4}, at)
        self.assertNotEqual(order[:64], fw.schedule(PARSED, 800, random.Random(2))[:64])

    def test_every_row_once_in_one_window_that_holds_it_and_the_remainder_as_without_the_option(self):
        d = durations(8005)
        sampler = fw.WindowSampler(rows_of(d), 2, PARSED, 16)
        plain = rt.EpochSampler(len(d), seed=2)
        for epoch in (0, 1):
            sampler.set_epoch(epoch)
            plain.set_epoch(epoch)
            got = list(iter(sampler))
            left_out = list(iter(plain))[len(d) // 16 * 16:]        # what drop_last does not read today
            self.assertEqual(len(left_out), 8005 % 16)
            self.assertEqual(sorted(got), sorted(set(range(len(d))) - set(left_out)))
            self.assertEqual(len(sampler), len(got))
            for at in range(0, len(got), 16):
                seconds = {sampler.window_of(i) for i in got[at:at + 16]}
                self.assertEqual(len(seconds), 1, at)
                window = seconds.pop()
                self.assertTrue(all(d[i] <= window + fw.TOLERANCE_S for i in got[at:at + 16]))
            planned = sampler.planned()
            total = sum(planned.values())
            for w, share in PARSED:
                self.assertLessEqual(abs(planned[w] - share * total), 1, w)

    def test_the_short_rows_are_spread_over_all_windows(self):
        d = durations(8000)
        sampler = fw.WindowSampler(rows_of(d), 2, PARSED, 16)
        of_short = collections.Counter(sampler.window_of(i) for i in range(len(d)) if d[i] <= 9)
        for window, n in of_short.items():
            self.assertGreater(n / sum(of_short.values()), 0.07, window)

    def test_the_layout_follows_seed_and_pass(self):
        d = rows_of(durations(1600))
        a, b = fw.WindowSampler(d, 2, PARSED, 16), fw.WindowSampler(d, 2, PARSED, 16)
        self.assertEqual(list(iter(a)), list(iter(b)))
        first = list(iter(a))
        a.set_epoch(1)
        self.assertNotEqual(list(iter(a)), first)
        a.set_epoch(0)
        self.assertEqual(list(iter(a)), first)
        self.assertNotEqual(list(iter(fw.WindowSampler(d, 3, PARSED, 16))), first)

    def test_the_window_a_dataset_names_is_that_of_the_current_pass_also_in_worker_processes(self):
        # the trainer loads in its own process (num_workers=0); a worker has a copy of the sampler, made when the
        # pass's iterator is made, so both must name the windows of the pass that is being read
        sampler = fw.WindowSampler(rows_of(durations(640)), 2, PARSED, 16)

        class Rows(torch.utils.data.Dataset):
            def __len__(self):
                return 640

            def __getitem__(self, row):
                return sampler.epoch, row, sampler.window_of(row)

        for workers in (0, 2):
            loader = torch.utils.data.DataLoader(Rows(), batch_size=16, sampler=sampler, drop_last=True,
                                                 num_workers=workers, collate_fn=list,
                                                 generator=torch.Generator())
            for epoch, skip in ((0, 0), (1, 0), (1, 3)):      # two passes, and a resume inside the second
                sampler.set_epoch(epoch)
                sampler.skip_next(skip * 16)
                batches = list(loader)
                self.assertEqual(len(batches), 40 - skip, (workers, epoch))
                sampler.set_epoch(epoch)
                want = fw.WindowSampler(rows_of(durations(640)), 2, PARSED, 16)
                want.set_epoch(epoch)
                planned = {row: want.window_of(row) for row in iter(want)}
                for batch in batches:
                    self.assertEqual({seen for seen, _, _ in batch}, {epoch}, workers)
                    self.assertEqual(len({window for _, _, window in batch}), 1, (workers, epoch))
                    self.assertTrue(all(planned[row] == window for _, row, window in batch), (workers, epoch))

    def test_skip_next_goes_on_where_it_stood(self):
        sampler = fw.WindowSampler(rows_of(durations(1600)), 2, PARSED, 16)
        whole = list(iter(sampler))
        sampler.skip_next(7 * 16)
        self.assertEqual(list(iter(sampler)), whole[7 * 16:])
        self.assertEqual(list(iter(sampler)), whole)

    def test_a_pinned_row_gets_its_window(self):
        d = durations(1600)
        rows = rows_of(d)
        pinned = [i for i, x in enumerate(d) if 9 < x <= 10]
        for i in pinned:
            rows[i][fw.PIN] = 10
        sampler = fw.WindowSampler(rows, 2, PARSED, 16)
        read = set(iter(sampler))
        self.assertTrue(pinned)
        self.assertEqual({sampler.window_of(i) for i in pinned if i in read}, {10.0})

    def test_what_cannot_be_laid_out_is_refused(self):
        for rows in ([{"duration": 31.0}] * 32,                             # longer than every window
                     [{"duration": 25.0}] * 32,                             # more than the 30 s share holds
                     [{"duration": 12.0, fw.PIN: 10}] + [{"duration": 1.0}] * 31):
            with self.subTest(rows[0]), self.assertRaises(ValueError):
                list(iter(fw.WindowSampler(rows, 0, PARSED, 16)))
        with self.assertRaises(ValueError):
            fw.WindowSampler([{"duration": 1.0, fw.PIN: 12}], 0, PARSED, 16)

    def test_the_count_refuses_two_windows_and_a_clip_that_does_not_fit(self):
        count = fw.Count(PARSED)
        self.assertEqual(count.check([500, 500], [9.9, 10.0]), 500)
        with self.assertRaises(fw.Breach):
            count.check([500, 750], [1.0, 1.0])
        with self.assertRaises(fw.Breach):
            count.check([500, 500], [1.0, 10.01])
        self.assertEqual(count.step_text(), " win_s=10 longest_s=10.00")
        self.assertEqual(count.step_text(), "")
        other = fw.Count(PARSED)
        other.load_state(json.loads(json.dumps(count.state())))
        self.assertEqual(other.summary(), count.summary())


class ShortWindowOfOneSize(unittest.TestCase):
    """What the short path does with one window for all rows of a micro-batch."""

    def setUp(self):
        self.model = test_short_window.tiny()
        g = torch.Generator().manual_seed(1)
        self.mel = torch.randn(2, 8, 3000, generator=g)
        self.ids = torch.randint(3, 50, (2, 7), generator=g)

    def test_it_is_the_cut_clip_and_the_first_positions(self):
        with torch.no_grad():
            got = sw.encode(self.model.model.encoder, self.mel, torch.tensor([500, 500]))
            self.assertEqual(got.shape[1], 500)
            for i in range(2):
                want = test_short_window.cut_alone(self.model.model.encoder, self.mel[i], 500)[0]
                torch.testing.assert_close(got[i], want, atol=1e-5, rtol=1e-5)

    def test_gradient_checkpointing_gives_the_same_gradients(self):
        def gradients(checkpointing):
            model = copy.deepcopy(self.model).train()
            if checkpointing:
                model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
                model.config.use_cache = False
            switch = sw.ShortWindow(model.model)
            switch.set(torch.tensor([500, 500]))
            mel = self.mel.clone().requires_grad_(False)
            out = model(input_features=mel, decoder_input_ids=self.ids, labels=self.ids)
            out.loss.backward()
            return {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}
        a, b = gradients(False), gradients(True)
        self.assertEqual(a.keys(), b.keys())
        self.assertIn("model.encoder.layers.0.fc1.weight", a)
        for name in a:
            torch.testing.assert_close(a[name], b[name], atol=1e-6, rtol=1e-6, msg=name)

    def test_the_ctc_loss_reads_only_the_frames_of_the_window(self):
        torch.manual_seed(0)
        head = torch.nn.Linear(16, 9)
        states = torch.randn(2, 500, 16)
        targets, lengths = torch.tensor([[1, 2, 3], [4, 4, -1]]), torch.tensor([3, 2])
        got = ctc_aux.ctc_loss_of_batch(head, states, targets, lengths, norm="frames",
                                        windows=torch.tensor([500, 500]))
        log_probs = head(states).log_softmax(-1).transpose(0, 1)
        sums = torch.nn.functional.ctc_loss(log_probs, torch.tensor([1, 2, 3, 4, 4]), torch.tensor([500, 500]),
                                            lengths, reduction="none")
        torch.testing.assert_close(got, (sums / 1500).mean())          # divided by the 30 s window, as ever


class Train(base.MainSmoke):
    """The wiring. The inherited tests are those of test_train_main_cpu and run there."""

    WINDOWS = {"--windows": SPEC, "--ctc-weight": "0.3", "--ctc-norm": "frames", "--spec-augment": None,
               "--batch-size": "2"}
    LENGTHS = [1.0, 1.2, 9.5, 12.0, 1.1, 18.0, 1.3, 25.0, 1.4, 2.0, 2.2, 2.4, 14.5, 1.6, 1.8, 3.0]

    def setUp(self):
        super().setUp()
        self.write_rows(self.LENGTHS)

    def write_rows(self, lengths, said=None):
        rng = np.random.RandomState(1)
        texts = ["今天天氣很好", "請打開檔案", "我們來測試訓練", "資料已經準備好"]
        with open(os.path.join(self.data, "manifest.jsonl"), "w", encoding="utf-8") as f:
            for i, seconds in enumerate(lengths):
                wav = (rng.randn(int(seconds * 16000)) * 0.05).astype("float32")
                sf.write(os.path.join(self.data, f"w{i}.wav"), wav, 16000)
                f.write(json.dumps({"audio": f"w{i}.wav", "text": texts[i % 4] + str(i),
                                    "duration": (said or {}).get(i, seconds)}, ensure_ascii=False) + "\n")

    def watched(self):
        """(patches, record): what the model was given."""
        seen = {"encode": [], "encode_nograd": 0, "ctc": [], "masks": []}
        real_encode, real_ctc, real_mask = sw.encode, ctc_aux.ctc_loss_of_batch, spec_augment.spec_augment

        def encode(encoder, features, ctx):
            if torch.is_grad_enabled():
                seen["encode"].append(sorted(set(ctx.tolist())))
            else:
                seen["encode_nograd"] += 1
            return real_encode(encoder, features, ctx)

        def ctc(head, encoder_out, targets, lengths, norm="target", windows=None, full_frames=1500):
            seen["ctc"].append((torch.is_grad_enabled(), encoder_out.shape[1],
                                None if windows is None else sorted(set(windows.tolist()))))
            return real_ctc(head, encoder_out, targets, lengths, norm=norm, windows=windows,
                            full_frames=full_frames)

        def mask(features, valid_frames=None, **kw):
            seen["masks"].append(int(valid_frames.max()))
            return real_mask(features, valid_frames=valid_frames, **kw)
        return [mock.patch.object(sw, "encode", encode), mock.patch.object(ctc_aux, "ctc_loss_of_batch", ctc),
                mock.patch.object(spec_augment, "spec_augment", mask)], seen

    def test_one_window_for_each_micro_batch_reaches_the_model_the_ctc_loss_and_the_log(self):
        patches, seen = self.watched()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.train("w", **{**self.WINDOWS, "--max-steps": "4", "--grad-accum": "2",
                           "--dev-manifest": os.path.join(self.data, "manifest.jsonl"), "--dev-loss-every": "1"})
        # 4 steps of 2 micro-batches: one block of 8, four of them short
        self.assertEqual(sorted(x for one in seen["encode"] for x in one), [500, 500, 750, 1000])
        self.assertTrue(all(len(one) == 1 for one in seen["encode"]))
        self.assertEqual(seen["encode_nograd"], 0)               # the dev pass is on the full window
        training = [(frames, windows) for grad, frames, windows in seen["ctc"] if grad]
        self.assertEqual(sorted(f for f, _ in training), [500, 500, 750, 1000, 1500, 1500, 1500, 1500])
        for frames, windows in training:
            self.assertEqual(windows, None if frames == 1500 else [frames])
        text = self.log_text("w")
        lines = [l for l in self.steps_logged("w") if " win_s=" in l]
        self.assertEqual(len(lines), 4)
        for line in lines:
            sizes = [float(x) for x in line.split(" win_s=")[1].split()[0].split(",")]
            longest = [float(x) for x in line.split(" longest_s=")[1].split()[0].split(",")]
            self.assertEqual(len(sizes), 2)
            self.assertTrue(all(a <= w for a, w in zip(longest, sizes)), line)
        self.assertIn("micro-batches of pass 0 by window (s): {10.0: 2, 15.0: 1, 20.0: 1, 30.0: 4}", text)
        self.assertRegex(text, r"no breach: 10 s: 2 micro-batches \(25\.00 %\), 4 rows.*30 s: 4 micro-batches "
                               r"\(50\.00 %\), 8 rows, longest sound 25\.00 s")
        # the time masks stay inside the clip, and so inside its window
        self.assertEqual(len(seen["masks"]), 8)
        self.assertLessEqual(max(seen["masks"]), 2500)

    def test_a_resume_goes_on_bitwise(self):
        over = {**self.WINDOWS, "--dev-manifest": os.path.join(self.data, "manifest.jsonl"), "--dev-loss-every": "2"}
        self.train("straight", **over)
        with self.assertRaises(base.Crash):
            self.train("resumed", crash_after=3, **over)
        self.train("resumed", **over)
        a, b = self.adapter("straight"), self.adapter("resumed")
        for k in a:
            self.assertTrue(torch.equal(a[k], b[k]), k)
        summary = lambda run: self.log_text(run).split("no breach: ")[-1].splitlines()[0]  # noqa: E731
        self.assertEqual(summary("straight"), summary("resumed"))
        lines = lambda run: {l.split(" step=")[1].split()[0]: l.split(" win_s=")[1]  # noqa: E731
                             for l in self.steps_logged(run) if " win_s=" in l}
        self.assertEqual(len(lines("resumed")), 6)
        self.assertEqual(lines("straight"), lines("resumed"))

    def test_rows_and_their_prompts_are_those_of_a_run_without_the_option(self):
        given = {}
        real = self.t.WhisperASRDataset.__getitem__

        def spy(dataset, idx):
            item = real(dataset, idx)
            given.setdefault(run, {})[dataset.epoch_of(), idx] = (item["decoder_input_ids"].tolist(),
                                                                  item["labels"].tolist())
            return item
        common = {"--batch-size": "2", "--grad-accum": "2", "--max-steps": "8", "--prompt-fraction": "0.7"}
        with mock.patch.object(self.t.WhisperASRDataset, "__getitem__", spy):
            for run, over in (("plain", {}), ("fixed", {"--windows": SPEC})):
                self.train(run, **{**common, **over})
        self.assertEqual(len(given["plain"]), 32)                # two passes over 16 rows
        self.assertEqual(given["plain"], given["fixed"])
        self.assertTrue(any(self.processor.tokenizer.convert_tokens_to_ids("<|startofprev|>") in dec
                            for dec, _ in given["fixed"].values()))

    def test_a_clip_longer_than_its_window_stops_the_run_with_its_own_exit_code(self):
        self.write_rows(self.LENGTHS, said={3: 1.0, 5: 1.0, 7: 1.0, 12: 1.0})     # the manifest lies
        with self.assertRaises(SystemExit) as cm:
            self.train("b", **{**self.WINDOWS, "--windows": "2:0.5,30:0.5", "--max-steps": "8"})
        self.assertEqual(cm.exception.code, fw.BREACH_EXIT)
        self.assertIn("WINDOW BREACH", self.log_text("b"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "models", "b", "final")))

    def test_refusals_at_start(self):
        for over in ({"--windows": "10:0.5"}, {"--windows": SPEC, "--short-window-share": "0.5"}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("x", **over)
            self.assertEqual(cm.exception.code, 2)
        with self.assertRaises(SystemExit) as cm:
            self.train("y", **{"--windows": "10:1"})             # rows of 25 s have no window
        self.assertEqual(cm.exception.code, 3)

    def test_a_resume_with_other_windows_or_without_them_is_refused(self):
        self.train("r", **{**self.WINDOWS, "--max-steps": "2"})
        for windows in ("30:0.5,10:0.5", None):
            over = dict(self.WINDOWS, **{"--max-steps": "4"})
            if windows is None:
                del over["--windows"]
            else:
                over["--windows"] = windows
            with self.subTest(windows), self.assertRaises(SystemExit) as cm:
                self.train("r", **over)
            self.assertEqual(cm.exception.code, 3)
            self.assertIn("windows: checkpoint=", self.log_text("r").split("RESUME REFUSED")[-1])

    def test_a_resume_with_another_pinned_window_is_refused(self):
        # the field changes the batches: the fingerprint holds it (the digest of the manifest, and the number of pins)
        self.train("r", **{**self.WINDOWS, "--max-steps": "2"})
        path = os.path.join(self.data, "manifest.jsonl")
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        rows[2][fw.PIN] = 10                                  # the 9.5 s row
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        with self.assertRaises(SystemExit) as cm:
            self.train("r", **{**self.WINDOWS, "--max-steps": "4"})
        self.assertEqual(cm.exception.code, 3)
        refused = self.log_text("r").split("RESUME REFUSED")[-1]
        self.assertIn("data_sha256: checkpoint=", refused)
        self.assertIn("'pinned_rows': 1", refused)

    def test_without_the_option_nothing_of_it_runs(self):
        never = mock.Mock(side_effect=AssertionError("called without the option"))
        with mock.patch.object(fw, "WindowSampler", never), mock.patch.object(fw, "Count", never), \
                mock.patch.object(sw, "ShortWindow", never):
            self.train("o", **{"--ctc-weight": "0.3", "--spec-augment": None})
        text = self.log_text("o")
        for word in ("win_s", "fixed windows", "no breach"):
            self.assertNotIn(word, text)
        state = torch.load(os.path.join(self.ckpt_root("o"), "ckpt-6", rt.STATE_FILE), weights_only=False)
        self.assertEqual(set(state), {"optimizer", "scheduler", "scaler", "step", "epoch", "batches_in_epoch",
                                      "ctc_head"})
        with open(os.path.join(self.ckpt_root("o"), "ckpt-6", rt.META_FILE), encoding="utf-8") as f:
            self.assertNotIn("windows", json.load(f)["fingerprint"])


for _name in dir(base.MainSmoke):
    if _name.startswith("test_"):
        setattr(Train, _name, None)

if __name__ == "__main__":
    unittest.main()
