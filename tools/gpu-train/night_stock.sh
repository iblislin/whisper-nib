#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The night of the probes from the stock model (#292) with nobody awake: B (only prompts that help), D (the mixed ones of the list), A (none).
#
#   night_stock.sh             detached
#
#   1. waits for the job before it: the line MARK in MARK_LOG, or, if that never comes, UNTIL (02:30)
#   2. takes the first of B, D, A that is ready: its 20 steps, then its run, both with the stops of run_probes.sh. An arm that is not ready yet is
#      asked for again when the others are through; PAUSE seconds of free lock between two arms. When no arm is ready it waits for GRACE seconds
#      (45 minutes); when none has started by then, OTHER, the night of H and N, takes the card
#   3. the judging (JUDGE) as soon as B and D have both ended, for those that are DONE; A after its own run. While r8.1/stock/HOLD-A is there,
#      A waits after that judging, an hour at the longest
# Ends with one line in r8.1/stock/NIGHT. The course is in r8.1/stock/logs/night.log. It lies BESIDE the copy that trains, as run_probes.sh does.
set -euo pipefail
W="${GPU_TRAIN_DIR:-$HOME/gpu-train}"
export SET=stock
P="$W/r8.1/stock"
SELF="$(dirname "$(readlink -f "$0")")"
MARK="${MARK:-CARD FREE nib3-script}" MARK_LOG="${MARK_LOG:-$HOME/tmp/nib3-script/log/night.log}"
UNTIL="${UNTIL:-02:30}" JUDGE="${JUDGE:-$W/rounds/runs/stock-prompt-probes/run.sh}"
OTHER="${OTHER:-$W/r8.1/probes/starter/night_probes.sh}"
umask 077
mkdir -p "$P/logs"
say() { echo "[$(date '+%F %T')] night: $*" | tee -a "$P/logs/night.log"; }
end() { say "$*"; echo "$*" > "$P/NIGHT"; exit 0; }

if [[ -z "${NIGHT:-}" ]]; then
  [[ ! -e "$P/NIGHT" ]] || { echo "night_stock.sh: a night has ended here: $(cat "$P/NIGHT")" >&2; exit 2; }
  exec 8>>"$P/night.lock"
  flock -n 8 || { echo "night_stock.sh: a night is waiting or running already" >&2; exit 2; }
  exec 8>&-
  NIGHT=1 setsid nohup bash "$SELF/night_stock.sh" > "$P/logs/night.out" 2>&1 < /dev/null &
  echo "queued; the course is in $P/logs/night.log, the end in $P/NIGHT"
  exit 0
fi
exec 8>>"$P/night.lock"
flock -n 8 || exit 2
trap 'code=$?; [[ -e "$P/NIGHT" ]] || { say "STOPPED: the starter itself ended with $code"; echo "STOPPED: the starter itself ended with $code" > "$P/NIGHT"; }' EXIT
pause() { sleep "$1" 8>&-; }

last="$(date -d "$UNTIL" +%s)"
[[ "$last" -gt "$(date +%s)" ]] || last=$(( last + 86400 ))
say "waits for \"$MARK\" in $MARK_LOG, at the longest until $(date -d "@$last" '+%F %T')"
why=""
while [[ -z "$why" ]]; do
  if grep -q "^$MARK" "$MARK_LOG" 2> /dev/null; then why="the card was given over"
  elif [[ "$(date +%s)" -ge "$last" ]]; then why="$UNTIL has come without the line"
  else pause "${EVERY:-60}"; fi
done
say "$why; the lock decides from here on"

missing() {            # what an arm still needs, nothing when it is ready
  local need
  for need in "YES-$1" "KEPT_OUT-$1" "record/$1-before.json" "data/GATES_OK-$1"; do [[ -s "$P/$need" ]] || { echo "$need"; return; }; done
}
try() {                # its 20 steps, three times when they did not end
  local n code
  for n in 1 2 3; do
    code=0; bash "$SELF/run_probes.sh" try "$1" 8>&- || code=$?
    [[ "$code" == 3 ]] || return "$code"
    say "steps that did not end: time $n of 3"
    [[ "$n" == 3 ]] || pause "${AGAIN:-600}"
  done
  return 3
}
judged=" "
judge() {              # the arms that are DONE, have their record from after the run and are not judged yet
  local arm code=0 what=() lock
  for arm in "$@"; do
    [[ "$judged" != *" $arm "* && -e "$P/logs/probe-$arm/DONE" && -s "$P/record/$arm-after.json" ]] || continue
    what+=("$arm" "$P/models/probe-$arm/merged-hf" "$P/models/probe-$arm/probe-$arm-q8_0.bin"); judged+="$arm "
  done
  [[ ${#what[@]} -gt 0 ]] || return 0
  say "judging:$(printf ' %s' "$@" | tr -d '\n')"
  pause "${PAUSE:-300}"
  timeout -k 60 "${JUDGE_SECONDS:-14400}" bash "$JUDGE" "${what[@]}" >> "$P/logs/judging.log" 2>&1 8>&- || code=$?
  [[ "$code" != 0 ]] || { say "judged"; return 0; }
  pause "${LET_GO:-30}"
  flock -n "$W/gpu1.lock" true && lock="the lock is free" || lock="THE LOCK IS STILL HELD"
  say "the judging ended with $code, $lock; see logs/judging.log, it is run by hand"
  failed=1
}

todo=(B D A) first=1 failed=0 free="$(date +%s)" told="" ran=0
while [[ ${#todo[@]} -gt 0 ]]; do
  now="" rest=() words=""
  for arm in "${todo[@]}"; do
    lacks="$(missing "$arm")"
    if [[ -z "$now" && -z "$lacks" ]]; then now="$arm"; else rest+=("$arm"); [[ -z "$lacks" ]] || words+=" $arm lacks $lacks;"; fi
  done
  if [[ -z "$now" ]]; then
    [[ "$words" == "$told" ]] || { say "no arm is ready:$words"; told="$words"; }
    [[ $(( $(date +%s) - free )) -lt "${GRACE:-2700}" ]] || break
    pause "${EVERY:-60}"
    continue
  fi
  todo=(${rest[@]+"${rest[@]}"})
  [[ "$first" == 1 ]] || pause "${PAUSE:-300}"
  first=0
  if [[ -e "$P/HOLD-$now" && " ${todo[*]-} " != *" B "* && " ${todo[*]-} " != *" D "* ]]; then
    # another measurement has the card: until somebody takes the file away, at the longest HOLD_MOST seconds (an hour). B and D are never held for A
    since="$(date +%s)"
    say "$now is held: $P/HOLD-$now is there; it starts by itself in $(( ${HOLD_MOST:-3600} / 60 )) minutes"
    while [[ -e "$P/HOLD-$now" && $(( $(date +%s) - since )) -lt "${HOLD_MOST:-3600}" ]]; do pause "${EVERY:-60}"; done
    [[ -e "$P/HOLD-$now" ]] && say "$now: the time is over, HOLD-$now is still there" || say "$now: HOLD-$now is gone"
  fi
  if try "$now"; then
    ran=1
    GOING=1 bash "$SELF/run_probes.sh" go "$now" 8>&- || say "$now: run_probes.sh ended with $?"
  else
    say "$now does not start: its 20 steps, status $?"
  fi
  free="$(date +%s)"
  [[ " ${todo[*]-} " == *" B "* || " ${todo[*]-} " == *" D "* ]] || judge B D
done
judge B D A
if [[ "$ran" == 0 ]]; then
  say "no arm could start; H and N take the card"
  echo "STOPPED: no arm from the stock model could start; H and N take the card" > "$P/NIGHT"
  exec 8>&-
  exec env -u SET -u NIGHT -u GOING UNTIL="$(date -d '+1 minute' +%H:%M)" bash "$OTHER"           # it has waited long enough, line or no line
fi
done=""
for arm in B D A; do [[ ! -e "$P/logs/probe-$arm/DONE" ]] || done+=" $arm"; done
[[ "$done" == " B D A" && "$failed" == 0 ]] && end "DONE: B, D, A and their judging"
end "STOPPED: DONE are$done; judged are$judged; $([[ "$failed" == 0 ]] || echo 'a judging failed; ')see logs/night.log"
