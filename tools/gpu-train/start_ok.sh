#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# r8.1 (#293): may a training start on the files in this folder?
#
#   start_ok.sh DATA_FOLDER      status 0: yes; 2: no
#
# START_OK is written by the last gate before a training, which asks for the agreed rule, the start, the limits and that
# nothing judged is in the list. Its form is that of GATES_OK: `sha256sum` lines of the four files, in this order.
set -euo pipefail
no() { echo "the start gate has not passed for these files ($1); train through the DVC stage" >&2; exit 2; }
cd "${1:?the data folder}" 2>/dev/null || no "no data folder"
[[ -s START_OK ]] || no "no START_OK"
[[ "$(cut -c67- START_OK)" == $'train_mix.jsonl\ndev.jsonl\nprompts.jsonl\ndev-prompts.jsonl' ]] || no "START_OK does not name the four files"
[[ -s GATES_OK && ! GATES_OK -nt START_OK ]] || no "START_OK is older than GATES_OK"
sha256sum --status -c START_OK 2>/dev/null || no "other digests"
