#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Does this CI run need the Helm install test (#42)? Prints `run=true` or `run=false`.
#
# Always for a tag and a manual run. Otherwise only when the chart, the server or the test of the
# two changed: against the pull request's base, on main against the commit before the push, on
# another branch against where it left main. When the base cannot be told, it runs.
#
# Reads EVENT, REF_TYPE, REF_NAME, BEFORE (the push's previous commit) and BASE_SHA (the pull
# request's base); run inside the checkout, with history.
set -euo pipefail

PATHS='^(deploy/helm/|deploy/images/|server/|tests/fixtures/helm/|tests/contract/|tests/test_helm_chart\.py$|tools/helm_smoke\.sh$|tools/helm_ci_changed\.sh$|tools/fetch_k8s_tools\.sh$|tools/contract_check\.py$|src/whisperwriter/(__init__\.py|postprocess\.py|numerals\.py|taiwan_script\.py|opencc_tables\.json|opencc_builtin_keep\.json)$|\.github/workflows/server\.yml$)'

answer() {
    echo "run=$1"
    exit 0
}

[ "${REF_TYPE:-}" = tag ] && answer true
[ "${EVENT:-}" = workflow_dispatch ] && answer true

case "${EVENT:-}" in
    pull_request) base="${BASE_SHA:-}" ;;
    *)
        if [ "${REF_NAME:-}" = main ]; then
            base="${BEFORE:-}"
        else
            base="$(git merge-base origin/main HEAD 2>/dev/null)" || base=''
        fi
        ;;
esac
case "$base" in ''|0000000000000000000000000000000000000000) answer true ;; esac
git cat-file -e "${base}^{commit}" 2>/dev/null || answer true

changed="$(git diff --name-only "$base" HEAD)" || answer true
if grep -Eq "$PATHS" <<< "$changed"; then
    answer true
fi
answer false
