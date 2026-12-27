#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Run the whole test suite (tools/run_tests_parallel.py) on another machine's CPUs, in a
# container, and stream the log back. Needs ssh, rsync, bash, flock and docker on the other machine.
#
#   WN_SUITE_HOST=somehost tools/remote_suite.sh                  # this worktree, 32 shards
#   tools/remote_suite.sh --host somehost --jobs 24 --cpus 32
#   tools/remote_suite.sh --host somehost -- --modules test_tray  # flags after -- go to the runner
#   tools/remote_suite.sh --host somehost --as-github             # the jobs of GitHub's tests.yml
#   tools/remote_suite.sh --host somehost --as-github -- 4 timing # two of them
#
# What it does:
#   1. refuses a worktree with uncommitted changes (--allow-dirty ships them as they are);
#   2. checks the free disk space of the host, builds the image once per (poetry.lock,
#      pyproject.toml, server/requirements*.txt, tools/remote-suite/Dockerfile) on the host,
#      tagged whisper-nib-suite:<hash> with the label org.whispernib.suite=1, and after a build
#      removes the oldest tags that carry the label, so that five stay (nothing else on the host
#      is ever touched);
#   3. copies the files git tracks (--allow-dirty: their working-tree content, plus the files
#      named with --include), never .env files, src/config.yaml or recordings, into a fresh
#      directory (mode 700) there;
#   4. waits for one of the host's run slots (default 2: at most two runs at a time, each on its
#      own block of cores) and runs the runner in the container as your uid:gid, niced;
#   5. prints the runner's output as it arrives and keeps a copy in a private temp directory;
#   6. removes the run directory (also on failure and on Ctrl-C), reports the disk it used, and
#      exits 0 only when the runner's last line is `OK`.
#
# Disk: the container always runs with --rm, has no volume (the run directory is bind-mounted,
# /tmp is a tmpfs, i.e. RAM), and the image is the only thing a run leaves behind (about 5 GB
# each, five tags at most). A run refuses to start with less than 10 GB free where the run directory lives, an
# image build with less than 20 GB. Run directories that a killed run left over (older than a
# day, in our own base directory) are removed at the start of the next run.
#
# Options (each also has an environment variable; the option wins):
#   --host H        WN_SUITE_HOST          the machine (anything `ssh H` accepts). Required.
#   --jobs N        WN_SUITE_JOBS          runner shards (default 32)
#   --cpus N        WN_SUITE_CPUS          how many CPUs one run may use (default 32; the machine is
#                                          shared). Run slot k uses the block of N cores that ends
#                                          k*N cores before the last core of the host (slot 0: the
#                                          last N cores, slot 1: the N before them), enforced with
#                                          taskset inside the container: Docker's own --cpus /
#                                          --cpuset-cpus do not work on every host (measured on the
#                                          one this was written for: the kernel has no CFS quota)
#   --cpu-list L    WN_SUITE_CPU_LIST      an explicit core list for taskset (e.g. 0-39); beats
#                                          --cpus (the run still takes a slot). 0-3 is kept for tests
#                                          that measure time, one at a time. Such a run says how busy
#                                          these cores and their other threads were (thread_siblings_list
#                                          under /sys/devices/system/cpu; 40-43 on an 80-CPU machine).
#                                          Were they busy, its times only compare two versions that ran
#                                          by turns
#   --slots N       WN_SUITE_SLOTS         how many runs may be active at once on the host (default 2)
#   --slot-wait S   WN_SUITE_SLOT_WAIT     seconds to wait for a free slot (default 3600)
#   --memory SIZE   WN_SUITE_MEMORY        container memory limit (default 64g)
#   --nice N        WN_SUITE_NICE          niceness of the runner inside the container (default 10)
#   --worktree DIR                         what to test (default: the current directory's checkout)
#   --allow-dirty                          ship uncommitted changes of tracked files
#   --include PATH                         with --allow-dirty: also ship this untracked file or
#                                          directory (relative to the checkout); repeatable. Nothing
#                                          untracked is shipped otherwise.
#   --as-github                            what is red only there, before the push: the same modules in one
#                                          process in the same order (tools/remote-suite/as_github.py
#                                          reads the workflow; --jobs does not count), the fonts and
#                                          the Python packages of its jobs, in an image of its own
#                                          (whisper-nib-suite-github:<hash>, two stay). After --: job
#                                          numbers, `timing`
#   --rebuild                              build the image again even when the tag exists
#   --pull-logs DIR                        copy the runner's per-shard logs and JSON results to DIR
#   --fqt-dir DIR   WN_SUITE_FQT_DIR       a fomantic-qt checkout (default: $FOMANTIC_QT_DIR, else
#                                          ~/git/fomantic-qt). Its coverage.yaml and harness/components
#                                          at the tag of the pinned version (pyproject.toml,
#                                          fomantic-qt==X -> vX) are shipped, read-only, and
#                                          tests/test_semantic_gap.py runs its two harness tests with
#                                          them. Without a checkout or the tag those two are skipped.
#   --min-free GB   WN_SUITE_MIN_FREE_GB   free disk required for a run (default 10; 20 to build)
#   --base-image I  WN_SUITE_BASE_IMAGE    the Dockerfile's BASE_IMAGE (default python:3.14-slim)
#   --pip-index U   WN_SUITE_PIP_INDEX     the Dockerfile's PIP_INDEX_URL (default: PyPI). A build
#                                          argument stays in `docker history`, so a URL with
#                                          credentials in it is refused.
#   WN_SUITE_REMOTE_BASE                   directory on the host for the run directories, locks and
#                                          the durations file (default $HOME/.cache/whisper-nib-suite
#                                          there; mode 700). It must be one the Docker daemon can
#                                          bind-mount.
#
# MALLOC_PERTURB_ and GLIBC_TUNABLES, where the caller has set them, are set in the container too
# (tools/run_tests_parallel.py says what they do and which values it sets otherwise).
#
# The runner's per-module durations live in $WN_SUITE_REMOTE_BASE/test-durations.json on the host,
# so the shards are balanced with that machine's own timings from the second run on.
set -euo pipefail
umask 077

die() { echo "remote_suite.sh: $*" >&2; exit 2; }

# The whole script is one function that is parsed before anything runs. Bash reads a script file as
# it executes it, by offset, so a file replaced meanwhile (a `git merge` or checkout in the worktree
# during a run of 8 minutes) made the run die with "line 340: syntax error near unexpected token".
main() {
HOST="${WN_SUITE_HOST:-}"
JOBS="${WN_SUITE_JOBS:-32}"
CPUS="${WN_SUITE_CPUS:-32}"
CPU_LIST="${WN_SUITE_CPU_LIST:-}"
SLOTS="${WN_SUITE_SLOTS:-2}"
SLOT_WAIT="${WN_SUITE_SLOT_WAIT:-3600}"
MEMORY="${WN_SUITE_MEMORY:-64g}"
NICE="${WN_SUITE_NICE:-10}"
MIN_FREE_GB="${WN_SUITE_MIN_FREE_GB:-10}"
BASE_IMAGE="${WN_SUITE_BASE_IMAGE:-}"
PIP_INDEX="${WN_SUITE_PIP_INDEX:-}"
WORKTREE=""
ALLOW_DIRTY=0
REBUILD=0
AS_GITHUB=0
PULL_LOGS=""
FQT_DIR="${WN_SUITE_FQT_DIR:-${FOMANTIC_QT_DIR:-$HOME/git/fomantic-qt}}"
INCLUDES=()
RUNNER_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="${2:?--host needs a value}"; shift ;;
    --jobs) JOBS="${2:?--jobs needs a value}"; shift ;;
    --cpus) CPUS="${2:?--cpus needs a value}"; shift ;;
    --cpu-list) CPU_LIST="${2:?--cpu-list needs a value}"; shift ;;
    --slots) SLOTS="${2:?--slots needs a value}"; shift ;;
    --slot-wait) SLOT_WAIT="${2:?--slot-wait needs a value}"; shift ;;
    --memory) MEMORY="${2:?--memory needs a value}"; shift ;;
    --nice) NICE="${2:?--nice needs a value}"; shift ;;
    --worktree) WORKTREE="${2:?--worktree needs a directory}"; shift ;;
    --base-image) BASE_IMAGE="${2:?--base-image needs a value}"; shift ;;
    --pip-index) PIP_INDEX="${2:?--pip-index needs a value}"; shift ;;
    --min-free) MIN_FREE_GB="${2:?--min-free needs a value}"; shift ;;
    --include) INCLUDES+=("${2:?--include needs a path}"); shift ;;
    --allow-dirty) ALLOW_DIRTY=1 ;;
    --rebuild) REBUILD=1 ;;
    --as-github) AS_GITHUB=1 ;;
    --pull-logs) PULL_LOGS="${2:?--pull-logs needs a directory}"; shift ;;
    --fqt-dir) FQT_DIR="${2:?--fqt-dir needs a directory}"; shift ;;
    -h|--help) sed -n '4,83p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    --) shift; RUNNER_ARGS=("$@"); break ;;
    *) die "unknown option $1 (flags for the runner go after --)" ;;
  esac
  shift
done

[[ -n "$HOST" ]] || die "no host: give --host or set WN_SUITE_HOST"
[[ "$JOBS" =~ ^[0-9]+$ && "$JOBS" -ge 1 ]] || die "--jobs must be a positive integer"
[[ "$CPUS" =~ ^[0-9]+$ && "$CPUS" -ge 1 ]] || die "--cpus must be a positive integer"
[[ "$SLOTS" =~ ^[0-9]+$ && "$SLOTS" -ge 1 ]] || die "--slots must be a positive integer"
[[ "$SLOT_WAIT" =~ ^[0-9]+$ ]] || die "--slot-wait must be a number of seconds"
[[ "$MIN_FREE_GB" =~ ^[0-9]+$ ]] || die "--min-free must be a number of GB"
[[ "$NICE" =~ ^[0-9]+$ && "$NICE" -le 19 ]] || die "--nice must be 0-19"
[[ "$MEMORY" =~ ^[0-9]+[kKmMgG]?$ ]] || die "--memory must look like 64g"
[[ -z "$CPU_LIST" || "$CPU_LIST" =~ ^[0-9,-]+$ ]] || die "--cpu-list must look like 0-39 or 2,4,6"
[[ -z "$PIP_INDEX" || "$PIP_INDEX" =~ ^https?://[^@]*$ ]] \
  || die "--pip-index must be an http(s) URL without credentials: a build argument shows in docker history"
[[ -z "$BASE_IMAGE" || "$BASE_IMAGE" =~ ^[A-Za-z0-9./:_@-]+$ ]] || die "--base-image looks wrong"
[[ "${#INCLUDES[@]}" -eq 0 || "$ALLOW_DIRTY" -eq 1 ]] || die "--include goes with --allow-dirty"

ROOT="$(git -C "${WORKTREE:-.}" rev-parse --show-toplevel)" || die "not inside a git checkout"
CTX_FILES=(poetry.lock pyproject.toml tools/remote-suite/Dockerfile
           server/requirements.txt server/requirements-dev.txt server/requirements-accounts.txt)
for f in "${CTX_FILES[@]}" tools/run_tests_parallel.py tools/remote-suite/entry.sh; do
  [[ -f "$ROOT/$f" ]] || die "$ROOT/$f is missing: not a whisper-nib checkout"
done

if [[ "$ALLOW_DIRTY" -eq 0 ]]; then
  if [[ -n "$(git -C "$ROOT" status --porcelain)" ]]; then
    git -C "$ROOT" status --short >&2
    die "the worktree has uncommitted changes (see above); commit them or pass --allow-dirty"
  fi
fi

# Never shipped, whatever git says or --include names: credentials, the user's own settings and
# what the app records. A tracked template (.env.example) is not one of them.
denied() {
  case "$1" in
    *.example|*.sample|*.template) return 1 ;;
    .env|*/.env|.env.*|*/.env.*|src/config.yaml|src/config.yaml.*|config.yaml|*/config.yaml) return 0 ;;
    recordings|recordings/*|*/recordings|*/recordings/*|last_recording.wav|*/last_recording.wav) return 0 ;;
    ios-settings.json|*/ios-settings.json|.test-durations.json*|*/.test-durations.json*) return 0 ;;
  esac
  return 1
}

# One private directory (mode 700, from mktemp -d) holds everything this run writes locally: the
# log, the build log and the list of files to ship. No predictable name next to it.
WORK="$(mktemp -d "${TMPDIR:-/tmp}/remote-suite.XXXXXX")"
LOG="$WORK/run.log"
IMAGE_REPO="whisper-nib-suite"
LABEL="org.whispernib.suite=1"
KEEP_IMAGES=5       # tags with our label that stay on the host, the one of this run included
if [[ "$AS_GITHUB" -eq 1 ]]; then       # a label of its own: neither kind pushes the other's images out
  IMAGE_REPO="whisper-nib-suite-github"; LABEL="org.whispernib.suite=github"; KEEP_IMAGES=2
fi

# The image's identity: every file the Dockerfile copies, the Dockerfile, and the build arguments.
SHA="$(cd "$ROOT" && sha256sum "${CTX_FILES[@]}" | awk '{print $1}')"
SHA="$(printf '%s|%s|%s' "$SHA" "$BASE_IMAGE" "$PIP_INDEX" | sha256sum | cut -c1-12)"
IMAGE="$IMAGE_REPO:$SHA"

SSH=(ssh -o BatchMode=yes -o LogLevel=ERROR "$HOST")
RSH="ssh -o BatchMode=yes -o LogLevel=ERROR"

# The host resolves its own $HOME; nothing about it is written here.
REMOTE_BASE="${WN_SUITE_REMOTE_BASE:-}"
if [[ -z "$REMOTE_BASE" ]]; then
  # shellcheck disable=SC2016  # $HOME is the host's, expanded there
  REMOTE_BASE="$("${SSH[@]}" 'printf %s "$HOME/.cache/whisper-nib-suite"' 2>/dev/null || true)"
fi
[[ -n "$REMOTE_BASE" ]] || die "cannot reach $HOST over ssh (BatchMode)"
[[ "$REMOTE_BASE" =~ ^/[A-Za-z0-9._/-]+$ ]] || die "the remote base directory has a character this script does not quote: $REMOTE_BASE"
RUN_ID="$(date +%Y%m%d-%H%M%S)-$$"
RDIR="$REMOTE_BASE/run-$RUN_ID"
CNAME="wn-suite-$RUN_ID"

# shellcheck disable=SC2329  # called by the trap
cleanup() {
  # Best effort; the container normally exited already (--rm). The run directory goes in every case.
  # run.sh may outlive a killed ssh and write into the directory while it is being removed: stop it
  # first (its pid is in the directory), and remove again until the directory is gone.
  "${SSH[@]}" "kill \$(cat '$RDIR/run.pid' 2>/dev/null) 2>/dev/null; docker rm -f '$CNAME' >/dev/null 2>&1; \
    for i in 1 2 3 4 5; do rm -rf '$RDIR'; [ -e '$RDIR' ] || break; sleep 1; done" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'echo "remote_suite.sh: interrupted" >&2; exit 130' INT TERM

# Modes first: the base and the run directory are ours alone, 700, and the script checks it.
"${SSH[@]}" "umask 077; mkdir -p '$REMOTE_BASE' '$RDIR/src' && chmod 700 '$REMOTE_BASE' '$RDIR' '$RDIR/src' \
  && [ \"\$(stat -c %a '$REMOTE_BASE')\" = 700 ] && [ \"\$(stat -c %a '$RDIR')\" = 700 ]" \
  || die "could not make $REMOTE_BASE and the run directory with mode 700 on $HOST"

# Run directories that a killed run left behind (ours: run-* in our own base, over a day old).
"${SSH[@]}" "find '$REMOTE_BASE' -maxdepth 1 -type d -name 'run-*' -mmin +1440 -exec rm -rf {} + 2>/dev/null || true"

free_gb() {   # free GB where the base directory lives
  "${SSH[@]}" "df -Pk '$REMOTE_BASE' | awk 'NR==2 {print int(\$4/1048576)}'"
}
FREE="$(free_gb)"
[[ "$FREE" =~ ^[0-9]+$ ]] || die "could not read the free disk space of $HOST:$REMOTE_BASE"

# ---- the image ---------------------------------------------------------------------------------
have_image() { "${SSH[@]}" "docker image inspect '$IMAGE' >/dev/null 2>&1"; }
if [[ "$REBUILD" -eq 1 ]] || ! have_image; then
  NEED=$((MIN_FREE_GB > 20 ? MIN_FREE_GB : 20))
  [[ "$FREE" -ge "$NEED" ]] || die "$HOST has $FREE GB free in $REMOTE_BASE, an image build needs $NEED GB: free some space or lower --min-free"
  echo "== building $IMAGE on $HOST (once per lock / Dockerfile change)"
  CTX="$RDIR/ctx"
  "${SSH[@]}" "mkdir -p '$CTX'"
  (cd "$ROOT" && rsync -aR --chmod=Dgo-rwx,Fgo-rwx -e "$RSH" "${CTX_FILES[@]}" "$HOST:$CTX/")
  BUILD_ARGS=""
  [[ -n "$BASE_IMAGE" ]] && BUILD_ARGS+=" --build-arg BASE_IMAGE='$BASE_IMAGE'"
  [[ -n "$PIP_INDEX" ]] && BUILD_ARGS+=" --build-arg PIP_INDEX_URL='$PIP_INDEX'"
  [[ "$AS_GITHUB" -eq 1 ]] && BUILD_ARGS+=" --build-arg AS_GITHUB=1 --label '$LABEL'"
  # flock: two runs that both find the tag missing build it once. --force-rm: a failed build
  # leaves no stopped container behind.
  "${SSH[@]}" "flock '$REMOTE_BASE/build.lock' sh -c \"
      if [ '$REBUILD' = 1 ] || ! docker image inspect '$IMAGE' >/dev/null 2>&1; then
        docker build --pull --force-rm -f '$CTX/tools/remote-suite/Dockerfile' -t '$IMAGE' $BUILD_ARGS '$CTX' || exit 1
      fi\"" 2>&1 | tee "$WORK/build.log" | tail -n 25
  [[ "${PIPESTATUS[0]}" -eq 0 ]] || die "image build failed (log: $WORK/build.log)"
  # Remove old tags that carry OUR label, and only those. The newest ones stay (docker lists the
  # newest first): a run of another branch may be waiting for a slot with one of them, and its
  # `docker run` failed when this step removed every other tag (2026-12-23).
  "${SSH[@]}" "docker images --filter 'label=$LABEL' --format '{{.Repository}}:{{.Tag}}' \
      | grep -v -x '$IMAGE' | tail -n +$KEEP_IMAGES | xargs -r docker rmi >/dev/null 2>&1 || true"
  FREE="$(free_gb)"
fi
[[ "$FREE" -ge "$MIN_FREE_GB" ]] || die "$HOST has $FREE GB free in $REMOTE_BASE, a run needs $MIN_FREE_GB GB (--min-free)"

# ---- the files ---------------------------------------------------------------------------------
echo "== copying the checkout to $HOST"
{
  git -C "$ROOT" ls-files -z
  for inc in "${INCLUDES[@]+"${INCLUDES[@]}"}"; do
    [[ -e "$ROOT/$inc" ]] || die "--include $inc: no such file in the checkout"
    ! denied "$inc" || die "--include $inc: that kind of file (.env, config.yaml, recordings) is never shipped"
    if [[ -d "$ROOT/$inc" ]]; then (cd "$ROOT" && find "$inc" -type f -print0); else printf '%s\0' "$inc"; fi
  done
} | while IFS= read -r -d '' f; do
  denied "$f" && continue
  [[ -f "$ROOT/$f" ]] && printf '%s\0' "$f"
done > "$WORK/files"
[[ -s "$WORK/files" ]] || die "the file list is empty"
if [[ "$ALLOW_DIRTY" -eq 1 ]]; then
  # What is left out, so that a forgotten new file is noticed rather than a test failing oddly.
  NOT_SHIPPED="$(git -C "$ROOT" ls-files --others --exclude-standard | while IFS= read -r f; do
    grep -qzxF -- "$f" "$WORK/files" || echo "  $f"; done)"
  [[ -z "$NOT_SHIPPED" ]] || { echo "== untracked files that are NOT shipped (use --include):"; echo "$NOT_SHIPPED"; }
fi
rsync -a --chmod=Dgo-rwx,Fgo-rwx --from0 --files-from="$WORK/files" -e "$RSH" "$ROOT/" "$HOST:$RDIR/src/"

# ---- fomantic-qt's coverage file and harness (tests/test_semantic_gap.py) ---------------------------
HAVE_FQT=0
FQT_VERSION="$(sed -n 's/^ *"fomantic-qt==\([0-9][0-9.]*\)".*/\1/p' "$ROOT/pyproject.toml" | head -n 1)"
if [[ "$AS_GITHUB" -eq 1 ]]; then
  echo "== no fomantic-qt checkout, as on GitHub: the 2 harness tests of test_semantic_gap will be skipped"
elif [[ -n "$FQT_VERSION" ]] && git -C "$FQT_DIR" rev-parse -q --verify "refs/tags/v$FQT_VERSION" >/dev/null 2>&1; then
  mkdir -p "$WORK/fqt"
  git -C "$FQT_DIR" archive "v$FQT_VERSION" coverage.yaml harness/components | tar -x -C "$WORK/fqt"
  "${SSH[@]}" "umask 077; mkdir -p '$RDIR/fqt' && chmod 700 '$RDIR/fqt'"
  rsync -a --chmod=Dgo-rwx,Fgo-rwx -e "$RSH" "$WORK/fqt/" "$HOST:$RDIR/fqt/"
  HAVE_FQT=1
  echo "== fomantic-qt v$FQT_VERSION: coverage.yaml and harness/components shipped"
else
  echo "== no fomantic-qt checkout with the tag v${FQT_VERSION:-?} in $FQT_DIR: the 2 harness tests of test_semantic_gap will be skipped" >&2
fi

# ---- the run -----------------------------------------------------------------------------------
# The part that runs on the host is a script of its own (bash), written to the run directory:
# quoting a long command through ssh and the host's login shell (zsh here) cost several runs.
#
# --user: files the container writes belong to the caller, so rm -rf of the run directory works.
# passwd and group files of our own: the caller's uid has no entry in the image, and tests ask for
# the account's home directory. (Not the host's /etc/passwd: the Docker daemon may not be where
# the ssh session is, and then that file does not hold the uid either; measured.)
# --tmpfs /tmp: the workstation's temp directory is RAM too, and tests that list a directory
# without sorting (rewrite_specs/test_utils_spec.py) get the same order there as locally, which
# the container's overlay filesystem does not give. The size counts against --memory.
# --tmpfs /run/user/<uid>: the directory a desktop session has. A unix socket path may be at most
# 106 bytes; correction_ipc.posix_paths() moves a longer one there when the directory is the
# caller's and private, and tests/test_single_instance.py builds paths of that length (with a
# 5-digit uid, as the remote account has, they are over the limit): without it they get
# `cannot_wake` instead of `not_responding` / `woke` (measured).
# --init: without it xvfb-run is the container's PID 1 and never returns after the runner exits
# (measured: the run hung for 9 minutes after the last test).
# nice and the CPU affinity (taskset) are inherited by the runner's whole process tree.
{
  echo '#!/bin/bash'
  echo 'set -u; umask 077'
  printf 'BASE=%q RDIR=%q IMAGE=%q CNAME=%q RUN_ID=%q HAVE_FQT=%q\n' "$REMOTE_BASE" "$RDIR" "$IMAGE" "$CNAME" "$RUN_ID" "$HAVE_FQT"
  # shellcheck disable=SC2016  # written into run.sh as it is
  echo 'echo $$ > "$RDIR/run.pid"'
  printf 'JOBS=%q CPUS=%q CPU_LIST=%q SLOTS=%q SLOT_WAIT=%q MEMORY=%q NICE=%q\n' \
         "$JOBS" "$CPUS" "$CPU_LIST" "$SLOTS" "$SLOT_WAIT" "$MEMORY" "$NICE"
  # what the caller set for glibc's heap goes into the container, where the runner keeps it (#268)
  printf 'HEAP=('; for n in MALLOC_PERTURB_ GLIBC_TUNABLES; do if [[ -n "${!n+set}" ]]; then printf '%q %q ' -e "$n=${!n}"; fi; done; printf ')\n'
  if [[ "$AS_GITHUB" -eq 1 ]]; then
    echo 'WAY=(--as-github) MARKS=(-e CI=true -e GITHUB_ACTIONS=true)'
  else
    printf 'WAY=(--jobs %q) MARKS=()\n' "$JOBS"
  fi
  printf 'RUNNER_ARGS=('; for a in "${RUNNER_ARGS[@]+"${RUNNER_ARGS[@]}"}"; do printf '%q ' "$a"; done; printf ')\n'
  cat <<'REMOTE'
# A slot: one of SLOTS lock files, taken with flock for as long as this script lives (the lock is
# released by the kernel when it exits, however it exits). The waiting is polling, once per 5 s.
slot=-1; waited=0
while :; do
  for ((i = 0; i < SLOTS; i++)); do
    exec {fd}>"$BASE/slot-$i.lock"
    if flock -n "$fd"; then slot=$i; break 2; fi
    exec {fd}>&-
  done
  if ((waited == 0)); then echo "== all $SLOTS run slots of this host are busy; waiting (at most $SLOT_WAIT s)"; fi
  ((waited >= SLOT_WAIT)) && { echo "no free run slot after $SLOT_WAIT s" >&2; exit 75; }
  sleep 5; ((waited += 5))
done
if [[ -z "$CPU_LIST" ]]; then
  nproc=$(nproc); end=$((nproc - 1 - slot * CPUS)); start=$((end - CPUS + 1))
  ((start >= 0)) || { echo "slot $slot of $SLOTS needs cores $start..$end: --cpus $CPUS is too many for $nproc cores" >&2; exit 2; }
  CPU_LIST="$start-$end"
fi
echo "== running: slot $slot, cores $CPU_LIST, ${WAY[*]#--}, nice $NICE, image $IMAGE"
cp "$BASE/test-durations.json" "$RDIR/src/.test-durations.json" 2>/dev/null || true
uid=$(id -u); gid=$(id -g)
printf 'root:x:0:0:root:/root:/bin/sh\nsuite:x:%s:%s:suite:/home/suite:/bin/sh\n' "$uid" "$gid" > "$RDIR/passwd"
printf 'root:x:0:\nsuite:x:%s:\n' "$gid" > "$RDIR/group"
du -sm "$RDIR" | awk '{print "disk: run directory before the run: " $1 " MB"}' > "$RDIR/disk-report.txt"
FQT=()
[[ "$HAVE_FQT" == 1 ]] && FQT=(-v "$RDIR/fqt":/fqt:ro -e FOMANTIC_QT_DIR=/fqt)
rc=0
docker run --rm --init --name "$CNAME" --user "$uid:$gid" \
  --memory "$MEMORY" --tmpfs /tmp:rw,exec,mode=1777,size=24g \
  --tmpfs "/run/user/${uid}:rw,mode=0700,uid=${uid},gid=${gid}" \
  -e HOME=/tmp -v "$RDIR/passwd":/etc/passwd:ro -v "$RDIR/group":/etc/group:ro \
  "${HEAP[@]+"${HEAP[@]}"}" "${MARKS[@]+"${MARKS[@]}"}" "${FQT[@]+"${FQT[@]}"}" -v "$RDIR/src":/work -w /work "$IMAGE" \
  sh tools/remote-suite/entry.sh "$CPU_LIST" "$NICE" "${WAY[@]}" --log-dir /work/.suite-logs "${RUNNER_ARGS[@]+"${RUNNER_ARGS[@]}"}" || rc=$?
if [ -s "$RDIR/src/.test-durations.json" ]; then
  cp "$RDIR/src/.test-durations.json" "$BASE/test-durations.json.tmp.$RUN_ID" \
    && mv "$BASE/test-durations.json.tmp.$RUN_ID" "$BASE/test-durations.json"
fi
{
  du -sm "$RDIR" | awk '{print "disk: run directory after the run:  " $1 " MB (removed now)"}'
  docker image inspect "$IMAGE" --format 'disk: image {{.Size}} bytes (kept)' 2>/dev/null
  df -Pk "$BASE" | awk 'NR==2 {print "disk: " int($4/1048576) " GB free in the base directory"}'
} >> "$RDIR/disk-report.txt"
exit $rc
REMOTE
} > "$WORK/run.sh"
rsync -a --chmod=Dgo-rwx,Fgo-rwx -e "$RSH" "$WORK/run.sh" "$HOST:$RDIR/run.sh"

set +e
"${SSH[@]}" "bash '$RDIR/run.sh'" 2>&1 | tee "$LOG" &
# In the background and waited for, so that Ctrl-C and kill reach the trap at once instead of
# after the run (the trap removes the container).
wait $!
set -e

if [[ -n "$PULL_LOGS" ]]; then
  mkdir -p "$PULL_LOGS"
  # before the trap removes the directory; the copy must not turn a failed run into a pass
  "${SSH[@]}" "test -d '$RDIR/src/.suite-logs'" 2>/dev/null \
    && rsync -a -e "$RSH" "$HOST:$RDIR/src/.suite-logs/" "$PULL_LOGS/" || true
fi

LAST="$(grep -v '^[[:space:]]*$' "$LOG" | tail -n 1)"
"${SSH[@]}" "cat '$RDIR/disk-report.txt'" 2>/dev/null | tee -a "$LOG" || true
echo "== last line of the runner: $LAST   (log: $LOG)"
[[ "$LAST" == "OK" ]]
}

main "$@"
exit $?
