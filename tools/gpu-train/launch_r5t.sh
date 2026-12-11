#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launch a round-5 TEACHER pipeline container (pipeline_r5t.sh, issue #63).
# This is launch_r4.sh with one change: the HF cache mounted at /hf-cache is
# $W/train/hf-cache-r5t (owned by the calling user, read-only here, offline),
# which holds MediaTek-Research/Breeze-ASR-25 (model.safetensors and the
# tokenizer/config files only). Round 4's notes, unchanged:
# Launch a round-4 pipeline container (derived from launch_r32.sh: same image,
# mounts, device cgroup rules, working dir), with three round-4 differences:
#   * it runs as the CALLING USER (--user uid:gid, HOME=/tmp/home), so every
#     file it writes is owned by that user, not root. The shared HF cache is
#     root-owned from earlier rounds, so it is mounted READ-ONLY with
#     HF_HUB_OFFLINE=1 (the base model is already cached there);
#   * the GPU set is explicit: --gpu 1 (GPU 1 only, single process) or
#     --gpu all (both, DDP). GPU 0 is shared with other people: use "all" only
#     when they have agreed. The chosen GPU(s) must show < 100 MiB in use right
#     now, or the launch is refused;
#   * the user set comes in through --user-dir DIR (mounted read-only at
#     /work/user; must hold user_set.jsonl and wav/). A path with a "dry"
#     component is REFUSED: that is the local builder's --dry-run output, never
#     proven disjoint from the eval set. A real run without --user-dir is
#     refused by the pipeline.
# Copy kept in whisper-nib: tools/gpu-train/launch_r5t.sh.
#
# Usage:
#   launch_r5t.sh <container-name> --gpu 1|all [--user-dir DIR] [pipeline flags...]
# Pipeline flags: --trial | --checks-only, --deadline-hours H, --user-copies N,
# --batch-size B, --grad-accum A, --base-model M (see pipeline_r5t.sh).
set -euo pipefail
NAME="${1:?container name}"; shift
# The training directory on the GPU machine (train/, eval/, data/, models/, logs/ below it):
# $GPU_TRAIN_DIR, else ~/gpu-train (#43: no one's home directory in the source).
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"

GPU=""
USER_DIR=""
PASS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpu) GPU="${2:?--gpu needs 1 or all}"; shift ;;
    --user-dir) USER_DIR="${2:?--user-dir needs a directory}"; shift ;;
    --user-manifest|--user-audio-root|--single-gpu)
      echo "launch_r5t.sh: $1 is set by this script (use --user-dir / --gpu)" >&2; exit 2 ;;
    *) PASS+=("$1") ;;
  esac
  shift
done

refuse_dry() {
  # $1 = a path; refuse if any component is exactly "dry" (after resolving).
  local p
  p="$(realpath -m -- "$1")"
  case "/$p/" in
    */dry/*) echo "launch_r5t.sh: REFUSING $1 -- it is under a dry/ directory (a --dry-run manifest is not trainable)" >&2; exit 3 ;;
  esac
}

GPU_ARGS=()
case "$GPU" in
  1)   GPU_ARGS=(--gpus device=1); PASS+=(--single-gpu); CHECK_IDX="1" ;;
  all) GPU_ARGS=(--gpus all); CHECK_IDX="0 1" ;;
  *)   echo "launch_r5t.sh: --gpu 1|all is required" >&2; exit 2 ;;
esac

for a in "${PASS[@]}"; do
  if [[ "$a" == "--trial" && "$GPU" != "1" ]]; then
    echo "launch_r5t.sh: --trial runs on GPU 1 only (--gpu 1)" >&2; exit 2
  fi
done

USER_MOUNT=()
if [[ -n "$USER_DIR" ]]; then
  refuse_dry "$USER_DIR"
  USER_DIR="$(realpath -e -- "$USER_DIR")"
  refuse_dry "$USER_DIR"
  for f in "$USER_DIR/user_set.jsonl" "$USER_DIR/wav"; do
    [[ -e "$f" ]] || { echo "launch_r5t.sh: missing $f" >&2; exit 2; }
    refuse_dry "$(realpath -e -- "$f")"   # also refuses a symlink into dry/
  done
  MODE="$(stat -c %a "$USER_DIR")"
  if [[ "$MODE" != "700" ]]; then
    echo "launch_r5t.sh: $USER_DIR is mode $MODE; the user set must live in a mode-700 directory" >&2; exit 2
  fi
  USER_MOUNT=(-v "$USER_DIR":/work/user:ro)
  PASS+=(--user-manifest /work/user/user_set.jsonl --user-audio-root /work/user/wav)
fi

# GPU idle check, immediately before launch. nvidia-smi on this host is a shim
# that only prints the plain table (see pick_gpu.sh), so parse the
# "NNNMiB / NNNNNMiB" cells in GPU-index order.
mapfile -t MEM < <(nvidia-smi | grep -oE '[0-9]+MiB */ *[0-9]+MiB' | grep -oE '^[0-9]+')
if [[ "${#MEM[@]}" -lt 2 ]]; then
  echo "launch_r5t.sh: could not parse nvidia-smi memory cells" >&2; exit 2
fi
for i in $CHECK_IDX; do
  if [[ "${MEM[$i]}" -ge 100 ]]; then
    echo "launch_r5t.sh: GPU $i is in use (${MEM[$i]} MiB); not launching" >&2; exit 4
  fi
done

docker run -d --name "$NAME" "${GPU_ARGS[@]}" \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp/home \
  -e HF_HOME=/tmp/home/.cache/huggingface \
  -e HF_HUB_CACHE=/hf-cache -e TRANSFORMERS_CACHE=/hf-cache \
  -e HF_HUB_OFFLINE=1 \
  -e PYTHONDONTWRITEBYTECODE=1 \
  --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw" \
  -v "$W/train":/work/train \
  -v "$W/eval":/work/eval \
  -v "$W/data":/work/data:ro \
  -v "$W/models":/work/models \
  -v "$W/logs":/work/logs \
  -v "$W/train/hf-cache-r5t":/hf-cache:ro \
  "${USER_MOUNT[@]}" \
  -w /work/train \
  breeze-train:cu124 bash /work/train/pipeline_r5t.sh "${PASS[@]}"
