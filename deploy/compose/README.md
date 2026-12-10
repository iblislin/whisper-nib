# WhisperNib server: Compose project

Runs the transcription server (#21) on one host: the gateway ([`server/gateway/`](../../server/DESIGN.md):
API keys, limits, `/health`, server-side post-processing) in front of one decoding backend. It
replaces `server/serve.sh`.

| File | What it is |
|---|---|
| `compose.yaml` | the base: `gateway`, `backend`, and the one-shot `model-fetch` (profile `setup`) |
| `compose.cuda.yaml` | overlay: reserve one named NVIDIA GPU for the backend |
| `compose.vulkan.yaml` | overlay: AMD / Intel GPU through `/dev/dri` with the Vulkan image. **Preview, not verified on a GPU**; the image is not released yet |
| `compose.cpu-ci.yaml` | overlay: build the images from this checkout and decode on the CPU. What CI runs |
| `.env.example` | every parameter with its default; copy to `.env` |

Parameter names are the ones of [`server/DESIGN-deploy.md`](../../server/DESIGN-deploy.md): `IMAGE_VARIANT`,
`MODEL_ID`, `MAX_CONCURRENT_DECODES`, `QUEUE_MAX`, `MAX_UPLOAD_BYTES`, `GPU_ID`, `PORT`.

## What you get

```
host 127.0.0.1:18180 --> gateway :8000 --(internal network `private`)--> backend :8000
```

- Only the gateway publishes a port, on `127.0.0.1` unless you set `BIND_ADDRESS`. The backend is on an
  internal network: nothing outside the project can reach it, and it cannot reach out.
- Keys are never values: the backend key is a `secrets:` file, client keys are in the gateway's
  key store (a named volume), weights are in a named volume. Nothing secret is in an image, an
  environment value, `docker inspect` or the process list.
- The gateway runs read-only, as UID 10001, without capabilities.
- `docker compose down -v` removes the containers, the network **and the volumes** (key store and
  downloaded models). Use plain `down` to keep them.

## First start (NVIDIA)

All commands run in `deploy/compose/`. Use the project's own name (`-p`) if other stacks run on
the host; `docker compose down -v` below only touches this project's volumes.

```bash
cp .env.example .env            # then edit: WHISPERNIB_VERSION, IMAGE_PREFIX, MODEL_ID, GPU_ID, ...

# 1. The backend key: one random value shared by the gateway and the backend, in a file that
#    UID 10001 can read (the mount carries the host file's mode; keep the directory private).
mkdir -p -m 0700 secrets
( umask 022; head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > secrets/backend-key )

# 2. The images: pull them (IMAGE_PREFIX), or build them (deploy/images/README.md), or use the
#    CPU overlay below, which builds them.
FILES="-f compose.yaml -f compose.cuda.yaml"

# 3. The model, once. This is the only step that needs the internet; it asks for the commit
#    pinned in MODEL_REVISION and the server then runs offline on exactly those bytes.
docker compose $FILES --profile setup run --rm model-fetch

# 4. The first client key. It creates the key store and prints the key ONCE, alone on stdout
#    (a notice goes to stderr): capture it into a file only you can read, never into a shell
#    history or a log. The gateway refuses to start without a key store.
( umask 077; docker compose $FILES run --rm --no-deps -T gateway \
    python -m gateway.keyctl issue --owner local:admin --name first-key > my-key )

# 5. Start.
docker compose $FILES up -d
curl -fsS http://127.0.0.1:18180/health          # status, version, ready, capabilities
```

Point WhisperNib's API mode at `http://127.0.0.1:18180/v1` with the key in `my-key` (Settings →
API, then 「測試連線」). `docker compose $FILES run --rm --no-deps gateway python -m
gateway.keyctl list` shows ids and prefixes (never keys); `revoke ID` stops a key within 30
seconds. More keyctl options: [`server/README.md`](../../server/README.md).

`/health` is public and reports `ready: false` while the backend is still loading. A shared host:
set `GPU_ID` to the GPU that is yours and leave the others alone; the overlay reserves that one
device and no other.

## The GPU is not used

Without a CUDA device in the container, faster-whisper does not fail: it decodes on the CPU and
logs only a float16 to float32 warning, so `/health` and the contract suite still pass and the
server is just slow. The CUDA backend image therefore checks at start and says what it found.

**Verify the GPU is used.**

1. The first lines of the backend's log name the effective device, the number of CUDA devices the
   container sees, and the configured compute type (`default` lets CTranslate2 choose the best
   one the GPU supports):

   ```bash
   docker compose $FILES logs backend | grep whispernib-backend
   # whispernib-backend: device=cuda cuda_devices=1 compute_type=default
   ```

   `device=cuda cuda_devices=1` is what a single reserved GPU looks like.
2. While a request decodes, `nvidia-smi` on the host lists one compute process under the GPU you
   chose with `GPU_ID`, and that GPU's memory use rises by the model's size. The model loads on the
   first request, so the GPU stays at 0 MiB until then. Because the process lives in the
   container's PID namespace, the host may show a PID it cannot resolve and a process name of
   `[Not Found]`; compare the GPU with the backend stopped and running instead of looking for a
   recognisable process name.
3. Inside the container, `docker compose $FILES exec backend ls /dev | grep nvidia` should list
   one `nvidia<N>` (the GPU you chose; `<N>` is its index even when `GPU_ID` is a UUID),
   `nvidiactl` and `nvidia-uvm`, and no other `nvidia<N>`. The backend image
   does not ship `nvidia-smi`, so do not expect to run it there.

**It refuses to start.** With no CUDA device visible the backend exits at once with
`whispernib-backend: no CUDA device is visible in the container; refusing to decode on the CPU ...`
(the container restarts and fails again; `docker compose logs backend` shows the line). That is
deliberate. Check, in this order: the NVIDIA Container Toolkit is installed and Docker was
restarted after it; `GPU_ID` is an index or UUID that `nvidia-smi -L` lists; a throwaway
`docker run --rm --gpus device=<GPU_ID> <any CUDA base image> nvidia-smi` sees the GPU (if it does
not, the cause is the host's container GPU setup, not this project). If the project's backend
sees no device but the throwaway container does, or neither does, see the next point.

**Some hosts need a device cgroup rule.** On such a host `device_ids` alone gives the container no
usable GPU (`cuInit` returns 100, no device) even though the toolkit is installed; adding the rules
below made exactly the named GPU visible. It is a host-dependent fix, so it is not in
`compose.cuda.yaml` and not on by default: put it in a local overlay of your own, for example
`compose.local.yaml`, and add `-f compose.local.yaml` to `$FILES`:

```yaml
services:
  backend:
    device_cgroup_rules:
      - "c 195:* rmw"     # NVIDIA GPU character devices: /dev/nvidia0, /dev/nvidiactl, ...
      - "c 505:* rmw"     # nvidia-uvm; this major number is assigned per host
```

The numbers are Linux device major numbers (`c` is a character device; `rmw` is read, mknod and
write). 195 is the fixed major of the NVIDIA GPU devices. The major of `nvidia-uvm` is allocated
dynamically at module load, so 505 is only an example: read yours with
`grep nvidia /proc/devices` and use that number. The rule widens what the container's device
cgroup may open; it does not add device nodes. `device_ids` still decides which nodes are created
in the container, so only the named GPU's node is exposed (the backend runs as an unprivileged
user and cannot create the others). Verify with the log line above, and check `nvidia-smi` inside
the container lists one GPU.

**Decoding on the CPU on purpose.** Set `WHISPERNIB_ALLOW_CPU=1` in the backend's `environment:`
(`compose.cpu-ci.yaml` does, for CI). The start log then says `device=cpu cuda_devices=0`. It is
not a Compose parameter in `.env.example` and no GPU overlay sets it: on a GPU host it would hide
exactly the failure this section is about.

## Check the project without a GPU

`compose.cpu-ci.yaml` builds both images from this checkout and decodes on the CPU (int8, the small
default model). It is the same project, so it proves the wiring, the secrets, the key store and the
contract; it says nothing about GPU speed. It sets `WHISPERNIB_ALLOW_CPU=1` on the backend, the
explicit "a CPU run is intended" switch described under "The GPU is not used" above.

```bash
export WHISPERNIB_VERSION="$(python -c "import tomllib; print(tomllib.load(open('../../pyproject.toml','rb'))['project']['version'])")"
FILES="-f compose.yaml -f compose.cpu-ci.yaml"
docker compose -p whisper-check --env-file .env.example $FILES build
# ...then steps 1, 3, 4, 5 above with `-p whisper-check --env-file .env.example`, and
python ../../tools/contract_check.py --url http://127.0.0.1:18180 --key-file my-key \
    --audio jfk.wav --expect-capability post_processing
docker compose -p whisper-check --env-file .env.example $FILES down -v
```

`jfk.wav` is whisper.cpp's public-domain sample (`samples/jfk.wav`, tag `v1.9.6`, sha256
`59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e`); the CI job fetches it by that
URL and checks the hash. The `compose-smoke` job of `.github/workflows/server.yml` does exactly this.

## AMD / Intel (preview)

`compose.vulkan.yaml` is written but has not run on an AMD or Intel GPU, and the Vulkan image is not
released. It needs: `IMAGE_VARIANT=vulkan`; a directory `LOCALAI_MODELS_DIR` (default
`./localai-models`) holding a ggml model and its LocalAI YAML whose `name:` equals `MODEL_ID`;
and, besides `secrets/backend-key`, a JSON list with the same key at `secrets/backend-keys.json`
(LocalAI reads its keys from a JSON file):

```bash
python -c 'import json,sys; print(json.dumps([open(sys.argv[1]).read().strip()]))' secrets/backend-key \
    > secrets/backend-keys.json
```

## Upgrading

Server first (`docs/api/compatibility.md`): set the new `WHISPERNIB_VERSION`, pull or build the
images, `docker compose $FILES up -d`. The key store and the model cache are on volumes and survive
it. Check `/health` shows the new version before updating the apps.

## Not in this project (yet)

- The account service (OIDC login, self-service keys; server plan Tasks 15-16) is not part of the
  0.3.0 floor; keys are issued with `keyctl` as above. It joins this project as an optional
  service when it ships.
- The Helm chart (Kubernetes) is a separate artefact (`deploy/helm/`, server plan Task 19).
