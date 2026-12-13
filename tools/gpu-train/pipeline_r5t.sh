#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Round-5 TEACHER pipeline ("r5t", issue #63): pipeline_r4.sh with the base model
# swapped from openai/whisper-large-v3-turbo (4-layer decoder) to
# MediaTek-Research/Breeze-ASR-25 (Whisper large-v2 architecture, 32-layer
# decoder, Apache-2.0). Everything else is round 4's recipe: same mix (public +
# user clips x --user-copies), label normalisation and gates, prompt
# conditioning, 1,793 optimizer steps, LoRA r32/alpha64 on the same modules
# (encoder AND decoder), effective batch 32. Differences:
#   * --base-model (default Breeze-ASR-25) reaches the trainer, BOTH label/item
#     gates (they load that model's tokenizer) and merge_and_convert.sh;
#   * --batch-size B / --grad-accum A (B x A must stay 32 on one GPU): the
#     32-layer decoder does not fit batch 16 on a 16 GB V100;
#   * outputs under r5tdata / models/r5t / eval/results/r5t / logs/train/r5t,
#     markers R5T_DONE / R5T_FAILED; round 4's files are never touched.
# Runs INSIDE breeze-train:cu124, started by launch_r5t.sh as the calling user.
# Copy kept in whisper-nib: tools/gpu-train/pipeline_r5t.sh.
#
# Round 4 (the recipe reused here) = round 3.2 exactly (same public mix recipe, seeds, label
# normalisation + gates, prompt conditioning, 1,793 steps, LoRA
# hyper-parameters, merge+convert) PLUS the user's own labelled clips:
#   --user-manifest /work/user/user_set.jsonl --user-audio-root /work/user/wav
# (written by whisper-writer's tools/build_r4_user_set.py, which proves the
# clips are disjoint from the user's eval set). build_train_mix_r4.py appends
# them to the real rows; without them the mix is round 3.2's.
#
# Modes (exactly one of):
#   (default) real run: REQUIRES --user-manifest/--user-audio-root.
#             Outputs train/r5tdata/real, models/r5t, eval/results/r5t,
#             logs/train/r5t (markers R5T_DONE / R5T_FAILED).
#   --trial   smoke run on PUBLIC data only (a user manifest is refused):
#             mix capped to 400 rows, 20 optimizer steps, checkpoint every 10,
#             no merge/convert, no eval. Outputs train/r5tdata/trial,
#             models/r5t/trial, logs/train/r5t/trial.
#   --checks-only  full-size build + gates + CPU item gate, then exit; no GPU.
#             Outputs train/r5tdata/checks, logs/train/r5t/checks.
# Other flags:
#   --single-gpu        one GPU; --grad-accum 2 keeps round 3.2's effective
#                       batch of 32 (2 ranks x 16 under DDP).
#   --user-copies N     how many times the user rows go into the mix (default 1;
#                       build_train_mix_r4.py's flag). The first real run used
#                       4 (about 6 % of the mix), 2026-12-11.
#   --deadline-hours H  training safety deadline, H hours after this script
#                       starts (default 10; trial: 0.5). --max-steps is the
#                       intended stop.
#   --checkpoint-dir D  where the resumable training checkpoints go (default:
#                       <models dir>/<run name>/checkpoints).
#
# Resuming (#74): a crashed or interrupted run is continued by launching the SAME command again.
# train_lora_r32.py is started with --resume auto: it continues from the latest complete
# checkpoint in the checkpoint dir (optimizer, scheduler, GradScaler, RNG and data position
# included, so the continued run equals an uninterrupted one) and refuses, listing what differs,
# when the base model, the mix or the key hyperparameters changed. When a checkpoint exists and
# the mix from the earlier launch is still on disk, the mix is NOT rebuilt (its hash is part of
# the compatibility check, so the identical file is what must be trained on). To start over,
# remove or rename the checkpoint dir. Layout: tools/gpu-train/README.md.
#
# Privacy: nothing here prints a training label. The build summary, the gates
# and the train log are counts only (verify_items_r32.py is run with
# --check-all, never --show).
#
# Deliberately NOT `set -e`: every risky command is checked explicitly so the
# failure message always names the phase and the real error. `set -u` IS on.
set -uo pipefail

TRIAL=0
CHECKS_ONLY=0
NPROC=2
DEADLINE_HOURS=""
USER_MANIFEST=""
USER_AUDIO_ROOT=""
USER_COPIES=1
BASE_MODEL="MediaTek-Research/Breeze-ASR-25"
BATCH_SIZE=""
GRAD_ACCUM_ARG=""
CKPT_DIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --checkpoint-dir) CKPT_DIR="${2:?--checkpoint-dir needs a directory}"; shift ;;
    --trial) TRIAL=1 ;;
    --checks-only) CHECKS_ONLY=1 ;;
    --single-gpu) NPROC=1 ;;
    --deadline-hours) DEADLINE_HOURS="${2:?--deadline-hours needs a value}"; shift ;;
    --user-manifest) USER_MANIFEST="${2:?--user-manifest needs a path}"; shift ;;
    --user-audio-root) USER_AUDIO_ROOT="${2:?--user-audio-root needs a path}"; shift ;;
    --user-copies) USER_COPIES="${2:?--user-copies needs a number}"; shift ;;
    --base-model) BASE_MODEL="${2:?--base-model needs a model id or path}"; shift ;;
    --batch-size) BATCH_SIZE="${2:?--batch-size needs a number}"; shift ;;
    --grad-accum) GRAD_ACCUM_ARG="${2:?--grad-accum needs a number}"; shift ;;
    *) echo "pipeline_r5t.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

W=/work
mkdir -p "${HOME:?HOME must be set}" || { echo "cannot create HOME=$HOME" >&2; exit 2; }

if [[ "$TRIAL" == "1" && "$CHECKS_ONLY" == "1" ]]; then
  echo "pipeline_r5t.sh: --trial and --checks-only are exclusive" >&2; exit 2
fi
if [[ "$TRIAL" == "1" ]]; then
  NPROC=1
  if [[ -n "$USER_MANIFEST" || -n "$USER_AUDIO_ROOT" ]]; then
    echo "pipeline_r5t.sh: --trial runs on public data only; refusing a user manifest" >&2; exit 2
  fi
fi
if [[ -n "$USER_MANIFEST" || -n "$USER_AUDIO_ROOT" ]]; then
  if [[ -z "$USER_MANIFEST" || -z "$USER_AUDIO_ROOT" ]]; then
    echo "pipeline_r5t.sh: --user-manifest and --user-audio-root go together" >&2; exit 2
  fi
  # Second guard behind launch_r5t.sh: a dry/ manifest was never proven
  # disjoint from the eval set. (build_train_mix_r4.py refuses it too.)
  case "/$USER_MANIFEST/" in
    */dry/*) echo "pipeline_r5t.sh: refusing a user manifest under dry/: $USER_MANIFEST" >&2; exit 2 ;;
  esac
  case "/$USER_AUDIO_ROOT/" in
    */dry/*) echo "pipeline_r5t.sh: refusing a user audio root under dry/: $USER_AUDIO_ROOT" >&2; exit 2 ;;
  esac
elif [[ "$TRIAL" != "1" && "$CHECKS_ONLY" != "1" ]]; then
  echo "pipeline_r5t.sh: a real run needs --user-manifest and --user-audio-root (use --trial for public data only)" >&2
  exit 2
fi

if [[ "$CHECKS_ONLY" == "1" ]]; then
  RUN_ROOT="$W/train/r5tdata/checks"
  MODELS_DIR="$W/models/r5t/checks"
  EVAL_RESULTS_DIR="$W/eval/results/r5t/checks"
  LOG_DIR="$W/logs/train/r5t/checks"
  RUN_NAME="checks-r5t"
elif [[ "$TRIAL" == "1" ]]; then
  RUN_ROOT="$W/train/r5tdata/trial"
  MODELS_DIR="$W/models/r5t/trial"
  EVAL_RESULTS_DIR="$W/eval/results/r5t/trial"
  LOG_DIR="$W/logs/train/r5t/trial"
  RUN_NAME="trial-r5t"
else
  RUN_ROOT="$W/train/r5tdata/real"
  MODELS_DIR="$W/models/r5t"
  EVAL_RESULTS_DIR="$W/eval/results/r5t"
  LOG_DIR="$W/logs/train/r5t"
  RUN_NAME="r5t-final"
fi
if [[ -z "$DEADLINE_HOURS" ]]; then
  if [[ "$TRIAL" == "1" ]]; then DEADLINE_HOURS=0.5; else DEADLINE_HOURS=10; fi
fi
: "${CKPT_DIR:=$MODELS_DIR/$RUN_NAME/checkpoints}"
# True when an earlier launch left at least one COMPLETE checkpoint (a ckpt-<step> directory with
# its meta.json; an interrupted write is only ever a ckpt-<step>.tmp and does not count).
has_checkpoint() {
  compgen -G "$CKPT_DIR/ckpt-*/meta.json" > /dev/null
}

mkdir -p "$RUN_ROOT" "$LOG_DIR" || { echo "cannot create $RUN_ROOT / $LOG_DIR" >&2; exit 2; }
if [[ "$CHECKS_ONLY" != "1" ]]; then mkdir -p "$MODELS_DIR"; fi
if [[ "$CHECKS_ONLY" != "1" && "$TRIAL" != "1" ]]; then mkdir -p "$EVAL_RESULTS_DIR"; fi

PIPELINE_LOG="$LOG_DIR/r5t-pipeline.log"
DONE_MARKER="$LOG_DIR/R5T_DONE"
FAILED_MARKER="$LOG_DIR/R5T_FAILED"
PHASE_WALLCLOCK_FILE="$RUN_ROOT/phase_wallclock.txt"
: > "$PHASE_WALLCLOCK_FILE"
rm -f "$DONE_MARKER" "$FAILED_MARKER"

now_cst() {
  python3 -c "import datetime; print(datetime.datetime.now(datetime.timezone.utc).astimezone(datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y-%m-%dT%H:%M:%S+08:00'))"
}

log() {
  echo "[$(now_cst)] $*" >> "$PIPELINE_LOG"
}

FINISHED_CLEANLY=0
CUR_PHASE_FOR_SAFETY_NET="startup"
on_exit() {
  local ec=$?
  if [[ "$FINISHED_CLEANLY" != "1" && ! -f "$FAILED_MARKER" && ! -f "$DONE_MARKER" ]]; then
    log "PIPELINE exiting unexpectedly during phase=$CUR_PHASE_FOR_SAFETY_NET (exit code $ec) -- writing FAILED marker as a safety net"
    {
      echo "phase=$CUR_PHASE_FOR_SAFETY_NET"
      echo "error=pipeline_r5t.sh exited unexpectedly with code $ec (see r5t-pipeline.log and per-phase logs under $LOG_DIR)"
      echo "time=$(now_cst)"
    } > "$FAILED_MARKER"
  fi
}
trap on_exit EXIT

fail() {
  local phase="$1"; shift
  local msg="$*"
  log "PHASE=$phase FAILED: $msg"
  {
    echo "phase=$phase"
    echo "error=$msg"
    echo "time=$(now_cst)"
  } > "$FAILED_MARKER"
  exit 1
}

phase_begin() {
  CUR_PHASE_FOR_SAFETY_NET="$1"
  CUR_PHASE_START=$(date +%s)
  log "PHASE=$1 START"
}
phase_end() {
  local phase="$1"
  local dt=$(( $(date +%s) - CUR_PHASE_START ))
  log "PHASE=$phase END elapsed_s=$dt"
  echo "$phase=$dt" >> "$PHASE_WALLCLOCK_FILE"
}

log "pipeline_r5t.sh starting, base_model=$BASE_MODEL batch=${BATCH_SIZE:-default} grad_accum=${GRAD_ACCUM_ARG:-default}, uid=$(id -u) gid=$(id -g) trial=$TRIAL checks_only=$CHECKS_ONLY nproc=$NPROC run_name=$RUN_NAME run_root=$RUN_ROOT user_manifest=${USER_MANIFEST:-none} checkpoint_dir=$CKPT_DIR"
if [[ "$(id -u)" == "0" ]]; then
  fail "startup" "running as root; launch_r5t.sh must pass --user \$(id -u):\$(id -g)"
fi
if [[ "$TRIAL" == "1" && "$CHECKS_ONLY" != "1" ]] && has_checkpoint; then
  # A trial is a disposable smoke run: never resume it, start it fresh (the old one is kept).
  PREV="${CKPT_DIR}.prev-$(date +%s)"
  mv "$CKPT_DIR" "$PREV" || fail "startup" "cannot move the previous trial's checkpoints to $PREV"
  log "trial: moved the previous trial's checkpoints to $PREV"
fi
RESUMING=0
if [[ "$TRIAL" != "1" && "$CHECKS_ONLY" != "1" ]] && has_checkpoint; then
  RESUMING=1
  log "RESUME: complete checkpoint(s) found in $CKPT_DIR; train_lora_r32.py continues from the latest"
fi

# ---------------------------------------------------------------------------
# Deadline: a safety net H hours after start, with an explicit +08:00 offset
# (deadline_util.parse_deadline() rejects a naive string; the container clock
# is UTC). --max-steps is the intended stop.
# ---------------------------------------------------------------------------
phase_begin "compute_deadline"
parse_deadline_epoch() {
  python3 -c "
import sys; sys.path.insert(0, '/work/train')
from deadline_util import parse_deadline
print(int(parse_deadline('$1')))
"
}
TRAIN_DEADLINE_STR=$(python3 -c "
import datetime
tz = datetime.timezone(datetime.timedelta(hours=8))
print((datetime.datetime.now(tz) + datetime.timedelta(hours=float('$DEADLINE_HOURS'))).strftime('%Y-%m-%dT%H:%M:%S+08:00'))
") || fail "compute_deadline" "bad --deadline-hours $DEADLINE_HOURS"
TRAIN_DEADLINE_EPOCH=$(parse_deadline_epoch "$TRAIN_DEADLINE_STR") || fail "compute_deadline" "failed to parse TRAIN_DEADLINE_STR=$TRAIN_DEADLINE_STR"
log "train deadline string=$TRAIN_DEADLINE_STR epoch=$TRAIN_DEADLINE_EPOCH (${DEADLINE_HOURS} h after start)"
phase_end "compute_deadline"

# ---------------------------------------------------------------------------
# Phase: the two public eval manifests must exist (prepared in round 3; this
# pipeline never rewrites them).
# ---------------------------------------------------------------------------
phase_begin "check_eval_manifests"
for SET in formosaspeech cv-zhtw-test; do
  N=$(wc -l < "/work/eval/${SET}/manifest.jsonl" 2>/dev/null || echo 0)
  if [[ "$N" -lt 1 ]]; then
    fail "check_eval_manifests" "/work/eval/${SET}/manifest.jsonl missing or empty"
  fi
  log "eval manifest ${SET}: $N rows"
done
phase_end "check_eval_manifests"

# ---------------------------------------------------------------------------
# Phase: build the training mix -- round 3.2's exact arguments plus the user
# slot.
# ---------------------------------------------------------------------------
phase_begin "build_mix"
MIX_MANIFEST="$RUN_ROOT/train_mix.jsonl"
DEV_MANIFEST="$RUN_ROOT/dev.jsonl"
MIX_SUMMARY_JSON="$RUN_ROOT/mix_summary.json"
MULTI_WAV_DIR="$RUN_ROOT/multi_wav"
REUSE_MIX=0
if [[ "$RESUMING" == "1" && -s "$MIX_MANIFEST" && -s "$DEV_MANIFEST" && -s "$MIX_SUMMARY_JSON" ]]; then
  REUSE_MIX=1
  log "build_mix: RESUME, reusing the mix written by the earlier launch ($MIX_MANIFEST); the gates below still run on it"
fi
if [[ "$REUSE_MIX" != "1" ]]; then   # (body below is not re-indented, to keep the diff small)

CAP_ARGS=()
if [[ "$TRIAL" == "1" ]]; then
  CAP_ARGS=(--cap-total 400 --cap-seed 0)
fi
USER_ARGS=()
if [[ -n "$USER_MANIFEST" ]]; then
  USER_ARGS=(--user-manifest "$USER_MANIFEST" --user-audio-root "$USER_AUDIO_ROOT"
             --user-copies "$USER_COPIES")
fi

python3 /work/train/build_train_mix_r4.py \
  --synth-manifests-drop-source "$W/data/synth4/manifest.jsonl" \
  --dedupe-synth-by-text \
  --clean-cjk-labels \
  --no-oversample \
  --ntuml-train-manifest "$W/data/ntuml2021/train/manifest.jsonl" \
  --ntuml-audio-root "$W/data/ntuml2021/train" \
  --ntuml-sample-n 3000 \
  --extra-real-manifests-raw "$W/data/cv-zhtw/train/manifest.jsonl" \
  --dev-manifest-external "$W/data/cv-zhtw/dev/manifest.jsonl" --dev-sample-n 300 \
  --dev-holdout 0 --seed 0 \
  --normalise-labels \
  --multi-fraction 0.3 --multi-wav-dir "$MULTI_WAV_DIR" \
  --multi-max-seconds 28 --multi-gap-seconds 0.3 --multi-seed 31 \
  --out-mix "$MIX_MANIFEST" --out-dev "$DEV_MANIFEST" \
  --out-summary "$MIX_SUMMARY_JSON" \
  "${USER_ARGS[@]}" "${CAP_ARGS[@]}" >> "$LOG_DIR/${RUN_NAME}-build-mix.log" 2>&1
BM_STATUS=$?
if [[ "$BM_STATUS" != "0" ]]; then
  fail "build_mix" "build_train_mix_r4.py exited $BM_STATUS, see $LOG_DIR/${RUN_NAME}-build-mix.log"
fi
log "build_mix summary: $(cat "$MIX_SUMMARY_JSON")"
if [[ -n "$USER_MANIFEST" ]]; then
  N_USER=$(python3 -c "import json; print(json.load(open('$MIX_SUMMARY_JSON'))['n_user_in_mix'])")
  if [[ "$N_USER" -lt 1 ]]; then
    fail "build_mix" "a user manifest was given but n_user_in_mix=$N_USER"
  fi
fi
fi   # REUSE_MIX != 1
phase_end "build_mix"

# ---------------------------------------------------------------------------
# Phase: gates (round 3 CJK-space-CJK share == 0; round 3.1 label gate 0/0/0),
# over the WRITTEN mix and dev -- user rows included.
# ---------------------------------------------------------------------------
phase_begin "verify_label_cleaning"
MIX_CHECK=$(python3 /work/train/clean_labels.py --check-jsonl "$MIX_MANIFEST" --label train_mix)
DEV_CHECK=$(python3 /work/train/clean_labels.py --check-jsonl "$DEV_MANIFEST" --label dev)
log "label cleaning check: mix=$MIX_CHECK dev=$DEV_CHECK"
MIX_SHARE=$(echo "$MIX_CHECK" | python3 -c "import json,sys; print(json.load(sys.stdin)['share'])")
DEV_SHARE=$(echo "$DEV_CHECK" | python3 -c "import json,sys; print(json.load(sys.stdin)['share'])")
if [[ "$MIX_SHARE" != "0.0" || "$DEV_SHARE" != "0.0" ]]; then
  fail "verify_label_cleaning" "post-clean CJK-space-CJK share is not zero: mix_share=$MIX_SHARE dev_share=$DEV_SHARE"
fi

MIX_NORM=$(python3 /work/train/label_norm_r31.py --check-jsonl "$MIX_MANIFEST" --label train_mix)
DEV_NORM=$(python3 /work/train/label_norm_r31.py --check-jsonl "$DEV_MANIFEST" --label dev)
log "label normalisation gate: mix=$MIX_NORM dev=$DEV_NORM"
MIX_GATE=$(echo "$MIX_NORM" | python3 -c "import json,sys; print(json.load(sys.stdin)['gate_ok'])")
DEV_GATE=$(echo "$DEV_NORM" | python3 -c "import json,sys; print(json.load(sys.stdin)['gate_ok'])")
if [[ "$MIX_GATE" != "True" || "$DEV_GATE" != "True" ]]; then
  fail "verify_label_cleaning" "label normalisation gate FAILED: mix=$MIX_NORM dev=$DEV_NORM"
fi
phase_end "verify_label_cleaning"

# ---------------------------------------------------------------------------
# Phase: label construction check on the real tokenizer (round 3.1's gate).
# Its decoded examples are fixed public strings, never mix rows.
# ---------------------------------------------------------------------------
phase_begin "verify_label_ids"
# verify_labels_r5t.py = verify_labels_r31.py without its two round-3-history asserts,
# which are about openai/whisper-large-v3-turbo's tokenizer template (see its docstring).
python3 /work/train/verify_labels_r5t.py --mix "$MIX_MANIFEST" --base-model "$BASE_MODEL" \
  >> "$LOG_DIR/${RUN_NAME}-verify-labels.log" 2>&1
VL_STATUS=$?
if [[ "$VL_STATUS" != "0" ]]; then
  fail "verify_label_ids" "verify_labels_r5t.py exited $VL_STATUS, see $LOG_DIR/${RUN_NAME}-verify-labels.log"
fi
log "verify_label_ids: $(grep -E 'timestamp rows in' "$LOG_DIR/${RUN_NAME}-verify-labels.log" | tail -1)"
phase_end "verify_label_ids"

# ---------------------------------------------------------------------------
# Phase: round 3.2's prompt-conditioned decoder-example gate over EVERY row
# (CPU, no audio). --check-all prints counts only.
# ---------------------------------------------------------------------------
phase_begin "verify_prompt_items"
python3 /work/train/verify_items_r32.py --mix "$MIX_MANIFEST" --base-model "$BASE_MODEL" --check-all \
  >> "$LOG_DIR/${RUN_NAME}-verify-items.log" 2>&1
VI_STATUS=$?
if [[ "$VI_STATUS" != "0" ]]; then
  fail "verify_prompt_items" "verify_items_r32.py --check-all exited $VI_STATUS, see $LOG_DIR/${RUN_NAME}-verify-items.log"
fi
log "verify_prompt_items: $(grep -E 'CHECK-ALL OK' "$LOG_DIR/${RUN_NAME}-verify-items.log" | tail -1)"
phase_end "verify_prompt_items"

if [[ "$CHECKS_ONLY" == "1" ]]; then
  FINISHED_CLEANLY=1
  touch "$LOG_DIR/CHECKS_OK"
  log "R5T CHECKS-ONLY DONE (no training, no GPU)"
  exit 0
fi

# ---------------------------------------------------------------------------
# Phase: LoRA training with round 3.2's trainer and hyper-parameters, FRESH
# from $BASE_MODEL. Effective batch 32: DDP 2x16, or one GPU with
# --batch-size B x --grad-accum A (default 16 x 2, as round 4).
# ---------------------------------------------------------------------------
phase_begin "train"
INTERNAL_TRAIN_LOG="$LOG_DIR/${RUN_NAME}.log"
TRAIN_STDOUT_LOG="$LOG_DIR/${RUN_NAME}-train-stdout.log"

if [[ "$TRIAL" == "1" ]]; then
  DEV_LOSS_EVERY=1000
  CHECKPOINT_EVERY=10
  WARMUP_STEPS=5
  MAX_STEPS=20
else
  DEV_LOSS_EVERY=250
  CHECKPOINT_EVERY=250      # a full checkpoint is the resume point: at most 250 steps are lost
  WARMUP_STEPS=200
  MAX_STEPS=1793
fi

if [[ "$NPROC" -gt 1 ]]; then
  TORCHRUN_ARGS=(torchrun --nproc_per_node="$NPROC" --master_port=29514)
  GRAD_ACCUM=1
  BATCH=16
  if [[ -n "$BATCH_SIZE$GRAD_ACCUM_ARG" ]]; then
    fail "train" "--batch-size/--grad-accum are for a single GPU (DDP keeps 2 x 16)"
  fi
else
  TORCHRUN_ARGS=(python3)
  BATCH="${BATCH_SIZE:-16}"
  GRAD_ACCUM="${GRAD_ACCUM_ARG:-$(( 32 / BATCH ))}"
  if [[ $(( BATCH * GRAD_ACCUM )) -ne 32 ]]; then
    fail "train" "batch $BATCH x grad-accum $GRAD_ACCUM != 32 (round 3.2's effective batch)"
  fi
fi
log "train: base_model=$BASE_MODEL nproc=$NPROC batch=$BATCH grad_accum=$GRAD_ACCUM max_steps=$MAX_STEPS checkpoint_every=$CHECKPOINT_EVERY"

"${TORCHRUN_ARGS[@]}" /work/train/train_lora_r32.py \
  --manifests "$MIX_MANIFEST" \
  --dev-manifest "$DEV_MANIFEST" \
  --base-model "$BASE_MODEL" \
  --run-name "$RUN_NAME" \
  --models-dir "$MODELS_DIR" \
  --log-dir "$LOG_DIR" \
  --batch-size "$BATCH" --grad-accum "$GRAD_ACCUM" --lr 1e-4 \
  --warmup-steps "$WARMUP_STEPS" \
  --dev-loss-every "$DEV_LOSS_EVERY" \
  --checkpoint-every "$CHECKPOINT_EVERY" \
  --checkpoint-dir "$CKPT_DIR" --resume auto --keep-checkpoints 2 \
  --deadline-epoch "$TRAIN_DEADLINE_EPOCH" \
  --max-steps "$MAX_STEPS" \
  --lora-r 32 --lora-alpha 64 --lora-dropout 0.05 \
  --gradient-checkpointing \
  --seed 0 \
  --timestamp-fraction 0.5 \
  --prompt-fraction 0.5 \
  --hotwords-file /work/train/r32_live_hotwords.txt \
  --terms-file /work/train/r32_terms.txt \
  >> "$TRAIN_STDOUT_LOG" 2>&1
TRAIN_STATUS=$?
if [[ "$TRAIN_STATUS" != "0" ]]; then
  fail "train" "train_lora_r32.py (nproc=$NPROC) exited $TRAIN_STATUS, see $TRAIN_STDOUT_LOG and $INTERNAL_TRAIN_LOG"
fi

FINAL_ADAPTER_DIR="$MODELS_DIR/$RUN_NAME/final"
if [[ ! -d "$FINAL_ADAPTER_DIR" ]]; then
  fail "train" "train_lora_r32.py exited 0 but final adapter dir $FINAL_ADAPTER_DIR is missing"
fi

LAST_STEP_LINE=$(grep -E 'rank0:.*step=[0-9]+/' "$INTERNAL_TRAIN_LOG" | tail -1 || true)
STEPS_COMPLETED=$(echo "$LAST_STEP_LINE" | grep -oE 'step=[0-9]+' | head -1 | grep -oE '[0-9]+' || true)
FINAL_TRAIN_LOSS=$(echo "$LAST_STEP_LINE" | grep -oE 'loss=[0-9.]+' | head -1 | grep -oE '[0-9.]+' || true)
LAST_DEV_LINE=$(grep -E 'rank0:.*(DEV_LOSS|FINAL_DEV_LOSS)' "$INTERNAL_TRAIN_LOG" | tail -1 || true)
FINAL_DEV_LOSS=$(echo "$LAST_DEV_LINE" | grep -oE 'dev_loss=[0-9.]+' | tail -1 | grep -oE '[0-9.]+' || true)
STEPS_COMPLETED="${STEPS_COMPLETED:-unknown}"
FINAL_TRAIN_LOSS="${FINAL_TRAIN_LOSS:-unknown}"
FINAL_DEV_LOSS="${FINAL_DEV_LOSS:-unknown}"
log "train: nproc=$NPROC steps_completed=$STEPS_COMPLETED final_train_loss=$FINAL_TRAIN_LOSS final_dev_loss=$FINAL_DEV_LOSS stop=$(grep -oE 'stop_reason=[a-z_]+' "$INTERNAL_TRAIN_LOG" | tail -1)"
phase_end "train"

if [[ "$TRIAL" == "1" ]]; then
  FINISHED_CLEANLY=1
  touch "$DONE_MARKER"
  log "R5T TRIAL DONE (public data only; no merge, no eval)"
  exit 0
fi

# ---------------------------------------------------------------------------
# Phase: merge LoRA into the base model + convert to CT2 fp16 (round 3's
# merge_and_convert.sh, unchanged; its 4th argument names the base model).
# ---------------------------------------------------------------------------
phase_begin "merge_convert"
MERGED_DIR="$MODELS_DIR/${RUN_NAME}-merged-hf"
CT2_DIR="$MODELS_DIR/r5t-final-ct2"

bash /work/train/merge_and_convert.sh "$FINAL_ADAPTER_DIR" "$MERGED_DIR" "$CT2_DIR" "$BASE_MODEL" \
  >> "$LOG_DIR/${RUN_NAME}-merge-convert.log" 2>&1
MC_STATUS=$?
if [[ "$MC_STATUS" != "0" ]]; then
  fail "merge_convert" "merge_and_convert.sh exited $MC_STATUS, see $LOG_DIR/${RUN_NAME}-merge-convert.log"
fi
if ! grep -q "CT2 model loaded OK" "$LOG_DIR/${RUN_NAME}-merge-convert.log"; then
  fail "merge_convert" "merge_and_convert.sh exited 0 but its own faster-whisper load-check line is missing from the log"
fi
log "merge_convert: CT2 model ready at $CT2_DIR"
phase_end "merge_convert"

# ---------------------------------------------------------------------------
# Phase: evaluate r5t on the two PUBLIC sets, both decode modes, with and
# without the live hotwords string. Layout as round 3.2:
#   $EVAL_RESULTS_DIR/r5t/<ts|nots>[_hw]/<set>.jsonl
# r3.2's own hypotheses (eval/results/r32/r32/...) are only READ by the
# report phase, never re-decoded.
# ---------------------------------------------------------------------------
phase_begin "evaluate"
HOTWORDS_STR="$(cat /work/train/r32_live_hotwords.txt)"
if [[ -z "$HOTWORDS_STR" ]]; then
  fail "evaluate" "/work/train/r32_live_hotwords.txt is empty"
fi
log "evaluate: hotwords string ($(printf %s "$HOTWORDS_STR" | wc -c) bytes)"

if [[ ! -f "$CT2_DIR/model.bin" ]]; then
  fail "evaluate" "r5t CT2 model missing at $CT2_DIR"
fi
for HW in 0 1; do
  for MODE in ts nots; do
    MODE_ARGS=()
    if [[ "$MODE" == "nots" ]]; then MODE_ARGS=(--without-timestamps); fi
    HW_ARGS=(); MODE_KEY="$MODE"
    if [[ "$HW" == "1" ]]; then HW_ARGS=(--hotwords "$HOTWORDS_STR"); MODE_KEY="${MODE}_hw"; fi
    for SET in formosaspeech cv-zhtw-test; do
      AUDIO_ROOT="/work/eval/${SET}"
      if [[ "$SET" == "cv-zhtw-test" ]]; then AUDIO_ROOT="$W/data/cv-zhtw/test"; fi
      OUT="$EVAL_RESULTS_DIR/r5t/${MODE_KEY}/${SET}.jsonl"
      mkdir -p "$(dirname "$OUT")"
      python3 /work/eval/baseline_eval_r32.py \
        --model-id "$CT2_DIR" \
        --manifest "/work/eval/${SET}/manifest.jsonl" \
        --audio-root "$AUDIO_ROOT" \
        --out "$OUT" \
        --device cuda --compute-type float16 \
        "${MODE_ARGS[@]}" "${HW_ARGS[@]}" \
        >> "$LOG_DIR/${RUN_NAME}-eval-r5t-${MODE_KEY}-${SET}.log" 2>&1
      ES=$?
      if [[ "$ES" != "0" ]]; then
        fail "evaluate" "baseline_eval_r32.py failed on r5t/${MODE_KEY}/${SET} (exit $ES), see $LOG_DIR/${RUN_NAME}-eval-r5t-${MODE_KEY}-${SET}.log"
      fi
    done
  done
done
log "evaluate: wrote r5t hypotheses (no hotwords + hotwords), both decode modes, both sets"
phase_end "evaluate"

# ---------------------------------------------------------------------------
# Phase: report -- r3.2 and r4 (read-only, eval/results/r32, eval/results/r4) vs r5t, with
# make_r32_report.py's own stats() (CER, U+FFFD, doubled marks, full-width !).
# ---------------------------------------------------------------------------
phase_begin "report"
REPORT_MD="$EVAL_RESULTS_DIR/REPORT.md"
REPORT_NOTE="Mode: ${RUN_NAME}; steps_completed=${STEPS_COMPLETED}; final_train_loss=${FINAL_TRAIN_LOSS}; final_dev_loss=${FINAL_DEV_LOSS}; user_manifest=${USER_MANIFEST}."
python3 - "$EVAL_RESULTS_DIR" "$REPORT_MD" "$REPORT_NOTE" >> "$LOG_DIR/${RUN_NAME}-report.log" 2>&1 <<'PYEOF'
import os, sys
sys.path.insert(0, "/work/eval")
from make_r32_report import stats, SETS, MODES
results, out, note = sys.argv[1], sys.argv[2], sys.argv[3]
rows = [("r3.2", "/work/eval/results/r32", "r32"), ("r4", "/work/eval/results/r4", "r4"),
        ("r5t", results, "r5t")]
lines = ["# Round 5 teacher (Breeze-ASR-25 + LoRA) evaluation (public sets; beam 5, language zh, vad off)", "", note, "",
         "| Model | Decode mode | Hotwords | Eval set | n | CER % | lines with U+FFFD | U+FFFD chars | "
         "lines with doubled-mark run | `！` count |", "|---|---|---|---|---|---|---|---|---|---|"]
for label, base, key in rows:
    for okey, olabel in MODES:
        for hw in (0, 1):
            for sname, manifest in SETS:
                st = stats(os.path.join(base, key, okey + ("_hw" if hw else ""), f"{sname}.jsonl"), manifest)
                hwl = "yes" if hw else "no"
                if st is None:
                    lines.append(f"| {label} | {olabel} | {hwl} | {sname} | MISSING | | | | | |")
                    continue
                lines.append(f"| {label} | {olabel} | {hwl} | {sname} | {st['n']} | {st['cer']:.2f} | "
                             f"{st['l_fffd']} | {st['c_fffd']} | {st['l_dbl']} | {st['excl']} |")
with open(out, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
print("\n".join(lines))
PYEOF
RP_STATUS=$?
if [[ "$RP_STATUS" != "0" ]]; then
  fail "report" "report step exited $RP_STATUS, see $LOG_DIR/${RUN_NAME}-report.log"
fi
log "report: wrote $REPORT_MD"
phase_end "report"

FINISHED_CLEANLY=1
touch "$DONE_MARKER"
log "R5T PIPELINE DONE"
