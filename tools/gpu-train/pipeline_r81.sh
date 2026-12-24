#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# whisper-turbo-zhtw-r8.1 (#292, #293): r7.1's sounds and recipe, taught rightly. Runs inside the container that
# launch_r81.sh starts.
#
#   pipeline_r81.sh data             CPU: the list, the prompts of every use, the dev set, and every gate
#   pipeline_r81.sh train [--smoke N]  GPU: the training, then merge and convert; the same command resumes it
#
# What differs from r7.1 (pipeline_r7.sh r71), each behind a value of its own:
#   leave_out.py                      no row that holds a judged sentence
#   lecture_case.py [--letters]       the English of the lecture labels with its true capitals
#   one_form.py                       臺 and not 台, 裡 and not 裏: labels, lists and texts in the program's own form
#   build_joined_rows.py --seams      not used (the maintainer, 2026-12-24): only when `recipe` asks for joined rows, and then for short windows too
#   more_rows.py                      the clips with a said Latin term more often, each time with a list
#   row_prompts.py -> --row-prompts   what stands in the prompt, a new draw for every use
#   build_dev_r81.py                  the set that picks the checkpoint
#   --keep-checkpoints 3              for the average of the last three
# Held equal to r7.1: base model, seed 0, 1.5 passes, learning rate and its curve, LoRA, CTC, SpecAugment, noise, full
# windows. Seed 1 is never used: the order of pass e comes from seed + e, so it would begin with seed 0's second pass.
# Privacy: nothing here prints a training label or a prompt (counts, hashes and losses only).
set -euo pipefail
STEP="${1:?data or train}"; shift
SMOKE=0
[[ "${1:-}" != "--smoke" ]] || SMOKE="${2:?--smoke needs a step count}"
[[ "$(id -u)" != "0" ]] || { echo "pipeline_r81.sh: running as root; use launch_r81.sh" >&2; exit 2; }
umask 077                                  # list, prompts and checkpoints hold the user's words and voice
C="$(dirname "$(readlink -f "$0")")"
R=/work/r81
IN=$R/in DATA=$R/data BASE=openai/whisper-large-v3-turbo
OLD=/work/train/r7data/r71                 # r7.1's checked mix: r8's 78,347 single rows
LECTURES=/work/data/ntuml2021/train/manifest.jsonl
X=/w/c71/r6bc/data                         # /w: the whole training directory, read-only, for what is judged on
JUDGED=(/work/eval/ntuml2021/manifest.jsonl /w/r8-shortwin/ctx/L.jsonl "$X/cv300/manifest.jsonl" "$X/longref/manifest.jsonl"
        /work/eval/v3t87/own/records.jsonl /w/private-r7eval/heldout413/manifest.jsonl
        $R/judging/near-sound.jsonl $R/judging/names.jsonl)
NAMES=("$IN/names-set.json" "$IN/names2-set.json")   # the names that judge the model, both halves
CORPUS=/w/r81-decode/keep-out/fs-text.jsonl  # FormosaSpeech, kept for judging
WORDS=(--hotwords-file /work/train/r32_live_hotwords.txt --terms-file /work/train/r32_terms.txt)
TABLES=(--by-sentence "$IN/by-sentence.tsv" --table "$IN/cased.tsv")
mkdir -p "${HOME:?}"
# What may still change stands in one place, `recipe` in data_sense_r81.json, with its limits beside it: by what factor there are fewer lists,
# the share of joined rows, the share of short windows. A list built with one recipe is trained with that one.
recipe() { python3 -c 'import json, sys; print(json.load(open(sys.argv[2], encoding="utf-8"))["recipe"][sys.argv[1]])' "$1" "$2"; }

if [[ "$STEP" == data ]]; then
  [[ ! -e $R/models/r8.1 ]] || { echo "r8.1 has trained on this data; it stays" >&2; exit 3; }
  mkdir -p "$DATA"
  rm -f "$DATA/GATES_OK" "$DATA/START_OK"
  # the recipe and its limits as this list is built and counted with them, beside it; PROMPTS (mixed, helping, none) takes another pair of lists and
  # texts, idle: helping texts, and helping lists with a few useless ones
  LIMITS="$DATA/limits.json"
  python3 -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as f: limits = json.load(f)
if sys.argv[2]: limits["recipe"].update(lists=sys.argv[2], texts="helping" if sys.argv[2] == "idle" else sys.argv[2])
with open(sys.argv[3], "w", encoding="utf-8") as f: json.dump(limits, f, ensure_ascii=False, indent=1)
sys.path.insert(0, sys.argv[4]); import data_sense; print(limits["recipe"], len(data_sense.limits_of(limits)), "limits")' "$C/data_sense_r81.json" "${PROMPTS:-}" "$LIMITS" "$C"
  (cd "$OLD" && sha256sum --status -c GATES_OK) || { echo "r7.1's mix is not the one that passed its gates" >&2; exit 1; }
  echo "== labels"
  python3 "$C/leave_out.py" --mix "$OLD/train_mix.jsonl" --checks "$IN/leave-out.txt" --out "$DATA/kept.jsonl"
  python3 "$C/lecture_case.py" --mix "$DATA/kept.jsonl" "${TABLES[@]}" --letters --out "$DATA/cased.jsonl" \
    --summary "$DATA/case.json"
  [[ "$(recipe one_form "$LIMITS")" == True ]] && FORM=() || FORM=(--off)
  python3 "$C/one_form.py" --mix "$DATA/cased.jsonl" --out "$DATA/single.jsonl" --summary "$DATA/one-form.json" ${FORM[@]+"${FORM[@]}"}
  (cd "$DATA" && sha256sum single.jsonl > SINGLE_OK)
  JOINED="$(recipe joined "$LIMITS")" FEWER="$(recipe fewer_lists "$LIMITS")"
  echo "== joined rows ($JOINED), lists divided by $FEWER"
  if [[ "$JOINED" =~ ^0(\.0*)?$ ]]; then cp "$DATA/single.jsonl" "$DATA/joined-mix.jsonl"; else
  python3 "$C/build_joined_rows.py" --seams --share "$JOINED" --mix "$DATA/single.jsonl" --gates "$DATA/SINGLE_OK" \
    --cv-tsv-dir /work/data/cv25-zhtw/source --workers 8 \
    --heldout "cv300=$X/cv300/manifest.jsonl:$X/cv300" --heldout "long43=$X/longref/manifest.jsonl:$X/longref" \
    --heldout "ntuml300=${JUDGED[0]}:/work/eval/ntuml2021" \
    --heldout "own50=/work/eval/v3t87/own/records.jsonl:/work/eval/v3t87/own/wav" \
    --heldout "held413=/w/private-r7eval/heldout413/manifest.jsonl:/w/private-r7eval/heldout413" \
    --heldout "dev=$OLD/dev.jsonl:/" \
    --wav-dir "$DATA/wav" --out-mix "$DATA/joined-mix.jsonl" --out-summary "$DATA/joined.json" > "$DATA/joined.log" 2>&1
  fi
  echo "== more rows with a said term"
  python3 "$C/list_words.py" --word-counts "$IN/word-counts.tsv" --cedict "$IN/cedict.txt.gz" --out "$DATA/list-words.txt"
  LISTS="$(recipe lists "$LIMITS")" TEXTS="$(recipe texts "$LIMITS")"
  if [[ "$LISTS" == none ]]; then cp "$DATA/joined-mix.jsonl" "$DATA/train_mix.jsonl"; else        # these rows are there for their lists
  python3 "$C/more_rows.py" --mix "$DATA/joined-mix.jsonl" --word-counts "$IN/word-counts.tsv" --cedict "$IN/cedict.txt.gz" \
    --list-words "$DATA/list-words.txt" --forbidden "${NAMES[@]}" --out "$DATA/train_mix.jsonl"
  fi
  echo "== dev set"
  python3 "$C/build_dev_r81.py" --dev "$OLD/dev.jsonl" --mix "$DATA/train_mix.jsonl" --lectures "$LECTURES" --judged "${JUDGED[@]}" \
    --forbidden "${NAMES[@]}" "${TABLES[@]}" --wav-dir "$DATA/dev-wav" --out "$DATA/dev.jsonl"
  echo "== prompts"
  MORE=(--lectures "$LECTURES" --judged "${JUDGED[@]}" --corpus "$CORPUS" "${TABLES[@]}" --forbidden "${NAMES[@]}" --word-counts "$IN/word-counts.tsv"
        --list-words "$DATA/list-words.txt" --cedict "$IN/cedict.txt.gz" "${WORDS[@]}" --base-model "$BASE" --seed 0 --fewer-lists "$FEWER")
  # the dev set keeps mixed prompts whatever the recipe says: it asks whether the model can use one, and whether it can leave one alone
  python3 "$C/row_prompts.py" --mix "$DATA/train_mix.jsonl" --uses 2 "${MORE[@]}" --lists "$LISTS" --texts "$TEXTS" --judged "${JUDGED[@]}" "$DATA/dev.jsonl" --out "$DATA/prompts.jsonl"   # argparse takes the last of the two
  python3 "$C/row_prompts.py" --mix "$DATA/train_mix.jsonl" --rows "$DATA/dev.jsonl" --uses 1 "${MORE[@]}" --out "$DATA/dev-prompts.jsonl"
  echo "== gates"
  for list in train_mix dev; do
    python3 -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as f, open(sys.argv[2], "w", encoding="utf-8") as out:
    out.writelines(line for line in f if json.loads(line)["text"].strip())' "$DATA/$list.jsonl" "$DATA/speech.jsonl"
    python3 "$C/clean_labels.py" --check-jsonl "$DATA/speech.jsonl" --label "$list" | tee "$DATA/$list-gates.log" \
      | grep -q '"n_spaced": 0,' || { echo "gate: spaces between CJK characters in $list" >&2; exit 1; }
    python3 "$C/label_norm_r31.py" --check-jsonl "$DATA/speech.jsonl" --label "$list" | tee -a "$DATA/$list-gates.log" \
      | grep -q '"gate_ok": true' || { echo "gate: label normalisation in $list" >&2; exit 1; }
  done
  rm -f "$DATA/speech.jsonl" "$DATA/kept.jsonl" "$DATA/cased.jsonl"
  python3 "$C/verify_items_r81.py" --mix "$DATA/train_mix.jsonl" --prompts "$DATA/prompts.jsonl" --base-model "$BASE"
  python3 "$C/verify_items_r81.py" --mix "$DATA/dev.jsonl" --prompts "$DATA/dev-prompts.jsonl" --base-model "$BASE"
  python3 "$C/data_sense.py" --mix "$DATA/train_mix.jsonl" --prompts "$DATA/prompts.jsonl" --lectures "$LECTURES" \
    --judged "${JUDGED[@]}" "$DATA/dev.jsonl" --names "${NAMES[@]}" --list-words "$DATA/list-words.txt" --cedict "$IN/cedict.txt.gz" --base-model "$BASE" --limits "$LIMITS" --out "$DATA/data_sense.json"
  (cd "$DATA" && sha256sum train_mix.jsonl dev.jsonl prompts.jsonl dev-prompts.jsonl data_sense.json | tee GATES_OK)
  exit 0
fi

[[ "$STEP" == train ]] || { echo "pipeline_r81.sh: unknown step $STEP" >&2; exit 2; }
bash "$C/start_ok.sh" "$DATA" || exit 2
(cd "$DATA" && sha256sum --status -c GATES_OK) || { echo "the data are not what passed the gates" >&2; exit 1; }
# 1.5 passes, as every round since r6, so a single clip is used as often as in r8
MAX_STEPS="$(python3 -c 'import sys; print(round(1.5 * sum(1 for _ in open(sys.argv[1], encoding="utf-8")) / 32))' "$DATA/train_mix.jsonl")"
RUN=r8.1 EVERY=250 EXTRA=()
if [[ "$SMOKE" != 0 ]]; then RUN=smoke; EVERY="$SMOKE"; EXTRA=(--stop-at-step "$SMOKE"); fi
MODELS="$R/models/$RUN" LOGS="$R/logs/$RUN" CKPT="$R/models/$RUN/$RUN/checkpoints"
mkdir -p "$MODELS" "$LOGS"
rm -f "$LOGS/DONE" "$LOGS/FAILED"
log() { echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $*" >> "$LOGS/pipeline.log"; }
PHASE=startup
trap 'ec=$?; [[ -f "$LOGS/DONE" ]] || { log "FAILED in phase=$PHASE (exit $ec)"; echo "phase=$PHASE exit=$ec" > "$LOGS/FAILED"; }' EXIT
log "run=$RUN base=$BASE max_steps=$MAX_STEPS ${EXTRA[*]-}"
PHASE=train
python3 "$C/train_lora_r32.py" \
  --manifests "$DATA/train_mix.jsonl" --row-prompts "$DATA/prompts.jsonl" \
  --dev-manifest "$DATA/dev.jsonl" --dev-row-prompts "$DATA/dev-prompts.jsonl" \
  --base-model "$BASE" --run-name "$RUN" --models-dir "$MODELS" --log-dir "$LOGS" \
  --batch-size 16 --grad-accum 2 --lr 1e-4 --warmup-steps 200 --lr-decay cosine \
  --dev-loss-every "$EVERY" --checkpoint-every "$EVERY" \
  --checkpoint-dir "$CKPT" --resume auto --keep-checkpoints 3 --keep-best-dev --max-steps "$MAX_STEPS" ${EXTRA[@]+"${EXTRA[@]}"} \
  --lora-r 32 --lora-alpha 64 --lora-dropout 0.1 --weight-decay 0.05 \
  --ctc-weight 0.1 --ctc-targets chars --ctc-norm frames --ctc-warmup-steps 300 --max-grad-norm 1.0 \
  --spec-augment --freq-mask-param 15 --num-freq-masks 2 --time-mask-param 50 --num-time-masks 2 \
  --gradient-checkpointing --seed 0 "${WORDS[@]}" \
  --noise-pool /work/data/noise-pool-r7.1/manifest.jsonl --noise-prob 0.5 --noise-snr-min 0 --noise-snr-max 30 \
  --short-window-share "$(recipe short_windows "$DATA/data_sense.json")" >> "$LOGS/train-stdout.log" 2>&1
STOP="$(grep -oE 'stop_reason=[a-z_]+' "$LOGS/$RUN.log" | tail -1)"
log "train: $STOP"
if [[ "$SMOKE" != 0 ]]; then touch "$LOGS/DONE"; exit 0; fi
[[ "$STOP" == "stop_reason=max_steps" ]] || { log "stopped before the last step: launch the same command again"; exit 1; }
PHASE=merge_convert
bash "$C/merge_and_convert.sh" --best-dev "$CKPT" "$MODELS/merged-hf" "$MODELS/ct2" "$BASE" >> "$LOGS/merge-convert.log" 2>&1
grep -q "CT2 model loaded OK" "$LOGS/merge-convert.log"
log "merged model ready: $MODELS/merged-hf"
touch "$LOGS/DONE"
