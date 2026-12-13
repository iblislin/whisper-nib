#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests of the export side of the CTC auxiliary loss (#91): the merged model of a run trained
with a CTC head has exactly the key set of the original Whisper model, and a head that did end up on
the model is dropped (or the merge refuses). The CTranslate2 conversion and decode of such a model is
in test_train_main_cpu.py (it needs the tokenizer).

Run: python -m unittest -v test_ctc_export        # from tools/gpu-train; see README.md
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import torch
from safetensors.torch import load_file

import ctc_aux
import merge_adapter
import test_resumable_train as trt


def saved_keys(model_dir):
    return set(load_file(os.path.join(model_dir, "model.safetensors")))


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ctc-export-")
        cls.base = trt.make_base(cls.tmp)
        trt.run_leg(cls.base, os.path.join(cls.tmp, "ckpt"), max_steps=4, checkpoint_every=2,
                    ctc_weight=0.3)
        cls.adapter = os.path.join(cls.tmp, "ckpt", "ckpt-4", "adapter")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def merge(self, name):
        out = os.path.join(self.tmp, name)
        merge_adapter.merge_adapter(self.adapter, out, self.base, dtype=torch.float32,
                                    save_processor=False)
        return out

    def test_merged_model_of_a_ctc_run_has_the_original_keys_and_no_head(self):
        keys = saved_keys(self.merge("merged"))
        self.assertEqual(keys, saved_keys(self.base))
        self.assertFalse([k for k in keys if "ctc" in k or "lora" in k])

    def attach_head(self, result):
        result.ctc_head = torch.nn.Linear(16, 7)        # a trainer that left the head on the model
        return result

    def test_a_head_left_on_the_merged_model_is_not_exported(self):
        from peft.tuners.lora import LoraModel
        real = LoraModel.merge_and_unload

        def merge_and_unload(this, *a, **k):
            return self.attach_head(real(this, *a, **k))

        with mock.patch.object(LoraModel, "merge_and_unload", merge_and_unload):
            out = self.merge("with-head")
        keys = saved_keys(out)
        self.assertEqual(keys, saved_keys(self.base))
        self.assertFalse([k for k in keys if "ctc" in k])

    def test_the_merge_refuses_when_the_key_set_is_not_the_plain_one(self):
        # even a head under another name, or a missing tensor, must stop the export
        with self.assertRaises(ValueError):
            ctc_aux.assert_plain_whisper_keys({"a": 1, "other_head.weight": 2}, {"a"})
        with self.assertRaises(ValueError):
            ctc_aux.assert_plain_whisper_keys({"a": 1}, {"a", "b"})
        ctc_aux.assert_plain_whisper_keys({"a": 1, "b": 2}, {"a", "b"})

    def test_strip_ctc_head_drops_only_the_head(self):
        sd = {"model.encoder.layers.0.fc1.weight": 1, "ctc_head.weight": 2, "ctc_head.bias": 3}
        self.assertEqual(ctc_aux.strip_ctc_head(sd), {"model.encoder.layers.0.fc1.weight": 1})


if __name__ == "__main__":
    unittest.main()
