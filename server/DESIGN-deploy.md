# Deployment artefacts (draft for 0.3.0)

Status: draft, 2026-12-05. Design only; implementation is planned to start with next week's quota.

## What we ship

| Artefact | For | Notes |
|---|---|---|
| **Container images** `whisper-server:<ver>-cuda`, `whisper-server:<ver>-vulkan` | everyone | one front, two backends (see `DESIGN.md`); multi-stage build, non-root user, no weights or keys inside |
| **Docker Compose** file (`deploy/compose/`) | a single host | took the place of the [first server](README.md#if-you-still-run-the-first-server) |
| **Helm chart** (`deploy/helm/whisper-server/`) | Kubernetes | the de-facto packaging for third-party apps on Kubernetes |
| Plain manifests rendered from the chart (`helm template`) | Kustomize / GitOps users | generated in CI, never hand-edited, so they cannot drift |

Kubernetes options considered: **Helm** (templated, versioned, values per environment — the most
common way to distribute an app), **Kustomize** (built into `kubectl`, overlays without templating
— good for in-house config, weaker for distributing a parameterised app), plain YAML (no
parameters). An Operator is out of scope (no lifecycle logic that needs one). Helm is the primary
artefact; Kustomize users get the rendered manifests.

## Versioning — one version for app and server (decided 2026-12-05)

- The WhisperNib app and the server (images, Compose, chart, auth component) **always carry
  the same version number**. `<ver>` above is that number: release 0.3.0 = MSI `win-v0.3.0` +
  images `whisper-server:0.3.0-cuda` / `-vulkan` + chart `appVersion: 0.3.0`.
- Every release ships both sides, even when one side has no code change (it is rebuilt and
  retagged), so "app X.Y.Z talks to server X.Y.Z" is always true and testable.
- The contract tests run in CI for each release against both sides at that version; a release is
  blocked if either side fails.
- Upstream components (speaches, LocalAI) are pinned by version/digest inside our images; their
  own version numbers never appear in ours.
- The server reports its version on `/health` (and `GET /v1/models` metadata); the app shows it in
  「關於」 and warns when the connected server's version differs from its own.

## GPU access per target

| Target | CUDA image | Vulkan image |
|---|---|---|
| Compose | `deploy.resources.reservations.devices` (driver `nvidia`, count/ids) | `devices: ["/dev/dri:/dev/dri"]` + render group |
| Kubernetes | NVIDIA device plugin / GPU Operator → `resources.limits: nvidia.com/gpu: 1` | AMD device plugin `amd.com/gpu`, Intel `gpu.intel.com/i915` |
| Old hosts (nvidia-container-cli 1.2.0, e.g. the remote GPU machine) | no image of ours carries the host's driver libraries (`nvlibs/`) | — |

## Chart / Compose parameters

Same names in both, mirroring the server's configuration:

- `image.variant`: `cuda` | `vulkan`; `image.repository`, `image.tag`
- `model`: id / path; `modelCache`: persistent volume (Compose: named volume; Helm: PVC) so weights
  download once
- `apiKey.existingSecret` (Helm) / key file mount (Compose) — never a plain value in values.yaml
- limits from `DESIGN-accounts.md` (`maxConcurrentDecodes`, `queueMax`, `maxUploadBytes`, …)
- `replicas`: one per GPU (one decode per GPU); scheduling by GPU resource, not CPU
- probes: liveness and readiness on `/health` (readiness false while the model loads)
- `service` (ClusterIP default), optional `ingress` with TLS, optional `ServiceMonitor` for
  `/metrics`
- AAA ships in 0.3.0 (no release without it): the auth component — LocalAI's built-in auth, or
  whatever fills its gaps — as part of the same Compose project / chart

## Setup skill shipped with the app (0.3.0, user idea 2026-12-05)

An agent skill (a `SKILL.md` folder in the Agent Skills format, usable by Claude Code and other
agents that load skills) that lets a user hand "set up my WhisperNib server" to their coding
agent.

- **Where it lives:** `server/skill/whisper-server-setup/` (`SKILL.md` + helper scripts +
  references to the Compose file and chart). Versioned with everything else — the skill shipped
  with app X.Y.Z sets up server X.Y.Z.
- **How users get it:** Settings → API → 「下載伺服器架設 skill」 saves the zip bundled in the
  MSI (offline, no repo access needed), with a one-line note on where to unpack it for their
  agent. Since #112 the page also has 「安裝到 Claude Code」 (copies the folder straight to
  `$CLAUDE_CONFIG_DIR/skills/` or `~/.claude/skills/`, asking before it overwrites) and
  「匯入連線設定」: the skill ends a setup by writing `whispernib-connection.json` (the Base URL and
  whether the server has sign-in, never a key) and the app fills the Base URL from it
  (`docs/server-connection-file.md`).
- **What it covers, in order:** detect the host (GPU vendor, driver, Docker / Kubernetes, NVIDIA
  toolkit or `/dev/dri`) → choose image variant and Compose vs Helm → identity provider setup
  (Entra ID app registration, GitLab application) → issue the first admin and API key → optional
  OTel Collector → verify (`/health` version, contract smoke test, WhisperNib 「測試連線」) →
  the upgrade rule (server first) → troubleshooting (old nvidia-container-cli, port clashes).
- **Safety rules inside the skill:** never print or echo secrets (keys, client secrets) — write
  them to files with 600 permissions and confirm by length; bind to localhost unless the user asks
  otherwise; ask before installing system packages or touching a shared GPU host.
- **Verification:** a cold-agent dogfood run per release on a throwaway host (CPU image is enough
  for the flow); the skill must reach a passing contract smoke test without help.
- **Status (2026-12-14, #67, 0.3.0):** `SKILL.md`, `scripts/` (`detect-host.sh`, `wn-compose.sh`,
  `contract-smoke.sh`) and `assets/` (the CPU overlay, the one-origin front) are written from a
  first real run (rc.10 images, a CPU backend on a workstation without the NVIDIA Container
  Toolkit, Entra ID created with `az`). That run found what the Compose README does not say and the
  skill now carries: the app offers sign-in only when the Base URL and `accounts.url` have the same
  origin (scheme, host and port), so plain-http loopback needs a one-origin front; the CUDA image
  needs an explicit CPU overlay of its own, because `compose.cpu-ci.yaml` builds from a checkout;
  `SHA256SUMS.txt` does not list the Compose bundle; the contract suite needs more than
  `tools/contract_check.py` from the source zip. Not done yet: the cold-agent dogfood run, the
  app's download / install / import buttons and the zip in the MSI, the OTel and Helm sections.

## Registry and supply chain

- Base images and packages can be pulled through a pull-through mirror or a private registry
  (configurable, e.g. a `BASE_REGISTRY` build argument) instead of the upstream defaults;
  published images go to a container registry chosen by the operator.
- Pin base images by digest; images built in CI only; SBOM + licence notices (NVIDIA runtime
  wheels, ffmpeg if still present) inside the image under `/licenses`.

## Verification

- CI: `docker compose config` + a CPU-only smoke start with a tiny model; `helm lint` + `helm
  template` + kubeconform schema validation; the contract test suite against the started server.
- GPU smoke tests run on a real GPU host by hand (shared hosts: GPU 1 only, never disturb others).
