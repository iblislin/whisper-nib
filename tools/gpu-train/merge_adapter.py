#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Merge a LoRA adapter into its Whisper base model and save plain Hugging Face weights.

merge_and_convert.sh's merge step. The exported model must be the plain Whisper architecture
whatever the training did: a CTC auxiliary head (#91, ctc_aux.py) is never part of it, so whisper.cpp
and CTranslate2 need no change. The head is not in the adapter, but this step does not rely on that:
any `ctc_head.*` tensor is dropped and the saved key set must equal the base model's, else the merge
stops with an error before anything is converted.

    python3 merge_adapter.py [--best-dev] <adapter_dir> <merged_hf_dir> [base_model]

With `--best-dev`, <adapter_dir> is the run's `--checkpoint-dir` and the adapter merged is its
`best-dev/` (the lowest dev loss, written by `train_lora_r32.py --keep-best-dev`), not a final adapter;
a checkpoint directory without one is an error, never a silent fallback to another adapter.
"""
import json
import os
import sys

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import best_dev as best_dev_module   # noqa: E402
import ctc_aux                       # noqa: E402

DEFAULT_BASE = "openai/whisper-large-v3-turbo"


def resolve_adapter_dir(path, best_dev=False):
    """`path` itself, or with `best_dev` the `best-dev/` directory of the checkpoint directory `path`."""
    if not best_dev:
        return path
    adapter = os.path.join(path, best_dev_module.DIR_NAME)
    if not os.path.isfile(os.path.join(adapter, "adapter_config.json")):
        raise FileNotFoundError(f"--best-dev: no {os.path.basename(adapter)}/adapter_config.json in {path} "
                                "(train with --keep-best-dev and a --dev-manifest)")
    return adapter


def merge_adapter(adapter_dir, merged_dir, base_model, *, dtype=torch.float16, save_processor=True,
                  best_dev=False):
    from peft import PeftModel
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    adapter_dir = resolve_adapter_dir(adapter_dir, best_dev=best_dev)

    base = WhisperForConditionalGeneration.from_pretrained(base_model, torch_dtype=dtype)
    reference_keys = set(base.state_dict())
    model = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload()
    full = model.state_dict()
    state = ctc_aux.strip_ctc_head(full)
    ctc_aux.assert_plain_whisper_keys(state, reference_keys)
    # state_dict= only when something was dropped, so the usual merge saves exactly as before
    model.save_pretrained(merged_dir, **({} if len(state) == len(full) else {"state_dict": state}))
    if save_processor:
        processor = WhisperProcessor.from_pretrained(base_model, language="zh", task="transcribe")
        processor.save_pretrained(merged_dir)
    return sorted(state)


def main(argv):
    args = list(argv[1:])
    use_best = "--best-dev" in args
    if use_best:
        args.remove("--best-dev")
    if len(args) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    base_model = args[2] if len(args) == 3 else DEFAULT_BASE
    if use_best:
        with open(os.path.join(resolve_adapter_dir(args[0], best_dev=True), best_dev_module.FILE_NAME),
                  encoding="utf-8") as f:
            best = json.load(f)
        print(f"merging best-dev: step {best.get('step')}, {best.get('metric')} {best.get('value')}")
    keys = merge_adapter(args[0], args[1], base_model, best_dev=use_best)
    print(f"merge done -> {args[1]} ({len(keys)} tensors, plain Whisper keys)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
