# WhisperNib server: install on Kubernetes with Helm

The chart in [`whisper-server/`](whisper-server/) (#42) installs what the Compose project
([`deploy/compose/`](../compose/README.md)) runs on one host: the gateway (API keys, limits,
`/health`, server-side post-processing) in front of one decoding backend, and, if you want them,
the account service (sign in, issue your own keys), an HTTPS front through the cluster's ingress
controller and an OpenTelemetry Collector. Names, defaults and refusals follow the Compose project.

**Not published yet.** Releases do not carry the packaged chart until the maintainer turns that on
([Releases](#releases)); until then install from a checkout. It has been installed on a test
cluster without a GPU; **it has not run on a GPU cluster**.

The backend decodes with faster-whisper. In 0.5.0 whisper.cpp takes its place. Nothing has to be done
now; the notes of that release will say what changes for an installed server.

## What you get

| Object | What it is |
|---|---|
| `<release>-gateway` | Deployment (1 replica) and Service (port 8000). With `accounts.enabled`, the account service is a second container of the same pod, with its own Service (port 8002) |
| `<release>-backend` | Deployment (1 replica, one GPU) and Service. Only the gateway reaches it |
| `<release>-model-fetch` | Job after install and upgrade, with `modelFetch.enabled` |
| `<release>-otel-collector` | Deployment, Service and ConfigMap, with `telemetry.enabled` |
| `<release>-keys`, `<release>-models` | PersistentVolumeClaims: the key store and the model cache. `helm uninstall` keeps them |
| NetworkPolicies | the backend: in from the gateway only, **nothing out**; the Collector: in from the gateway only |

`<release>` is the release name if it contains `whisper-server`, else `<release>-whisper-server`.
The examples use `whisper-server`.

Every pod runs as UID 10001 with no capabilities, no privilege escalation, the default seccomp
profile and no service account token. The gateway, the account service and the Collector have
read-only file systems (the backend does not, as in the Compose project). No pod mounts a host
path. The third-party image (the Collector) is pinned by digest; `image.digests` can pin ours.

The account service shares the gateway's pod on purpose: both write one SQLite file, which needs
one host and one mount of the volume. A broken sign-in does not take transcription down: with
`accounts.enabled` the gateway's Service sends to the pod even while the pod is not ready
(`publishNotReadyAddresses`; [how to see that sign-in is down](#is-sign-in-down)).

The cost of that: the Service also sends requests to a gateway that is **still starting**, so during
a restart or an upgrade a client can see a short connection error instead of being held back.

There is no PodDisruptionBudget: each workload is a single replica (one SQLite writer, one GPU),
so a budget would only stop a node from being drained.

## 1. Prerequisites

- Kubernetes 1.29 or newer, Helm 3 or 4, and `kubectl`.
- A cluster network that **enforces NetworkPolicy**. Without one the policies are accepted and do
  nothing, and any pod of the cluster can reach the backend (which still wants its key).
- A default StorageClass, or name one (`keyStore.storageClass`, `modelCache.storageClass`). The
  key store needs a block or local file system: **not NFS**.
- For NVIDIA: the NVIDIA device plugin or GPU Operator, so that nodes offer `nvidia.com/gpu`. Where
  the NVIDIA runtime is not the default, set `backend.runtimeClassName` (often `nvidia`).

## 2. Secrets

The chart never creates a Secret and no value can hold one. Make them first:

```bash
kubectl create namespace whisper
( umask 077; head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > backend-key )
kubectl -n whisper create secret generic whisper-backend-key --from-file=backend-key=backend-key
shred -u backend-key
```

## 3. Install

A new install lets **nobody** in: its key store is empty and every request is refused with 401
until you issue the [first key](#4-the-first-key).

Write your own values file; keep it, every upgrade needs it.

```yaml
# my-values.yaml
image:
  prefix: ghcr.io/<owner>/     # where the release's images are, with the trailing slash
  tag: "<version>"             # empty: the chart's appVersion
backendKey:
  existingSecret: whisper-backend-key
model:
  id: Systran/faster-whisper-tiny                      # check the licence of your model
  revision: d90ca5fe260221311c53c58e660288d3deb8d356   # the Hub commit, never a branch
```

```bash
# The first time: also download the model (the only step that needs the internet).
helm -n whisper install whisper-server deploy/helm/whisper-server -f my-values.yaml \
    --set modelFetch.enabled=true --wait --timeout 30m
```

The backend runs offline (`backend.hfHubOffline`): without the download, transcriptions fail. The
Job runs on the backend's node, because the model cache is a ReadWriteOnce volume.

**Choosing the GPU.** The backend asks for exactly one GPU (`nvidia.com/gpu: 1`), and the cluster
decides which. To choose the card, choose the node, for example
`backend.nodeSelector: {nvidia.com/gpu.product: "..."}`; to choose a slice, name its resource in
`backend.gpu.resourceName`. The chart has no setting for a device index: an index given to a pod by
hand would bypass the scheduler and could take another workload's card. Check the backend's first
log line says `device=cuda cuda_devices=1`
(`kubectl -n whisper logs deploy/whisper-server-backend | grep whispernib-backend`). With no GPU
it refuses to start; see the Compose README, "The GPU is not used".

**The idle model.** After `backend.modelIdleTimeoutSeconds` (300) without a request the CUDA backend
unloads the model, and the next request waits until it is loaded again. `-1` keeps it loaded: no wait
after a pause, and its GPU memory stays taken. A pod keeps the whole GPU it asked for either way, so on
a GPU that is not shared (no time-slicing) the freed memory helps nobody. Numbers and the other values: the
Compose README, "The idle model".

`backend.allowCpu: true` decodes on the CPU on purpose and asks for no GPU. CI uses it; do not set
it on a GPU cluster.

## 4. The first key

On a new volume an init container creates an **empty** key store, so the gateway starts and lets
nobody in until you issue a key (Compose refuses to start instead; in a cluster there would be no
running pod to issue it from).

```bash
( umask 077; kubectl -n whisper exec deploy/whisper-server-gateway -c gateway -- \
    python -m gateway.keyctl issue --owner local:admin --name first-key > my-key )
```

`keyctl list` and `keyctl revoke ID` run the same way.

```bash
kubectl -n whisper port-forward svc/whisper-server-gateway 18180:8000
curl -fsS http://127.0.0.1:18180/health
```

The app's API address is then `http://127.0.0.1:18180/v1`, or your ingress (below).

## Sign-in (optional)

As in the [Compose README](../compose/README.md#5-keys-pick-how-people-get-them), option B: register
`<publicUrl>/callback/<provider id>` at your provider and write `providers.yaml`. Then:

```bash
kubectl -n whisper create secret generic whisper-accounts-config \
    --from-file=providers.yaml --from-file=entra-client-secret
( umask 077; head -c 48 /dev/urandom | base64 | tr -d '=+/\n' > session )
kubectl -n whisper create secret generic whisper-accounts-session \
    --from-file=accounts-session-secret=session && shred -u session
```

```yaml
accounts:
  enabled: true
  publicUrl: https://whisper.example.com
  config: {existingSecret: whisper-accounts-config}
  sessionSecret: {existingSecret: whisper-accounts-session}
  # caFile: ca.pem        # a private CA, as a key of the config Secret
```

`sessionHours`, `maxKeysPerUser`, `maxKeyDays`, `appKeyDays` and `trustedProxies` mean what their
`ACCOUNTS_*` counterparts mean in `deploy/compose/.env.example`. `trustedProxies` is empty here:
name your ingress controller (a host name that resolves to its pods) if the per-client rate limit
should count clients and not the controller.

### Ending access when somebody leaves the group (optional)

Off by default. What it does, whom to tell, and what to know about the 72 hours is in the
[Compose README](../compose/README.md#ending-access-when-somebody-leaves-the-group-optional); it was
tried with Microsoft Entra ID, not with GitLab. Add `recheck: true` to the provider in
`providers.yaml`, replace the config Secret, and make the key:

```bash
( umask 077; openssl rand -base64 32 > token-keys )
kubectl -n whisper create secret generic whisper-accounts-token-keys \
    --from-file=accounts-token-keys=token-keys && shred -u token-keys
```

```yaml
accounts:
  recheck:
    enabled: true
    tokenKeySecret: {existingSecret: whisper-accounts-token-keys}
```

The pod then needs HTTPS to the provider all the time, not only while somebody signs in: allow it if
your cluster restricts egress. Do not keep a copy of this Secret beside a backup of the key store.
To switch it off, take `recheck: true` out of `providers.yaml` first and let the account service start
once (that lifts the time limits of everybody who has access then), then set `enabled: false`. The
`keyctl` commands of the Compose README run in the gateway container:
`kubectl -n whisper exec deploy/whisper-server-gateway -c gateway -- python -m gateway.keyctl list`.

### Is sign-in down?

Transcription keeps working when the account service does not, so look for it:

```bash
kubectl -n whisper get pods -l app.kubernetes.io/component=gateway      # 2/2; 1/2 is one down
kubectl -n whisper logs deploy/whisper-server-gateway -c accounts       # why it does not start
kubectl -n whisper port-forward deploy/whisper-server-gateway 18182:8002 &
curl -fsS http://127.0.0.1:18182/health                                 # does it answer
```

A wrong or missing Secret shows as `1/2` with a growing restart count, and `helm upgrade --wait`
reports the release as not ready. A service that hangs is restarted after about a minute and a half.

## HTTPS through the cluster's ingress (optional)

```yaml
ingress:
  enabled: true
  className: nginx                 # your controller's class
  host: whisper.example.com
  tlsSecretName: whisper-tls       # an existing TLS Secret, or the one cert-manager writes
  annotations: {}
```

`/v1` and `/health` go to the gateway, everything else to the account service. The chart refuses an
ingress without TLS. Set your controller's limits with `annotations`, with the numbers of the
Compose README's table: a request body of 28311552 bytes (`maxUploadBytes` + 2 MiB) and read and
send timeouts of 420 s (`queueTimeoutSeconds` + `requestTimeoutSeconds` + 60). Many controllers
default to 1 MiB and 60 s, which is too little.

## Telemetry (optional)

As `compose.otel.yaml`: the gateway sends traces, metrics and logs to a Collector in the release,
which forwards them. What is and is not sent is in the Compose README.

```yaml
telemetry:
  enabled: true
  exportEndpoint: https://otel.example.org
  compression: gzip                  # "none" (default) for the Aspire Dashboard
  # allowInsecureExport: true        # needed for a plaintext http:// endpoint on another host
```

An exporter that needs credentials: put a whole `collector.yaml` (start from
`whisper-server/files/collector.yaml`) with its `headers:` into a Secret and name it in
`telemetry.existingConfigSecret`. Never put a credential in the URL or in a value.

## Changing a Secret

The pods read the Secrets at start. After replacing one:

```bash
kubectl -n whisper rollout restart deploy/whisper-server-gateway deploy/whisper-server-backend
```

## Upgrading

Server first, then the apps (`docs/api/compatibility.md`). Back up the key store:

```bash
( umask 077
  kubectl -n whisper exec deploy/whisper-server-gateway -c gateway -- sh -c '
    python -c "
import sqlite3
src = sqlite3.connect(\"file:/var/lib/whisper-nib/keys.db?mode=ro\", uri=True)
dst = sqlite3.connect(\"/tmp/keys-backup.db\")
src.backup(dst); dst.close(); src.close()" && cat /tmp/keys-backup.db && rm -f /tmp/keys-backup.db' \
    > "keys-$(date +%F).db" )
```

Then, with the chart of the new version and your values file:

```bash
helm -n whisper upgrade whisper-server deploy/helm/whisper-server -f my-values.yaml --wait --timeout 30m
curl -fsS https://whisper.example.com/health      # shows the new version
```

If `model.id` or `model.revision` changed, add `--set modelFetch.enabled=true`. Set `image.tag`
(or leave it empty) so that all images come from one release. The gateway and the backend are
replaced, not rolled, so the server is down while the new pods start.

## Rollback

```bash
helm -n whisper history whisper-server
helm -n whisper rollback whisper-server <revision> --wait --timeout 30m
```

A rollback restores the chart and values of that revision. It does **not** restore data: the
volumes keep what the newer version wrote. A gateway refuses a key store whose schema is newer than
it knows; then restore the copy you made before the upgrade: scale the gateway down
(`kubectl -n whisper scale deploy/whisper-server-gateway --replicas=0`), replace `keys.db` on the
`whisper-server-keys` claim from a temporary pod (delete `keys.db-wal` and `keys.db-shm` with it,
owner 10001), and scale up again.

## Uninstall

```bash
helm -n whisper uninstall whisper-server
kubectl -n whisper delete pvc whisper-server-keys whisper-server-models   # only to lose keys and models
```

## AMD / Intel (preview)

`image.variant: vulkan` is written but has not run on a GPU, and the Vulkan image is not released.
It needs `backend.gpu.resourceName` (`amd.com/gpu` or `gpu.intel.com/i915`), a claim
`vulkan.modelsClaim` with the ggml model and its LocalAI YAML, a Secret `vulkan.apiKeysSecret` with
a JSON list holding the backend key, and, on many nodes, `backend.supplementalGroups` with the
host's `render` group id.

## Releases

The release workflow (`.github/workflows/server.yml`, job `release-assets`) packages the chart on
every release tag and dry run, with `version` and `appVersion` from the tag and `image.prefix` set to
the release's registry. **It attaches the package to the release only when the repository variable
`PUBLISH_HELM_CHART` is `true`** (Settings, Secrets and variables, Actions, Variables). Unset, the
package is built, checked and thrown away. With it on, install straight from the release:

```bash
helm -n whisper install whisper-server \
    https://github.com/iblislin/whisper-nib/releases/download/v<version>/whisper-server-<version>.tgz \
    -f my-values.yaml
```

## Checking the chart

`tests/test_helm_chart.py` compares `helm template` with the rendered files under
`tests/fixtures/helm/` and checks their security settings (`UPDATE_GOLDEN=1` rewrites them; read
the diff). `tools/helm_smoke.sh` installs the chart on a throw-away kind cluster and runs the
contract suite, the NetworkPolicy checks, an upgrade and a rollback; the `helm-install` job of
`server.yml` runs it when the chart or the server changes.
