#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The night of the two probes (#292) on the GPU machine, around launch_probes.sh, with the conditions that must hold before and while they run.
#
#   run_probes.sh try N [H]     the control's own prompts for 20 steps, which must be the steps of its record, then 20 steps of each arm
#   run_probes.sh go H N        detached: each arm in this order
#
# An arm of `go` starts only when `try` has shown the control's steps (TRIED) and has run the arm, when the record from before its first step is
# there (by_hand.sh before ARM), when keep_out.py has been read (KEPT_OUT-ARM), and when YES-ARM is there: the agreement to its rows. While it runs, probe_watch.py looks once a minute: a loss
# that is no number, more than twice the control's seconds a step, or 15 minutes without a line stop the arm, and the next one starts.
# After an arm that is DONE, by_hand.sh after ARM. The course is in $PROBES/logs/night.log.
#
# This script and probe_watch.py lie BESIDE the copy of the repository that trains ($PROBES/repo), whose files are in the record.
set -euo pipefail
WHAT="${1:?try or go}"; shift
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
export SET="${SET:-probes}"                # stock: A, B and D from the stock model; there is no older run whose steps they must repeat
case "$SET" in probes) KNOWN=" N H " RUNS=r7.1-prompt-probes ;; stock) KNOWN=" A B D " RUNS=stock-prompt-probes ;; *) echo "run_probes.sh: unknown set $SET" >&2; exit 2 ;; esac
P="$W/r8.1/$SET"
SELF="$(dirname "$(readlink -f "$0")")"
LAUNCH="$P/repo/tools/gpu-train/launch_probes.sh"
RECORD="${CONTROL_LOG:-$W/r8-shortwin/logs/shortwindow-control/shortwindow-control.log}"
BY_HAND="${BY_HAND:-$W/rounds/runs/$RUNS/by_hand.sh}"
umask 077
mkdir -p "$P/logs"
say() { echo "[$(date '+%F %T')] $*" | tee -a "$P/logs/night.log"; }
watch() { python3 -I "$SELF/probe_watch.py" "$@"; }
[[ $# -gt 0 ]] || { echo "run_probes.sh: which arms?" >&2; exit 2; }
for arm in "$@"; do [[ "$KNOWN" == *" $arm "* ]] || { echo "run_probes.sh: unknown arm $arm" >&2; exit 2; }; done

smoke() {              # 20 steps from the beginning, never a run that goes on from an older one
  rm -rf "$P/models/smoke-$1" "$P/logs/smoke-$1"
  bash "$LAUNCH" smoke "$1" 20 >> "$P/logs/smoke.out" 2>&1 && [[ -e "$P/logs/smoke-$1/DONE" ]]
}

if [[ "$WHAT" == try ]]; then
  if [[ "$SET" == probes && ! -e "$P/TRIED-control" ]]; then
    say "20 steps with the control's own prompts"
    smoke control || { say "the control's 20 steps did not end"; exit 3; }         # 3: may be tried again; 1: must not
    said="$(watch same "$P/logs/smoke-control/smoke-control.log" "$RECORD")" || { say "STOP: not the control's steps: $said"; exit 1; }
    say "the control's steps: $said"
    echo "$said" > "$P/TRIED-control"
  fi
  for arm in "$@"; do
    rm -f "$P/TRIED-$arm"
    smoke "$arm" || { say "the 20 steps of $arm did not end"; exit 3; }
    said=""
    if [[ "$SET" == probes ]]; then
      ! said="$(watch same "$P/logs/smoke-$arm/smoke-$arm.log" "$RECORD")" || { say "STOP: $arm has other prompts and the same steps: $said"; exit 1; }
      said="; not the control's steps, as it must be: $said"
    fi
    well="$(watch well "$P/logs/smoke-$arm")" || { say "STOP: $arm is not well: $well"; exit 1; }
    say "$arm, 20 steps: $well$said"
    echo "$well" > "$P/TRIED-$arm"
  done
  exit 0
fi

[[ "$WHAT" == go ]] || { echo "run_probes.sh: unknown step $WHAT" >&2; exit 2; }
ready() {
  local need control=(TRIED-control)
  [[ "$SET" == probes ]] || control=()
  for need in ${control[@]+"${control[@]}"} "TRIED-$1" "YES-$1" "KEPT_OUT-$1" "record/$1-before.json" "data/GATES_OK-$1"; do
    [[ -s "$P/$need" ]] || { echo "$need is missing"; return 1; }
  done
}
for arm in "$@"; do why="$(ready "$arm")" || { echo "run_probes.sh: $arm does not start: $why" >&2; exit 2; }; done
if [[ -z "${GOING:-}" ]]; then
  GOING=1 nohup bash "$SELF/run_probes.sh" go "$@" > "$P/logs/night.out" 2>&1 < /dev/null &
  echo "going: $*; the course is in $P/logs/night.log"
  exit 0
fi
first=1
for arm in "$@"; do
  [[ "$first" == 1 ]] || sleep "${PAUSE:-300}"           # the lock is free for that long: a job that waits for it goes first
  first=0
  logs="$P/logs/probe-$arm"
  say "$arm: asks for the card"
  DETACHED=1 bash "$LAUNCH" run "$arm" >> "$P/logs/run.log" 2>&1 &
  pid=$! why=""
  while kill -0 "$pid" 2> /dev/null; do
    sleep "${EVERY:-60}"
    # only while the arm's container is there: before it, the arm waits for the lock
    [[ -n "$(docker ps -q --filter "name=^r81-probe-$arm\$")" && -d "$logs" ]] || continue
    if ! why="$(watch well "$logs")"; then
      say "$arm: STOPPED, $why"
      docker stop -t 60 "r81-probe-$arm" > /dev/null 2>&1 || true
      break
    fi
  done
  wait "$pid" || true
  if [[ -e "$logs/DONE" ]]; then
    say "$arm: DONE"
    bash "$BY_HAND" after "$arm" >> "$P/logs/night.log" 2>&1 || say "$arm: by_hand.sh after REFUSED"
  else
    say "$arm: FAILED ($(cat "$logs/FAILED" 2> /dev/null || echo "no word from the run"))"
  fi
done
say "ALL ENDED"
