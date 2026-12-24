#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Merged Hugging Face weights -> one ggml file for whisper.cpp, with the two programs that made r7.1's, r8's and the
# stock model's files. CPU only; run it in the training image (it needs torch and transformers).
#
#   to_ggml.sh <merged_hf_dir> <out.bin> [q8_0|q4_0|f16]
#
# GGML_TOOLS names a folder with three files, and each must be the one that was used so far:
#   convert-h5-to-ggml.py   whisper.cpp v1.9.6, models/convert-h5-to-ggml.py, unchanged
#   mel_filters.npz         openai/whisper, whisper/assets/mel_filters.npz
#   whisper-quantize        whisper.cpp v1.9.6, built for the CPU (GGML_NATIVE=OFF, GGML_CUDA=OFF, static libraries)
# A new build of whisper-quantize has another digest: convert a known model with it, compare the result by SHA-256, then
# change the digest here. <out.bin> appears only when it is whole; a file that is there already is never replaced.
set -euo pipefail
HF="${1:?merged_hf_dir}" OUT="${2:?out.bin}" TYPE="${3:-q8_0}"
TOOLS="${GGML_TOOLS:?GGML_TOOLS: the folder with convert-h5-to-ggml.py, mel_filters.npz and whisper-quantize}"
CHECKSUMS="${GGML_TOOLS_SUMS:-9cc282dfcd9a24da03ffa1b4123b5508ee935e19e369c33520b1a73f89440094  convert-h5-to-ggml.py
7450ae70723a5ef9d341e3cee628c7cb0177f36ce42c44b7ed2bf3325f0f6d4c  mel_filters.npz
6031e851ac6eb1d1e07df54b078a32cdb53b24473daaab19ddf6bedf2e69b200  whisper-quantize}"

case "$TYPE" in q8_0|q4_0|f16) ;; *) echo "to_ggml.sh: unknown type $TYPE" >&2; exit 2 ;; esac
[[ -s "$HF/model.safetensors" ]] || { echo "to_ggml.sh: no model.safetensors in $HF" >&2; exit 2; }
[[ ! -e "$OUT" ]] || { echo "to_ggml.sh: $OUT is there already" >&2; exit 3; }
(cd "$TOOLS" && sha256sum --quiet --strict -c - <<< "$CHECKSUMS") || { echo "to_ggml.sh: these are not the programs used so far" >&2; exit 3; }

WORK="$(mktemp -d "$(dirname "$OUT")/.to-ggml.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/openai/whisper/assets" "$WORK/out"
cp "$TOOLS/mel_filters.npz" "$WORK/openai/whisper/assets/"
python3 "$TOOLS/convert-h5-to-ggml.py" "$HF" "$WORK/openai" "$WORK/out"        # writes out/ggml-model.bin, fp16
if [[ "$TYPE" == f16 ]]; then
  mv "$WORK/out/ggml-model.bin" "$WORK/whole.bin"
else
  "$TOOLS/whisper-quantize" "$WORK/out/ggml-model.bin" "$WORK/whole.bin" "$TYPE"
fi
[[ -s "$WORK/whole.bin" ]] || { echo "to_ggml.sh: nothing was written" >&2; exit 1; }
mv -n "$WORK/whole.bin" "$OUT"
sha256sum "$OUT"
