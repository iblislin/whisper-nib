#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Merge a LoRA adapter into its Whisper base model and save plain Hugging Face weights.

merge_and_convert.sh's merge step. The exported model must be the plain Whisper architecture
whatever the training did: a CTC auxiliary head (#91, ctc_aux.py) is never part of it, so whisper.cpp
and CTranslate2 need no change. The head is not in the adapter, but this step does not rely on that:
any `ctc_head.*` tensor is dropped and the saved key set must equal the base model's, else the merge
stops with an error before anything is converted.

    python3 merge_adapter.py <adapter_dir> <merged_hf_dir> [base_model]
"""
import os
import sys

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctc_aux   # noqa: E402

DEFAULT_BASE = "openai/whisper-large-v3-turbo"


def merge_adapter(adapter_dir, merged_dir, base_model, *, dtype=torch.float16, save_processor=True):
    from peft import PeftModel
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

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
    if len(argv) not in (3, 4):
        print(__doc__, file=sys.stderr)
        return 2
    base_model = argv[3] if len(argv) == 4 else DEFAULT_BASE
    keys = merge_adapter(argv[1], argv[2], base_model)
    print(f"merge done -> {argv[2]} ({len(keys)} tensors, plain Whisper keys)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
