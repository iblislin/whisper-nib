#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launch one run of the short-window experiment (#145) in a container on the GPU machine: pipeline_r8.sh
# says what each step does.
#
#   launch_r8.sh mix-joined                      build and check probe2's mix, in the foreground, CPU only
#   launch_r8.sh probe|probe2|control|full       detached; the SAME command resumes it
#   launch_r8.sh probe|... --smoke N             N steps of the same run under another name, in the foreground
#
# Run it from a copy of the repository's tools/gpu-train below $GPU_TRAIN_DIR/r8-shortwin; everything it
# writes goes to $GPU_TRAIN_DIR/r8-shortwin/{models,logs}. r7.1's checked mix is read, never changed.
# GPU 1 only. The run holds the lock $GPU_TRAIN_DIR/gpu1.lock that every job on that GPU takes.
set -euo pipefail
STEP="${1:?mix-joined, probe, probe2, control or full}"; shift
case "$STEP" in mix-joined|probe|probe2|control|full) ;; *) echo "launch_r8.sh: unknown step $STEP" >&2; exit 2 ;; esac
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
D="$W/r8-shortwin"
SELF="$(dirname "$(readlink -f "$0")")"
[[ "$SELF" == "$D"/* ]] || { echo "launch_r8.sh: run the copy below $D" >&2; exit 2; }
[[ -s "$W/train/r7data/r71/GATES_OK" ]] || { echo "launch_r8.sh: r7.1's checked mix is missing" >&2; exit 2; }
NAME="r8-$STEP"; SMOKE=0
[[ "${1:-}" != "--smoke" ]] || { SMOKE=1; NAME="r8-smoke-$STEP"; }
mkdir -p "$D/models" "$D/logs"
chmod 700 "$D"

GPU=(--gpus device=1 --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw")
[[ "$STEP" != mix-joined ]] || GPU=(-v "$W":/w:ro)
# The mounts are r7's (the mix names files by those paths), read-only except this experiment's folder.
CMD=(docker run --rm --init --name "$NAME" --user "$(id -u):$(id -g)" "${GPU[@]}"
     -e HOME=/tmp/home -e HF_HOME=/tmp/home/.cache/huggingface -e HF_HUB_CACHE=/hf-cache
     -e TRANSFORMERS_CACHE=/hf-cache -e HF_HUB_OFFLINE=1 -e PYTHONDONTWRITEBYTECODE=1 -e OMP_NUM_THREADS=8
     -v "$W/train":/work/train:ro -v "$W/data":/work/data:ro -v "$W/eval":/work/eval:ro
     -v "$W/train/hf-cache":/hf-cache:ro -v "$W/private-r6":/work/user:ro -v "$W/models":/work/models:ro
     -v "$D":/work/r8 -w /work/r8 breeze-train:cu124
     bash "/work/r8/${SELF#"$D"/}/pipeline_r8.sh" "$STEP" "$@")
[[ "$STEP" != mix-joined ]] || exec nice -n 19 "${CMD[@]}"
# The check that the GPU is idle runs after the lock is ours: before it, another job may still be there.
# shellcheck disable=SC2016
LOCKED='exec 9>>"$1"; shift; flock 9
used="$(/usr/bin/nvidia-smi -i 1 --query-gpu=memory.used --format=csv,noheader,nounits)"
[[ "$used" =~ ^[0-9]+$ && "$used" -lt 100 ]] || { echo "GPU 1 is in use ($used MiB); not launching"; exit 4; }
"$@"'
if [[ "$SMOKE" == 1 ]]; then
  exec bash -c "$LOCKED" locked "$W/gpu1.lock" "${CMD[@]}"
fi
nohup bash -c "$LOCKED" locked "$W/gpu1.lock" "${CMD[@]}" >> "$D/logs/$NAME.launch" 2>&1 < /dev/null &
echo "launched $NAME (it waits for gpu1.lock); logs in $D/logs/"
