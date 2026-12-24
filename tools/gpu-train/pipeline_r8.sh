#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Short encoder windows (#145): r7.1's recipe and data with one change, short_window.py: half of the
# micro-batches are computed on windows cut to each clip's length plus a margin instead of 30 s.
#
#   probe     a new LoRA on r7.1's merged weights, PROBE_STEPS steps of the same recipe: does it work at all?
#   control   the same as probe with the share 0: what the extra steps alone do
#   full      r8: from openai/whisper-large-v3-turbo on the mix with the joined rows, 1.5 passes as r7.1
#   mix-joined  (CPU) r7.1's mix plus 10 % rows of 15-29 s joined from its own clips (build_joined_rows.py),
#             with r7.1's gates; the first probe left out text on long inputs
#   probe2    the same as probe on that mix
#
# The recipe is pipeline_r7.sh's r71 arm (LoRA r32/alpha64, dropout 0.1, weight decay 0.05, LR 1e-4, 200
# warm-up then cosine, batch 16 x 2, CTC 0.1, SpecAugment 15/2/50/2, clipping 1.0, noise 0.5 at U(0, 30) dB,
# seed 0). The checkpoint kept is the one with the lowest dev CE; with short windows, the lowest mean of
# the dev CE on the full window and on short ones.
#
# Runs INSIDE breeze-train:cu124, started by launch_r8.sh. The same command again resumes the run.
# Privacy: nothing here prints a training label (counts, hashes and losses only).
set -uo pipefail
STEP="${1:?probe, control, full, mix-joined or probe2}"; shift
SMOKE=0
[[ "${1:-}" != "--smoke" ]] || SMOKE="${2:?--smoke needs a step count}"
[[ "$(id -u)" != "0" ]] || { echo "pipeline_r8.sh: running as root; use launch_r8.sh" >&2; exit 2; }
umask 077                                  # the checkpoints hold the user's voice
C="$(dirname "$(readlink -f "$0")")"
DATA=/work/train/r7data/r71
PROBE_STEPS=1200
JOINED=/work/r8/data/mix-joined
if [[ "$STEP" == mix-joined ]]; then
  set -e
  BASE=openai/whisper-large-v3-turbo
  [[ ! -e /work/r8/models/shortwindow-probe2 ]] || { echo "probe2 has trained on this mix; it stays" >&2; exit 3; }
  mkdir -p "$JOINED" "${HOME:?}"
  rm -f "$JOINED/GATES_OK"
  # /w: the whole training directory, read-only, for the held-out sets
  X=/w/c71/r6bc/data
  python3 "$C/build_joined_rows.py" --mix "$DATA/train_mix.jsonl" --gates "$DATA/GATES_OK" \
    --cv-tsv-dir /work/data/cv25-zhtw/source --workers 16 \
    --heldout "cv300=$X/cv300/manifest.jsonl:$X/cv300" --heldout "long43=$X/longref/manifest.jsonl:$X/longref" \
    --heldout "ntuml300=/w/eval/ntuml2021/manifest.jsonl:/w/eval/ntuml2021" \
    --heldout "own50=/w/eval/v3t87/own/records.jsonl:/w/eval/v3t87/own/wav" \
    --heldout "held413=/w/private-r7eval/heldout413/manifest.jsonl:/w/private-r7eval/heldout413" \
    --heldout "dev=$DATA/dev.jsonl:/" \
    --wav-dir "$JOINED/wav" --out-mix "$JOINED/train_mix.jsonl" --out-summary "$JOINED/mix_summary.json" \
    > "$JOINED/mix.log" 2>&1
  cp "$DATA/dev.jsonl" "$JOINED/dev.jsonl"
  python3 -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as f, open(sys.argv[2], "w", encoding="utf-8") as out:
    out.writelines(line for line in f if json.loads(line)["text"].strip())' "$JOINED/train_mix.jsonl" "$JOINED/speech_rows.jsonl"
  python3 "$C/clean_labels.py" --check-jsonl "$JOINED/speech_rows.jsonl" --label joined | tee "$JOINED/gates.log" \
    | grep -q '"n_spaced": 0,' || { echo "gate: spaces between CJK characters" >&2; exit 1; }
  python3 "$C/label_norm_r31.py" --check-jsonl "$JOINED/speech_rows.jsonl" --label joined | tee -a "$JOINED/gates.log" \
    | grep -q '"gate_ok": true' || { echo "gate: label normalisation" >&2; exit 1; }
  python3 /work/train/v3t/verify_labels_r5t.py --mix "$JOINED/speech_rows.jsonl" --base-model "$BASE" > "$JOINED/verify-labels.log" 2>&1
  python3 /work/train/v3t/verify_items_r32.py --mix "$JOINED/speech_rows.jsonl" --base-model "$BASE" --check-all \
    > "$JOINED/verify-items.log" 2>&1
  grep -E "CHECK-ALL OK" "$JOINED/verify-items.log"
  python3 "$C/verify_nonspeech_r7.py" --mix "$JOINED/train_mix.jsonl" --base-model "$BASE" \
    --hotwords-file /work/train/r32_live_hotwords.txt --terms-file /work/train/r32_terms.txt --expect-empty 2300 \
    > "$JOINED/verify-nonspeech.log" 2>&1
  grep -E "NONSPEECH CHECK OK" "$JOINED/verify-nonspeech.log"
  rm -f "$JOINED/speech_rows.jsonl"
  sha256sum "$JOINED/train_mix.jsonl" "$JOINED/dev.jsonl" | sed 's#/work/.*/##' | tee "$JOINED/GATES_OK"
  exit 0
fi
SHARE=0.5
DEV_EVERY=200
case "$STEP" in
  probe|probe2|control) BASE_MODEL=/work/models/r7/r7.1/r7.1-bestdev-merged-hf; MAX_STEPS="$PROBE_STEPS" ;;
  full) BASE_MODEL=openai/whisper-large-v3-turbo; MAX_STEPS=4080; DEV_EVERY=250 ;;   # 1.5 x 87,051 rows / 32
  *) echo "pipeline_r8.sh: unknown step $STEP" >&2; exit 2 ;;
esac
[[ "$STEP" != control ]] || SHARE=0
[[ "$STEP" != probe2 && "$STEP" != full ]] || DATA="$JOINED"
RUN="shortwindow-$STEP"
EXTRA=()                                    # after the recipe's own flags, so it wins over them
if [[ "$STEP" == full ]]; then
  RUN=r8; EXTRA=(--keep-checkpoints 1)      # disk; the best-dev adapter is kept besides
fi
if [[ "$SMOKE" != "0" ]]; then
  RUN="smoke-$STEP"; DEV_EVERY="$SMOKE"; EXTRA+=(--stop-at-step "$SMOKE")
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
