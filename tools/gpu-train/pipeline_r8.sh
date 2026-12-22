#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Short encoder windows (#145): r7.1's recipe and data with one change, short_window.py: half of the
# micro-batches are computed on windows cut to each clip's length plus a margin instead of 30 s.
#
#   probe     a new LoRA on r7.1's merged weights, PROBE_STEPS steps of the same recipe: does it work at all?
#   control   the same as probe with the share 0: what the extra steps alone do
#   full      from openai/whisper-large-v3-turbo, r7.1's number of steps
#
# The recipe is pipeline_r7.sh's r71 arm (LoRA r32/alpha64, dropout 0.1, weight decay 0.05, LR 1e-4, 200
# warm-up then cosine, batch 16 x 2, CTC 0.1, SpecAugment 15/2/50/2, clipping 1.0, noise 0.5 at U(0, 30) dB,
# seed 0). The checkpoint kept is the one with the lowest dev CE; with short windows, the lowest mean of
# the dev CE on the full window and on short ones.
#
# Runs INSIDE breeze-train:cu124, started by launch_r8.sh. The same command again resumes the run.
# Privacy: nothing here prints a training label (counts, hashes and losses only).
set -uo pipefail
STEP="${1:?probe, control or full}"; shift
SMOKE=0
[[ "${1:-}" != "--smoke" ]] || SMOKE="${2:?--smoke needs a step count}"
[[ "$(id -u)" != "0" ]] || { echo "pipeline_r8.sh: running as root; use launch_r8.sh" >&2; exit 2; }
umask 077                                  # the checkpoints hold the user's voice
C="$(dirname "$(readlink -f "$0")")"
DATA=/work/train/r7data/r71
PROBE_STEPS=1200
SHARE=0.5
DEV_EVERY=200
case "$STEP" in
  probe|control) BASE_MODEL=/work/models/r7/r7.1/r7.1-bestdev-merged-hf; MAX_STEPS="$PROBE_STEPS" ;;
  full) BASE_MODEL=openai/whisper-large-v3-turbo; MAX_STEPS="$(cat "$DATA/max_steps.txt")"; DEV_EVERY=250 ;;
  *) echo "pipeline_r8.sh: unknown step $STEP" >&2; exit 2 ;;
esac
[[ "$STEP" != control ]] || SHARE=0
RUN="shortwindow-$STEP"
EXTRA=()
if [[ "$SMOKE" != "0" ]]; then
  RUN="smoke-$STEP"; DEV_EVERY="$SMOKE"; EXTRA=(--stop-at-step "$SMOKE")
fi
MODELS_DIR="/work/r8/models/$RUN"
LOG_DIR="/work/r8/logs/$RUN"
CKPT_DIR="$MODELS_DIR/$RUN/checkpoints"
mkdir -p "$MODELS_DIR" "$LOG_DIR" "${HOME:?}" || exit 2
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

(cd "$DATA" && sha256sum --status -c GATES_OK) || fail "the mix is not the one that passed its gates"
log "run=$RUN base=$BASE_MODEL max_steps=$MAX_STEPS short_window_share=$SHARE ${EXTRA[*]-}"
PHASE=train
python3 "$C/train_lora_r32.py" \
  --manifests "$DATA/train_mix.jsonl" --dev-manifest "$DATA/dev.jsonl" \
  --base-model "$BASE_MODEL" --run-name "$RUN" \
  --models-dir "$MODELS_DIR" --log-dir "$LOG_DIR" \
  --batch-size 16 --grad-accum 2 --lr 1e-4 \
  --warmup-steps 200 --lr-decay cosine \
  --dev-loss-every "$DEV_EVERY" --checkpoint-every "$DEV_EVERY" \
  --checkpoint-dir "$CKPT_DIR" --resume auto --keep-checkpoints 2 --keep-best-dev \
  --max-steps "$MAX_STEPS" ${EXTRA[@]+"${EXTRA[@]}"} \
  --lora-r 32 --lora-alpha 64 --lora-dropout 0.1 --weight-decay 0.05 \
  --ctc-weight 0.1 --ctc-targets chars --ctc-norm frames --ctc-warmup-steps 300 \
  --max-grad-norm 1.0 \
  --spec-augment --freq-mask-param 15 --num-freq-masks 2 --time-mask-param 50 --num-time-masks 2 \
  --gradient-checkpointing --seed 0 \
  --timestamp-fraction 0.5 --prompt-fraction 0.5 \
  --hotwords-file /work/train/r32_live_hotwords.txt --terms-file /work/train/r32_terms.txt \
  --noise-pool /work/data/noise-pool-r7.1/manifest.jsonl --noise-prob 0.5 --noise-snr-min 0 --noise-snr-max 30 \
  --short-window-share "$SHARE" \
  >> "$LOG_DIR/train-stdout.log" 2>&1 || fail "train_lora_r32.py failed, see train-stdout.log"
STOP="$(grep -oE 'stop_reason=[a-z_]+' "$LOG_DIR/$RUN.log" | tail -1)"
log "train: $STOP"
if [[ "$SMOKE" != "0" ]]; then
  touch "$LOG_DIR/DONE"; exit 0
fi
[[ "$STOP" == "stop_reason=max_steps" ]] || fail "stopped before the last step: launch the same command again"

PHASE=merge_convert
log "best-dev: $(tr -d '\n ' < "$CKPT_DIR/best-dev/best.json")"
bash "$C/merge_and_convert.sh" --best-dev "$CKPT_DIR" "$MODELS_DIR/merged-hf" "$MODELS_DIR/ct2" "$BASE_MODEL" \
  >> "$LOG_DIR/merge-convert.log" 2>&1 || fail "merge_and_convert.sh failed"
grep -q "CT2 model loaded OK" "$LOG_DIR/merge-convert.log" || fail "the load check is missing"
log "merged model ready: $MODELS_DIR/merged-hf"
touch "$LOG_DIR/DONE"
