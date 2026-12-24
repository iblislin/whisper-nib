#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# r8.1 (#293) on the GPU machine: pipeline_r81.sh says what each step does.
#
#   launch_r81.sh data            build the list and the prompts and run every gate; CPU only, in the foreground
#   launch_r81.sh train           detached, waits for gpu1.lock; the SAME command resumes it after a stop
#   launch_r81.sh train --smoke N   N steps under another name, in the foreground
#
# `train`, --smoke too, is refused unless the start gate has passed for exactly these files (start_ok.sh).
#
# Run it from a copy of the repository's tools/gpu-train and src below $GPU_TRAIN_DIR/r8.1; everything it
# writes goes to $GPU_TRAIN_DIR/r8.1/{data,models,logs}, the tables are read from r8.1/in. GPU 1 only.
set -euo pipefail
STEP="${1:?data or train}"; shift
[[ "$STEP" == data || "$STEP" == train ]] || { echo "launch_r81.sh: unknown step $STEP" >&2; exit 2; }
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
D="$W/r8.1"
SELF="$(dirname "$(readlink -f "$0")")"
[[ "$SELF" == "$D"/* ]] || { echo "launch_r81.sh: run the copy below $D" >&2; exit 2; }
NAME="r81-$STEP"; SMOKE=0
[[ "${1:-}" != "--smoke" ]] || { SMOKE=1; NAME="r81-smoke"; }
mkdir -p "$D/models" "$D/logs" "$D/data"
chmod 700 "$D"
if [[ "$STEP" == data ]]; then
  MORE=(-v "$W":/w:ro); RUN=(taskset -c "${CPUS:-24-31}" nice -n 19)
else
  bash "$SELF/start_ok.sh" "$D/data" || exit 2
  MORE=(--gpus device=1 --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw"); RUN=()
fi
# r7's mounts (the list names files by those paths), read-only except this round's folder
CMD=(docker run --rm --init --name "$NAME" --user "$(id -u):$(id -g)" --network none "${MORE[@]}"
     -e HOME=/tmp/home -e HF_HOME=/tmp/home/.cache/huggingface -e HF_HUB_CACHE=/hf-cache
     -e TRANSFORMERS_CACHE=/hf-cache -e HF_HUB_OFFLINE=1 -e PYTHONDONTWRITEBYTECODE=1 -e OMP_NUM_THREADS=8
     -v "$W/train":/work/train:ro -v "$W/data":/work/data:ro -v "$W/eval":/work/eval:ro
     -v "$W/train/hf-cache":/hf-cache:ro -v "$W/private-r6":/work/user:ro -v "$W/models":/work/models:ro
     -v "$D":/work/r81 -w /work/r81 breeze-train:cu124
     ${RUN[@]+"${RUN[@]}"} bash "/work/r81/${SELF#"$D"/}/pipeline_r81.sh" "$STEP" "$@")
[[ "$STEP" != data ]] || exec "${CMD[@]}"
# The check that the GPU is idle runs after the lock is ours: before it, another job may still be there.
# shellcheck disable=SC2016
LOCKED='exec 9>>"$1"; shift; flock 9
used="$(/usr/bin/nvidia-smi -i 1 --query-gpu=memory.used --format=csv,noheader,nounits)"
[[ "$used" =~ ^[0-9]+$ && "$used" -lt 100 ]] || { echo "GPU 1 is in use ($used MiB); not launching"; exit 4; }
"$@"'
[[ "$SMOKE" == 0 ]] || exec bash -c "$LOCKED" locked "$W/gpu1.lock" "${CMD[@]}"
nohup bash -c "$LOCKED" locked "$W/gpu1.lock" "${CMD[@]}" >> "$D/logs/$NAME.launch" 2>&1 < /dev/null &
echo "launched $NAME (it waits for gpu1.lock); logs in $D/logs/"
