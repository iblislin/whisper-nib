# WhisperNib server: install with Compose

This installs the WhisperNib transcription server (#21, #43) on one host with Docker Compose: the
gateway ([`server/gateway/`](../../server/DESIGN.md): API keys, limits, `/health`, server-side
post-processing) in front of one decoding backend, and, if you want them, a web page where people
sign in and issue their own keys (the account service) and an HTTPS front (Traefik). It replaces
the first, single-file server: [how to move](../../server/README.md#if-you-still-run-the-first-server).

The backend decodes with faster-whisper. **In 0.5.0 whisper.cpp takes its place. Nothing has to be done
now**; the notes of that release will say what changes for an installed server.

Read it top to bottom once; every step says whether it is optional.

| File | What it is |
|---|---|
| `compose.yaml` | the base: `gateway`, `backend`, and the one-shot `model-fetch` (profile `setup`) |
| `compose.cuda.yaml` | overlay: reserve one named NVIDIA GPU for the backend |
| `compose.vulkan.yaml` | overlay: AMD / Intel GPU through `/dev/dri` with the Vulkan image. **Preview, not verified on a GPU**; the image is not released yet |
| `compose.cpu-ci.yaml` | overlay: build the images from this checkout and decode on the CPU. What CI runs |
| `compose.accounts.yaml` | optional overlay: the account service (sign in with an OpenID Connect provider, issue your own keys) |
| `compose.traefik.yaml` | optional overlay: Traefik Proxy in front of the gateway and the account service, HTTPS with Let's Encrypt |
| `compose.traefik-certs.yaml` | optional overlay, with the one above: serve a certificate you already have instead |
| `compose.otel.yaml` | optional overlay: the gateway's OpenTelemetry (traces, metrics, logs) and a Collector that forwards it ([Telemetry](#telemetry-optional)) |
| `compose.aspire.yaml` | optional overlay, with the one above: the .NET Aspire Dashboard to look at it, in memory, on loopback |
| `.env.example` | every parameter with its default; copy to `.env` |

The release archive `whisper-server-compose-<version>.tar.gz` carries the files of this table except `compose.cpu-ci.yaml` (it builds from a checkout, so it is for CI and for a clone of the repository only), plus `otel/`, which `compose.otel.yaml` mounts. Its `.env.example` already has the release's version and image prefix. Its checksum line is in `SHA256SUMS-server.txt` on the same release. The list of files is computed by `tools/server_bundle.py` from the overlays' own mounts.

Parameter names are the ones of [`server/DESIGN-deploy.md`](../../server/DESIGN-deploy.md): `IMAGE_VARIANT`,
`MODEL_ID`, `MAX_CONCURRENT_DECODES`, `QUEUE_MAX`, `MAX_UPLOAD_BYTES`, `GPU_ID`, `PORT`.

## What you get

```
                          +-- /v1/*, /health --> gateway :8000 --(internal network `private`)--> backend :8000
browser / app --> Traefik +
 (HTTPS, :443)            +-- everything else -> accounts :8002 --- both open keys.db on the `keydb` volume
```

- Without the optional overlays only the gateway publishes a port, on `127.0.0.1` unless you set
  `BIND_ADDRESS`. The backend is on an internal network: nothing outside the project can reach
  it, and it cannot reach out.
- Keys are never values: the backend key and the account service's cookie-signing secret are
  `secrets:` files, the identity provider's client secrets are files in a directory mounted
  read-only, client keys are in the key store (a named volume), weights are in a named volume.
  Nothing secret is in an image, an environment value, `docker inspect` or the process list.
- The gateway and the account service run read-only, as UID 10001, without capabilities.
- `docker compose down -v` removes the containers, the networks **and the volumes** (key store,
  audit log and downloaded models). Use plain `down` to keep them.

## 1. Prerequisites

**The host.**

- Linux with Docker Engine and the Compose plugin (`docker compose version` works; use a recent
  release: the files rely on interpolation features of Compose v2).
- For NVIDIA: the NVIDIA driver and the NVIDIA Container Toolkit, with Docker restarted after the
  toolkit was installed. Check both before anything else:

  ```bash
  nvidia-smi -L                                              # lists your GPUs, with index and UUID
  docker run --rm --gpus device=0 ubuntu:24.04 nvidia-smi -L # a container sees the GPU
  ```

  If the second command fails, or the project's backend later logs that it sees no CUDA device,
  read [The GPU is not used](#the-gpu-is-not-used) below: some hosts also need a **device cgroup
  rule**, which is a host fix and not part of this project.
- On a shared GPU host decide which GPU is yours (`GPU_ID`); the overlay reserves that one device
  and no other.

**For HTTPS (optional).** A DNS name pointing at this host (`whisper.example.com` below), and, for
Let's Encrypt, port 443 reachable from the internet. For your own certificate, the certificate
files.

**For sign-in (optional).** An OpenID Connect provider you can register an application at
(Microsoft Entra ID, a self-hosted GitLab, Keycloak, ...) and a way to say who may sign in (a
tenant, a group). Without it, keys are issued by an administrator with `keyctl` (step 5, option A).

## 2. Configure

All commands run in `deploy/compose/`. Use the project's own name (`-p`) if other stacks run on
the host; `docker compose down -v` below only touches this project's volumes.

```bash
cp .env.example .env     # then edit: WHISPERNIB_VERSION, IMAGE_PREFIX, MODEL_ID, GPU_ID, ...

# The backend key: one random value shared by the gateway and the backend, in a file that
# UID 10001 can read (the mount carries the host file's mode; keep the directory private).
mkdir -p -m 0700 secrets
( umask 022; head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > secrets/backend-key )
```

Pick the overlays you want and keep them in one shell variable for every command below
(`up`, `logs`, `exec` and `down` must all see the same files):

```bash
FILES="-f compose.yaml -f compose.cuda.yaml"                                    # keys with keyctl, no HTTPS
FILES="-f compose.yaml -f compose.cuda.yaml -f compose.accounts.yaml"           # + sign-in
FILES="-f compose.yaml -f compose.cuda.yaml -f compose.accounts.yaml -f compose.traefik.yaml"   # + HTTPS
```

The images are pulled from `IMAGE_PREFIX` (the release's `.env.example` names the registry), or
built from a checkout ([`deploy/images/README.md`](../images/README.md)), or built by the CPU
overlay.

## 3. The model

Once. This is the only step that needs the internet; it asks for the commit pinned in
`MODEL_REVISION` and the server then runs offline on exactly those bytes. Check a model's licence
before you choose one.

```bash
docker compose $FILES --profile setup run --rm model-fetch
```

## 4. HTTPS with Traefik (optional)

Skip this step if the server is only used on a private network, or you terminate TLS elsewhere
(then put your proxy in front of `127.0.0.1:18180` for the gateway and `127.0.0.1:18182` for the
account service; the same host-and-path split below applies).

Traefik routes **one host name**: `/v1/*` and `/health` go to the gateway (so the API address
is `https://whisper.example.com/v1`), everything else to the account service (the sign-in and key
pages). Routing is by Docker labels, set in the overlays; there is no proxy configuration file.

In `.env`:

```
PUBLIC_HOST=whisper.example.com
PUBLIC_URL=https://whisper.example.com      # what the account service tells browsers; same host
ACME_EMAIL=you@example.com                  # optional contact for expiry notices
PROXY_BIND_ADDRESS=0.0.0.0                  # or the host's public address
```

`PROXY_BIND_ADDRESS` is `127.0.0.1` by default on purpose: nothing here listens on the network
until you say so. Setting it to the public address publishes ports 80 (redirects to HTTPS) and 443;
the certificate comes from Let's Encrypt (the TLS-ALPN-01 challenge, port 443) and its account is
kept on the `acme` volume. While you are trying things out, set `ACME_CA_SERVER` to Let's
Encrypt's staging server (the line is in `.env.example`) so a mistake does not use up the
production rate limits.

**A certificate you already have.** Add `compose.traefik-certs.yaml` to `FILES` and turn the ACME
resolver off by setting it to nothing in `.env`:

```
PROXY_CERT_RESOLVER=
PROXY_CERTS_DIR=./secrets/proxy-certs
```

`PROXY_CERTS_DIR` holds your chain, your private key, and a file `tls.yaml` that names them as the
proxy sees them (it watches the directory, so a renewal needs no restart). The proxy runs as root
**without** the capability to read other users' files, so the files must be **owned by root**
(`sudo chown root:root ...`, key mode `0600`); a key owned by your own user with mode `0600` is
not readable to it, and the proxy then silently serves its built-in self-signed certificate.
Keep the directory closed to everyone else:

```yaml
tls:
  certificates:
    - certFile: /certs/fullchain.pem
      keyFile: /certs/privkey.pem
```

**The limits, and where the numbers come from.** The proxy must not cut off anything the gateway
still wants to answer:

| Setting | Default | Why |
|---|---|---|
| `PROXY_MAX_BODY_BYTES` | `28311552` (27 MiB) | `MAX_UPLOAD_BYTES` (25 MiB = 26214400) + the gateway's 1 MiB allowance for the other multipart parts + 1 MiB headroom. An upload over the gateway's cap but under this limit reaches the gateway, which answers with its own `413` and error body; one over this limit is refused by the proxy. The account service's pages get a fixed 64 KiB limit |
| `PROXY_TIMEOUT_S` | `420` | `QUEUE_TIMEOUT_S` (60 s: the longest a request waits for a decode slot) + `REQUEST_TIMEOUT_S` (300 s: the longest a decode may run) = 360 s, plus 60 s for the upload and the connection. The proxy's **read**, **write** and **response-header** timeouts are all this long. Its idle timeout is 180 s |

If you raise `MAX_UPLOAD_BYTES`, set `PROXY_MAX_BODY_BYTES` to the new value + 2 MiB; if you raise
`QUEUE_TIMEOUT_S` or `REQUEST_TIMEOUT_S`, set `PROXY_TIMEOUT_S` to their sum + 60. Uploads are
buffered by the proxy before they are forwarded (the part above 4 MiB waits in a 512 MiB `tmpfs`
of the proxy container), so the gateway sees whole requests; the access log is off, because a
sign-in callback URL carries a one-time code.

**The Docker socket.** Traefik discovers the labels through the Docker API, so the overlay
mounts `/var/run/docker.sock` **read-only into the proxy container**. Read-only does not limit
what the API can do: whoever controls the proxy process can start containers on this host. That
is the price of label routing on a single host; the proxy runs read-only, with every capability
dropped but the one for low ports, `no-new-privileges`, no dashboard and no API (they are off, and
`8080` is not published). If the host also runs things you cannot afford to expose that way, put
a Docker socket proxy that allows only the read calls in front of the socket, or terminate TLS
with a proxy that does not need the socket. On Kubernetes none of this applies: the cluster's own
ingress is used (`deploy/helm/`). Traefik's documentation:
<https://doc.traefik.io/>.

## 5. Keys: pick how people get them

### Option A: an administrator issues keys with `keyctl`

```bash
# The first client key. It creates the key store and prints the key ONCE, alone on stdout
# (a notice goes to stderr): capture it into a file only you can read, never into a shell
# history or a log. The gateway refuses to start without a key store.
( umask 077; docker compose $FILES run --rm --no-deps -T gateway \
    python -m gateway.keyctl issue --owner local:admin --name first-key > my-key )
```

Once the stack runs, `docker compose $FILES exec gateway python -m gateway.keyctl list` shows ids
and prefixes (never keys); `revoke ID` stops a key within 30 seconds. More keyctl options:
[`server/README.md`](../../server/README.md). (Use `exec` on a running stack, or `run` with
`--label traefik.enable=false`: a plain `run` container carries the gateway's proxy labels, and
the proxy would route to it while it lives.)

### Option B: people sign in and issue their own keys (the account service)

1. **Register the application at your identity provider.** The redirect URI is
   `<PUBLIC_URL>/callback/<provider id>`, for example
   `https://whisper.example.com/callback/entra`. Note the client id and create a client secret.
2. **Make the directory** the service reads, and put the provider list and every client secret in
   it as files. The directory is mounted read-only; its files must be readable by UID 10001 (the
   private `secrets/` above keeps other users of the host out):

   ```bash
   mkdir -p secrets/accounts && chmod 0755 secrets/accounts
   ( umask 022; printf '%s' 'the-client-secret' > secrets/accounts/entra-client-secret )
   ```

   `secrets/accounts/providers.yaml` (a provider without a `gate`, the claims a person must have,
   is refused at start-up; `client_secret_file` is a file name inside this directory):

   ```yaml
   - id: entra                          # [a-z0-9_-]; appears in URLs
     issuer_url: https://login.example.com/<tenant-id>/v2.0
     client_id: <client-id>
     client_secret_file: entra-client-secret
     gate:                              # every entry must hold
       - {claim: tid, equals: <tenant-id>}
       - {claim: groups, contains_any: [<group-object-id>]}   # optional
   ```

   The full format, the gate rules and what the gate does and does not guarantee are in
   [`server/README.md`](../../server/README.md) and
   [`server/DESIGN-accounts.md`](../../server/DESIGN-accounts.md). A provider you run yourself
   behind a **private certificate authority**: put the CA's PEM file in the same directory and set
   `ACCOUNTS_CA_FILE=/etc/whispernib/accounts/<file name>` in `.env`.
3. **The cookie-signing secret**, 32 bytes or more, in a file:

   ```bash
   ( umask 022; head -c 48 /dev/urandom | base64 | tr -d '=+/\n' > secrets/accounts-session-secret )
   ```

4. **Start** (step 6). The service creates the key store if it does not exist yet, so Option A's
   `keyctl issue` is not needed first.
5. **Name an administrator** (optional; there is no default one). Sign in once: the keys page
   says `Signed in as entra:<subject>`, and the part after the colon is your `sub`. Then, with
   the stack running:

   ```bash
   docker compose $FILES exec accounts \
       python -m accounts.bootstrap_admin --provider entra --subject <your sub>
   ```

   The administrator sees every key and its usage and can revoke any of them at `/admin`,
   and sets there how long new keys may last.

People then either use the app, or the web page. **In the app** (0.3.0 and later), they enter the
server's address in Settings › Model options (Recognition: API) and press 「登入」 ("Sign in"): the browser opens
`PUBLIC_URL`, they sign in and press Allow, and the key goes straight into the operating system's
credential store without being shown or copied (signing out in the app revokes it here). **On the
web page**, they open `PUBLIC_URL`, sign in, press "Create key" (the key is shown once) and put it
into WhisperNib by hand. The gate is checked at sign-in only, unless you switch the re-check on
(next section); to cut someone off at once run
`python -m gateway.keyctl revoke --owner PROVIDER:SUBJECT`. Otherwise a web key lives until
the day its owner chose, at most `ACCOUNTS_MAX_KEY_DAYS` days ahead. Leave that unset and the limit is
365 days, and an administrator can change it and allow keys without an end on `/admin`. Set it and
the page cannot change it (`0` allows keys that never expire). A key the WhisperNib app obtains by signing in lives `ACCOUNTS_APP_KEY_DAYS` days
(180 by default; an `ACCOUNTS_MAX_KEY_DAYS` you set to a smaller non-zero value caps it too).
`PUBLIC_URL` is also given to the gateway, which advertises it on `/health` so the app can offer
"sign in" (only when it is on the same address as the API, as it is behind the Traefik overlay).

The service and the gateway open the **same SQLite file** (`keys.db` on the `keydb` volume), in
**WAL (write-ahead log) mode**: a reader never waits for a writer, only two writers exclude each
other, and the second waits up to 5 seconds (the busy timeout) for the first's commit. Both
services set the mode on every connection they open; it is stored in the file, so an existing
`keys.db` is converted the first time the new version opens it. Beside `keys.db` SQLite then keeps
`keys.db-wal` and `keys.db-shm` on the same volume: they are part of the database (never copy,
move or delete `keys.db` alone while a service runs; see the restore steps below). WAL needs a
local file system on one host, which a named Docker volume is; do not put `keydb` on NFS. The
gateway honours a key the page issued, or a revocation, within its 30 second lookup cache.

### Ending access when somebody leaves the group (optional)

By default the gate is checked when a person signs in and never again. With the re-check the
account service asks the identity provider once an hour whether each person may still have access.
Who left the group, or whose account was disabled, is signed out and their keys stop, about an hour
later at the latest. The keys are **revoked** only when the provider proves it (its answer lists the
person's groups and yours is not among them); in every doubtful case (the account is disabled, the
answer lists no groups at all, you changed the `gate`) they are **suspended**: refused just the same,
but they work again when the person signs in and passes the gate. Tried with Microsoft Entra ID on 2026-12-25: a person taken out of the group
lost the key at the next check. **Not tried with GitLab, nor with a disabled account.** The live test script, the
bounds and the threat notes are in
[`docs/research/accounts-refresh-recheck.md`](../../docs/research/accounts-refresh-recheck.md). Do that
test first.

1. Make the key that encrypts the stored refresh tokens. It is a secret of its own, apart from the
   database; do not keep it in the same backup.

   ```bash
   ( umask 022; openssl rand -base64 32 > secrets/accounts/token-keys )
   ```

2. In `.env`: `ACCOUNTS_TOKEN_KEY_FILE=/etc/whispernib/accounts/token-keys`.
3. In `secrets/accounts/providers.yaml`, add `recheck: true` to the provider (beside `gate`).
4. `docker compose $FILES up -d --force-recreate accounts`.
5. **Tell the people who already have keys to sign in once within 14 days**
   (`ACCOUNTS_RECHECK_FIRST_SIGN_IN_DAYS`). The keys page says so, and the server tells their app with
   every transcription, which shows a notice once a day. **An app older than this server shows nothing**,
   so tell people yourself too. After that time their keys are suspended until they sign in.

What to know:

- When the provider cannot be asked (an outage, an expired client secret, a person in more than 200
  Entra groups), nothing happens for 72 hours after the last good check (`ACCOUNTS_RECHECK_GRACE_HOURS`);
  then the keys are suspended, not revoked, and work again after the next good check or sign-in. The
  log line to watch for is `re-check provider=<id>: ...`; `refresh_client_refused` usually means the
  client secret expired.
- **The gateway enforces those 72 hours itself.** If the account service is not running, everybody
  it re-checks is suspended after that time.
- Entra: in the app registration choose "Groups assigned to the application" for the groups claim, so
  nobody runs into the limit of 200 groups (nested groups then do not count). A Conditional Access
  *sign-in frequency* policy on this application makes Entra refuse the refresh token, which suspends the
  person's keys until they sign in again: exclude the application from such a policy, or leave the
  re-check off. Before you change which groups the claim carries, switch the re-check off.
- **Many people suspended at once?** Look at `reason=` in the log (`access suspended provider=...`).
  `gate_changed`: is the group id in `providers.yaml` right? Correct it and recreate `accounts`; the next
  check brings everybody back. `claim_missing`: the provider sends no groups in its answers to the
  re-check; switch it off, and people sign in once.
- Signing out on the web page ends all web sessions of that person. Their keys stay.
- Keys you make with `keyctl` for `<provider>:<subject>` count as that person's. Give a key that
  belongs to no person an owner outside `providers.yaml`, for example `service:backup`.
- To change the key: put a new line above the old one, recreate `accounts` (it encrypts every token
  again), remove the old line, recreate it once more.
- To switch it off: remove `recheck: true` and recreate `accounts` **once, and let it start**. That
  deletes the tokens and lifts the time limits of everybody who has access then; only stopping the
  service does not. Who is suspended stays so until they sign in, because they may have left.
- If you remove a provider from `providers.yaml`, its people cannot sign in any more: those with access
  keep their keys until these expire, those who are suspended stay so. You decide about each of them:

  ```bash
  docker compose $FILES exec gateway python -m gateway.keyctl list        # STATUS says suspended
  docker compose $FILES exec gateway python -m gateway.keyctl revoke --owner PROVIDER:SUBJECT
  docker compose $FILES exec gateway python -m gateway.keyctl resume --owner PROVIDER:SUBJECT --days 14
  ```

  `resume` also helps when a provider is down for longer than the 72 hours.

## 6. Start

```bash
docker compose $FILES up -d
docker compose $FILES ps                                # every service "healthy" after a minute
curl -fsS http://127.0.0.1:18180/health                 # status, version, ready, capabilities
curl -fsS http://127.0.0.1:18182/health                 # the account service, if you added it
curl -fsS https://whisper.example.com/health            # through the proxy, if you added it
```

`/health` is public and reports `ready: false` while the backend is still loading.

Point WhisperNib's API mode at `https://whisper.example.com/v1` (or `http://127.0.0.1:18180/v1`
without the proxy) with a key (Settings › Model options (Recognition: API), then 「測試連線」).

### The idle model

The CUDA backend loads the model at the first request, not at the start, and unloads it after 5
minutes without one. `MODEL_IDLE_TIMEOUT_S` in `.env` changes that:

| Value | The model | GPU memory | A request after a pause |
|---|---|---|---|
| `300` (default) | is unloaded after 300 idle seconds | free again while nobody dictates | waits until the model is loaded |
| `-1` | stays loaded after the first request | stays taken until the backend stops | does not wait |
| `0` | is unloaded after every request | taken only while decoding | every request waits |

Measured with a large-v3-turbo model on a V100: the model takes about 2.4 GB, and the request that
loads it took 2.9 to 3.3 s instead of 0.4 s. Choose `-1` when the GPU is there for this server; keep a time
limit when other programs share it. The first request after a start always waits, also with `-1`, and
`/health` says `ready: true` whether the model is loaded or not. The setting has no effect on the Vulkan
backend. Apply a change with `docker compose $FILES up -d`.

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

## Telemetry (optional)

OFF unless you add `compose.otel.yaml`: without it the gateway exports nothing and does not even
load the OpenTelemetry libraries. With it, the gateway sends **traces, metrics and logs** (OTLP
over HTTP) to an OpenTelemetry Collector in the project, and the Collector forwards them to the
backend you name. The app sends a W3C `traceparent` with every dictation (WhisperNib 0.3.0), so
one trace runs from the app's request through the gateway's queue, the decode and the
post-processing, and the gateway passes the trace on to the backend: "where did the time go" is
one trace, and the dictation's trace id is logged by the app (`recordings/decode.jsonl`, the
console), so a slow one can be looked up.

What is sent: counts, durations, sizes, the HTTP status, the model id and device, and the trace
and span ids. **Never** audio, transcript text, prompts, hotwords, post-processing rules, file
names, API keys or request headers; `tests/test_gateway_telemetry.py` runs a request full of
sentinel text through the real exporters to a receiver and scans every byte they send, and the
gateway refuses to attach an attribute that is not on a fixed list. The metrics carry **no
per-user or per-key label** (cardinality and privacy): per user usage is on the account service's
admin page, not here.

```bash
# .env: where the Collector sends it (the Aspire Dashboard below is the first thing to try)
OTEL_COLLECTOR_EXPORT_ENDPOINT=http://aspire-dashboard:18890
FILES="-f compose.yaml -f compose.cuda.yaml -f compose.otel.yaml -f compose.aspire.yaml"
docker compose $FILES up -d
docker compose $FILES logs aspire-dashboard | grep "Login"      # the login link, new at every start
```

**Looking at it: the Aspire Dashboard** (`compose.aspire.yaml`, MIT licence): one container, OTLP
in, traces, structured logs and metrics out, **in memory only** (a restart forgets everything). Its
UI is published on `127.0.0.1:18888` (`DASHBOARD_BIND_ADDRESS`, `DASHBOARD_PORT`) with its browser
token login; to reach it from elsewhere, put it behind the Traefik overlay with authentication or
reach it through a VPN or an SSH tunnel, never on a public address by itself. Its OTLP ports take
data without authentication, so they are not published: only containers of this project can send
to them. The image is pinned by version and digest. Measured (Aspire 13.6.5, Collector 0.167.0):
the dashboard answers a gzip-compressed OTLP/HTTP request with HTTP 500, so the Collector sends
uncompressed by default (`OTEL_EXPORTER_OTLP_COMPRESSION=none`).

**Long-term storage: Grafana's stack.** Point the Collector at any OTLP/HTTP receiver:
`OTEL_COLLECTOR_EXPORT_ENDPOINT=https://otel.example.org` (set `OTEL_EXPORTER_OTLP_COMPRESSION=gzip`
for a remote one, and add the credentials it wants as `headers:` in `otel/collector.yaml`, never in
the URL). The all-in-one Grafana LGTM stack (`grafana/otel-lgtm`) is a convenient target: it receives OTLP on 4318
and keeps traces in Tempo, logs in Loki and metrics in Prometheus behind Grafana. **Grafana, Loki and
Tempo are AGPL-3.0**: running them as a service for others, or modifying them, has licence
obligations that the MIT and Apache-2.0 components of this project do not; read them before you
make them part of a deployment. The Collector (Apache-2.0), the Aspire Dashboard (MIT) and the
OpenTelemetry libraries in the gateway image (Apache-2.0; their dependencies protobuf is BSD-3-Clause,
requests and googleapis-common-protos Apache-2.0, urllib3 and charset-normalizer MIT) are not.

**Which settings.** The gateway reads the standard `OTEL_*` variables and nothing custom
(`compose.otel.yaml` sets them): `OTEL_TRACES_EXPORTER`, `OTEL_METRICS_EXPORTER` and
`OTEL_LOGS_EXPORTER` (`otlp`, `console` or `none`; **unset means off**, unlike the standard's
default of `otlp`), `OTEL_EXPORTER_OTLP_ENDPOINT` (and the per-signal ones), `OTEL_EXPORTER_OTLP_HEADERS`,
`OTEL_TRACES_SAMPLER`, `OTEL_RESOURCE_ATTRIBUTES`, `OTEL_SERVICE_NAME`. Two rules the gateway
enforces and refuses to start over: the protocol is `http/protobuf` (no gRPC in the image), and a
plaintext `http://` endpoint on another host needs `OTEL_EXPORTER_OTLP_INSECURE=true`, which
`compose.otel.yaml` sets because that hop stays on the project's private network; `https://`,
and `http://localhost`, need nothing.

## Upgrading

Server first (`docs/api/compatibility.md`): set the new `WHISPERNIB_VERSION` in `.env`, then

```bash
docker compose $FILES pull          # or build the images, deploy/images/README.md
docker compose $FILES up -d
```

The key store, the audit log, the proxy's certificate account and the model cache are on volumes
and survive it. The images of one release belong together: the gateway, the account service and
the backend all take `WHISPERNIB_VERSION`, and a mix of releases is not supported. Check `/health`
shows the new version before updating the apps. The proxy is pinned by digest; changing it is a
reviewed change of `compose.traefik.yaml` (or `TRAEFIK_IMAGE` in `.env`).

## Backups

What is worth keeping, and what is not:

| What | Where | Back it up? |
|---|---|---|
| The key store: key hashes, accounts, administrators, usage, the audit log, and with the re-check the encrypted refresh tokens | `keys.db` on the `keydb` volume (these files configure no separate accounting database, so the usage and audit tables are in the same file; if you add `WHISPERNIB_ACCOUNTING_DB` to both services, back that file up too) | **Yes** |
| Your secrets: `secrets/` (the backend key, the account service's directory, certificates) | the host | **Yes**, like any credential store: encrypted |
| The ACME account and certificates | `acme` volume | Optional: they are issued again |
| The model cache | `models` volume | No: `model-fetch` downloads it again |

Take a consistent copy of the key store while the server runs, with SQLite's own backup call,
streamed out of the running gateway container (the file is not touched, and the backup never
contains a half-written page):

```bash
( umask 077
  docker compose $FILES exec -T gateway sh -c '
    python -c "
import sqlite3
src = sqlite3.connect(\"file:/var/lib/whisper-nib/keys.db?mode=ro\", uri=True)
dst = sqlite3.connect(\"/tmp/keys-backup.db\")
src.backup(dst); dst.close(); src.close()" && cat /tmp/keys-backup.db && rm -f /tmp/keys-backup.db' \
    > "keys-$(date +%F).db" )
```

The copy is keyed hashes and audit rows, never a key and never what anyone said; still keep it
private. With the re-check on it also holds refresh tokens, encrypted with `secrets/accounts/token-keys`:
keep that file in another place than the copy. After a restore a provider that replaces refresh tokens
on every use (GitLab) refuses the old ones; those people's keys are suspended until they sign in again.
To restore, stop the services that use the file, copy the backup over it, start again:

```bash
docker compose $FILES stop gateway accounts
chmod 0644 keys-2026-01-01.db            # UID 10001 must be able to read the copy
docker compose $FILES run --rm --no-deps -T --label traefik.enable=false \
    -v "$PWD/keys-2026-01-01.db:/restore/keys.db:ro" gateway \
    python -c "import os, shutil
d = '/var/lib/whisper-nib/'
[os.path.exists(d + 'keys.db' + s) and os.remove(d + 'keys.db' + s) for s in ('-wal', '-shm')]
shutil.copyfile('/restore/keys.db', d + 'keys.db')"
docker compose $FILES up -d
```

## Check the project without a GPU

`compose.cpu-ci.yaml` builds the images from this checkout and decodes on the CPU (int8, the small
default model). It is the same project, so it proves the wiring, the secrets, the key store and the
contract; it says nothing about GPU speed. It sets `WHISPERNIB_ALLOW_CPU=1` on the backend, the
explicit "a CPU run is intended" switch described under "The GPU is not used" above.

```bash
export WHISPERNIB_VERSION="$(python -c "import tomllib; print(tomllib.load(open('../../pyproject.toml','rb'))['project']['version'])")"
FILES="-f compose.yaml -f compose.cpu-ci.yaml"
docker compose -p whisper-check --env-file .env.example $FILES build
# ...then the steps above with `-p whisper-check --env-file .env.example`, and
python ../../tools/contract_check.py --url http://127.0.0.1:18180 --key-file my-key \
    --audio jfk.wav --expect-capability post_processing
docker compose -p whisper-check --env-file .env.example $FILES down -v
```

`jfk.wav` is whisper.cpp's public-domain sample (`samples/jfk.wav`, tag `v1.9.6`, sha256
`59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e`); the CI job fetches it by that
URL and checks the hash. The `compose-smoke` job of `.github/workflows/server.yml` does exactly
this, and then also: builds the account service image, signs a person in against a fake identity
provider (`tests/accounts_fake_idp_server.py`, over HTTPS with a throw-away certificate
authority), issues a key on the page and runs the contract suite with it against the gateway, and
puts Traefik with a generated certificate in front to check the routes, the redirect, the missing
dashboard and the body limits.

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

## Not in this project

- The Helm chart (Kubernetes) is a separate artefact (`deploy/helm/`, server plan Task 19); a
  cluster uses its own ingress, not the Traefik overlay.
