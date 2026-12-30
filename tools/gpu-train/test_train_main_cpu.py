#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""End-to-end CPU smoke of train_lora_r32.main() with checkpoint/resume (issue #74, step 1).

test_resumable_train.py proves the equivalence of the loop on a tiny model; this file proves the
WIRING in train_lora_r32.py: the real argument parser, dataset (real large-v3 tokenizer, 128-mel
feature extractor, prompt conditioning), peft LoRA, fingerprint, --resume auto/none/PATH and the
refusal paths, run through main() with only the CUDA/fp16 specifics replaced by CPU stand-ins.

The base model is a tiny random Whisper with large-v3's vocabulary, 128 mel bins and 1500 source
positions (3 decoder layers, so nothing assumes turbo's 4 or large-v3's 32). The tokenizer and
feature extractor come from the local Hugging Face cache (`openai/whisper-large-v3-turbo`, which
shares large-v3's); the test is SKIPPED when they are not cached, because it cannot download.

DDP (world size > 1) is not exercised here; test_resumable_train.DistributedSaveTests covers the
two-rank save protocol with gloo.

Run: python -m unittest -v test_train_main_cpu     (from tools/gpu-train; see README.md)
"""
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import soundfile as sf
import torch
from safetensors.torch import load_file
from transformers import WhisperConfig, WhisperForConditionalGeneration, WhisperProcessor
from transformers.utils import logging as transformers_logging

import ctc_aux
import resumable_train as rt

torch.set_num_threads(1)
transformers_logging.disable_progress_bar()
PROCESSOR_SOURCE = os.environ.get("RESUME_SMOKE_PROCESSOR", "openai/whisper-large-v3-turbo")


def load_processor():
    try:
        return WhisperProcessor.from_pretrained(PROCESSOR_SOURCE, language="zh", task="transcribe",
                                                local_files_only=True)
    except Exception as e:      # noqa: BLE001 - any failure to find it locally means "skip"
        raise unittest.SkipTest(f"{PROCESSOR_SOURCE} tokenizer/feature extractor not in the local "
                                f"HF cache ({type(e).__name__}); set RESUME_SMOKE_PROCESSOR") from e


class Crash(Exception):
    pass


class MainSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.processor = load_processor()
        import train_lora_r32 as t
        cls.t = t

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="resume-main-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        tok = self.processor.tokenizer
        cfg = WhisperConfig(
            vocab_size=len(tok), num_mel_bins=128, d_model=16, encoder_layers=2, decoder_layers=3,
            encoder_attention_heads=2, decoder_attention_heads=2, encoder_ffn_dim=32,
            decoder_ffn_dim=32, max_source_positions=1500, max_target_positions=448,
            decoder_start_token_id=tok.convert_tokens_to_ids("<|startoftranscript|>"),
            bos_token_id=tok.convert_tokens_to_ids("<|startoftranscript|>"),
            eos_token_id=tok.eos_token_id, pad_token_id=tok.eos_token_id,
            dropout=0.1, attention_dropout=0.1, activation_dropout=0.1,
            suppress_tokens=[], begin_suppress_tokens=[])
        torch.manual_seed(7)
        self.base = os.path.join(self.tmp, "base")
        WhisperForConditionalGeneration(cfg).save_pretrained(self.base)
        self.processor.save_pretrained(self.base)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        rng = np.random.RandomState(0)
        texts = ["今天天氣很好", "請打開檔案", "我們來測試訓練", "資料已經準備好",
                 "這是一段聽寫", "再說一次看看", "模型可以接續", "最後一句話"]
        with open(os.path.join(self.data, "manifest.jsonl"), "w", encoding="utf-8") as f:
            for i, text in enumerate(texts):
                wav = (rng.randn(16000 + 800 * i) * 0.05).astype("float32")
                sf.write(os.path.join(self.data, f"{i}.wav"), wav, 16000)
                f.write(json.dumps({"audio": f"{i}.wav", "text": text,
                                    "duration": len(wav) / 16000}, ensure_ascii=False) + "\n")
        self.hot = os.path.join(self.tmp, "hot.txt")
        self.terms = os.path.join(self.tmp, "terms.txt")
        with open(self.hot, "w", encoding="utf-8") as f:
            f.write("甲乙, 丙丁, 戊己\n")
        with open(self.terms, "w", encoding="utf-8") as f:
            f.write("# terms\n庚辛\n壬癸\n子丑\n寅卯\n辰巳\n")

    def argv(self, run, **over):
        a = {"--manifests": os.path.join(self.data, "manifest.jsonl"), "--base-model": self.base,
             "--run-name": run, "--models-dir": os.path.join(self.tmp, "models"),
             "--log-dir": os.path.join(self.tmp, "logs"), "--batch-size": "2", "--grad-accum": "2",
             "--lr": "1e-2", "--max-steps": "6", "--warmup-steps": "2", "--checkpoint-every": "2",
             "--lora-r": "4", "--lora-alpha": "8", "--seed": "0", "--hotwords-file": self.hot,
             "--terms-file": self.terms}
        a.update(over)
        out = ["train_lora_r32.py"]
        for k, v in a.items():
            out += [k] if v is None else [k, str(v)]
        return out

    @contextlib.contextmanager
    def cpu_standins(self, crash_after=None):
        """CUDA / fp16 specifics of main() replaced by CPU equivalents; nothing else is patched."""
        real_from_pretrained = WhisperForConditionalGeneration.from_pretrained.__func__

        def from_pretrained(cls, path, *a, **kw):
            kw.pop("torch_dtype", None)                       # fp16 weights are a GPU choice
            return real_from_pretrained(cls, path, *a, **kw)

        real_run = rt.run_training

        def run_training(**kw):
            if crash_after is not None:
                inner = kw["on_step"]

                def on_step(step, loss, lr):
                    inner(step, loss, lr)
                    if step == crash_after:
                        raise Crash(f"simulated crash after step {step}")
                kw["on_step"] = on_step
            return real_run(**kw)

        with contextlib.ExitStack() as st:
            st.enter_context(mock.patch.object(WhisperForConditionalGeneration, "from_pretrained",
                                               classmethod(from_pretrained)))
            st.enter_context(mock.patch.object(torch.nn.Module, "cuda", lambda self, *a, **k: self))
            st.enter_context(mock.patch.object(torch.Tensor, "cuda", lambda self, *a, **k: self))
            st.enter_context(mock.patch.object(torch.Tensor, "half", lambda self: self))
            st.enter_context(mock.patch.object(torch, "autocast",
                                               lambda *a, **k: contextlib.nullcontext()))
            st.enter_context(mock.patch.object(torch.cuda.amp, "GradScaler",
                                               lambda: torch.amp.GradScaler("cpu", init_scale=1024.0,
                                                                            growth_interval=2)))
            st.enter_context(mock.patch.object(torch.cuda, "reset_peak_memory_stats", lambda: None))
            st.enter_context(mock.patch.object(torch.cuda, "max_memory_allocated", lambda *a: 0))
            st.enter_context(mock.patch.object(rt, "run_training", run_training))
            yield

    def train(self, run, crash_after=None, **over):
        with self.cpu_standins(crash_after), mock.patch.object(sys, "argv", self.argv(run, **over)):
            self.t.main()

    def adapter(self, run, which="final"):
        path = os.path.join(self.tmp, "models", run, which, "adapter_model.safetensors")
        return load_file(path)

    def ckpt_root(self, run):
        return os.path.join(self.tmp, "models", run, "checkpoints")

    def steps_logged(self, run):
        with open(os.path.join(self.tmp, "logs", f"{run}.log"), encoding="utf-8") as f:
            return [line for line in f if " step=" in line and "loss=" in line]

    def test_resume_after_crash_matches_an_uninterrupted_run_bitwise(self):
        self.train("straight")
        with self.assertRaises(Crash):
            self.train("resumed", crash_after=3)
        self.assertEqual([s for s, _p, _m in rt.CheckpointManager(self.ckpt_root("resumed")).list_complete()],
                         [2])
        self.train("resumed")                                # --resume auto is the default
        a, b = self.adapter("straight"), self.adapter("resumed")
        self.assertEqual(a.keys(), b.keys())
        self.assertGreater(len(a), 10)
        for k in a:
            self.assertTrue(torch.equal(a[k], b[k]), k)
        # steps 3..6 were run by the resumed process; the loss lines match the straight run's
        def loss_by_step(run, lo):
            out = {}
            for line in self.steps_logged(run):
                part = line.split(" step=")[1].split()[0]
                step = int(part.split("/")[0])
                if step >= lo:
                    out[step] = line.split("loss=")[1].split()[0]
            return out
        self.assertEqual(loss_by_step("straight", 3), loss_by_step("resumed", 3))
        self.assertEqual(sorted(loss_by_step("resumed", 3)), [3, 4, 5, 6])
        # the layout the README promises
        root = self.ckpt_root("resumed")
        self.assertEqual(sorted(n for n in os.listdir(root)), ["ckpt-2", "ckpt-4", "ckpt-6", "progress.json"])   # 2, 4 periodic (keep 2), 6 final
        with open(os.path.join(root, "progress.json")) as f:
            self.assertEqual(json.load(f)["state"], "finished")
        self.assertTrue(os.path.isfile(os.path.join(root, "ckpt-6", "adapter", "tokenizer_config.json")))

    def test_a_changed_base_model_data_or_hyperparameter_is_refused_before_training(self):
        self.train("r", **{"--max-steps": "2"})
        base2 = os.path.join(self.tmp, "base2")
        shutil.copytree(self.base, base2)
        for over, key in (({"--lora-r": "8"}, "lora_r"), ({"--lr": "5e-3"}, "lr"),
                          ({"--base-model": base2}, "base_model"),
                          ({"--hotwords-file": self.terms}, "hotwords_sha256")):
            with self.subTest(key):
                with self.assertRaises(SystemExit) as cm:
                    self.train("r", **over)
                self.assertEqual(cm.exception.code, 3)
                with open(os.path.join(self.tmp, "logs", "r.log"), encoding="utf-8") as f:
                    self.assertIn(f"{key}: checkpoint=", f.read().split("RESUME REFUSED")[-1])

    def test_resume_none_refuses_existing_checkpoints_and_max_steps_may_change(self):
        self.train("r", **{"--max-steps": "2"})
        with self.assertRaises(SystemExit):
            self.train("r", **{"--resume": "none"})
        self.train("r", **{"--max-steps": "4"})                      # extension is allowed
        done = [(s, m["reason"]) for s, _p, m in rt.CheckpointManager(self.ckpt_root("r")).list_complete()]
        self.assertEqual(done, [(2, "final"), (4, "final")])

    def test_checkpoint_dir_is_configurable(self):
        elsewhere = os.path.join(self.tmp, "drive", "ckpts")
        self.train("r", **{"--max-steps": "2", "--checkpoint-dir": elsewhere})
        self.assertTrue(os.path.isfile(os.path.join(elsewhere, "ckpt-2", "meta.json")))
        self.assertFalse(os.path.exists(self.ckpt_root("r")))

    def test_ctc_weight_runs_resume_bitwise_with_the_head_and_log_the_losses_apart(self):
        ctc = {"--ctc-weight": "0.3", "--dev-manifest": os.path.join(self.data, "manifest.jsonl"),
               "--dev-loss-every": "2"}
        self.train("cstraight", **ctc)
        with self.assertRaises(Crash):
            self.train("cresumed", crash_after=3, **ctc)
        self.train("cresumed", **ctc)

        def head_and_adapter(run):
            ckpt = os.path.join(self.ckpt_root(run), "ckpt-6")
            state = torch.load(os.path.join(ckpt, rt.STATE_FILE), weights_only=False)
            return state["ctc_head"], load_file(os.path.join(ckpt, "adapter", "adapter_model.safetensors"))
        (ha, aa), (hb, ab) = head_and_adapter("cstraight"), head_and_adapter("cresumed")
        self.assertEqual(set(ha), {"weight", "bias"})
        self.assertGreater(ha["weight"].shape[0], 8)                # characters + blank
        for k in ha:
            self.assertTrue(torch.equal(ha[k], hb[k]), k)
        for k in aa:
            self.assertTrue(torch.equal(aa[k], ab[k]), k)
        self.assertFalse([k for k in aa if "ctc" in k])
        self.assertFalse([k for k in self.adapter("cresumed") if "ctc" in k])   # final/ stays plain
        lines = [l for l in self.steps_logged("cstraight") if "/6 loss=" in l]
        self.assertEqual(len(lines), 6)
        self.assertTrue(all(" ce=" in l and " ctc=" in l for l in lines))
        with open(os.path.join(self.tmp, "logs", "cstraight.log"), encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, r"DEV_LOSS dev_loss=\S+ dev_ce=\S+ dev_ctc=\S+")
        self.assertRegex(text, r"FINAL_DEV_LOSS dev_loss=\S+ dev_ce=\S+ dev_ctc=\S+")
        with open(os.path.join(self.ckpt_root("cstraight"), "progress.json")) as f:
            p = json.load(f)
        self.assertIn("ce_loss", p)
        self.assertIn("ctc_loss", p)

    def test_resuming_a_ctc_run_without_ctc_is_refused(self):
        self.train("r", **{"--max-steps": "2", "--ctc-weight": "0.3"})
        with self.assertRaises(SystemExit) as cm:
            self.train("r", **{"--max-steps": "4"})
        self.assertEqual(cm.exception.code, 3)

    def test_without_ctc_the_log_lines_and_checkpoints_are_as_before(self):
        self.train("plain", **{"--dev-manifest": os.path.join(self.data, "manifest.jsonl"),
                               "--dev-loss-every": "2"})
        with open(os.path.join(self.tmp, "logs", "plain.log"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn(" ce=", text)
        self.assertNotIn("dev_ce", text)
        self.assertRegex(text, r"DEV_LOSS dev_loss=\d+\.\d{4}\n")
        state = torch.load(os.path.join(self.ckpt_root("plain"), "ckpt-6", rt.STATE_FILE),
                           weights_only=False)
        self.assertNotIn("ctc_head", state)

    def test_a_ctc_run_exports_the_plain_model_and_ctranslate2_decodes_it(self):
        try:
            import ctranslate2
            from faster_whisper import WhisperModel
        except ImportError as e:
            self.skipTest(f"ctranslate2 / faster-whisper not installed ({e})")
        import merge_adapter
        self.train("c", **{"--ctc-weight": "0.3"})
        merged, ct2 = os.path.join(self.tmp, "merged"), os.path.join(self.tmp, "ct2")
        keys = merge_adapter.merge_adapter(os.path.join(self.tmp, "models", "c", "final"), merged,
                                           self.base, dtype=torch.float32)
        self.assertEqual(set(load_file(os.path.join(merged, "model.safetensors"))),
                         set(load_file(os.path.join(self.base, "model.safetensors"))))
        self.assertFalse([k for k in keys if "ctc" in k])
        self.processor.feature_extractor.save_pretrained(merged)   # transformers 5 names it differently
        ctranslate2.converters.TransformersConverter(
            merged, copy_files=["tokenizer.json", "preprocessor_config.json"]
        ).convert(ct2, quantization="float32", force=True)
        model = WhisperModel(ct2, device="cpu", compute_type="float32")
        audio = (np.random.RandomState(0).randn(16000) * 0.05).astype("float32")
        segments, info = model.transcribe(audio, language="zh", beam_size=1, without_timestamps=True,
                                          vad_filter=False, max_new_tokens=8)
        self.assertEqual(info.language, "zh")
        self.assertEqual(len(list(segments)), 1)            # a decode really ran on the exported model

    # ------------------------------------------------------------------ --short-window-share (#145)

    SHORT = {"--short-window-share": "0.5", "--ctc-weight": "0.3", "--ctc-norm": "frames", "--spec-augment": None}

    def test_short_windows_resume_bitwise_and_reach_the_model(self):
        import short_window
        widths = []
        real = short_window.encode

        def spy(encoder, features, ctx):
            if torch.is_grad_enabled():
                widths.append(int(ctx.max()))
            return real(encoder, features, ctx)
        over = {**self.SHORT, **self.dev()}
        with mock.patch.object(short_window, "encode", spy):
            self.train("straight", **over)
        self.assertTrue(0 < len(widths) < 12, widths)           # 6 steps x 2 micro-batches, about half short
        self.assertLess(min(widths), 1500)
        with self.assertRaises(Crash):
            self.train("resumed", crash_after=3, **over)
        self.train("resumed", **over)
        a, b = self.adapter("straight"), self.adapter("resumed")
        for k in a:
            self.assertTrue(torch.equal(a[k], b[k]), k)
        self.assertRegex(self.log_text("straight"), r"DEV_LOSS .* dev_ce=\S+ .*dev_ce_short=\S+ dev_ctc_short=\S+")
        rec = self.best_json("straight")
        self.assertEqual(rec["metric"], "dev_ce_both_windows")
        self.assertAlmostEqual(rec["value"], (rec["dev_ce"] + rec["dev_ce_short"]) / 2, places=6)

    def test_a_resume_with_another_share_is_refused(self):
        self.train("r", **{**self.SHORT, "--max-steps": "2"})
        with self.assertRaises(SystemExit) as cm:
            self.train("r", **{**self.SHORT, "--short-window-share": "0.25"})
        self.assertEqual(cm.exception.code, 3)

    # ------------------------------------------------------------------ helpers of the #91 recipe tests

    def log_text(self, run):
        with open(os.path.join(self.tmp, "logs", f"{run}.log"), encoding="utf-8") as f:
            return f.read()

    def lrs_logged(self, run):
        """{step: lr} from the step lines of the (last process of the) run's log."""
        out = {}
        for line in self.steps_logged(run):
            m = re.search(r" step=(\d+)/\d+ loss=\S+.* lr=(\S+) ", line)
            out[int(m[1])] = float(m[2])
        return out

    def dev_series(self, run):
        """[(step, dev_loss, dev_ce or None)] of the periodic DEV_LOSS lines (not the FINAL one)."""
        return [(int(m[1]), float(m[2]), None if m[3] is None else float(m[3]))
                for m in re.finditer(r"step=(\d+) DEV_LOSS dev_loss=(\S+)(?: dev_ce=(\S+))?",
                                     self.log_text(run))]

    def best_dir(self, run):
        return os.path.join(self.ckpt_root(run), "best-dev")

    def best_json(self, run):
        with open(os.path.join(self.best_dir(run), "best.json"), encoding="utf-8") as f:
            return json.load(f)

    def adapter_file(self, directory):
        return load_file(os.path.join(directory, "adapter_model.safetensors"))

    def assert_same_adapter(self, a_dir, b_dir):
        a, b = self.adapter_file(a_dir), self.adapter_file(b_dir)
        self.assertEqual(a.keys(), b.keys())
        for k in a:
            self.assertTrue(torch.equal(a[k], b[k]), k)

    def assert_different_adapter(self, a_dir, b_dir):
        a, b = self.adapter_file(a_dir), self.adapter_file(b_dir)
        self.assertTrue(any(not torch.equal(a[k], b[k]) for k in a))

    def final_adapter(self, run):
        return os.path.join(self.tmp, "models", run, "final")

    @contextlib.contextmanager
    def scripted_dev_loss(self, values):
        """The dev loss of the n-th evaluation (counted across train() calls inside the `with`) is
        values[n] (the last one repeats). Training batches are untouched. The dev set is the 8-row
        manifest at batch size 2, so one evaluation is 4 no-grad batches."""
        real = ctc_aux.loss_from_output
        seen = {"batches": 0}

        def scripted(out, batch, head, weight, norm="target", windows=None):
            result = real(out, batch, head, weight, norm=norm, windows=windows)
            if torch.is_grad_enabled():
                return result
            idx = min(seen["batches"] // 4, len(values) - 1)
            seen["batches"] += 1
            return out.loss * 0 + values[idx]
        with mock.patch.object(ctc_aux, "loss_from_output", scripted):
            yield

    def dev(self, **over):
        a = {"--dev-manifest": os.path.join(self.data, "manifest.jsonl"), "--dev-loss-every": "2",
             "--keep-checkpoints": "6", "--keep-best-dev": None}
        a.update(over)
        return a

    # ------------------------------------------------------------------ --keep-best-dev

    def test_keep_best_dev_saves_the_adapter_of_the_true_minimum_not_the_last(self):
        with self.scripted_dev_loss([0.5, 0.2, 0.4]):          # steps 2, 4, 6 (and the final eval)
            self.train("b", **self.dev())
        rec = self.best_json("b")
        self.assertEqual((rec["step"], rec["metric"]), (4, "dev_loss"))
        self.assertAlmostEqual(rec["value"], 0.2, places=5)
        self.assertEqual([round(l, 4) for _s, l, _c in self.dev_series("b")], [0.5, 0.2, 0.4])
        self.assert_same_adapter(self.best_dir("b"), os.path.join(self.ckpt_root("b"), "ckpt-4", "adapter"))
        self.assert_different_adapter(self.best_dir("b"), self.final_adapter("b"))
        for name in ("adapter_config.json", "best.json", "tokenizer_config.json"):
            self.assertTrue(os.path.isfile(os.path.join(self.best_dir("b"), name)), name)
        self.assertFalse(os.path.exists(os.path.join(self.best_dir("b"), "ctc_head.pt")))
        self.assertRegex(self.log_text("b"), r"best-dev: step=4 \S+=0\.2\d* saved")

    def test_the_final_dev_loss_off_a_boundary_can_be_the_best(self):
        with self.scripted_dev_loss([0.5, 0.4, 0.1]):          # steps 2, 4, then the final eval at 5
            self.train("b", **self.dev(**{"--max-steps": "5"}))
        self.assertEqual(self.best_json("b")["step"], 5)
        self.assert_same_adapter(self.best_dir("b"), self.final_adapter("b"))

    def test_without_the_flag_nothing_is_kept_and_nothing_is_logged_about_it(self):
        self.train("n", **{k: v for k, v in self.dev().items() if k != "--keep-best-dev"})
        self.assertFalse(os.path.exists(self.best_dir("n")))
        self.assertNotIn("best-dev", self.log_text("n"))

    def test_keep_best_dev_without_a_dev_manifest_is_refused_at_start(self):
        with self.assertRaises(SystemExit) as cm:
            self.train("n", **{"--keep-best-dev": None})
        self.assertEqual(cm.exception.code, 2)

    def test_a_resume_restores_the_best_and_a_worse_later_value_does_not_replace_it(self):
        with self.scripted_dev_loss([0.5, 0.2, 0.4, 0.3]):     # 2, 4 | crash at 5 | 6, 8, final
            with self.assertRaises(Crash):
                self.train("r", crash_after=5, **self.dev(**{"--max-steps": "8"}))
            self.assertEqual(self.best_json("r")["step"], 4)
            self.train("r", **self.dev(**{"--max-steps": "8"}))
        self.assertEqual(self.best_json("r")["step"], 4)
        self.assertEqual([s for s, _l, _c in self.dev_series("r")], [2, 4, 6, 8])
        self.assert_same_adapter(self.best_dir("r"), os.path.join(self.ckpt_root("r"), "ckpt-4", "adapter"))
        self.assertRegex(self.log_text("r"), r"restored best-dev: step=4")

    def test_a_better_value_after_a_resume_replaces_it(self):
        with self.scripted_dev_loss([0.5, 0.3, 0.4, 0.2]):
            with self.assertRaises(Crash):
                self.train("r", crash_after=5, **self.dev(**{"--max-steps": "8"}))
            self.train("r", **self.dev(**{"--max-steps": "8"}))
        self.assertEqual(self.best_json("r")["step"], 8)
        self.assert_same_adapter(self.best_dir("r"), self.final_adapter("r"))

    def test_with_ctc_the_best_is_chosen_by_dev_ce_and_the_head_is_saved_beside_it(self):
        self.train("c", **self.dev(**{"--ctc-weight": "0.3"}))
        series = self.dev_series("c")
        rec = self.best_json("c")
        self.assertEqual(rec["metric"], "dev_ce")
        want = min(series, key=lambda t: t[2])
        self.assertEqual(rec["step"], want[0])
        self.assertAlmostEqual(rec["value"], want[2], places=3)
        self.assertIn("dev_loss", rec)
        head = torch.load(os.path.join(self.best_dir("c"), "ctc_head.pt"), weights_only=True)
        self.assertEqual(set(head), {"weight", "bias"})
        self.assertFalse([k for k in self.adapter_file(self.best_dir("c")) if "ctc" in k])

    def test_a_failing_best_dev_save_is_logged_and_training_goes_on(self):
        import best_dev
        real = best_dev.BestDev.consider
        calls = {"n": 0}

        def flaky(this, step, value, save, extra=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError(28, "No space left on device")
            return real(this, step, value, save, extra)
        with mock.patch.object(best_dev.BestDev, "consider", flaky):
            self.train("f", **self.dev())
        self.assertRegex(self.log_text("f"), r"WARNING: best-dev save at step 2 FAILED")
        self.assertTrue(os.path.isfile(os.path.join(self.final_adapter("f"), "adapter_model.safetensors")))
        self.assertTrue(os.path.isfile(os.path.join(self.best_dir("f"), "best.json")))

    # ------------------------------------------------------------------ --weight-decay

    def optimizer_wd(self, run):
        state = torch.load(os.path.join(self.ckpt_root(run), "ckpt-6", rt.STATE_FILE), weights_only=False)
        return {g["weight_decay"] for g in state["optimizer"]["param_groups"]}

    def test_the_weight_decay_in_use_today_is_torchs_adamw_default_and_the_flag_sets_it(self):
        self.train("d")
        self.assertEqual(self.optimizer_wd("d"), {0.01})        # what every run before the flag trained with
        self.train("z", **{"--weight-decay": "0"})
        self.assertEqual(self.optimizer_wd("z"), {0.0})
        self.train("w", **{"--weight-decay": "0.05"})
        self.assertEqual(self.optimizer_wd("w"), {0.05})

    def test_the_explicit_default_is_bitwise_the_run_without_the_flag_and_another_value_differs(self):
        self.train("d")
        self.train("e", **{"--weight-decay": "0.01"})
        self.assert_same_adapter(self.final_adapter("d"), self.final_adapter("e"))
        self.train("big", **{"--weight-decay": "5"})
        self.assert_different_adapter(self.final_adapter("d"), self.final_adapter("big"))

    def test_a_weight_decay_run_resumes_bitwise_and_a_changed_value_is_refused(self):
        wd = {"--weight-decay": "0.1"}
        self.train("s", **wd)
        with self.assertRaises(Crash):
            self.train("r", crash_after=3, **wd)
        self.train("r", **wd)
        self.assert_same_adapter(self.final_adapter("s"), self.final_adapter("r"))
        self.assertEqual(self.optimizer_wd("r"), {0.1})
        with self.assertRaises(SystemExit) as cm:
            self.train("r", **{"--weight-decay": "0.2", "--max-steps": "8"})
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("weight_decay: checkpoint=", self.log_text("r").split("RESUME REFUSED")[-1])

    def test_a_negative_weight_decay_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            self.train("n", **{"--weight-decay": "-0.1"})
        self.assertEqual(cm.exception.code, 2)

    # ------------------------------------------------------------------ --lr-decay

    def test_without_the_flag_the_lr_is_warmup_then_constant(self):
        self.train("k")                                          # lr 1e-2, warmup 2, 6 steps
        self.assertEqual(self.lrs_logged("k"), {1: 0.005, 2: 0.01, 3: 0.01, 4: 0.01, 5: 0.01, 6: 0.01})

    def test_cosine_decay_follows_the_curve_and_a_resume_does_not_restart_it(self):
        import math
        cos = {"--lr-decay": "cosine", "--max-steps": "8"}
        self.train("s", **cos)
        want = {k: 1e-2 * min(1.0, k / 2) * 0.5 * (1 + math.cos(math.pi * max(0, k - 1 - 2) / 6))
                for k in range(1, 9)}
        got = self.lrs_logged("s")
        for k in want:
            self.assertAlmostEqual(got[k], want[k], places=7, msg=f"step {k}")
        self.assertTrue(all(got[k] >= got[k + 1] for k in range(2, 8)), "the lr went up again")
        with self.assertRaises(Crash):
            self.train("r", crash_after=5, **{**cos, "--checkpoint-every": "2"})
        self.train("r", **{**cos, "--checkpoint-every": "2"})
        resumed = self.lrs_logged("r")
        self.assertEqual({k: resumed[k] for k in (5, 6, 7, 8)}, {k: got[k] for k in (5, 6, 7, 8)})
        self.assert_same_adapter(self.final_adapter("s"), self.final_adapter("r"))

    def test_linear_decay_ends_near_zero(self):
        self.train("l", **{"--lr-decay": "linear", "--max-steps": "6"})
        got = self.lrs_logged("l")
        self.assertAlmostEqual(got[3], 1e-2, places=9)
        self.assertAlmostEqual(got[6], 1e-2 * 1 / 4, places=9)       # 1 / (total - warmup)

    def test_a_decay_run_cannot_be_resumed_with_another_max_steps_but_a_constant_one_can(self):
        self.train("d", **{"--lr-decay": "linear", "--max-steps": "4"})
        with self.assertRaises(SystemExit) as cm:
            self.train("d", **{"--lr-decay": "linear", "--max-steps": "6"})
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("lr_decay: checkpoint=", self.log_text("d").split("RESUME REFUSED")[-1])
        with self.assertRaises(SystemExit):                               # and not without the decay either
            self.train("d", **{"--max-steps": "6"})

    def test_a_decay_that_ends_inside_the_warmup_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            self.train("x", **{"--lr-decay": "cosine", "--max-steps": "2"})      # warmup is 2
        self.assertEqual(cm.exception.code, 2)

    # ------------------------------------------------------------------ --spec-augment

    @contextlib.contextmanager
    def spy_spec_augment(self):
        import spec_augment
        real = spec_augment.spec_augment
        seen = []

        def spy(features, *a, **k):
            out = real(features, *a, **k)
            seen.append({"in": features.clone(), "out": out.clone(), "kw": dict(k), "args": a})
            return out
        with mock.patch.object(spec_augment, "spec_augment", spy):
            yield seen

    SPEC = {"--spec-augment": None, "--freq-mask-param": "20", "--time-mask-param": "30",
            "--num-freq-masks": "2", "--num-time-masks": "2"}

    def test_spec_augment_is_applied_to_every_training_batch_and_never_to_the_dev_loss(self):
        with self.spy_spec_augment() as seen:
            self.train("a", **self.SPEC, **{"--dev-manifest": os.path.join(self.data, "manifest.jsonl"),
                                           "--dev-loss-every": "2"})
        self.assertEqual(len(seen), 6 * 2)                       # steps x grad_accum; 3 dev evals add none
        self.assertTrue(any((c["out"] == 0).sum() > (c["in"] == 0).sum() for c in seen))
        for c in seen:
            self.assertEqual(c["out"].shape, c["in"].shape)
            self.assertEqual(c["kw"]["valid_frames"].shape, (2,))        # the batch size
            self.assertTrue(bool((c["kw"]["valid_frames"] < 3000).all()))   # 1 s clips in a 30 s window
            self.assertTrue(bool((c["kw"]["valid_frames"] >= 100).all()))

    def test_without_the_flag_it_is_never_called_and_the_batches_carry_no_extra_field(self):
        with self.spy_spec_augment() as seen:
            self.train("o")
        self.assertEqual(seen, [])
        self.assertTrue(self.final_adapter("o"))

    def test_the_masks_are_seeded_from_the_run_seed(self):
        def first_mask(run, seed):
            """Digests of the masked-cell patterns of the first calls (a digest, not the cells: a
            failing assertEqual on millions of indices would spend minutes building its diff)."""
            import hashlib
            with self.spy_spec_augment() as seen:
                self.train(run, **self.SPEC, **{"--seed": str(seed), "--max-steps": "2"})
            self.assertGreaterEqual(len(seen), 2)
            return [hashlib.sha256((c["out"] == 0).numpy().tobytes()).hexdigest() for c in seen[:2]]
        a, b, c = first_mask("a", 0), first_mask("b", 0), first_mask("c", 1)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_spec_augment_changes_the_training_and_resumes_bitwise(self):
        self.train("plain")
        self.train("s", **self.SPEC)
        self.assert_different_adapter(self.final_adapter("plain"), self.final_adapter("s"))
        with self.assertRaises(Crash):
            self.train("r", crash_after=3, **self.SPEC)
        self.train("r", **self.SPEC)
        self.assert_same_adapter(self.final_adapter("s"), self.final_adapter("r"))

    def test_a_resume_with_other_spec_augment_settings_or_without_it_is_refused(self):
        self.train("r", **{**self.SPEC, "--max-steps": "2"})
        for over in ({**self.SPEC, "--freq-mask-param": "10"}, {}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("r", **{**over, "--max-steps": "4"})
            self.assertEqual(cm.exception.code, 3)
            self.assertIn("spec_augment: checkpoint=", self.log_text("r").split("RESUME REFUSED")[-1])

    def test_defaults_when_only_the_switch_is_given_and_mask_options_without_it_are_refused(self):
        with self.spy_spec_augment() as seen:
            self.train("d", **{"--spec-augment": None, "--max-steps": "2"})
        self.assertTrue(seen)
        self.assertIn("spec-augment: freq_mask_param=15 num_freq_masks=2 time_mask_param=50 "
                      "num_time_masks=2", self.log_text("d"))
        with self.assertRaises(SystemExit) as cm:
            self.train("x", **{"--freq-mask-param": "10"})
        self.assertEqual(cm.exception.code, 2)

    def test_a_mask_wider_than_the_input_is_refused_at_start(self):
        with self.assertRaises(SystemExit) as cm:
            self.train("x", **{"--spec-augment": None, "--freq-mask-param": "200"})   # 128 mel bins
        self.assertEqual(cm.exception.code, 2)

    # ------------------------------------------------------------------ CTC norm / warm-up, clipping, early stop

    def ctc_lines(self, run):
        """[(step, loss, ce, ctc)] of the step lines of the run's log (the last process's, per step)."""
        out = {}
        for line in self.steps_logged(run):
            m = re.search(r" step=(\d+)/\d+ loss=(\S+) ce=(\S+) ctc=(\S+) lr=", line)
            if m:
                out[int(m[1])] = (float(m[2]), float(m[3]), float(m[4]))
        return [(s, *out[s]) for s in sorted(out)]

    def head_and_adapter(self, run, step=6):
        ckpt = os.path.join(self.ckpt_root(run), f"ckpt-{step}")
        state = torch.load(os.path.join(ckpt, rt.STATE_FILE), weights_only=False)
        return state.get("ctc_head"), self.adapter_file(os.path.join(ckpt, "adapter"))

    def assert_run_equal(self, a, b, step=6):
        (ha, aa), (hb, ab) = self.head_and_adapter(a, step), self.head_and_adapter(b, step)
        if ha is not None:
            for k in ha:
                self.assertTrue(torch.equal(ha[k], hb[k]), k)
        for k in aa:
            self.assertTrue(torch.equal(aa[k], ab[k]), k)

    def test_ctc_norm_frames_starts_small_resumes_bitwise_and_is_part_of_the_fingerprint(self):
        base = {"--ctc-weight": "0.3"}
        self.train("t", **base)
        self.train("f", **base, **{"--ctc-norm": "frames"})
        self.assertGreater(self.ctc_lines("t")[0][3], 100)           # per character: 1500 frames / ~6 characters
        self.assertLess(self.ctc_lines("f")[0][3], 20)               # per frame: about ln(classes)
        self.assertIn("CTC normalisation: frames", self.log_text("f"))
        with self.assertRaises(Crash):
            self.train("fr", crash_after=3, **base, **{"--ctc-norm": "frames"})
        self.train("fr", **base, **{"--ctc-norm": "frames"})
        self.assert_run_equal("f", "fr")
        with self.assertRaises(SystemExit) as cm:
            self.train("fr", **base, **{"--max-steps": "8"})            # back to the default norm
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("ctc: checkpoint=", self.log_text("fr").split("RESUME REFUSED")[-1])

    def test_ctc_warmup_ramps_the_weight_resumes_inside_the_ramp_bitwise_and_is_fingerprinted(self):
        base = {"--ctc-weight": "0.3", "--ctc-warmup-steps": "4"}
        self.train("w", **base)
        for step, total, ce, ctc in self.ctc_lines("w"):
            w = 0.3 * min(1.0, step / 4)
            self.assertAlmostEqual(total, (1 - w) * ce + w * ctc, delta=2e-3, msg=f"step {step}")
        self.assertIn("CTC weight warm-up: 0 -> 0.3", self.log_text("w"))
        with self.assertRaises(Crash):
            self.train("wr", crash_after=3, **base)                     # last checkpoint: step 2, in the ramp
        self.train("wr", **base)
        self.assert_run_equal("w", "wr")
        for over in ({"--ctc-warmup-steps": "5"}, {"--ctc-warmup-steps": "0"}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("wr", **{"--ctc-weight": "0.3", "--max-steps": "8", **over})
            self.assertEqual(cm.exception.code, 3)

    def test_the_dev_loss_uses_the_full_weight_during_the_ramp(self):
        self.train("d", **{"--ctc-weight": "0.3", "--ctc-warmup-steps": "100", **self.dev()})
        found = re.findall(r"step=\d+ DEV_LOSS dev_loss=(\S+) dev_ce=(\S+) dev_ctc=(\S+)", self.log_text("d"))
        self.assertEqual(len(found), 3)
        for total, ce, ctc in found:        # steps 2, 4, 6 of a 100-step ramp: the train weight is <= 0.02
            self.assertAlmostEqual(float(total), 0.7 * float(ce) + 0.3 * float(ctc), delta=2e-3)

    def test_ctc_norm_and_warmup_without_a_ctc_weight_are_refused(self):
        for over in ({"--ctc-norm": "frames"}, {"--ctc-warmup-steps": "5"}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("x", **over)
            self.assertEqual(cm.exception.code, 2)
        with self.assertRaises(SystemExit) as cm:
            self.train("x", **{"--ctc-weight": "0.1", "--ctc-warmup-steps": "-1"})
        self.assertEqual(cm.exception.code, 2)

    def test_max_grad_norm_clips_logs_the_norm_resumes_bitwise_and_is_fingerprinted(self):
        clip = {"--max-grad-norm": "1e-3"}
        self.train("plain")
        self.assertNotIn("gnorm", self.log_text("plain"))
        self.train("c", **clip)
        lines = [l for l in self.steps_logged("c") if " lr=" in l and "/6 " in l]
        self.assertEqual(len(lines), 6)
        self.assertTrue(all(re.search(r" gnorm=\d+\.\d+ ", l) for l in lines))
        self.assert_different_adapter(self.final_adapter("plain"), self.final_adapter("c"))
        with self.assertRaises(Crash):
            self.train("cr", crash_after=3, **clip)
        self.train("cr", **clip)
        self.assert_same_adapter(self.final_adapter("c"), self.final_adapter("cr"))
        with self.assertRaises(SystemExit) as cm:
            self.train("cr", **{"--max-grad-norm": "2", "--max-steps": "8"})
        self.assertEqual(cm.exception.code, 3)
        self.assertIn("max_grad_norm: checkpoint=", self.log_text("cr").split("RESUME REFUSED")[-1])

    def test_a_non_positive_max_grad_norm_or_stop_step_is_refused(self):
        for over in ({"--max-grad-norm": "0"}, {"--max-grad-norm": "-1"}, {"--stop-at-step": "0"}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("x", **over)
            self.assertEqual(cm.exception.code, 2)

    def test_stop_at_step_stops_early_and_the_same_run_continues_to_the_same_end(self):
        self.train("s")
        self.train("p", **{"--stop-at-step": "3", "--checkpoint-every": "2"})
        self.assertIn("stop_reason=stop_at_step steps_completed=3", self.log_text("p"))
        done = {s: m["reason"] for s, _p, m in rt.CheckpointManager(self.ckpt_root("p")).list_complete()}
        self.assertEqual(done[3], "final")
        self.train("p", **{"--checkpoint-every": "2"})                  # no --stop-at-step: continue
        self.assert_same_adapter(self.final_adapter("s"), self.final_adapter("p"))
        self.assertEqual(self.lrs_logged("p")[6], self.lrs_logged("s")[6])

    def test_the_whole_pilot_recipe_together_resumes_bitwise(self):
        every = {"--ctc-weight": "0.1", "--ctc-norm": "frames", "--ctc-warmup-steps": "4",
                 "--max-grad-norm": "1.0", "--spec-augment": None, "--lr-decay": "cosine",
                 "--weight-decay": "0.05", "--lora-dropout": "0.1", **self.dev()}
        self.train("s", **every)
        with self.assertRaises(Crash):
            self.train("r", crash_after=3, **every)
        self.train("r", **every)
        self.assert_run_equal("s", "r")
        self.assert_same_adapter(self.final_adapter("s"), self.final_adapter("r"))
        # the norm reaches the dev loss too: per frame (about ln(classes) = 4 here), not per character (~800)
        self.assertTrue(all(0 < float(m[1]) < 50 for m in
                            re.finditer(r"DEV_LOSS dev_loss=\S+ dev_ce=\S+ dev_ctc=(\S+)", self.log_text("s"))
                            ) and "dev_ctc" in self.log_text("s"))
        self.assertEqual(self.best_json("s")["metric"], "dev_ce")
        self.assertEqual(self.best_json("s")["step"], self.best_json("r")["step"])
        self.assertTrue(os.path.isfile(os.path.join(self.best_dir("r"), "ctc_head.pt")))

    # ------------------------------------------------------------------ --distill-teacher (#111)

    def teacher_dir(self, seed=11):
        """A random teacher with another decoder depth than the student's 3 layers."""
        cfg = WhisperConfig.from_pretrained(self.base)
        cfg.decoder_layers = 5
        torch.manual_seed(seed)
        path = os.path.join(self.tmp, f"teacher{seed}")
        WhisperForConditionalGeneration(cfg).save_pretrained(path)
        return path

    ARM_A = {"--ctc-weight": "0.1", "--ctc-norm": "frames", "--ctc-warmup-steps": "4", "--max-grad-norm": "1.0",
             "--spec-augment": None, "--lr-decay": "cosine", "--weight-decay": "0.05", "--lora-dropout": "0.1"}

    def test_zero_weight_is_bitwise_arm_a_also_with_a_teacher_named(self):
        self.train("a", **self.ARM_A, **self.dev())
        self.train("z", **self.ARM_A, **self.dev(),
                   **{"--distill-teacher": self.teacher_dir(), "--distill-weight": "0"})
        self.assert_run_equal("a", "z")
        self.assertEqual(self.ctc_lines("a"), self.ctc_lines("z"))
        self.assertEqual(self.dev_series("a"), self.dev_series("z"))
        self.assertNotIn(" kd=", self.log_text("z"))
        self.train("b", **self.ARM_A, **self.dev(),
                   **{"--distill-teacher": self.teacher_dir(), "--distill-weight": "1"})
        self.assert_different_adapter(self.final_adapter("a"), self.final_adapter("b"))     # control

    def test_the_total_is_the_ordinary_loss_plus_the_weighted_term_and_the_dev_loss_has_none(self):
        self.train("b", **self.ARM_A, **self.dev(), **{"--distill-teacher": self.teacher_dir(),
                   "--distill-weight": "0.7", "--distill-temperature": "2"})
        seen = 0
        for line in self.steps_logged("b"):
            m = re.search(r" step=(\d+)/\d+ loss=(\S+) ce=(\S+) ctc=(\S+) kd=(\S+) lr=", line)
            if m:
                step, total, ce, ctc, kd = int(m[1]), *(float(m[i]) for i in range(2, 6))
                w = 0.1 * min(1.0, step / 4)
                self.assertAlmostEqual(total, (1 - w) * ce + w * ctc + 0.7 * kd, delta=2e-3)
                self.assertGreater(kd, 0)
                seen += 1
        self.assertEqual(seen, 6)
        self.assertNotIn("dev_kd", self.log_text("b"))
        self.assertEqual(self.best_json("b")["metric"], "dev_ce")

    def test_a_distillation_run_resumes_bitwise_and_other_settings_are_refused(self):
        kd = {"--distill-teacher": self.teacher_dir(), "--distill-weight": "1", "--distill-temperature": "2"}
        self.train("s", **self.ARM_A, **self.dev(), **kd)
        with self.assertRaises(Crash):
            self.train("r", crash_after=3, **self.ARM_A, **self.dev(), **kd)
        self.train("r", **self.ARM_A, **self.dev(), **kd)
        self.assert_run_equal("s", "r")
        self.assertEqual(self.best_json("s")["step"], self.best_json("r")["step"])
        for over in ({"--distill-weight": "0.5"}, {"--distill-temperature": "1"}, {"--distill-weight": "0"},
                     {"--distill-teacher": self.teacher_dir(12)}, {"--distill-teacher-input": "augmented"}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("r", **self.ARM_A, **self.dev(), **{**kd, **over})
            self.assertEqual(cm.exception.code, 3)
            self.assertIn("distill: checkpoint=", self.log_text("r").split("RESUME REFUSED")[-1])
        # the checkpoint and the exported adapter hold nothing of the teacher
        state = torch.load(os.path.join(self.ckpt_root("s"), "ckpt-6", rt.STATE_FILE), weights_only=False)
        self.assertFalse([k for k in state if "teacher" in k or "distill" in k])
        self.assertFalse([k for k in self.adapter("s") if "lora_" not in k])

    def test_the_teacher_hears_the_clean_batch_unless_told_otherwise(self):
        import distill
        real = distill.teacher_logits

        def heard(run, choice):
            seen = []

            def spy(teacher, features, dec_in):
                seen.append(features.clone())
                return real(teacher, features, dec_in)
            with mock.patch.object(distill, "teacher_logits", spy), self.spy_spec_augment() as spec:
                self.train(run, **self.SPEC, **{"--distill-teacher": self.teacher_dir(), "--distill-weight": "1",
                                               "--max-steps": "2", "--distill-teacher-input": choice})
            return seen, spec
        for choice, key in (("clean", "in"), ("augmented", "out")):
            seen, spec = heard(choice, choice)
            self.assertEqual(len(seen), 4)
            for got, s in zip(seen, spec):
                self.assertFalse(torch.equal(s["in"], s["out"]))
                self.assertTrue(torch.equal(got, s[key]))

    def test_bad_distillation_options_are_refused_at_start(self):
        for over in ({"--distill-weight": "1"}, {"--distill-weight": "-1"}, {"--distill-temperature": "0"},
                     {"--distill-teacher": os.path.join(self.tmp, "nowhere")}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("x", **over)
            self.assertEqual(cm.exception.code, 2)

    # ------------------------------------------------------------------ --init-adapter, --keep-adapters-every (#548)

    def source_run(self, run="src", **over):
        """A finished run with the CTC loss: ckpt-6 (final), best-dev and final/ of it can be a start."""
        self.train(run, **{**self.ARM_A, **self.dev(), **over})
        return os.path.join(self.ckpt_root(run), "ckpt-6", "adapter")

    def restart(self, folder, **over):
        return {**self.ARM_A, **self.dev(), "--init-adapter": folder, "--seed": "1", **over}

    def fingerprint(self, run, step):
        with open(os.path.join(self.ckpt_root(run), f"ckpt-{step}", rt.META_FILE), encoding="utf-8") as f:
            return json.load(f)["fingerprint"]

    def assert_init_refused(self, run, want, **over):
        with self.assertRaises(SystemExit) as cm:
            self.train(run, **over)
        self.assertEqual(cm.exception.code, 3)
        said = self.log_text(run).split("INIT ADAPTER REFUSED")
        self.assertEqual(len(said), 2, "not refused as a start")
        self.assertIn(want, said[1])
        self.assertEqual(rt.CheckpointManager(self.ckpt_root(run)).list_complete(), [])      # nothing was trained

    def test_a_start_from_an_adapter_is_the_source_model_until_the_first_step_changes_it(self):
        start = self.source_run()
        # a learning rate of 0 changes nothing, so the dev pass after one step is that of the start
        still = {"--lr": "0", "--stop-at-step": "1", "--seed": "0"}
        self.train("still", **self.restart(start, **still))
        self.train("new", **{k: v for k, v in self.restart(start, **still).items() if k != "--init-adapter"})
        (h, a), (h1, a1) = self.head_and_adapter("src", 6), self.head_and_adapter("still", 1)
        for old, new in ((h, h1), (a, a1)):
            self.assertEqual(old.keys(), new.keys())
            self.assertTrue(all(torch.equal(old[k], new[k]) for k in old))
        final = {run: re.search(r"FINAL_DEV_LOSS (.*)", self.log_text(run))[1] for run in ("src", "still", "new")}
        self.assertEqual(final["src"], final["still"])
        self.assertNotEqual(final["src"], final["new"])           # control: the figures can tell two models apart

    def test_every_kind_of_folder_gives_its_own_weights_and_head(self):
        self.source_run(**{"--keep-adapters-every": "3"})
        root = self.ckpt_root("src")
        for i, name in enumerate(("best-dev", "adapter-3")):
            with self.subTest(name):
                self.train(f"w{i}", **self.restart(os.path.join(root, name), **{"--lr": "0", "--stop-at-step": "1"}))
                head, adapter = self.head_and_adapter(f"w{i}", 1)
                want = self.adapter_file(os.path.join(root, name))
                self.assertTrue(all(torch.equal(want[k], adapter[k]) for k in want))
                want = torch.load(os.path.join(root, name, "ctc_head.pt"), weights_only=True)
                self.assertTrue(all(torch.equal(want[k], head[k]) for k in want))

    def test_the_restart_is_a_new_run_and_resumes_bitwise(self):
        start = self.source_run()
        self.train("s", **self.restart(start))
        with self.assertRaises(Crash):
            self.train("r", crash_after=3, **self.restart(start))
        self.train("r", **self.restart(start))
        self.assert_run_equal("s", "r")
        self.assert_same_adapter(self.final_adapter("s"), self.final_adapter("r"))
        self.assertEqual(self.best_json("s")["value"], self.best_json("r")["value"])
        lrs = {run: re.findall(r" step=(\d+/\d+) loss=.* lr=(\S+) ", self.log_text(run)) for run in ("s", "src")}
        self.assertEqual(lrs["s"], lrs["src"])                    # one whole curve of its own, from its first step
        self.assertEqual(len(lrs["s"]), 6)
        self.assertRegex(self.log_text("s"), r" step=1/6 .* epoch=0 batch_in_epoch=2 ")
        states = [torch.load(os.path.join(self.ckpt_root(run), "ckpt-6", rt.STATE_FILE), weights_only=False)
                  for run in ("src", "s")]
        for state in states:            # the optimizer of the source is not carried on: 6 steps, not 12
            self.assertEqual({int(p["step"]) for p in state["optimizer"]["state"].values()}, {6})
        fp = self.fingerprint("s", 6)["init_adapter"]
        self.assertEqual(fp["adapter_sha256"], rt.file_sha256(os.path.join(start, "adapter_model.safetensors")))
        self.assertRegex(fp["ctc_head_sha256"], r"^[0-9a-f]{64}$")

    def test_the_seed_of_the_restart_gives_it_another_order(self):
        start = self.source_run()
        self.train("a", **self.restart(start, **{"--seed": "0"}))
        self.train("b", **self.restart(start, **{"--seed": "1"}))
        self.assert_different_adapter(self.final_adapter("a"), self.final_adapter("b"))

    def test_an_adapter_of_another_kind_is_refused(self):
        start = self.source_run()
        self.assert_init_refused("r", "lora_r: adapter=4 this run=8", **self.restart(start, **{"--lora-r": "8"}))
        self.assert_init_refused("a", "lora_alpha: adapter=8 this run=16",
                                 **self.restart(start, **{"--lora-alpha": "16"}))
        for i, (change, want) in enumerate((({"target_modules": ["q_proj", "v_proj"]}, "target_modules: adapter="),
                                            ({"use_rslora": True}, "use_rslora: adapter=True"),
                                            ({"rank_pattern": {"fc1": 8}}, "rank_pattern: adapter="))):
            with self.subTest(want):
                other = os.path.join(self.tmp, f"other{i}")
                shutil.copytree(start, other)
                path = os.path.join(other, "adapter_config.json")
                with open(path, encoding="utf-8") as f:
                    cfg = json.load(f)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({**cfg, **change}, f)
                self.assert_init_refused(f"t{i}", want, **self.restart(other))

    def test_a_base_model_of_another_shape_is_refused(self):
        start = self.source_run()
        cfg = WhisperConfig.from_pretrained(self.base)
        cfg.decoder_layers = 2
        shallow = os.path.join(self.tmp, "shallow")
        WhisperForConditionalGeneration(cfg).save_pretrained(shallow)
        self.processor.save_pretrained(shallow)
        self.assert_init_refused("b", "base model of another shape", **self.restart(start, **{"--base-model": shallow}))
        alone = os.path.join(self.tmp, "alone")         # without a checkpoint beside it the tensors themselves say it
        shutil.copytree(start, alone)
        self.assert_init_refused("c", "does not fit a base model of this shape",
                                 **self.restart(alone, **{"--base-model": shallow}))

    def edit_metas(self, run, change):
        """`change(meta)` on every checkpoint of `run`."""
        for _step, folder, meta in rt.CheckpointManager(self.ckpt_root(run)).list_complete():
            change(meta)
            with open(os.path.join(folder, rt.META_FILE), "w", encoding="utf-8") as f:
                json.dump(meta, f)

    def another_base(self, name="other-base"):
        """A base model of the same shape with other weights."""
        torch.manual_seed(8)
        folder = os.path.join(self.tmp, name)
        WhisperForConditionalGeneration(WhisperConfig.from_pretrained(self.base)).save_pretrained(folder)
        self.processor.save_pretrained(folder)
        return folder

    def test_another_base_model_of_the_same_shape_is_refused_by_its_weights(self):
        start = self.source_run()
        other = self.another_base()
        self.assert_init_refused("o", "was trained on other base weights", **self.restart(start, **{"--base-model": other}))
        self.assert_init_refused("b", "was trained on other base weights",      # best-dev: the record is beside it
                                 **self.restart(self.best_dir("src"), **{"--base-model": other}))
        moved = os.path.join(self.tmp, "moved")             # control: the same weights in another place are the same
        shutil.copytree(self.base, moved)
        self.train("m", **self.restart(start, **{"--base-model": moved, "--stop-at-step": "1"}))
        self.assertNotIn("only the NAME of the base model", self.log_text("m"))

    def test_the_same_name_with_other_weights_is_refused(self):
        start = self.source_run()
        other = self.another_base()
        shutil.rmtree(self.base)
        os.rename(other, self.base)
        self.assert_init_refused("o", "was trained on other base weights", **self.restart(start))

    def test_an_older_adapter_without_the_record_is_judged_by_the_name_and_the_log_says_so(self):
        start = self.source_run()
        self.edit_metas("src", lambda meta: meta["args"].pop("base_model_sha256"))
        self.assert_init_refused("o", "was trained on the base model",
                                 **self.restart(start, **{"--base-model": self.another_base()}))
        self.train("n", **self.restart(start, **{"--stop-at-step": "1"}))
        self.assertIn("WARNING: only the NAME of the base model was compared", self.log_text("n"))

    def test_the_digest_of_the_base_is_recorded_and_an_older_checkpoint_still_resumes(self):
        self.train("r", **{"--stop-at-step": "2"})
        want = rt.file_sha256(os.path.join(self.base, "model.safetensors"))
        with open(os.path.join(self.ckpt_root("r"), "ckpt-2", rt.META_FILE), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["args"]["base_model_sha256"], want)
        self.edit_metas("r", lambda meta: meta["args"].pop("base_model_sha256"))
        self.train("r")
        self.assertIn("RESUMED from", self.log_text("r"))

    def test_a_missing_ctc_head_is_refused_only_while_the_ctc_loss_is_on(self):
        self.source_run()
        self.assert_init_refused("h", "there is no CTC head", **self.restart(self.final_adapter("src")))
        self.train("n", **{"--init-adapter": self.final_adapter("src"), "--seed": "1", "--max-steps": "4"})
        self.assertIsNone(self.fingerprint("n", 4)["init_adapter"]["ctc_head_sha256"])

    def test_a_head_that_spells_other_characters_is_refused(self):
        start = self.source_run()
        with open(os.path.join(self.data, "manifest.jsonl"), encoding="utf-8") as f:
            text = f.read()
        for run, new, want in (("size", "請打開檔案夾", "has another size"),       # one character more
                               ("same", "請打開檔柜", "spells other characters")):       # as many, another one
            with self.subTest(run):
                other = os.path.join(self.data, f"{run}.jsonl")
                with open(other, "w", encoding="utf-8") as f:
                    f.write(text.replace("請打開檔案", new))
                self.assert_init_refused(run, want, **self.restart(start, **{"--manifests": other}))
        alone = os.path.join(self.tmp, "alone")             # nothing beside it says which characters
        shutil.copytree(self.best_dir("src"), alone)
        self.assert_init_refused("alone", "is not known", **self.restart(alone))

    def test_checkpoints_of_different_runs_beside_the_adapter_are_refused(self):
        self.source_run()
        with open(os.path.join(self.ckpt_root("src"), "ckpt-4", rt.META_FILE), encoding="utf-8") as f:
            meta = json.load(f)
        meta["fingerprint"]["ctc"]["charset_sha256"] = "0" * 64
        with open(os.path.join(self.ckpt_root("src"), "ckpt-4", rt.META_FILE), "w", encoding="utf-8") as f:
            json.dump(meta, f)
        self.assert_init_refused("m", "of different runs", **self.restart(self.best_dir("src")))

    def test_a_checkpoint_of_another_start_is_not_continued(self):
        start = self.source_run()
        self.train("new", **{**self.ARM_A, **self.dev(), "--stop-at-step": "2"})
        self.train("old", **self.restart(start, **{"--seed": "0", "--stop-at-step": "2"}))
        same = self.restart(start, **{"--seed": "0"})
        for run, over in (("new", same),                                                     # began from a new LoRA
                          ("old", {k: v for k, v in same.items() if k != "--init-adapter"}),
                          ("old", {**same, "--init-adapter": os.path.join(self.ckpt_root("src"), "ckpt-4", "adapter")})):
            with self.subTest(run), self.assertRaises(SystemExit) as cm:
                self.train(run, **over)
            self.assertEqual(cm.exception.code, 3)
            self.assertIn("init_adapter: checkpoint=", self.log_text(run).split("RESUME REFUSED")[-1])
        self.train("old", **same)                            # control: the same start goes on
        self.assertIn("RESUMED from", self.log_text("old"))

    def test_a_folder_without_an_adapter_and_a_bad_interval_are_refused_at_start(self):
        for over, want in (({"--init-adapter": os.path.join(self.tmp, "nowhere")}, "--init-adapter: no adapter_config"),
                           ({"--init-adapter": self.data}, "--init-adapter: no adapter_config"),
                           ({"--keep-adapters-every": "0"}, "--keep-adapters-every must be at least 1")):
            said = io.StringIO()
            with self.subTest(over), contextlib.redirect_stderr(said), self.assertRaises(SystemExit) as cm:
                self.train("x", **over)
            self.assertEqual(cm.exception.code, 2)
            self.assertIn(want, said.getvalue())

    def test_without_the_options_nothing_of_them_runs_and_the_fingerprint_has_the_old_keys(self):
        import init_adapter
        never = mock.Mock(side_effect=AssertionError("called without the option"))
        with mock.patch.object(init_adapter, "load_adapter", never), \
                mock.patch.object(init_adapter, "load_head", never), mock.patch.object(rt, "write_folder", never):
            self.source_run("o")
        self.assertEqual(set(self.fingerprint("o", 6)), {
            *rt.COMPAT_KEYS, "arch", "data_sha256", "hotwords_sha256", "terms_sha256", "weight_decay",
            "max_grad_norm", "lr_decay", "spec_augment", "ctc"})
        self.assertFalse([n for n in os.listdir(self.ckpt_root("o")) if n.startswith("adapter-")])

    def test_kept_adapters_are_those_of_their_steps_and_are_not_pruned(self):
        over = {**self.ARM_A, "--keep-adapters-every": "2", "--keep-checkpoints": "1"}
        self.train("k", **over)
        root = self.ckpt_root("k")
        self.assertEqual(sorted(os.listdir(root)),
                         ["adapter-2", "adapter-4", "adapter-6", "ckpt-4", "ckpt-6", "progress.json"])
        for step in (4, 6):
            self.assert_same_adapter(os.path.join(root, f"adapter-{step}"), os.path.join(root, f"ckpt-{step}", "adapter"))
        self.assertNotIn(rt.STATE_FILE, os.listdir(os.path.join(root, "adapter-2")))
        with self.assertRaises(Crash):
            self.train("r", crash_after=5, **{**over, "--checkpoint-every": "3"})      # goes back from 5 to 3: step 4 again
        self.train("r", **{**over, "--checkpoint-every": "3"})
        for step in (2, 4, 6):
            self.assert_same_adapter(os.path.join(root, f"adapter-{step}"),
                                     os.path.join(self.ckpt_root("r"), f"adapter-{step}"))
        self.assertEqual(self.log_text("r").count("adapter-4\n"), 2)

    def test_a_kept_adapter_that_cannot_be_written_does_not_stop_the_run(self):
        real, seen = rt._fsync_tree, []

        def full(path):
            if os.path.basename(path) == "adapter-2.tmp":
                seen.append(path)
                raise OSError(28, "No space left on device")
            return real(path)
        with mock.patch.object(rt, "_fsync_tree", full):
            self.train("f", **{"--keep-adapters-every": "2"})
        self.assertEqual(len(seen), 1)
        self.assertIn("WARNING: keeping the adapter of step 2 FAILED", self.log_text("f"))
        self.assertEqual([n for n in sorted(os.listdir(self.ckpt_root("f"))) if n.startswith("adapter-")],
                         ["adapter-4", "adapter-6"])

    def test_tiny_model_is_not_turbo_shaped(self):
        # the smoke model must differ from both turbo (4 decoder layers) and Breeze (80 mel)
        cfg = WhisperConfig.from_pretrained(self.base)
        self.assertEqual((cfg.decoder_layers, cfg.num_mel_bins), (3, 128))

    # ------------------------------------------------------------------ --noise-pool (#177 r7)

    def noise_pool(self):
        d = os.path.join(self.tmp, "pool")
        os.makedirs(os.path.join(d, "wav"), exist_ok=True)
        rng = np.random.RandomState(5)
        with open(os.path.join(d, "manifest.jsonl"), "w", encoding="utf-8") as f:
            for i in range(3):
                sf.write(os.path.join(d, "wav", f"n{i}.wav"), (rng.randn(12000) * 0.2).astype("float32"), 16000)
                f.write(json.dumps({"file": f"wav/n{i}.wav", "sha256": f"n{i}", "dur_s": 0.75}) + "\n")
        return os.path.join(d, "manifest.jsonl")

    def add_empty_rows(self, n=2):
        """Append non-speech rows (empty text) to the test manifest, as build_train_mix_r7.py does."""
        rng = np.random.RandomState(9)
        with open(os.path.join(self.data, "manifest.jsonl"), "a", encoding="utf-8") as f:
            for i in range(n):
                sf.write(os.path.join(self.data, f"ns{i}.wav"), (rng.randn(16000) * 0.01).astype("float32"), 16000)
                f.write(json.dumps({"audio": f"ns{i}.wav", "text": "", "duration": 1.0}) + "\n")

    @contextlib.contextmanager
    def spy_noise(self):
        import noise_mix
        real = noise_mix.NoiseMixer.__call__
        seen = []

        def spy(mixer, audio, key, epoch, text):
            out = real(mixer, audio, key, epoch, text)
            seen.append({"key": key, "epoch": epoch, "text": text, "changed": out is not audio
                         and not np.array_equal(out, audio)})
            return out
        with mock.patch.object(noise_mix.NoiseMixer, "__call__", spy):
            yield seen

    def test_noise_mixes_training_rows_only_never_empty_rows_and_never_the_dev_set(self):
        self.add_empty_rows()
        pool = self.noise_pool()
        with self.spy_noise() as seen:
            self.train("n", **{"--noise-pool": pool, "--noise-prob": "1.0", "--max-steps": "6",
                               "--dev-manifest": os.path.join(self.data, "manifest.jsonl"),
                               "--dev-loss-every": "3"})
        self.assertEqual(len(seen), 6 * 2 * 2)          # steps x grad_accum x batch: dev rows never come here
        self.assertTrue(any(c["text"] == "" for c in seen))
        for c in seen:
            self.assertEqual(c["changed"], c["text"] != "", c)
        self.assertEqual({c["epoch"] for c in seen}, {0, 1, 2})          # 10 rows, 5 batches per pass
        self.assertIn("noise mixing: pool", self.log_text("n"))
        self.assertIn("2 empty-text rows are never mixed", self.log_text("n"))

    def test_the_users_copies_of_one_clip_get_noise_of_their_own(self):
        with open(os.path.join(self.data, "manifest.jsonl"), encoding="utf-8") as f:
            first = f.readline()
        with open(os.path.join(self.data, "manifest.jsonl"), "a", encoding="utf-8") as f:
            f.write(first)
        with self.spy_noise() as seen:
            self.train("c", **{"--noise-pool": self.noise_pool(), "--max-steps": "2"})
        keys = [c["key"] for c in seen]
        self.assertEqual(len(keys), len(set((k, c["epoch"]) for k, c in zip(keys, seen))))
        self.assertTrue(all("|" in k for k in keys))

    def test_noise_changes_the_training_resumes_bitwise_and_is_fingerprinted(self):
        pool = self.noise_pool()
        self.train("plain")
        self.train("n", **{"--noise-pool": pool})
        self.assert_different_adapter(self.final_adapter("plain"), self.final_adapter("n"))
        with self.assertRaises(Crash):
            self.train("r", crash_after=3, **{"--noise-pool": pool})
        self.train("r", **{"--noise-pool": pool})
        self.assert_same_adapter(self.final_adapter("n"), self.final_adapter("r"))
        self.train("f", **{"--noise-pool": pool, "--max-steps": "2"})
        for over in ({"--noise-pool": pool, "--noise-prob": "0.25"}, {}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("f", **{**over, "--max-steps": "4"})
            self.assertEqual(cm.exception.code, 3)
            self.assertIn("noise: checkpoint=", self.log_text("f").split("RESUME REFUSED")[-1])

    def test_without_the_flag_nothing_is_mixed_and_nothing_is_logged(self):
        with self.spy_noise() as seen:
            self.train("o", **{"--max-steps": "2"})
        self.assertEqual(seen, [])
        self.assertNotIn("noise mixing", self.log_text("o"))
        state = os.path.join(self.ckpt_root("o"), "ckpt-2", rt.META_FILE)
        with open(state, encoding="utf-8") as f:
            self.assertNotIn("noise", json.load(f)["fingerprint"])

    def test_bad_noise_options_are_refused_at_start(self):
        pool = self.noise_pool()
        for over in ({"--noise-prob": "0.3"}, {"--noise-snr-max": "20"},
                     {"--noise-pool": os.path.join(self.tmp, "nowhere.jsonl")},
                     {"--noise-pool": pool, "--noise-prob": "0"},
                     {"--noise-pool": pool, "--noise-snr-min": "20", "--noise-snr-max": "10"}):
            with self.subTest(over), self.assertRaises(SystemExit) as cm:
                self.train("x", **over)
            self.assertEqual(cm.exception.code, 2)

    def test_a_previous_text_prompt_never_comes_from_an_empty_row(self):
        rows = [{"audio": f"{i}.wav", "text": "" if i % 2 else f"句{i}"} for i in range(40)]
        for i in range(0, 40, 2):
            j = self.t.pick_prev_index(i, rows, 0)
            self.assertNotEqual(rows[j]["text"], "")
            self.assertNotEqual(j, i)
        # the r7 gate: on the real tokenizer every empty row is prefix + end, and no prompt is empty
        import verify_nonspeech_r7 as v
        ds_rows = [dict(r, _audio_root="/", duration=1.5) for r in rows]
        ds = self.t.WhisperASRDataset(ds_rows, self.processor, timestamp_fraction=0.5, label_seed=0,
                                      prompt_fraction=0.5, term_vocab=["甲乙", "丙丁"], live_text="甲乙")
        out = v.check(ds, self.processor.tokenizer, 20)
        self.assertEqual(out["empty"], 20)
        self.assertGreater(out["empty_timestamp"], 0)
        self.assertGreater(out["empty_notimestamps"], 0)
        with self.assertRaises(SystemExit):
            v.check(ds, self.processor.tokenizer, 19)
        speech_only = [r for r in rows if r["text"]]
        mixed = [self.t.pick_prev_index(i, speech_only, 0) for i in range(len(speech_only))]
        again = [self.t.pick_prev_index(i, speech_only, 0) for i in range(len(speech_only))]
        self.assertEqual(mixed, again)


if __name__ == "__main__":
    unittest.main()
