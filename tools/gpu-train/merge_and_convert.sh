#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Merge a LoRA adapter checkpoint into openai/whisper-large-v3-turbo, save
# plain HF weights, then convert to a CTranslate2 (fp16) directory that
# faster-whisper can load directly.
#
# Usage (run INSIDE the breeze-train:cu124 container):
#   bash merge_and_convert.sh [--best-dev] <adapter_dir> <merged_hf_dir> <ct2_out_dir> [base_model]
#
# --best-dev    : optional; <adapter_dir> is then the run's --checkpoint-dir and its best-dev/ adapter
#                 (lowest dev loss, train_lora_r32.py --keep-best-dev) is merged. Default: off.
# adapter_dir   : e.g. /work/models/smoke-50/final  (peft adapter, saved by train_lora.py)
# merged_hf_dir : where to write the merged full-precision HF model
# ct2_out_dir   : where to write the CT2 model (this is what faster-whisper loads)
# base_model    : defaults to openai/whisper-large-v3-turbo
set -euo pipefail

BEST_DEV=()
if [ "${1:-}" = "--best-dev" ]; then
    BEST_DEV=(--best-dev)
    shift
fi
ADAPTER_DIR="${1:?adapter_dir required}"
MERGED_DIR="${2:?merged_hf_dir required}"
CT2_DIR="${3:?ct2_out_dir required}"
BASE_MODEL="${4:-openai/whisper-large-v3-turbo}"

echo "== merging adapter $ADAPTER_DIR${BEST_DEV:+/best-dev} onto $BASE_MODEL -> $MERGED_DIR =="
# merge_adapter.py sits next to this script; it also guarantees the merged model is the plain Whisper
# architecture (no CTC auxiliary head, #91). With --best-dev, ADAPTER_DIR is the training run's
# --checkpoint-dir and the adapter merged is its best-dev/ (--keep-best-dev), not a final adapter.
python3 "$(dirname "$(readlink -f "$0")")/merge_adapter.py" ${BEST_DEV[@]+"${BEST_DEV[@]}"} "$ADAPTER_DIR" "$MERGED_DIR" "$BASE_MODEL"
# Whether the training has used up its LoRA rank (#293): a warning in the log, never a reason to stop.
RANK_USE="$(dirname "$(readlink -f "$0")")/lora_rank_use.py"
if [ -f "$RANK_USE" ]; then
    python3 "$RANK_USE" "$ADAPTER_DIR" || true
fi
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
import ctranslate2
from faster_whisper import WhisperModel

ct2_dir = sys.argv[1]
# Without a GPU the check runs on the CPU (#74: convert on a CPU runtime, keep the GPU quota for training).
# CTranslate2 has no float16 on the CPU; int8 is supported there and needs the least RAM.
if ctranslate2.get_cuda_device_count() > 0:
    device, compute_type = "cuda", "float16"
else:
    device, compute_type = "cpu", "int8"
model = WhisperModel(ct2_dir, device=device, compute_type=compute_type)
print(f"CT2 model loaded OK from {ct2_dir} (device {device}, {compute_type})")
PYEOF

echo "== DONE: $CT2_DIR is ready for faster-whisper =="
