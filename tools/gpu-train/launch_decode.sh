#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# All texts of a round (decode_round.py) on the GPU machine, under one hold of gpu1.lock. The same command goes on after a stop.
#
#   launch_decode.sh <job.json> [arguments of decode_round.py, e.g. --limit 12 --models r8]
#
# Run it from a copy of the repository below $GPU_TRAIN_DIR; the job lies there too, and it writes only below the job's folder.
# In the containers $GPU_TRAIN_DIR is /w, so absolute paths in the job begin with /w. Two images, because the program's packages
# and torch are not in one: SERVER_IMAGE has the program's, TRAIN_IMAGE has torch. SERVER_LIBS: the folder with the CUDA
# libraries of whisper-server, as a path below $GPU_TRAIN_DIR.
set -euo pipefail
umask 077
W="$(readlink -f "${GPU_TRAIN_DIR:-$HOME/gpu-train}")"
SELF="$(dirname "$(readlink -f "$0")")"
JOB="$(readlink -f "${1:?job.json}")"; shift
SERVER_IMAGE="${SERVER_IMAGE:?SERVER_IMAGE: an image with the packages of the program}"
TRAIN_IMAGE="${TRAIN_IMAGE:-breeze-train:cu124}"
SERVER_LIBS="${SERVER_LIBS:-}"
CORES="${CORES:-20-31}"
for path in "$SELF" "$JOB"; do
  [[ "$path" == "$W"/* ]] || { echo "launch_decode.sh: $path is not below $W" >&2; exit 2; }
done
HERE="$(dirname "$JOB")"

echo "waiting for gpu1.lock $(date -u +%FT%TZ)"
exec 9>>"$W/gpu1.lock"
flock 9
until used="$(/usr/bin/nvidia-smi -i 1 --query-gpu=memory.used --format=csv,noheader,nounits)" && [[ "$used" =~ ^[0-9]+$ ]] && (( used < 100 )) \
    && (( $(cut -d. -f1 /proc/loadavg) <= 60 )); do sleep 5; done
echo "start $(date -u +%FT%TZ)"

run() {   # run <engine> <image> [docker options ...] -- [arguments ...]
  local engine="$1" image="$2" options=(); shift 2
  while [[ "$1" != -- ]]; do options+=("$1"); shift; done; shift
  docker run --rm --init --name "nib-decode-$engine" --network none --gpus '"device=1"' \
    --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw" --user "$(id -u):$(id -g)" --shm-size 2g \
    -v "$W":/w:ro -v "$HERE":"/w/${HERE#"$W"/}" --tmpfs /tmp:exec,mode=1777,size=2g \
    -e HOME=/tmp -e HF_HUB_OFFLINE=1 -e PYTHONDONTWRITEBYTECODE=1 -e OMP_NUM_THREADS=4 "${options[@]}" --entrypoint "" "$image" \
    nice -n 19 taskset -c "$CORES" python3 "/w/${SELF#"$W"/}/decode_round.py" "/w/${JOB#"$W"/}" --engine "$engine" "$@"
}
bad=0
run server "$SERVER_IMAGE" -e "LD_LIBRARY_PATH=${SERVER_LIBS:+/w/$SERVER_LIBS}" -e NVIDIA_DRIVER_CAPABILITIES=compute,utility \
  -e QT_QPA_PLATFORM=offscreen -- "$@" || bad=1
run greedy "$TRAIN_IMAGE" -- "$@" || bad=1
(( bad == 0 )) || { echo "not everything was made; the same command goes on" >&2; exit 1; }
echo "ALLDONE $(date -u +%FT%TZ)"
