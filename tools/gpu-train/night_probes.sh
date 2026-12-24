#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The whole night of the two probes (#292) with nobody awake, on the GPU machine.
#
#   night_probes.sh            detached: waits for the card, then run_probes.sh try and go, then the judging
#
#   1. waits for the job before it: the line MARK in MARK_LOG, or, if that never comes, UNTIL (a time of the clock, 02:30)
#   2. the control's own 20 steps; not those of its record: NIGHT holds STOPPED and nothing starts. The same steps of N must differ from it.
#      Steps that did not end (the card was in use) are tried again, three times in all
#   3. H if it is ready, else N; PAUSE seconds with the lock free; the other one, if it is ready then
#   4. both DONE and both records made after the run: the judging (JUDGE)
# Ends with one line in $PROBES/NIGHT: DONE ..., or STOPPED ... with the reason. The course is in $PROBES/logs/night.log.
set -euo pipefail
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
P="$W/r8.1/probes"
SELF="$(dirname "$(readlink -f "$0")")"
MARK="${MARK:-CARD FREE nib3-script}" MARK_LOG="${MARK_LOG:-$HOME/tmp/nib3-script/log/night.log}"
UNTIL="${UNTIL:-02:30}" JUDGE="${JUDGE:-$W/rounds/runs/r7.1-prompt-probes/run.sh}"
umask 077
mkdir -p "$P/logs"
say() { echo "[$(date '+%F %T')] night: $*" | tee -a "$P/logs/night.log"; }
end() { say "$*"; echo "$*" > "$P/NIGHT"; exit 0; }

if [[ -z "${NIGHT:-}" ]]; then
  [[ ! -e "$P/NIGHT" ]] || { echo "night_probes.sh: a night has ended here: $(cat "$P/NIGHT")" >&2; exit 2; }
  exec 8>>"$P/night.lock"
  flock -n 8 || { echo "night_probes.sh: a night is waiting or running already" >&2; exit 2; }
  exec 8>&-
  NIGHT=1 setsid nohup bash "$SELF/night_probes.sh" > "$P/logs/night.out" 2>&1 < /dev/null &
  echo "queued; the course is in $P/logs/night.log, the end in $P/NIGHT"
  exit 0
fi
exec 8>>"$P/night.lock"
flock -n 8 || exit 2
trap 'code=$?; [[ -e "$P/NIGHT" ]] || { say "STOPPED: the starter itself ended with $code"; echo "STOPPED: the starter itself ended with $code" > "$P/NIGHT"; }' EXIT

# the next time that the clock shows UNTIL
last="$(date -d "$UNTIL" +%s)"
[[ "$last" -gt "$(date +%s)" ]] || last=$(( last + 86400 ))
say "waits for \"$MARK\" in $MARK_LOG, at the longest until $(date -d "@$last" '+%F %T')"
why=""
while [[ -z "$why" ]]; do
  if grep -q "^$MARK" "$MARK_LOG" 2> /dev/null; then why="the card was given over"
  elif [[ "$(date +%s)" -ge "$last" ]]; then why="$UNTIL has come without the line"
  else sleep "${EVERY:-60}"; fi
done
say "$why; the lock decides from here on"

try() {                # the steps of these arms, three times when they did not end
  local n code
  for n in 1 2 3; do
    code=0; bash "$SELF/run_probes.sh" try "$@" 8>&- || code=$?
    [[ "$code" == 3 ]] || return "$code"
    say "steps that did not end: time $n of 3"
    [[ "$n" == 3 ]] || sleep "${AGAIN:-600}"
  done
  return 3
}
ready() {              # all but TRIED, which `try` writes
  local need
  for need in "YES-$1" "KEPT_OUT-$1" "record/$1-before.json" "data/GATES_OK-$1"; do
    [[ -s "$P/$need" ]] || { say "$1 is not ready: $need is missing"; return 1; }
  done
}
finished() { [[ -e "$P/logs/probe-$1/DONE" ]]; }

try N || end "STOPPED: the 20 steps of the control and of N, status $?; nothing was started"
started=" "
for turn in 1 2; do
  for arm in H N; do
    [[ "$started" != *" $arm "* ]] || continue
    ready "$arm" || continue
    [[ -s "$P/TRIED-$arm" ]] || try "$arm" || { say "$arm does not start: its 20 steps, status $?"; started+="$arm "; continue; }
    [[ "$turn" == 1 ]] || sleep "${PAUSE:-300}"
    started+="$arm "
    GOING=1 bash "$SELF/run_probes.sh" go "$arm" 8>&- || say "$arm: run_probes.sh ended with $?"
    break
  done
done
for arm in H N; do
  finished "$arm" || end "STOPPED: $arm is not DONE; no judging"
  [[ -s "$P/record/$arm-after.json" ]] || end "STOPPED: $arm has no record from after the run; no judging"
done
sleep "${PAUSE:-300}"
say "judging"
m="$P/models"
code=0                                     # about 1.5 hours; one that hangs is ended too, with all that it has started
timeout -k 60 "${JUDGE_SECONDS:-14400}" bash "$JUDGE" "$m/probe-H/merged-hf" "$m/probe-H/probe-H-q8_0.bin" "$m/probe-N/merged-hf" "$m/probe-N/probe-N-q8_0.bin" \
  > "$P/logs/judging.log" 2>&1 8>&- || code=$?
if [[ "$code" != 0 ]]; then
  sleep "${LET_GO:-30}"
  flock -n "$W/gpu1.lock" true && lock="the lock is free" || lock="THE LOCK IS STILL HELD"
  end "STOPPED: both arms are DONE, the judging ended with $code, $lock; see logs/judging.log, it is run by hand"
fi
end "DONE: both arms and the judging"
