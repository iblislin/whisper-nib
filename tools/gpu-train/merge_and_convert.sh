#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Merge a LoRA adapter checkpoint into openai/whisper-large-v3-turbo, save
# plain HF weights, then convert to a CTranslate2 (fp16) directory that
# faster-whisper can load directly.
#
# Usage (run INSIDE the breeze-train:cu124 container):
#   bash merge_and_convert.sh <adapter_dir> <merged_hf_dir> <ct2_out_dir> [base_model]
#
# adapter_dir   : e.g. /work/models/smoke-50/final  (peft adapter, saved by train_lora.py)
# merged_hf_dir : where to write the merged full-precision HF model
# ct2_out_dir   : where to write the CT2 model (this is what faster-whisper loads)
# base_model    : defaults to openai/whisper-large-v3-turbo
set -euo pipefail

ADAPTER_DIR="${1:?adapter_dir required}"
MERGED_DIR="${2:?merged_hf_dir required}"
CT2_DIR="${3:?ct2_out_dir required}"
BASE_MODEL="${4:-openai/whisper-large-v3-turbo}"

echo "== merging adapter $ADAPTER_DIR onto $BASE_MODEL -> $MERGED_DIR =="
python3 - "$ADAPTER_DIR" "$MERGED_DIR" "$BASE_MODEL" <<'PYEOF'
import sys
import torch
from transformers import WhisperForConditionalGeneration, WhisperProcessor
from peft import PeftModel

adapter_dir, merged_dir, base_model = sys.argv[1], sys.argv[2], sys.argv[3]

base = WhisperForConditionalGeneration.from_pretrained(base_model, torch_dtype=torch.float16)
model = PeftModel.from_pretrained(base, adapter_dir)
model = model.merge_and_unload()
model.save_pretrained(merged_dir)

processor = WhisperProcessor.from_pretrained(base_model, language="zh", task="transcribe")
processor.save_pretrained(merged_dir)
print("merge done ->", merged_dir)
PYEOF

echo "== converting $MERGED_DIR -> CT2 fp16 $CT2_DIR =="
ct2-transformers-converter \
    --model "$MERGED_DIR" \
    --output_dir "$CT2_DIR" \
    --quantization float16 \
    --copy_files tokenizer.json preprocessor_config.json \
    --force

echo "== verifying CT2 model loads with faster-whisper =="
python3 - "$CT2_DIR" <<'PYEOF'
import sys
from faster_whisper import WhisperModel

ct2_dir = sys.argv[1]
model = WhisperModel(ct2_dir, device="cuda", compute_type="float16")
print("CT2 model loaded OK from", ct2_dir)
PYEOF

echo "== DONE: $CT2_DIR is ready for faster-whisper =="
