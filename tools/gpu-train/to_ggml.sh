#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Merged Hugging Face weights -> ggml files for whisper.cpp, with the two programs that made r7.1's, r8's and the
# stock model's files. CPU only; run it in the training image (it needs torch and transformers).
#
#   to_ggml.sh <merged_hf_dir> <out.bin> [q8_0|q6_k|q4_0|f16] [<out.bin> <type> ...]
#
# Several files of one model come from ONE conversion: f16 is written once and the others are made from it.
# GGML_TOOLS names a folder with three files, and each must be the one that was used so far:
#   convert-h5-to-ggml.py   whisper.cpp v1.9.6, models/convert-h5-to-ggml.py, unchanged
#   mel_filters.npz         openai/whisper, whisper/assets/mel_filters.npz
#   whisper-quantize        whisper.cpp v1.9.6, built for the CPU (GGML_NATIVE=OFF, GGML_CUDA=OFF, static libraries)
# A new build of whisper-quantize has another digest: convert a known model with it, compare the result by SHA-256, then
# change the digest here. The files appear only when all of them are whole; a file that is there already is never replaced.
set -euo pipefail
HF="${1:?merged_hf_dir}" OUTS=("${2:?out.bin}") TYPES=("${3:-q8_0}")
shift $(( $# < 3 ? $# : 3 ))
(( $# % 2 == 0 )) || { echo "to_ggml.sh: a file and its type go together" >&2; exit 2; }
while (( $# )); do OUTS+=("$1") TYPES+=("$2"); shift 2; done
TOOLS="${GGML_TOOLS:?GGML_TOOLS: the folder with convert-h5-to-ggml.py, mel_filters.npz and whisper-quantize}"
CHECKSUMS="${GGML_TOOLS_SUMS:-9cc282dfcd9a24da03ffa1b4123b5508ee935e19e369c33520b1a73f89440094  convert-h5-to-ggml.py
7450ae70723a5ef9d341e3cee628c7cb0177f36ce42c44b7ed2bf3325f0f6d4c  mel_filters.npz
6031e851ac6eb1d1e07df54b078a32cdb53b24473daaab19ddf6bedf2e69b200  whisper-quantize}"

for type in "${TYPES[@]}"; do
  case "$type" in q8_0|q6_k|q4_0|f16) ;; *) echo "to_ggml.sh: unknown type $type" >&2; exit 2 ;; esac
done
[[ "$(printf '%s\n' "${OUTS[@]}" | sort -u | wc -l)" == "${#OUTS[@]}" ]] || { echo "to_ggml.sh: the same file twice" >&2; exit 2; }
[[ -s "$HF/model.safetensors" ]] || { echo "to_ggml.sh: no model.safetensors in $HF" >&2; exit 2; }
for out in "${OUTS[@]}"; do
  [[ ! -e "$out" ]] || { echo "to_ggml.sh: $out is there already" >&2; exit 3; }
done
(cd "$TOOLS" && sha256sum --quiet --strict -c - <<< "$CHECKSUMS") || { echo "to_ggml.sh: these are not the programs used so far" >&2; exit 3; }

WORK="$(mktemp -d "$(dirname "${OUTS[0]}")/.to-ggml.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/openai/whisper/assets" "$WORK/out"
cp "$TOOLS/mel_filters.npz" "$WORK/openai/whisper/assets/"
python3 "$TOOLS/convert-h5-to-ggml.py" "$HF" "$WORK/openai" "$WORK/out"        # writes out/ggml-model.bin, fp16
for i in "${!OUTS[@]}"; do
  if [[ "${TYPES[i]}" == f16 ]]; then
    ln "$WORK/out/ggml-model.bin" "$WORK/whole-$i.bin"
  else
    "$TOOLS/whisper-quantize" "$WORK/out/ggml-model.bin" "$WORK/whole-$i.bin" "${TYPES[i]}"
  fi
  [[ -s "$WORK/whole-$i.bin" ]] || { echo "to_ggml.sh: nothing was written" >&2; exit 1; }
done
for i in "${!OUTS[@]}"; do mv -n "$WORK/whole-$i.bin" "${OUTS[i]}"; done
sha256sum "${OUTS[@]}"
