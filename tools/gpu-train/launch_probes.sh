#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The two probes from r7.1 (#292) on the GPU machine: pipeline_probes.sh says what each step does.
#
#   launch_probes.sh data               the side files and their checks; CPU only, in the foreground
#   launch_probes.sh smoke ARM STEPS    some steps under another name, in the foreground
#   launch_probes.sh run H N            detached: each arm in this order; the SAME command resumes an arm that stopped
#
# Each arm takes gpu1.lock for itself and lets it go at its end, also when it dies or runs over HOURS (5). Between two arms the lock is
# free for PAUSE seconds (300), so that a job that waits for it goes first, and as long as the file probes/HOLD is there.
# An arm ends with logs/probe-ARM/DONE or FAILED; one that failed does not stop the next. logs/run.log tells the course.
# Run it from a copy of the repository's tools/gpu-train and src below $GPU_TRAIN_DIR/r8.1/probes. GPU 1 only.
set -euo pipefail
WHAT="${1:?data, smoke or run}"; shift
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
# SET=probes: H and N, from r7.1. SET=stock: A, B and D, from the stock model, in r8.1/stock.
SET="${SET:-probes}"
case "$SET" in probes) KNOWN=" N H " ;; stock) KNOWN=" A B D " ;; *) echo "launch_probes.sh: unknown set $SET" >&2; exit 2 ;; esac
D="$W/r8.1" P="$W/r8.1/$SET"
SELF="$(dirname "$(readlink -f "$0")")"
[[ "$SELF" == "$P"/* ]] || { echo "launch_probes.sh: run the copy below $P" >&2; exit 2; }
umask 077
mkdir -p "$P/models" "$P/logs" "$P/data"

container() {          # container NAME GPU|CPU ARGUMENTS...
  local name="$1" kind="$2"; shift 2
  local more=() run=()
  if [[ "$kind" == GPU ]]; then more=(--gpus device=1 --device-cgroup-rule="c 195:* rmw" --device-cgroup-rule="c 505:* rmw")
  else run=(taskset -c "${CPUS:-20-23}" nice -n 19); fi
  docker run --rm --init --name "$name" --user "$(id -u):$(id -g)" --network none ${more[@]+"${more[@]}"} \
    -e HOME=/tmp/home -e HF_HOME=/tmp/home/.cache/huggingface -e HF_HUB_CACHE=/hf-cache -e TRANSFORMERS_CACHE=/hf-cache \
    -e HF_HUB_OFFLINE=1 -e PYTHONDONTWRITEBYTECODE=1 -e OMP_NUM_THREADS=8 -e SET="$SET" ${ARMS:+-e ARMS="$ARMS"} \
    -v "$W":/w:ro -v "$W/train":/work/train:ro -v "$W/data":/work/data:ro -v "$W/eval":/work/eval:ro -v "$W/train/hf-cache":/hf-cache:ro \
    -v "$W/private-r6":/work/user:ro -v "$W/models":/work/models:ro -v "$D":/work/r81:ro -v "$P":"/work/r81/$SET" -w "/work/r81/$SET" \
    breeze-train:cu124 ${run[@]+"${run[@]}"} bash "/work/r81/${SELF#"$D"/}/pipeline_probes.sh" "$@"
}

on_the_card() {        # on_the_card NAME ARGUMENTS...: one container, alone on GPU 1, with the lock
  local name="$1" used status=0; shift
  exec 9>>"$W/gpu1.lock"
  flock 9
  used="$(/usr/bin/nvidia-smi -i 1 --query-gpu=memory.used --format=csv,noheader,nounits)"
  if [[ "$used" =~ ^[0-9]+$ && "$used" -lt 100 ]]; then
    # the lock is not handed to docker, and a run that hangs is stopped: neither may keep the card
    ( sleep "$(( ${HOURS:-5} * 3600 ))" && docker stop -t 60 "$name" ) > /dev/null 2>&1 9>&- &
    local watch=$!
    container "$name" GPU "$@" 9>&- || status=$?
    pkill -P "$watch" 2> /dev/null || true
    kill "$watch" 2> /dev/null || true
  else
    echo "GPU 1 is in use ($used MiB); $name is not launched" >&2; status=4
  fi
  exec 9>&-
  return "$status"
}

case "$WHAT" in
  data) container "r81-$SET-data" CPU data ;;
  smoke) on_the_card "r81-smoke-${1:?arm}" "$1" --smoke "${2:?steps}" ;;
  run)
    [[ $# -gt 0 ]] || { echo "launch_probes.sh: which arms, in which order?" >&2; exit 2; }
    for arm in "$@"; do
      [[ "$KNOWN" == *" $arm "* ]] || { echo "launch_probes.sh: unknown arm $arm" >&2; exit 2; }
      [[ -s "$P/data/GATES_OK-$arm" ]] || { echo "launch_probes.sh: arm $arm has no checked side file" >&2; exit 2; }
    done
    if [[ -z "${DETACHED:-}" ]]; then
      DETACHED=1 nohup bash "$SELF/launch_probes.sh" run "$@" >> "$P/logs/run.log" 2>&1 < /dev/null &
      echo "launched: $*; the course is in $P/logs/run.log"
      exit 0
    fi
    say() { echo "[$(date '+%F %T')] $*"; }
    first=1
    for arm in "$@"; do
      [[ ! -e "$P/logs/probe-$arm/DONE" ]] || { say "$arm is DONE already"; continue; }
      [[ "$first" == 1 ]] || sleep "${PAUSE:-300}"
      first=0
      while [[ -e "$P/HOLD" ]]; do sleep 20; done
      say "$arm waits for the card"
      status=0; on_the_card "r81-probe-$arm" "$arm" || status=$?
      mkdir -p "$P/logs/probe-$arm"
      # a container that was killed could not say so itself
      [[ "$status" == 0 && -e "$P/logs/probe-$arm/DONE" || -e "$P/logs/probe-$arm/FAILED" ]] || echo "status=$status" > "$P/logs/probe-$arm/FAILED"
      say "$arm ended with status $status: $([[ -e "$P/logs/probe-$arm/DONE" ]] && echo DONE || echo FAILED)"
    done
    say "ALL ENDED" ;;
  *) echo "launch_probes.sh: unknown step $WHAT" >&2; exit 2 ;;
esac
