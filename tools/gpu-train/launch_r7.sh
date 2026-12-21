#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launch one step of r7 (#177) in a container on the GPU machine: pipeline_r7.sh says what each does.
#
#   launch_r7.sh mix-noaug|mix-r7|mix-r71  build that arm's mix from r6's and run its gates (CPU)
#   launch_r7.sh noaug|r7|r71              the full run of the arm; detached; the SAME command resumes it
#   launch_r7.sh noaug|r7|r71 --smoke N [...]  N steps of the same run under another name, in the foreground
#
# Directories, all below $GPU_TRAIN_DIR (default ~/gpu-train):
#   train/r7        this directory's scripts (and r7-drop-ntuml.sha)
#   train/r6data/main   r6's checked mix, which both arms start from
#   train/r7data/<arm>  the arm's mix (mode 700)          data/noise-pool-r7   the noise pool (public)
#   private-r6      the user's clips (mode 700), which r6's mix names
# GPU 1 only. It must be idle, or nothing is started.
set -euo pipefail
STEP="${1:?mix-noaug, mix-r7, mix-r71, noaug, r7 or r71}"; shift
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
SMOKE=0
PASS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --smoke) SMOKE="${2:?--smoke needs a step count}"; PASS+=(--smoke "$2"); shift ;;
    *) PASS+=("$1") ;;
  esac
  shift
done
case "$STEP" in mix-noaug|mix-r7|mix-r71|noaug|r7|r71) ;; *) echo "launch_r7.sh: unknown step $STEP" >&2; exit 2 ;; esac

private() {  # $1 = directory that must exist with mode 700
  [[ -d "$1" ]] || { echo "launch_r7.sh: missing $1" >&2; exit 2; }
  [[ "$(stat -c %a "$1")" == "700" ]] || { echo "launch_r7.sh: $1 must be mode 700" >&2; exit 2; }
}
private "$W/private-r6"
private "$W/train/r6data"
mkdir -p "$W/train/r7data"
chmod 700 "$W/train/r7data"
private "$W/train/r7data"
POOL=noise-pool-r7; [[ "$STEP" != *r71 ]] || POOL=noise-pool-r7.1   # r7.1: r7 with the licence-clean pool
[[ -s "$W/data/$POOL/manifest.jsonl" || "$STEP" == *noaug ]] \
  || { echo "launch_r7.sh: no noise pool at $W/data/$POOL" >&2; exit 2; }
# the pipeline runs from the copy of train/ this script lives in (train/r7, or e.g. train/r71 for r7.1)
SELF="$(basename "$(dirname "$(readlink -f "$0")")")"
NAME="r7-$STEP"
# The containers write as the calling user; the data, the user's clips and the caches are read-only.
ARGS=(--user "$(id -u):$(id -g)" -e HOME=/tmp/home -e HF_HOME=/tmp/home/.cache/huggingface
      -e HF_HUB_CACHE=/hf-cache -e TRANSFORMERS_CACHE=/hf-cache -e HF_HUB_OFFLINE=1
      -e PYTHONDONTWRITEBYTECODE=1 -e OMP_NUM_THREADS=8
      -v "$W/train":/work/train -v "$W/data":/work/data:ro -v "$W/eval":/work/eval:ro
      -v "$W/train/hf-cache":/hf-cache:ro -v "$W/private-r6":/work/user:ro -w /work/train)

if [[ "$STEP" == mix-* ]]; then
  ARM="${STEP#mix-}"
  RUN="r7$ARM"; [[ "$ARM" == "r7" ]] && RUN="r7"; [[ "$ARM" == "r71" ]] && RUN="r7.1"
  # A mix an arm has trained on must stay: rebuilding it would make the arm's checkpoints unusable.
  if [[ -s "$W/train/r7data/$ARM/GATES_OK" ]] && compgen -G "$W/models/r7/$RUN/$RUN/checkpoints/ckpt-*" > /dev/null; then
    echo "launch_r7.sh: arm $ARM has checkpoints already; its mix stays" >&2; exit 3
  fi
  docker run --rm --name "$NAME" "${ARGS[@]}" breeze-train:cu124 \
    nice -n 19 bash "/work/train/$SELF/pipeline_r7.sh" "$STEP" ${PASS[@]+"${PASS[@]}"}
  exit 0
fi
[[ -s "$W/train/r7data/$STEP/GATES_OK" ]] || { echo "launch_r7.sh: no checked mix (run: launch_r7.sh mix-$STEP)" >&2; exit 2; }

MEM1="$(/usr/bin/nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits | awk -F', *' '$1 == 1 {print $2}')"
[[ "$MEM1" =~ ^[0-9]+$ ]] || { echo "launch_r7.sh: could not read GPU 1's memory" >&2; exit 2; }
[[ "$MEM1" -lt 100 ]] || { echo "launch_r7.sh: GPU 1 is in use (${MEM1} MiB); not launching" >&2; exit 4; }
mkdir -p "$W/models/r7" "$W/logs/train/r7"
ARGS+=(--gpus device=1 --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw"
       -v "$W/models":/work/models:ro -v "$W/models/r7":/work/models/r7 -v "$W/logs":/work/logs)
MODE=(-d)
[[ "$SMOKE" == "0" ]] || { MODE=(); NAME="r7-smoke-$STEP"; }
exec docker run --rm ${MODE[@]+"${MODE[@]}"} --name "$NAME" "${ARGS[@]}" breeze-train:cu124 \
  bash "/work/train/$SELF/pipeline_r7.sh" "$STEP" ${PASS[@]+"${PASS[@]}"}
