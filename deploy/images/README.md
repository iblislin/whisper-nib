# Server images

Definitions of the container images of the WhisperNib transcription server (#21). One front, one
backend per GPU family, as in [`server/DESIGN.md`](../../server/DESIGN.md):

| Image | Directory | What it is | Status |
|---|---|---|---|
| `whisper-server-gateway:<ver>` | [`gateway/`](gateway/Dockerfile) | The gateway (`server/gateway/`): API keys, limits, the contract's `/health`, server-side post-processing. No GPU, no decoding. `python:3.14-slim`, 185 MB | 0.3.0 |
| `whisper-server-accounts:<ver>` | [`accounts/`](accounts/Dockerfile) | The account service (`server/accounts/`, #43): sign in with an OpenID Connect provider, issue your own API keys. It shares the gateway's key store file (a volume) and carries its templates and the vendored Fomantic-UI assets. Optional: `deploy/compose/compose.accounts.yaml`. `python:3.14-slim` (the same pinned base as the gateway), ~250 MB (its pages' zh-TW and English need Babel and its locale data, #39) | 0.3.0 |
| `whisper-server:<ver>-cuda` | [`cuda/`](cuda/Dockerfile) | The decoding backend for NVIDIA GPUs: upstream [speaches](https://github.com/speaches-ai/speaches) v0.8.3 (faster-whisper) with our defaults, a non-root user, a key-from-file entrypoint and `/licenses`. 6.9 GB | 0.3.0; **provisional** until the GPU arm of the spike (server plan Task 9) decides "as-is, patched or our own backend" |
| `whisper-server:<ver>-vulkan` | [`vulkan/`](vulkan/Dockerfile) | The decoding backend for AMD and Intel GPUs: upstream [LocalAI](https://github.com/mudler/LocalAI) v5.2.0 (Vulkan) with its whisper.cpp backend installed by digest. 4.9 GB | **not yet released**: ships only if it is measured on a real AMD or Intel GPU, otherwise 0.3.1 |

The engine of the `-cuda` image, faster-whisper, is replaced by whisper.cpp in 0.5.0 (#272). Nothing has
to be done now.

`<ver>` is the one WhisperNib version (`pyproject.toml`; app and server share it). Upstream
versions never appear in our tags; they are pinned by digest inside each Dockerfile.

A running server is the gateway plus one backend, on a private network where only the gateway can
reach the backend. The Compose project (`deploy/compose/`) wires them.

## Build

From the repository root (the context is the whole checkout; each image's
`Dockerfile.dockerignore` is an allow-list that sends only what that image needs):

```
docker build -f deploy/images/gateway/Dockerfile --build-arg WHISPERNIB_VERSION=0.3.0 \
    -t whisper-server-gateway:0.3.0 .
docker build -f deploy/images/accounts/Dockerfile --build-arg WHISPERNIB_VERSION=0.3.0 \
    -t whisper-server-accounts:0.3.0 .
docker build -f deploy/images/cuda/Dockerfile    --build-arg WHISPERNIB_VERSION=0.3.0 \
    -t whisper-server:0.3.0-cuda .
docker build -f deploy/images/vulkan/Dockerfile  --build-arg WHISPERNIB_VERSION=0.3.0 \
    -t whisper-server:0.3.0-vulkan .
```

`WHISPERNIB_VERSION=X.Y.Z` is required; the build fails without it. Building needs no GPU. CI
builds all three on every push (`server.yml`, job `images`) and publishes none of them. Publishing
is the `publish` job of the same workflow, for a `v*` tag only (a hand-pushed `win-v*` one still works, #32), and releases the gateway and
CUDA images (never Vulkan): see [`docs/server-release.md`](../../docs/server-release.md).

### Pulling the base images through a mirror

Every `FROM` is `${BASE_REGISTRY}/<repository>@sha256:<digest>`. The argument defaults to the
public registry of that base (`docker.io` for the gateway and for LocalAI, `ghcr.io` for speaches)
and `BACKEND_REGISTRY` (default `quay.io`) names where the Vulkan image's whisper.cpp backend
comes from. To pull through a pull-through cache or a private registry, pass the mirror's prefix:

```
docker build --build-arg BASE_REGISTRY=<your-mirror-prefix> ...
```

The digest still pins the bytes, so a mirror cannot change what is built; a mirror that lacks the
digest fails the build. The prefix is never committed.

### Refreshing a pinned base

A base-image update is a reviewed change, not a rebuild side effect. Resolve the new index
digest and replace it in the Dockerfile together with the version in its comment:

```
docker buildx imagetools inspect docker.io/library/python:3.14-slim
docker buildx imagetools inspect ghcr.io/speaches-ai/speaches:0.8.3-cuda
```

## What is inside

- **Non-root.** Every image ends as UID 10001 (`whispernib` in the gateway and CUDA images,
  `localai` in the Vulkan image, which is LocalAI's own user). Give a mounted key store or secret
  to that UID (Compose and Kubernetes can set the file's group or mode).
- **No weights, no keys, no secrets.** Weights are downloaded into, or mounted at, `/models` at run
  time. Keys come from mounted files:
  - gateway: `WHISPERNIB_KEY_FILE` (default `/run/secrets/whisper-api-keys`) and/or the key store
    `WHISPERNIB_KEY_DB` (a volume mounted under `/var/lib/whisper-nib`); the backend's own key in
    `WHISPERNIB_BACKEND_KEY_FILE`;
  - CUDA backend: `WHISPERNIB_BACKEND_KEY_FILE`, which `entrypoint.sh` turns into the `API_KEY`
    that speaches reads, for the server process only;
  - Vulkan backend: a JSON list with the one shared key at `/configuration/api_keys.json`
    ([`docs/server-auth-evaluation.md`](../../docs/server-auth-evaluation.md)); LocalAI's account
    system stays off.
- **GPU check (CUDA backend).** At start `entrypoint.sh` logs one line
  (`whispernib-backend: device=cuda cuda_devices=1 compute_type=default`) and exits non-zero when
  the container sees no CUDA device, instead of silently decoding on the CPU. `WHISPERNIB_ALLOW_CPU=1`
  opts out for an intentional CPU run (the CI overlay). Troubleshooting:
  [`deploy/compose/README.md`](../compose/README.md#the-gpu-is-not-used).
- **No host driver libraries.** The old `nvlibs/` workaround for hosts with a very old
  `nvidia-container-cli` is never part of an image.
- **`/licenses`.** The Debian copyright file of every installed package (NVIDIA CUDA runtime,
  cuDNN, cuBLAS, ffmpeg and its libraries, Mesa), the licence files of the Python packages, the
  upstream project's licence, ours, and a `THIRD-PARTY.md` that says what each is.
- **Ports.** The gateway listens on 8000 inside its container (all interfaces, or the published
  port could not reach it); publish it on `127.0.0.1` unless you mean to expose it. The backends
  (8000 for CUDA, 8080 for Vulkan) are never published.
- **Health.** The gateway's `/health` is public and reports the WhisperNib version and whether the
  backend is ready. The backends' Docker health checks only say "listening".

## Checks

`tests/test_images_static.py` parses the Dockerfiles (digest-pinned `FROM`s behind
`BASE_REGISTRY`, public registry defaults, non-root numeric user, version label, no forbidden
`COPY`, `/licenses`, no internal host names, dockerignore allow-lists) and tests the CUDA
entrypoint. The CI job builds every image, and runs the gateway against its in-process fake
backend through `tools/contract_check.py`.

Not checked anywhere in CI, because there is no GPU: that a backend decodes on a GPU. That is the
maintainer's smoke test on a GPU host (server plan Task 20).
