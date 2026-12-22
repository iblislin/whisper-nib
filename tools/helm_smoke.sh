#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Install test of the Helm chart (#42) on a THROW-AWAY cluster, without a GPU: install, contract
# suite, exposure checks, upgrade, rollback, uninstall. It creates and deletes things in the
# cluster of $KUBECONFIG, so it refuses any context that is not a kind cluster.
#
#   kind create cluster --config tests/fixtures/helm/kind.yaml --image <pinned node image>
#   KUBECONFIG=/path/of/a/kind/config AUDIO=jfk.wav tools/helm_smoke.sh
#
# Needs: kubectl and helm on PATH; the three images (gateway, accounts, cuda) of the chart's
# appVersion already on the node (`kind load docker-image`); PYTHON with the test dependencies.
set -euo pipefail

: "${KUBECONFIG:?set KUBECONFIG to the config of a throw-away kind cluster}"
: "${AUDIO:?set AUDIO to a short speech WAV file}"
PYTHON="${PYTHON:-python3}"
NS="${NS:-whisper-smoke}"
ACCOUNTS_PORT="${ACCOUNTS_PORT:-18192}"
# The gateway's NodePort, mapped to the host's loopback by tests/fixtures/helm/kind.yaml.
url="http://127.0.0.1:30180"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
CHART="${CHART:-$REPO/deploy/helm/whisper-server}"
VALUES="$REPO/tests/fixtures/helm/values-kind.yaml"
REL=whisper-server

context="$(kubectl config current-context)"
case "$context" in
    kind-*) ;;
    *) echo "helm_smoke: context '$context' is not a kind cluster, refusing" >&2; exit 2 ;;
esac

work="$(mktemp -d)"
pids=()
cleanup() {
    status=$?
    for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
    if [ "$status" -ne 0 ]; then
        # Startup and access lines of the throw-away release; no real traffic ran.
        kubectl -n "$NS" get pods,pvc,jobs -o wide || true
        kubectl -n "$NS" get events --sort-by=.lastTimestamp | tail -30 || true
        for d in gateway backend otel-collector; do
            kubectl -n "$NS" logs "deploy/$REL-$d" --all-containers --tail=40 || true
        done
        kubectl -n "$NS" logs "job/$REL-model-fetch" --tail=20 || true
    fi
    rm -rf "$work"
}
trap cleanup EXIT

k() { kubectl -n "$NS" "$@"; }

echo "== Secrets (random values, never printed)"
kubectl create namespace "$NS"
( umask 077
  head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > "$work/backend-key"
  head -c 48 /dev/urandom | base64 | tr -d '=+/\n' > "$work/session"
  head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > "$work/client-secret"
  head -c 32 /dev/urandom | base64 > "$work/token-keys"
  printf '%s\n' '- id: fake' '  issuer_url: https://idp.example.org' '  client_id: ci-client' \
      '  client_secret_file: idp-client-secret' '  recheck: true' '  gate:' \
      '    - {claim: tid, equals: ci-tenant}' > "$work/providers.yaml" )
k create secret generic whisper-backend-key --from-file=backend-key="$work/backend-key"
k create secret generic whisper-accounts-session \
    --from-file=accounts-session-secret="$work/session"
# `recheck: true` above: the account service starts only when it can read and use this key.
k create secret generic whisper-accounts-token-keys \
    --from-file=accounts-token-keys="$work/token-keys"
k create secret generic whisper-accounts-config \
    --from-file=providers.yaml="$work/providers.yaml" \
    --from-file=idp-client-secret="$work/client-secret"

wait_ready() {
    for d in gateway backend otel-collector; do
        k rollout status "deploy/$REL-$d" --timeout=600s
    done
}

echo "== Install"
helm -n "$NS" install "$REL" "$CHART" -f "$VALUES" --wait --timeout 20m
wait_ready
k get pods,svc,pvc,networkpolicy

issue_key() {
    ( umask 077
      k exec "deploy/$REL-gateway" -c gateway -- \
          python -m gateway.keyctl issue --owner ci:smoke --name ci-smoke > "$work/key" )
    grep -Eq '^wn_[A-Za-z0-9_-]{43}$' "$work/key"
}

forward() {   # forward SERVICE LOCAL REMOTE
    k port-forward "svc/$1" "$2:$3" > "$work/forward-$2.log" 2>&1 &
    pids+=($!)
    for _ in $(seq 1 60); do
        curl -fsS "http://127.0.0.1:$2/health" > /dev/null 2>&1 && return 0
        sleep 1
    done
    echo "helm_smoke: no answer through the port-forward to $1" >&2
    return 1
}

stop_forwards() {
    for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; wait "$p" 2>/dev/null || true; done
    pids=()
}

models_status() {   # the HTTP status of /v1/models with the key in the file $1
    printf 'header = "Authorization: Bearer %s"\n' "$(cat "$1")" |
        curl -sS -K - -o /dev/null -w '%{http_code}' "$url/v1/models"
}

models_answer_200() {   # wait for it: the node's rules follow a new pod a moment after `rollout status`
    for _ in $(seq 1 30); do
        status="$(models_status "$work/key" 2>/dev/null || true)"
        [ "$status" = 200 ] && return 0
        sleep 1
    done
    echo "helm_smoke: /v1/models with a valid key ended with '$status', wanted 200" >&2
    return 1
}

echo "== A client key, and the contract suite through the gateway Service"
issue_key
for _ in $(seq 1 60); do
    [[ "$(curl -fsS "$url/health" 2>/dev/null)" == *'"ready":true'* ]] && break
    sleep 2
done
curl -fsS "$url/health"; echo
"$PYTHON" "$REPO/tools/contract_check.py" --url "$url" \
    --key-file "$work/key" --audio "$AUDIO" \
    --expect-capability post_processing --max-upload-bytes 26214400

echo "== The gateway's telemetry reaches the Collector (whose export goes nowhere here)"
traces_arrived() { [[ "$(k logs "deploy/$REL-otel-collector" 2>&1)" == *'"otelcol.signal": "traces"'* ]]; }
for _ in $(seq 1 60); do
    traces_arrived && break
    sleep 2
done
traces_arrived

echo "== The account service shares the key store"
forward "$REL-accounts" "$ACCOUNTS_PORT" 8002
k exec "deploy/$REL-gateway" -c accounts -- test -s /var/lib/whisper-nib/keys.db

echo "== Non-root, read-only, no service account token"
test "$(k exec "deploy/$REL-gateway" -c gateway -- id -u)" = 10001
test "$(k exec "deploy/$REL-gateway" -c accounts -- id -u)" = 10001
test "$(k exec "deploy/$REL-backend" -c backend -- id -u)" = 10001
if k exec "deploy/$REL-gateway" -c gateway -- touch /app/probe 2>/dev/null; then
    echo "the gateway's file system is writable" >&2; exit 1
fi
if k exec "deploy/$REL-gateway" -c gateway -- \
        test -e /var/run/secrets/kubernetes.io/serviceaccount/token; then
    echo "a service account token is mounted" >&2; exit 1
fi

echo "== NetworkPolicy: only the gateway reaches the backend and the Collector"
image="$(k get deploy "$REL-gateway" -o jsonpath='{.spec.template.spec.containers[0].image}')"
# Exit 0: connected; 3: the name resolved and no connection was made.
connect='import socket, sys, time
host, port, tries = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
socket.getaddrinfo(host, port)
for _ in range(tries):
    try:
        socket.create_connection((host, port), 3).close()
        sys.exit(0)
    except OSError:
        time.sleep(1)
sys.exit(3)'
probe() {   # probe NAME LABELS HOST PORT TRIES -> prints the exit code of the connect
    k run "$1" --image="$image" --image-pull-policy=IfNotPresent --restart=Never \
        --labels="$2" --command -- python -c "$connect" "$3" "$4" "$5" > /dev/null
    for _ in $(seq 1 90); do
        phase="$(k get pod "$1" -o jsonpath='{.status.phase}')"
        case "$phase" in Succeeded|Failed) break ;; esac
        sleep 1
    done
    k get pod "$1" -o jsonpath='{.status.containerStatuses[0].state.terminated.exitCode}'
    k delete pod "$1" --wait=true > /dev/null
}
gateway_labels="app.kubernetes.io/name=whisper-server,app.kubernetes.io/instance=$REL,app.kubernetes.io/component=gateway"
expect() {   # expect WANTED_EXIT_CODE NAME LABELS HOST PORT TRIES
    want="$1"; shift
    got="$(probe "$@")"
    if [ "$got" != "$want" ]; then
        echo "helm_smoke: $1 to $3:$4 ended with '$got', wanted $want (0 connected, 3 refused)" >&2
        return 1
    fi
}
# The control first: the same probe with the gateway's labels gets through.
expect 0 probe-allowed "$gateway_labels" "$REL-backend" 8000 20
expect 3 probe-denied app=probe "$REL-backend" 8000 3
expect 0 probe-allowed-otel "$gateway_labels" "$REL-otel-collector" 4318 20
expect 3 probe-denied-otel app=probe "$REL-otel-collector" 4318 3
# The backend reaches nothing outside; the gateway, which has no egress rule, is the control.
k exec "deploy/$REL-gateway" -c gateway -- python -c "$connect" 1.1.1.1 53 5
if k exec "deploy/$REL-backend" -- python -c "$connect" 1.1.1.1 53 3; then
    echo "the backend reached the internet" >&2; exit 1
fi
echo "backend: reachable from the gateway only, no egress"

echo "== Upgrade keeps the key store and the model"
stop_forwards
helm -n "$NS" upgrade "$REL" "$CHART" -f "$VALUES" --set gateway.queueMax=9 --wait --timeout 20m
wait_ready
test "$(k exec "deploy/$REL-gateway" -c gateway -- printenv WHISPERNIB_QUEUE_MAX)" = 9
models_answer_200

echo "== Rollback"
stop_forwards
helm -n "$NS" rollback "$REL" 1 --wait --timeout 20m
wait_ready
test "$(k exec "deploy/$REL-gateway" -c gateway -- printenv WHISPERNIB_QUEUE_MAX)" = 8
models_answer_200

echo "== A broken account service does not take transcription down"
# An image digest that does not exist: the account service's container never runs, and stays that
# way (a crashing one looks ready for a moment after each restart, which no test can rely on). No
# --wait: this release never becomes ready.
helm -n "$NS" upgrade "$REL" "$CHART" -f "$VALUES" \
    --set "image.digests.accounts=sha256:$(printf '0%.0s' $(seq 1 64))" --timeout 20m
accounts_broken() {   # one pod: gateway ready, account service not started, pod not ready
    state="$(k get pod -l app.kubernetes.io/component=gateway -o jsonpath='{range .items[*]}{.status.containerStatuses[?(@.name=="gateway")].ready} {.status.containerStatuses[?(@.name=="accounts")].ready} {.status.containerStatuses[?(@.name=="accounts")].state.waiting.reason} {.status.conditions[?(@.type=="Ready")].status};{end}' 2>/dev/null)"
    [[ "$state" =~ ^true\ false\ (ErrImagePull|ImagePullBackOff)\ False\;$ ]]
}
for _ in $(seq 1 120); do
    accounts_broken && break
    sleep 2
done
accounts_broken || { echo "helm_smoke: the account service did not end up broken: $state" >&2; exit 1; }
models_answer_200 || { echo "helm_smoke: the account service is down, and so is the API" >&2; exit 1; }
accounts_broken || { echo "helm_smoke: the pod changed while it was asked: $state" >&2; exit 1; }
echo "accounts down, a request with a valid key: $status"

echo "== Uninstall keeps the volumes"
stop_forwards
helm -n "$NS" uninstall "$REL" --wait
k get pvc "$REL-keys" "$REL-models" -o name
kubectl delete namespace "$NS" --wait=true
echo "helm_smoke: OK"
