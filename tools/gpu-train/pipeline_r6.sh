#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# r6 (#111): the next whisper-large-v3-turbo fine-tune, in two arms that differ ONLY in the distillation.
#
#   mix   build_train_mix_r6.py (one mix for both arms, clean of the evaluation sets) and the label gates
#   a     the v3t2b teacher's recipe on turbo: LoRA r32/alpha64, dropout 0.1, weight decay 0.05, LR 1e-4 with
#         200 warm-up steps then one cosine to ~0, 1.5 passes at batch 16 x 2, CTC 0.1 (characters, per
#         frame, 300-step ramp), SpecAugment 15/2/50/2, clipping at 1.0, seed 0, best-dev checkpoint
#   b     a + online logit distillation from v3t2b (distill.py): ordinary loss + KD_WEIGHT * T^2 * KL.
#         Weight 1.0 at T = 2 is what distil-whisper trained with (run_distillation.py: 0.8 * CE + 1.0 *
#         T^2 * KL); no grid was run on this data
#
# Runs INSIDE breeze-train:cu124, started by launch_r6.sh. The same command again resumes the run.
# --smoke N [--tag T] runs the first N steps of the real LR curve under models/r6/smoke-<arm>-<T>, with a
# dev loss and a checkpoint at the end and no merge; a larger N with the same tag resumes it.
# Privacy: nothing here prints a training label (counts, hashes and losses only).
set -uo pipefail
STEP="${1:?mix, a or b}"; shift

BASE_MODEL="openai/whisper-large-v3-turbo"
BATCH_SIZE=16
GRAD_ACCUM=2
PASSES=1.5
USER_COPIES=4
TEACHER="/work/models/v3t2b/v3t2b-bestdev-merged-hf"
KD_WEIGHT=1.0
KD_TEMPERATURE=2.0
DEADLINE_HOURS=40
MIX=main
EXTRA_USER=0
SMOKE=0
TAG=run
WORKERS=16
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mix) MIX="${2:?}"; shift ;;
    --extra-user) EXTRA_USER=1 ;;
    --smoke) SMOKE="${2:?}"; shift ;;
    --tag) TAG="${2:?}"; shift ;;
    --kd-weight) KD_WEIGHT="${2:?}"; shift ;;
    --kd-temperature) KD_TEMPERATURE="${2:?}"; shift ;;
    --deadline-hours) DEADLINE_HOURS="${2:?}"; shift ;;
    *) echo "pipeline_r6.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
[[ "$(id -u)" != "0" ]] || { echo "pipeline_r6.sh: running as root; use launch_r6.sh" >&2; exit 2; }
umask 077                                  # the mix and the checkpoints hold the user's labels or voice
C=/work/train/r6
DATA="/work/train/r6data/$MIX"
mkdir -p "${HOME:?}" "$DATA" || exit 2

# ------------------------------------------------------------------------------------------ mix
if [[ "$STEP" == "mix" ]]; then
  set -e
  rm -f "$DATA/GATES_OK"
  USER_DIRS=(--user-dir /work/user)
  [[ "$EXTRA_USER" == "0" ]] || USER_DIRS+=(--user-dir /work/user-extra)
  python3 "$C/build_train_mix_r6.py" \
    --base-mix /work/train/v3tdata/real/train_mix.jsonl --dev /work/train/v3tdata/real/dev.jsonl \
    --cv25-agreed /work/data/cv25-zhtw/labels/agreed.jsonl --cv25-root /work/data/cv25-zhtw \
    --cv25-tsv-dir /work/data/cv25-zhtw/source \
    "${USER_DIRS[@]}" --user-copies "$USER_COPIES" \
    --heldout-cv /work/data/cv-zhtw/test/manifest.jsonl \
    --heldout /work/eval/v3t87/own/records.jsonl /work/eval/v3t87/own/wav \
    --heldout /work/eval/formosaspeech/manifest.jsonl /work/eval/formosaspeech \
    --passes "$PASSES" --workers "$WORKERS" \
    --out-mix "$DATA/train_mix.jsonl" --out-dev "$DATA/dev.jsonl" \
    --out-steps "$DATA/max_steps.txt" --out-summary "$DATA/mix_summary.json"
  for f in train_mix dev; do
    python3 "$C/clean_labels.py" --check-jsonl "$DATA/$f.jsonl" --label "$f" | tee -a "$DATA/gates.log" | grep -q '"n_spaced": 0,' \
      || { echo "gate: spaces between CJK characters in $f" >&2; exit 1; }
    python3 "$C/label_norm_r31.py" --check-jsonl "$DATA/$f.jsonl" --label "$f" | tee -a "$DATA/gates.log" | grep -q '"gate_ok": true' \
      || { echo "gate: label normalisation of $f" >&2; exit 1; }
  done
  # The two token-level gates of the teacher's pipeline, run from the teacher's directory
  # (verify_items_r32.py and the round-3.1 trainer it compares with are on the GPU machine only).
  python3 /work/train/v3t/verify_labels_r5t.py --mix "$DATA/train_mix.jsonl" \
    --base-model "$BASE_MODEL" > "$DATA/verify-labels.log" 2>&1
  python3 /work/train/v3t/verify_items_r32.py --mix "$DATA/train_mix.jsonl" \
    --base-model "$BASE_MODEL" --check-all > "$DATA/verify-items.log" 2>&1
  grep -E "CHECK-ALL OK" "$DATA/verify-items.log"
  sha256sum "$DATA/train_mix.jsonl" "$DATA/dev.jsonl" | sed 's#/work/.*/##' | tee "$DATA/GATES_OK"
  exit 0
fi

# ------------------------------------------------------------------------------------------ train
RUN="r6$STEP"
DEV_EVERY=250; CKPT_EVERY=250
EXTRA=()
if [[ "$SMOKE" != "0" ]]; then
  RUN="smoke-$STEP-$TAG"; DEV_EVERY="$SMOKE"; CKPT_EVERY="$SMOKE"
  EXTRA=(--stop-at-step "$SMOKE")
fi
if [[ "$STEP" == "b" ]]; then
  EXTRA+=(--distill-teacher "$TEACHER" --distill-weight "$KD_WEIGHT" --distill-temperature "$KD_TEMPERATURE"
          --distill-teacher-input clean)
fi
MODELS_DIR="/work/models/r6/$RUN"
LOG_DIR="/work/logs/train/r6/$RUN"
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
log "run=$RUN mix=$MIX rows=$(wc -l < "$DATA/train_mix.jsonl") max_steps=$MAX_STEPS ${EXTRA[*]-}"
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
  --hotwords-file /work/train/r32_live_hotwords.txt --terms-file /work/train/r32_terms.txt \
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
