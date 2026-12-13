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
import json
import os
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

    def test_tiny_model_is_not_turbo_shaped(self):
        # the smoke model must differ from both turbo (4 decoder layers) and Breeze (80 mel)
        cfg = WhisperConfig.from_pretrained(self.base)
        self.assertEqual((cfg.decoder_layers, cfg.num_mel_bins), (3, 128))


if __name__ == "__main__":
    unittest.main()
