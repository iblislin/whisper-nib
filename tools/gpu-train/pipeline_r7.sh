#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# r7 (#177): r6's recipe, in two arms that differ ONLY in noise (maintainer decisions 2026-12-20).
#
#   mix-noaug  build_train_mix_r7.py: r6's finished mix minus the NTUML rows sharing a text with NTUML300
#              (their decoded-audio hashes in r7-drop-ntuml.sha), then r6's label gates
#   mix-r7     the same rows plus NONSPEECH_ROWS empty-text non-speech rows from the noise pool (#186's
#              form); the token gates run on the speech rows, verify_nonspeech_r7.py on the whole mix
#   noaug      r6 arm A's recipe unchanged on the noaug mix (LoRA r32/alpha64, dropout 0.1, weight decay
#              0.05, LR 1e-4, 200 warm-up then cosine, 1.5 passes at batch 16 x 2, CTC 0.1, SpecAugment
#              15/2/50/2, clipping 1.0, seed 0, best-dev checkpoint)
#   r7         the same recipe on the r7 mix + background noise mixed into the speech rows (noise_mix.py):
#              probability 0.5 per (row, pass), SNR U(0, 30) dB
#   mix-r71, r71   r7.1 (maintainer decision 2026-12-21): r7 exactly, with noise-pool-r7.1 (r7's pool minus
#              the 126 clips that are not PD/CC0/CC-BY) for both the non-speech rows and the mixing; run r7.1
#
# Runs INSIDE breeze-train:cu124, started by launch_r7.sh. The same command again resumes the run.
# --smoke N [--tag T] runs the first N steps of the real LR curve under models/r7/smoke-<arm>-<T>, with a
# dev loss and a checkpoint at the end and no merge.
# Privacy: nothing here prints a training label (counts, hashes and losses only).
set -uo pipefail
STEP="${1:?mix-noaug, mix-r7, mix-r71, noaug, r7 or r71}"; shift

BASE_MODEL="openai/whisper-large-v3-turbo"
BATCH_SIZE=16
GRAD_ACCUM=2
PASSES=1.5
NONSPEECH_ROWS=2300
NOISE_POOL=/work/data/noise-pool-r7/manifest.jsonl
[[ "$STEP" != *r71 ]] || NOISE_POOL=/work/data/noise-pool-r7.1/manifest.jsonl
NOISE_PROB=0.5
SNR_MIN=0
SNR_MAX=30
DEADLINE_HOURS=40
SMOKE=0
TAG=run
WORKERS=16
while [[ $# -gt 0 ]]; do
  case "$1" in
    --smoke) SMOKE="${2:?}"; shift ;;
    --tag) TAG="${2:?}"; shift ;;
    --deadline-hours) DEADLINE_HOURS="${2:?}"; shift ;;
    *) echo "pipeline_r7.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
[[ "$(id -u)" != "0" ]] || { echo "pipeline_r7.sh: running as root; use launch_r7.sh" >&2; exit 2; }
umask 077                                  # the mix and the checkpoints hold the user's labels or voice
C="$(dirname "$(readlink -f "$0")")"           # /work/train/r7, or the copy the run was launched from
R6=/work/train/r6data/main
HOT=/work/train/r32_live_hotwords.txt
TERMS=/work/train/r32_terms.txt
mkdir -p "${HOME:?}" || exit 2

# ------------------------------------------------------------------------------------------ mix
if [[ "$STEP" == mix-* ]]; then
  set -e
  ARM="${STEP#mix-}"
  DATA="/work/train/r7data/$ARM"
  mkdir -p "$DATA"
  rm -f "$DATA/GATES_OK"
  EXTRA=()
  if [[ "$ARM" == "r7" || "$ARM" == "r71" ]]; then
    rm -rf "$DATA/nonspeech"
    EXTRA=(--nonspeech-rows "$NONSPEECH_ROWS" --nonspeech-pool "$NOISE_POOL" --nonspeech-dir "$DATA/nonspeech")
  elif [[ "$ARM" != "noaug" ]]; then
    echo "pipeline_r7.sh: unknown mix $ARM" >&2; exit 2
  fi
  python3 "$C/build_train_mix_r7.py" --r6-mix "$R6/train_mix.jsonl" --r6-dev "$R6/dev.jsonl" \
    --r6-gates "$R6/GATES_OK" --drop-audio-sha "$C/r7-drop-ntuml.sha" --passes "$PASSES" --workers "$WORKERS" \
    ${EXTRA[@]+"${EXTRA[@]}"} \
    --out-mix "$DATA/train_mix.jsonl" --out-dev "$DATA/dev.jsonl" \
    --out-steps "$DATA/max_steps.txt" --out-summary "$DATA/mix_summary.json" > "$DATA/mix.log" 2>&1
  # r6's gates on the speech rows (the empty rows are checked by verify_nonspeech_r7.py instead)
  python3 -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as f, open(sys.argv[2], "w", encoding="utf-8") as out:
    for line in f:
        if json.loads(line)["text"].strip():
            out.write(line)' "$DATA/train_mix.jsonl" "$DATA/speech_rows.jsonl"
  for f in speech_rows dev; do
    python3 "$C/clean_labels.py" --check-jsonl "$DATA/$f.jsonl" --label "$f" | tee -a "$DATA/gates.log" | grep -q '"n_spaced": 0,' \
      || { echo "gate: spaces between CJK characters in $f" >&2; exit 1; }
    python3 "$C/label_norm_r31.py" --check-jsonl "$DATA/$f.jsonl" --label "$f" | tee -a "$DATA/gates.log" | grep -q '"gate_ok": true' \
      || { echo "gate: label normalisation of $f" >&2; exit 1; }
  done
  python3 /work/train/v3t/verify_labels_r5t.py --mix "$DATA/speech_rows.jsonl" \
    --base-model "$BASE_MODEL" > "$DATA/verify-labels.log" 2>&1
  python3 /work/train/v3t/verify_items_r32.py --mix "$DATA/speech_rows.jsonl" \
    --base-model "$BASE_MODEL" --check-all > "$DATA/verify-items.log" 2>&1
  grep -E "CHECK-ALL OK" "$DATA/verify-items.log"
  EXPECT=0; [[ "$ARM" == "noaug" ]] || EXPECT="$NONSPEECH_ROWS"
  python3 "$C/verify_nonspeech_r7.py" --mix "$DATA/train_mix.jsonl" --base-model "$BASE_MODEL" \
    --hotwords-file "$HOT" --terms-file "$TERMS" --expect-empty "$EXPECT" > "$DATA/verify-nonspeech.log" 2>&1
  grep -E "NONSPEECH CHECK OK" "$DATA/verify-nonspeech.log"
  rm -f "$DATA/speech_rows.jsonl"
  sha256sum "$DATA/train_mix.jsonl" "$DATA/dev.jsonl" | sed 's#/work/.*/##' | tee "$DATA/GATES_OK"
  exit 0
fi

# ------------------------------------------------------------------------------------------ train
case "$STEP" in noaug|r7|r71) ;; *) echo "pipeline_r7.sh: unknown step $STEP" >&2; exit 2 ;; esac
DATA="/work/train/r7data/$STEP"
RUN="r7$STEP"; [[ "$STEP" == "r7" ]] && RUN="r7"; [[ "$STEP" == "r71" ]] && RUN="r7.1"
DEV_EVERY=250; CKPT_EVERY=250
EXTRA=()
if [[ "$SMOKE" != "0" ]]; then
  RUN="smoke-$STEP-$TAG"; DEV_EVERY="$SMOKE"; CKPT_EVERY="$SMOKE"
  EXTRA=(--stop-at-step "$SMOKE")
fi
if [[ "$STEP" == "r7" || "$STEP" == "r71" ]]; then
  EXTRA+=(--noise-pool "$NOISE_POOL" --noise-prob "$NOISE_PROB" --noise-snr-min "$SNR_MIN" --noise-snr-max "$SNR_MAX")
fi
MODELS_DIR="/work/models/r7/$RUN"
LOG_DIR="/work/logs/train/r7/$RUN"
CKPT_DIR="$MODELS_DIR/$RUN/checkpoints"
mkdir -p "$MODELS_DIR" "$LOG_DIR" || exit 2
PIPELINE_LOG="$LOG_DIR/pipeline.log"
rm -f "$LOG_DIR/DONE" "$LOG_DIR/FAILED"
log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" >> "$PIPELINE_LOG"; }
PHASE=startup
on_exit() {
  local ec=$?
  [[ -f "$LOG_DIR/DONE" ]] || { log "FAILED in phase=$PHASE (exit $ec)"; echo "phase=$PHASE exit=$ec" > "$LOG_DIR/FAILED"; }
}
trap on_exit EXIT
fail() { log "$*"; exit 1; }

MAX_STEPS="$(cat "$DATA/max_steps.txt")"
(cd "$DATA" && sha256sum --status -c GATES_OK) || fail "the mix is not the one that passed its gates"
log "run=$RUN mix=$STEP rows=$(wc -l < "$DATA/train_mix.jsonl") max_steps=$MAX_STEPS ${EXTRA[*]-}"
PHASE=train
python3 "$C/train_lora_r32.py" \
  --manifests "$DATA/train_mix.jsonl" --dev-manifest "$DATA/dev.jsonl" \
  --base-model "$BASE_MODEL" --run-name "$RUN" \
  --models-dir "$MODELS_DIR" --log-dir "$LOG_DIR" \
  --batch-size "$BATCH_SIZE" --grad-accum "$GRAD_ACCUM" --lr 1e-4 \
  --warmup-steps 200 --lr-decay cosine \
  --dev-loss-every "$DEV_EVERY" --checkpoint-every "$CKPT_EVERY" \
  --checkpoint-dir "$CKPT_DIR" --resume auto --keep-checkpoints 2 --keep-best-dev \
  --deadline-epoch "$(python3 -c "import time; print(int(time.time() + float('$DEADLINE_HOURS') * 3600))")" \
  --max-steps "$MAX_STEPS" ${EXTRA[@]+"${EXTRA[@]}"} \
  --lora-r 32 --lora-alpha 64 --lora-dropout 0.1 --weight-decay 0.05 \
  --ctc-weight 0.1 --ctc-targets chars --ctc-norm frames --ctc-warmup-steps 300 \
  --max-grad-norm 1.0 \
  --spec-augment --freq-mask-param 15 --num-freq-masks 2 --time-mask-param 50 --num-time-masks 2 \
  --gradient-checkpointing --seed 0 \
  --timestamp-fraction 0.5 --prompt-fraction 0.5 \
  --hotwords-file "$HOT" --terms-file "$TERMS" \
  >> "$LOG_DIR/train-stdout.log" 2>&1 || fail "train_lora_r32.py failed, see train-stdout.log"
STOP="$(grep -oE 'stop_reason=[a-z_]+' "$LOG_DIR/$RUN.log" | tail -1)"
log "train: $STOP"
if [[ "$SMOKE" != "0" ]]; then
  touch "$LOG_DIR/DONE"; exit 0
fi
[[ "$STOP" == "stop_reason=max_steps" ]] || fail "stopped before the last step: launch the same command again"

PHASE=merge_convert
log "best-dev: $(tr -d '\n ' < "$CKPT_DIR/best-dev/best.json")"
CT2_DIR="$MODELS_DIR/$RUN-bestdev-ct2"
bash "$C/merge_and_convert.sh" --best-dev "$CKPT_DIR" "$MODELS_DIR/$RUN-bestdev-merged-hf" "$CT2_DIR" "$BASE_MODEL" \
  >> "$LOG_DIR/merge-convert.log" 2>&1 || fail "merge_and_convert.sh failed"
grep -q "CT2 model loaded OK" "$LOG_DIR/merge-convert.log" || fail "the load check is missing"
log "CT2 model ready: $CT2_DIR"
touch "$LOG_DIR/DONE"
