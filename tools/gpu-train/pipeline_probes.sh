#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Two probes from r7.1 (#292), never published: the control of 23 December (pipeline_r8.sh control) with other prompts and nothing
# else changed. Runs inside the container that launch_probes.sh starts.
#
#   pipeline_probes.sh data                 CPU: the side files control, N and H (probe_prompts.py), and every check
#   pipeline_probes.sh control|N|H [--smoke N]   1,200 steps from r7.1's merged weights, then merge and convert; the same command resumes
#
# The same as the control: list, dev set and its prompts, seed, steps, learning rate, noise, SpecAugment, CTC, full windows, time stamps.
# `control --smoke 20` is a proof of the code: its losses must be those of the control's own log.
# SET=stock: other arms, another start and another list, everything else as above; see below.
# Privacy: nothing here prints a training label or a prompt (counts, hashes and losses only).
set -euo pipefail
STEP="${1:?data, control, N or H}"; shift
SMOKE=0
[[ "${1:-}" != "--smoke" ]] || SMOKE="${2:?--smoke needs a step count}"
[[ "$(id -u)" != "0" ]] || { echo "pipeline_probes.sh: running as root; use launch_probes.sh" >&2; exit 2; }
umask 077
C="$(dirname "$(readlink -f "$0")")"
SET="${SET:-probes}"
R=/work/r81/$SET
IN=/work/r81/in DATA=$R/data
WORDS=(--hotwords-file /work/train/r32_live_hotwords.txt --terms-file /work/train/r32_terms.txt)
if [[ "$SET" == stock ]]; then
  # A (no prompt), B (only prompts that help), D (r8.1's candidate list as it is): from the stock model, on that list's rows, a run of 1,200 steps of its own.
  # Its dev set and that set's mixed prompts are the same for the three. The LAST step is kept, checkpoints as in the round
  KNOWN=" A B D " LIST=/work/r81/data START=openai/whisper-large-v3-turbo EVERY=250 KEEP=3
else
  KNOWN=" control N H " LIST=/work/train/r7data/r71 START=/work/models/r7/r7.1/r7.1-bestdev-merged-hf EVERY=200 KEEP=2
fi
mkdir -p "${HOME:?}"
(cd "$LIST" && sha256sum --status -c GATES_OK) || { echo "$LIST is not the list that passed its gates" >&2; exit 1; }

if [[ "$STEP" == data && "$SET" == stock ]]; then
  # prompts-B.jsonl is there: row_prompts.py --lists helping --texts helping, the same draw as the list's own prompts
  BASE=openai/whisper-large-v3-turbo X=/w/c71/r6bc/data
  ln -f "$LIST/prompts.jsonl" "$DATA/prompts-D.jsonl" 2> /dev/null || cp "$LIST/prompts.jsonl" "$DATA/prompts-D.jsonl"
  cp "$LIST/dev-prompts.jsonl" "$DATA/dev-prompts.jsonl"
  python3 "$C/prompt_arms.py" --mix "$LIST/train_mix.jsonl" --mixed "$DATA/prompts-D.jsonl" --helping "$DATA/prompts-B.jsonl" --none "$DATA/prompts-A.jsonl"
  for arm in B A D; do
    python3 "$C/verify_items_r81.py" --mix "$LIST/train_mix.jsonl" --prompts "$DATA/prompts-$arm.jsonl" --base-model "$BASE"
    (cd "$DATA" && sha256sum "prompts-$arm.jsonl" dev-prompts.jsonl > "GATES_OK-$arm" && cat "GATES_OK-$arm")
  done
  # the limits are those of the mixed list; which of them cannot fit A and B is said in their records, none is changed. D's count is the list's own
  for arm in B A; do
    python3 "$C/data_sense.py" --mix "$LIST/train_mix.jsonl" --prompts "$DATA/prompts-$arm.jsonl" --lectures /work/data/ntuml2021/train/manifest.jsonl \
      --judged /work/eval/ntuml2021/manifest.jsonl /w/r8-shortwin/ctx/L.jsonl "$X/cv300/manifest.jsonl" "$X/longref/manifest.jsonl" /work/eval/v3t87/own/records.jsonl \
      /w/private-r7eval/heldout413/manifest.jsonl /work/r81/judging/near-sound.jsonl /work/r81/judging/names.jsonl "$LIST/dev.jsonl" \
      --names "$IN/names-set.json" "$IN/names2-set.json" --list-words "$LIST/list-words.txt" --cedict "$IN/cedict.txt.gz" --base-model "$BASE" \
      --passes 0.48 --limits "$C/data_sense_r81.json" --out "$DATA/data_sense-$arm.json" || true
  done
  echo "DATA DONE"
  exit 0
fi

if [[ "$STEP" == data ]]; then
  X=/w/c71/r6bc/data BASE=openai/whisper-large-v3-turbo LECTURES=/work/data/ntuml2021/train/manifest.jsonl
  JUDGED=(/work/eval/ntuml2021/manifest.jsonl /w/r8-shortwin/ctx/L.jsonl "$X/cv300/manifest.jsonl" "$X/longref/manifest.jsonl"
          /work/eval/v3t87/own/records.jsonl /w/private-r7eval/heldout413/manifest.jsonl
          /work/r81/judging/near-sound.jsonl /work/r81/judging/names.jsonl "$LIST/dev.jsonl")
  NAMES=("$IN/names-set.json" "$IN/names2-set.json")
  mkdir -p "$DATA"
  for arm in ${ARMS:-control N H}; do
    [[ ! -e $R/models/probe-$arm ]] || { echo "probe $arm has trained on this file; it stays" >&2; exit 3; }
    rm -f "$DATA/GATES_OK-$arm"
    DRAWN=()
    if [[ "$arm" == H ]]; then
      python3 "$C/list_words.py" --word-counts "$IN/word-counts.tsv" --cedict "$IN/cedict.txt.gz" --out "$DATA/list-words.txt"
      python3 "$C/row_prompts.py" --mix "$LIST/train_mix.jsonl" --uses 1 --labels-as-they-are --fewer-lists 2 --lectures "$LECTURES" --judged "${JUDGED[@]}" \
        --corpus /w/r81-decode/keep-out/fs-text.jsonl --forbidden "${NAMES[@]}" --word-counts "$IN/word-counts.tsv" --list-words "$DATA/list-words.txt" \
        --cedict "$IN/cedict.txt.gz" "${WORDS[@]}" --base-model "$BASE" --seed 0 --out "$DATA/drawn-H.jsonl"
      DRAWN=(--drawn "$DATA/drawn-H.jsonl")
    fi
    python3 "$C/probe_prompts.py" "$arm" --mix "$LIST/train_mix.jsonl" "${WORDS[@]}" ${DRAWN[@]+"${DRAWN[@]}"} --out "$DATA/prompts-$arm.jsonl"
    if [[ "$arm" == control ]]; then                       # the dev set keeps the control's prompts in every arm: one measure picks the checkpoint
      python3 "$C/probe_prompts.py" control --mix "$LIST/dev.jsonl" "${WORDS[@]}" --out "$DATA/dev-prompts.jsonl"
      for list in train_mix:prompts-control dev:dev-prompts; do
        python3 "$C/verify_items_r81.py" --mix "$LIST/${list%:*}.jsonl" --same-as /w/r8-shortwin/repo/tools/gpu-train/train_lora_r32.py --own-draw \
          --prompts "$DATA/${list#*:}.jsonl" "${WORDS[@]}" --base-model "$BASE"
      done
    else
      python3 "$C/verify_items_r81.py" --mix "$LIST/train_mix.jsonl" --prompts "$DATA/prompts-$arm.jsonl" --base-model "$BASE"
    fi
    [[ -s "$DATA/list-words.txt" ]] || python3 "$C/list_words.py" --word-counts "$IN/word-counts.tsv" --cedict "$IN/cedict.txt.gz" --out "$DATA/list-words.txt"
    # the limits are those of r8.1's list; which of them do not fit a probe is said in its record, none is changed here
    python3 "$C/data_sense.py" --mix "$LIST/train_mix.jsonl" --prompts "$DATA/prompts-$arm.jsonl" --lectures "$LECTURES" --judged "${JUDGED[@]}" \
      --names "${NAMES[@]}" --list-words "$DATA/list-words.txt" --cedict "$IN/cedict.txt.gz" --base-model "$BASE" --passes 0.49 \
      --limits "$C/data_sense_r81.json" --out "$DATA/data_sense-$arm.json" || true
    (cd "$DATA" && sha256sum "prompts-$arm.jsonl" dev-prompts.jsonl > "GATES_OK-$arm" && cat "GATES_OK-$arm")
  done
  echo "DATA DONE"
  exit 0
fi

[[ "$KNOWN" == *" $STEP "* ]] || { echo "pipeline_probes.sh: unknown step $STEP" >&2; exit 2; }
(cd "$DATA" && sha256sum --status -c "GATES_OK-$STEP") || { echo "the side files are not those that were checked" >&2; exit 1; }
RUN="probe-$STEP" EXTRA=()
if [[ "$SMOKE" != 0 ]]; then RUN="smoke-$STEP"; EVERY="$SMOKE"; EXTRA=(--stop-at-step "$SMOKE"); fi
MODELS="$R/models/$RUN" LOGS="$R/logs/$RUN" CKPT="$R/models/$RUN/$RUN/checkpoints"
mkdir -p "$MODELS" "$LOGS"
rm -f "$LOGS/DONE" "$LOGS/FAILED"
log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" >> "$LOGS/pipeline.log"; }
PHASE=startup
trap 'ec=$?; [[ -f "$LOGS/DONE" ]] || { log "FAILED in phase=$PHASE (exit $ec)"; echo "phase=$PHASE exit=$ec" > "$LOGS/FAILED"; }' EXIT
log "run=$RUN start=$START ${EXTRA[*]-}"
PHASE=train
python3 "$C/train_lora_r32.py" \
  --manifests "$LIST/train_mix.jsonl" --dev-manifest "$LIST/dev.jsonl" \
  --row-prompts "$DATA/prompts-$STEP.jsonl" --dev-row-prompts "$DATA/dev-prompts.jsonl" \
  --base-model "$START" --run-name "$RUN" --models-dir "$MODELS" --log-dir "$LOGS" \
  --batch-size 16 --grad-accum 2 --lr 1e-4 --warmup-steps 200 --lr-decay cosine \
  --dev-loss-every "$EVERY" --checkpoint-every "$EVERY" \
  --checkpoint-dir "$CKPT" --resume auto --keep-checkpoints "$KEEP" --keep-best-dev --max-steps 1200 ${EXTRA[@]+"${EXTRA[@]}"} \
  --lora-r 32 --lora-alpha 64 --lora-dropout 0.1 --weight-decay 0.05 \
  --ctc-weight 0.1 --ctc-targets chars --ctc-norm frames --ctc-warmup-steps 300 --max-grad-norm 1.0 \
  --spec-augment --freq-mask-param 15 --num-freq-masks 2 --time-mask-param 50 --num-time-masks 2 \
  --gradient-checkpointing --seed 0 --timestamp-fraction 0.5 --prompt-fraction 0.5 "${WORDS[@]}" \
  --noise-pool /work/data/noise-pool-r7.1/manifest.jsonl --noise-prob 0.5 --noise-snr-min 0 --noise-snr-max 30 \
  --short-window-share 0 >> "$LOGS/train-stdout.log" 2>&1
STOP="$(grep -oE 'stop_reason=[a-z_]+' "$LOGS/$RUN.log" | tail -1)"
log "train: $STOP"
if [[ "$SMOKE" != 0 ]]; then touch "$LOGS/DONE"; exit 0; fi
[[ "$STOP" == "stop_reason=max_steps" ]] || { log "stopped before the last step: launch the same command again"; exit 1; }
PHASE=merge_convert
FROM=(--best-dev "$CKPT")
[[ "$SET" != stock ]] || FROM=("$MODELS/$RUN/final")
bash "$C/merge_and_convert.sh" "${FROM[@]}" "$MODELS/merged-hf" "$MODELS/ct2" "$START" >> "$LOGS/merge-convert.log" 2>&1
grep -q "CT2 model loaded OK" "$LOGS/merge-convert.log"
PHASE=ggml
GGML_TOOLS=/w/r81-decode/ggml-tools bash "$C/to_ggml.sh" "$MODELS/merged-hf" "$MODELS/$RUN-q8_0.bin" q8_0 >> "$LOGS/merge-convert.log" 2>&1
log "ready: $MODELS/merged-hf and $RUN-q8_0.bin"
touch "$LOGS/DONE"
