#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launch one step of r6 (#111) in a container on the GPU machine: pipeline_r6.sh says what each does.
#
#   launch_r6.sh mix                    build the training mix and run its gates (CPU)
#   launch_r6.sh a|b                    the full run of arm A (recipe + data) or arm B (A + distillation);
#                                       detached; the SAME command again resumes it
#   launch_r6.sh a|b --smoke N [...]    N steps of the same run under another name, in the foreground
#
# Directories, all below $GPU_TRAIN_DIR (default ~/gpu-train):
#   train/r6        this directory's scripts          train/r6data/<mix>   the mix (mode 700)
#   private-r6      the user's clips (mode 700): user_set.jsonl + wav/
# Options for every step:
#   --mix NAME            name of the mix directory (default: main)
#   --extra-user-dir DIR  one more user set, appended to the mix; with `mix` only (give the new mix its own
#                         --mix NAME, then name it again when launching the arms)
# GPU 1 only. It must be idle, or nothing is started.
set -euo pipefail
STEP="${1:?mix, a or b}"; shift
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
MIX=main
EXTRA=""
SMOKE=0
PASS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mix) MIX="${2:?--mix needs a name}"; shift ;;
    --extra-user-dir) EXTRA="$(realpath -e -- "${2:?--extra-user-dir needs a directory}")"; shift ;;
    --smoke) SMOKE="${2:?--smoke needs a step count}"; PASS+=(--smoke "$2"); shift ;;
    *) PASS+=("$1") ;;
  esac
  shift
done
case "$STEP" in mix|a|b) ;; *) echo "launch_r6.sh: unknown step $STEP" >&2; exit 2 ;; esac
[[ "$MIX" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "launch_r6.sh: bad mix name" >&2; exit 2; }

private() {  # $1 = directory that must exist with mode 700
  [[ -d "$1" ]] || { echo "launch_r6.sh: missing $1" >&2; exit 2; }
  [[ "$(stat -c %a "$1")" == "700" ]] || { echo "launch_r6.sh: $1 must be mode 700" >&2; exit 2; }
}
private "$W/private-r6"
private "$W/train/r6data"
NAME="r6-$STEP"
# The containers write as the calling user; the data, the user's clips and the caches are read-only.
ARGS=(--user "$(id -u):$(id -g)" -e HOME=/tmp/home -e HF_HOME=/tmp/home/.cache/huggingface
      -e HF_HUB_CACHE=/hf-cache -e TRANSFORMERS_CACHE=/hf-cache -e HF_HUB_OFFLINE=1
      -e PYTHONDONTWRITEBYTECODE=1 -e OMP_NUM_THREADS=8
      -v "$W/train":/work/train -v "$W/data":/work/data:ro -v "$W/eval":/work/eval:ro
      -v "$W/train/hf-cache":/hf-cache:ro -v "$W/private-r6":/work/user:ro -w /work/train)

if [[ "$STEP" == "mix" ]]; then
  # A mix an arm has trained on must stay: rebuilding it would make the arm's checkpoints unusable.
  if [[ -s "$W/train/r6data/$MIX/GATES_OK" ]] && compgen -G "$W/models/r6/r6[ab]/r6[ab]/checkpoints/ckpt-*" > /dev/null; then
    echo "launch_r6.sh: an arm has checkpoints already; build the new mix under another name (--mix NAME)" >&2; exit 3
  fi
  if [[ -n "$EXTRA" ]]; then
    private "$EXTRA"
    ARGS+=(-v "$EXTRA":/work/user-extra:ro)
    PASS+=(--extra-user)
  fi
  docker run --rm --name "$NAME" "${ARGS[@]}" breeze-train:cu124 \
    nice -n 19 bash /work/train/r6/pipeline_r6.sh mix --mix "$MIX" ${PASS[@]+"${PASS[@]}"}
  [[ -z "$EXTRA" ]] || printf '%s\n' "$EXTRA" > "$W/train/r6data/$MIX/extra_user_dir"
  exit 0
fi
[[ -z "$EXTRA" ]] || { echo "launch_r6.sh: --extra-user-dir belongs to the mix step" >&2; exit 2; }
[[ -s "$W/train/r6data/$MIX/GATES_OK" ]] || { echo "launch_r6.sh: no checked mix $MIX (run: launch_r6.sh mix)" >&2; exit 2; }
# The extra clips keep their container path, so a mix built with them needs the mount here too.
if [[ -s "$W/train/r6data/$MIX/extra_user_dir" ]]; then
  EXTRA="$(cat "$W/train/r6data/$MIX/extra_user_dir")"
  private "$EXTRA"
  ARGS+=(-v "$EXTRA":/work/user-extra:ro)
fi

MEM1="$(/usr/bin/nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits | awk -F', *' '$1 == 1 {print $2}')"
[[ "$MEM1" =~ ^[0-9]+$ ]] || { echo "launch_r6.sh: could not read GPU 1's memory" >&2; exit 2; }
[[ "$MEM1" -lt 100 ]] || { echo "launch_r6.sh: GPU 1 is in use (${MEM1} MiB); not launching" >&2; exit 4; }
mkdir -p "$W/models/r6" "$W/logs/train/r6"
ARGS+=(--gpus device=1 --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw"
       -v "$W/models":/work/models:ro -v "$W/models/r6":/work/models/r6 -v "$W/logs":/work/logs)
MODE=(-d)
[[ "$SMOKE" == "0" ]] || { MODE=(); NAME="r6-smoke-$STEP"; }
exec docker run --rm ${MODE[@]+"${MODE[@]}"} --name "$NAME" "${ARGS[@]}" breeze-train:cu124 \
  bash /work/train/r6/pipeline_r6.sh "$STEP" --mix "$MIX" ${PASS[@]+"${PASS[@]}"}
