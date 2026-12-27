#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# What runs inside the container of tools/remote_suite.sh, in the copy of the checkout mounted at
# /work:
#
#   entry.sh <cpu-list> <nice> <runner argument>...
#   entry.sh <cpu-list> <nice> --as-github <argument of as_github.py>...
#
# The copy carries git's files but not .git, and some tests read git (`git ls-files` for the
# licence headers, throwaway repositories for the export tools), so a one-commit repository is
# made out of what was copied. Then the runner starts with the given CPU affinity and niceness,
# on a virtual X display (pynput connects to $DISPLAY when it is imported).
set -eu
cpus="$1"; level="$2"; shift 2

git init -q
# -f: files that are tracked but match .gitignore must be in the index too, or `git ls-files`
# would list fewer files than the real checkout has.
git add -f -A -- . ':!.test-durations.json'
git -c user.name=suite -c user.email=suite@localhost commit -q --allow-empty -m 'the copy under test'

if [ "${1:-}" = --as-github ]; then
  shift
  exec taskset -c "$cpus" nice -n "$level" python tools/remote-suite/as_github.py "$@"
fi

# -noreset: without it the X server starts over each time its last client leaves, and cuts a client
# that connects at that moment (about 1 in 85 connections of a probe; a test module then failed to
# import pynput, twice in one day).
exec taskset -c "$cpus" nice -n "$level" xvfb-run -a -s '-screen 0 1280x1024x24 -noreset' \
  python tools/run_tests_parallel.py "$@"
