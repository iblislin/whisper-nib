---
name: whisper-server-setup
description: Set up transcription for the WhisperNib app on another machine, after asking about the user's situation first. Either a personal setup (one person, the GPU on a Windows machine, the app in a VM on it or on a machine on the same network, using the whisper-server.exe the Windows app already ships, no Docker) or a shared server (gateway, decoding backend, optional sign-in and key page) with Docker Compose. Checks it and tells the user what to enter in the WhisperNib app (Settings, API). Use when the user asks to set up, install, deploy, upgrade or troubleshoot a WhisperNib / WhisperWriter zh-TW server, a "whisper server", the API address and key for the app, sign-in with Microsoft Entra ID or GitLab for it, or to run WhisperNib in a VM or on a laptop while the GPU is on another machine.
license: Apache-2.0
metadata:
  whispernib-version: "0.3.0"
---

# Set up a WhisperNib server

This skill sets up the server release its own front matter names (`metadata.whispernib-version`, at
the top of this file): the skill that ships with app X.Y.Z installs server X.Y.Z, and a gateway,
backend and account service of different releases are not supported. Use that version unless the user names another, and spell it exactly as the release
tag does (`0.3.0`, or `0.3.0-rc.10` for a candidate).

Paths such as `scripts/...`, `assets/...` and `references/...` are relative to this skill's folder.

Two paths lead from here, and **step 0 decides which one**: do not start on either before it.

- The **Docker path** (the rest of this file): a gateway (API keys, limits, `/health`) in front of
  one decoding backend, optionally an account service (people sign in with Microsoft Entra ID or
  another OpenID Connect provider and get their own keys), all bound to the loopback address unless
  the user decides otherwise.
- The **personal sidecar** (`references/personal-windows-host.md`): the `whisper-server.exe` of the
  Windows app, started by hand on the machine with the GPU for one person. No Docker, no keys.

## 0. Ask about the situation

Before any command, ask the user these questions **in one message, in their language**, and skip
what they already told you. They decide the path; asking them one at a time, or guessing, sends
people down a path that does not fit (a Docker stack for one person with a Windows GPU, or an
unauthenticated server for a team).

1. Who will use it: only you, or several people (a team)? Is sign-in or a key per person wanted?
2. Where is the GPU (which machine), and whose: NVIDIA, AMD, Intel, or none? If there are several,
   which one may be used, and do other programs use it?
3. What does that machine run: Windows, Linux, macOS?
4. Where does WhisperNib itself run: on that same machine; in a VM on it (which product); on another
   machine on the same network; or elsewhere, over the internet?
5. Is Docker installed there, or welcome?

Then take the first row that fits:

| Answers | Path |
|---|---|
| The app and the GPU are on the **same machine**, no VM | **No server is needed.** The app has its own local model (Settings, leave "Use API" off; the Windows installer ships the whisper.cpp engine and a model). Say so and stop |
| **Only me**; the machine with the GPU runs **Windows** and has the WhisperNib app (or can have it: the MSI or the portable zip); the client is a **VM on it, or a machine on the same private network** | **Personal sidecar.** Read `references/personal-windows-host.md` and follow it; it replaces everything below from "Needs on the host" to "Hand back". The rules below still hold |
| A **team**; or sign-in, several keys or limits; or a **Linux host** with Docker; or the client reaches the host over the **internet**; or no Windows app on the GPU machine | **Docker path.** Continue below. (Docker on Windows or macOS is not exercised by this skill: say so, and prefer a Linux host.) |
| It fits none of these, or the answers contradict | Ask what is unclear; do not pick |

Say which path you chose and why, in a sentence, and let the user object before you change anything.

For the **Docker path**, what step 0 did not settle and you still need (ask it in the same breath when you
can, never as a second round for something already answered):

- How people reach the server: only this machine (loopback, plain http), this network, or the
  internet with a DNS name (needs the Traefik overlay and HTTPS: `README.md` of the bundle, step 4)?
- Keys: issued by an administrator with `keyctl`, or people sign in with an identity provider
  (Microsoft Entra ID is the exercised path; see "Identity provider")? Which tenant / group may
  sign in?
- Which model (default: the small `Systran/faster-whisper-tiny`, which proves the setup; say that
  the real model is a later, separate choice and check its licence)?
- Where to install (a new directory, mode 700; default `~/whispernib-server`).

## Rules that hold for the whole task

1. **Never print a secret.** A client secret, API key, session secret, token or one-time code goes
   straight from where it is made into a file with mode 600 (or the user's own secret store), and
   you confirm it by **byte count** (`wc -c < file`), never by showing it. This includes
   `cat`, `echo`, `docker inspect` without `--format`, `docker compose config` (it expands the env
   file; `scripts/wn-compose.sh` refuses it), `docker exec ... env`, and the logs of the account
   service while someone signs in. Commands that print a secret by default (`az ad app
   credential reset`) get `--query ... -o tsv` and a redirect into the file. This file's own
   examples use placeholders; keep it that way in anything you write down for the user.
2. **Bind to 127.0.0.1** (the default, `BIND_ADDRESS`) unless the user asks for a LAN or public
   address. Never `0.0.0.0` by accident. (The personal sidecar binds to one named adapter address,
   which the user chose in step 0 by saying where the client is; same rule, never `0.0.0.0`.)
3. **Ask before** installing a system package (NVIDIA Container Toolkit, Docker), touching a host
   other people use, using a GPU that other programs use, opening a port beyond loopback, or
   creating anything at the identity provider. Say what it will change.
4. **Touch only what you created.** Other containers, volumes and services on the host are not
   yours: do not stop, remove or inspect them. `docker compose down -v` deletes the key store
   and the model cache of THIS project: only with the user's yes.
5. **Do not edit the user's app configuration.** The user types the address and signs in in the
   app. You hand over the Base URL (the last step).
6. **Each block is a new shell.** Variables and the working directory do not survive from one block
   to the next. The version is written to `$DIR/.skill-env` in step 2; every block that uses `$DIR`
   starts with `DIR=` (your directory; the default is `$HOME/whispernib-server`) and, where it needs
   the version, `. "$DIR/.skill-env"`. `WORK`, the download directory, exists only in the block that
   made it.

## Needs on the host

bash, curl, tar, unzip, sha256sum, base64, python3 with the venv module (Debian and Ubuntu: the
`python3-venv` package), and Docker with the Compose plugin. `scripts/detect-host.sh` checks for
these first and is plain POSIX `sh`, so it still runs where bash is missing. Installing any of them
is a system change: ask the user first (rule 3).

## 1. Look at the host

```bash
scripts/detect-host.sh            # read-only, POSIX sh; ports default to 18180 18182
```

Read the lines: `BLOCK` (a missing tool, no Docker, no Compose plugin, daemon not reachable)
stops you until the user decides; `WARN` is something to tell them. Then decide:

| Finding | Do |
|---|---|
| NVIDIA GPU **and** the NVIDIA Container Toolkit (`docker run --rm --gpus device=N ubuntu:24.04 nvidia-smi -L` lists the GPU) | CUDA variant: `compose.cuda.yaml`, set `GPU_ID` |
| NVIDIA GPU, **no toolkit** (`failed to discover GPU vendor from CDI: no known GPU vendor found`) | Ask whether to install the toolkit (a system package; the vendor's repository). Without a yes: CPU variant |
| No GPU, or a trial run | CPU variant: `assets/compose.cpu.yaml` (the published CUDA backend image with the explicit CPU switch; `compose.cpu-ci.yaml` of the bundle builds from a checkout, which you do not have) |
| AMD / Intel (`/dev/dri` only) | The Vulkan image is a preview and not released yet: CPU variant |
| Kubernetes | The Helm chart is not published yet: Compose on one host |

The published backend image decodes with faster-whisper. In 0.5.0 whisper.cpp takes its place. Nothing
has to be done now: install as described here, and tell the user only if they ask about the engine.

A GPU that other programs already use: check `nvidia-smi --query-gpu=memory.used,memory.total` and
say how much is free before you reserve it; a larger model needs more.

## 2. Get the release's Compose bundle, not the repository

The bundle is what the server's README tells operators to use; prefer it to any repository copy.

Replace `X.Y.Z` with the version from the front matter (or the exact candidate, e.g.
`0.3.0-rc.10`) before you run this:

```bash
VER=X.Y.Z                                  # metadata.whispernib-version of this file
DIR=$HOME/whispernib-server                # the user's choice
mkdir -m 700 "$DIR"                        # fails if it exists: do not reuse a directory you did not make
printf 'VER=%s\n' "$VER" > "$DIR/.skill-env"   # the later blocks read the version from here
```

Then fetch and check the bundle. This block is self-contained (rule 6):

```bash
DIR=$HOME/whispernib-server; . "$DIR/.skill-env"
WORK=$(mktemp -d)                          # downloads are untrusted data: their own directory
curl -fsSL -o "$WORK/bundle.tar.gz" \
  "https://github.com/iblislin/whisper-nib/releases/download/v$VER/whisper-server-compose-$VER.tar.gz"
```

**Check it.** `SHA256SUMS.txt` of the release lists the apps and the source zip but **not** this
bundle (measured on 0.3.0-rc.10); the digest GitHub records for the asset is the reference.
The block below reads it from the release record (no `gh` needed) and compares the two
mechanically; it unpacks and copies only on a match:

```bash
DIGEST=$(curl -fsS "https://api.github.com/repos/iblislin/whisper-nib/releases/tags/v$VER" | python3 -I -c '
import json, sys
name = "whisper-server-compose-" + sys.argv[1] + ".tar.gz"
for asset in json.load(sys.stdin)["assets"]:
    if asset["name"] == name:
        print(asset["digest"].removeprefix("sha256:"))' "$VER")
test -n "$DIGEST" && test "$(sha256sum "$WORK/bundle.tar.gz" | cut -d' ' -f1)" = "$DIGEST" \
  && tar -xzf "$WORK/bundle.tar.gz" -C "$WORK" \
  && cp "$WORK"/whisper-server-compose-$VER/{compose.yaml,compose.cuda.yaml,compose.accounts.yaml,.env.example,README.md} "$DIR"/ \
  && cp "$DIR/.env.example" "$DIR/.env" && echo "bundle verified and unpacked" \
  || echo "STOP: no bundle, or its digest does not match; do not use it"
```

**If the download is a 404** (`curl` exits 22), the pinned release is not published yet (0.3.0 was
not, while only candidate tags existed). Take the newest tag from the release list, tell the user
which tag you used and why, write it into `.skill-env` in place of `VER` (without its leading `v`),
and run the fetch block again:

```bash
curl -fsS https://api.github.com/repos/iblislin/whisper-nib/releases | python3 -I -c '
import json, sys
releases = json.load(sys.stdin)
print(releases[0]["tag_name"] if releases else "none")'
```

Add what this skill ships next to them: `assets/compose.cpu.yaml` (CPU variant) and, for plain
http on loopback or a private network with sign-in, `assets/compose.front.yaml` +
`assets/front.nginx.conf` (see "One origin"). Copy `scripts/wn-compose.sh` somewhere stable too.

`.env.example` already names the images (`IMAGE_PREFIX=ghcr.io/iblislin/`, the release's version);
they pull without a login. Read the bundle's `README.md` once: it is the authority for every
parameter; this skill is the order of work and the snags.

Write the chosen files into `$DIR/overlays.txt`, in order, space-separated: one line from this table.

| Hardware | Sign-in | Line for `overlays.txt` |
|---|---|---|
| CPU | no | `compose.yaml compose.cpu.yaml` |
| CUDA | no | `compose.yaml compose.cuda.yaml` |
| CPU | yes | `compose.yaml compose.cpu.yaml compose.accounts.yaml compose.front.yaml` |
| CUDA | yes | `compose.yaml compose.cuda.yaml compose.accounts.yaml compose.front.yaml` |

The `front` overlay is the one-origin front for plain http (section "One origin"); behind HTTPS and
Traefik, the bundle's README is the authority. Agent shells do not keep
variables (`FILES=...`) or the working directory between commands, so every Compose command
below goes through the wrapper, which reads that file and passes `--project-directory`:

```bash
echo 'compose.yaml compose.cuda.yaml' > "$DIR/overlays.txt"   # the line of your row in the table
scripts/wn-compose.sh "$DIR" ps
```

## 3. Configure

Check `$DIR/.env` (nothing in it is a secret): `WHISPERNIB_VERSION` must already equal `$VER`, the
bundle's own release version (its `.env.example` carries it), so stop if it does not. Edit `MODEL_ID`,
`GPU_ID` and, for sign-in, `PUBLIC_URL`.
`PUBLIC_URL` must be what people type: `https://whisper.example.com` behind the proxy, and for loopback `http://localhost:18182` (http is accepted for loopback hosts only, by
design; `localhost` and `127.0.0.1` are different origins to the app, see "One origin").

Local secret files (modes matter: the containers run as **UID 10001** and the mount carries the
host file's mode; the private `$DIR` keeps other users out). Always:

```bash
DIR=$HOME/whispernib-server; . "$DIR/.skill-env"
mkdir -p -m 0700 "$DIR/secrets"
( umask 022; head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > "$DIR/secrets/backend-key" )
wc -c < "$DIR/secrets/backend-key"                                 # 32 or more bytes
```

Only with sign-in, the directory of client secrets and the cookie-signing secret:

```bash
DIR=$HOME/whispernib-server
mkdir -p "$DIR/secrets/accounts" && chmod 0755 "$DIR/secrets/accounts"
( umask 022; head -c 48 /dev/urandom | base64 | tr -d '=+/\n' > "$DIR/secrets/accounts-session-secret" )
wc -c < "$DIR/secrets/accounts-session-secret"                     # 32 or more bytes
```

The secret files are 0644 on purpose: UID 10001 must read them, and `secrets/` is 0700, so only the
owner and the container runtime reach them. Say this to the user when you report.

## 4. Identity provider (only with sign-in)

The account service needs: the provider's issuer URL, a client id, a client secret **file**, and a
**gate** (claims a person must have; a provider without one is refused at start-up). The redirect
URI to register is `<PUBLIC_URL>/callback/<provider id>`, e.g. `http://localhost:18182/callback/entra`.
The app asks for the `openid` scope only: **no API permissions and no admin consent** are needed.
(With `recheck: true`, below, it also asks for `offline_access`; a tenant that does not let users
consent for themselves then needs an administrator to consent once.)

### Microsoft Entra ID (the exercised path), with the Azure CLI

The user signs in to `az` themselves (`az login`; you never handle their credentials). Check
`az account show --query '{tenant:tenantId}' -o json` and confirm the tenant with them.

```bash
APP=$(az ad app create --display-name "WhisperNib (<site name>)" \
        --sign-in-audience AzureADMyOrg \
        --web-redirect-uris "<PUBLIC_URL>/callback/entra" --query appId -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
# The app needs a service principal in the tenant, or Microsoft answers AADSTS700016 after the
# password; the portal creates it, `az ad app create` does not.
az ad sp create --id "$APP" --query appId -o tsv
# The secret goes from az into the file; nothing is printed.
( umask 077; az ad app credential reset --id "$APP" --append --display-name whispernib --years 1 \
      --query password -o tsv | head -c -1 > "$DIR/secrets/accounts/entra-client-secret" )
chmod 0644 "$DIR/secrets/accounts/entra-client-secret"       # UID 10001 must read it; see step 3
wc -c < "$DIR/secrets/accounts/entra-client-secret"          # 40 bytes was the length of the secret in the first run
```

Read the registration back (no secret in this output): `az ad app show --id "$APP" --query
'{aud:signInAudience, redirect:web.redirectUris}'` must show `AzureADMyOrg` and the exact redirect
URI. A secret expires (here after a year): write the date down for the user.

If the user already keeps the secret in a store such as `pass`, pipe into the store instead and
write the file from it (`pass show ... | head -c -1 > file`, never into the transcript).

`$DIR/secrets/accounts/providers.yaml` (placeholders; fill the real ids, they are not secret):

```yaml
- id: entra                                   # [a-z0-9_-]; appears in the redirect URI
  issuer_url: https://login.microsoftonline.com/<tenant-id>/v2.0
  client_id: <application (client) id>
  client_secret_file: entra-client-secret     # a file name inside this directory
  gate:                                       # every entry must hold
    - {claim: tid, equals: <tenant-id>}
    # - {claim: groups, contains_any: [<group-object-id>]}    # optional: only some groups
```

The `tid` gate is the minimum: a person from another tenant cannot pass it. The format and
what a gate does and does not guarantee: the bundle's `README.md` step 5 and `server/DESIGN-accounts.md`.

The gate is checked at sign-in only. If the user wants access to end by itself when somebody leaves
the group, the server can ask the provider again every hour (`recheck: true` and a token key file:
the bundle's `README.md`, "Ending access when somebody leaves the group"). Say plainly that it has
not been tried against a real tenant yet, and leave it off unless they want it. The key file is a
secret like the client secret: create it with the command there, never print it.

### GitLab, Keycloak, others

Not exercised in 0.3.0 (live GitLab sign-in is planned for 0.3.x). The shape is the same: an OAuth
application with the redirect URI above and the `openid` scope, an `issuer_url`, a client id, a
secret file and a gate. A provider with a private certificate authority: put the PEM in
`secrets/accounts/` and set `ACCOUNTS_CA_FILE=/etc/whispernib/accounts/<file>` in `.env`.

## One origin: the app's "Sign in..." needs it

The app offers sign-in only when the **origin (scheme, host and port)** of the Base URL equals the
`accounts.url` the gateway advertises on `/health`. With the gateway on `127.0.0.1:18180` and the
account service on `localhost:18182` they never are, and the app says sign-in is unavailable
(`other_origin`). Behind the Traefik overlay (HTTPS) they already are one. For plain http on
loopback or a private network add the one-origin front:

1. `compose.front.yaml` and `front.nginx.conf` in `$DIR` (from `assets/`); add `compose.front.yaml`
   to `overlays.txt`.
2. In `.env`: `PUBLIC_URL=http://localhost:18182` (the front's address, the one registered at the
   identity provider), `ACCOUNTS_TRUSTED_PROXIES=front`. On a host that must use a mirror for
   Docker Hub images, set `FRONT_IMAGE` (the compose file's header explains the rest).

The front takes over the account service's published port; the gateway stays reachable on its
own port as well, which is handy for checks. The app's Base URL is then **`http://localhost:18182/v1`**,
spelled with `localhost` exactly like `PUBLIC_URL`.

## 5. Pull, model, first key, start, wait

The images are large: the CUDA backend image (`whisper-server:<ver>-cuda`) is about 11 GB, the CPU
variant pulls it too, and the gateway is about 290 MB. The first pull took about 15 minutes on the
cold-run host. Before the pull, check the `WARN` line that `detect-host.sh` prints for the Docker
root: under about 20 GB free, ask the user first.

Run the pull in the background and poll its log instead of waiting on the command (the agent's
background run, or redirect to `"$DIR/pull.log"` and look with `tail -n 3`):

```bash
DIR=$HOME/whispernib-server; . "$DIR/.skill-env"
scripts/wn-compose.sh "$DIR" pull > "$DIR/pull.log" 2>&1
```

When the pull has finished, fetch the model (the only step that needs the internet). Then, **without
sign-in**, make the first key before the stack starts: the gateway refuses to start without a key
store, so a stack started first crash-loops and the key cannot be made with `exec` afterwards. This is
the order of the bundle README's Option A. The key is printed once, on stdout, straight into a file only
you can read:

```bash
DIR=$HOME/whispernib-server; . "$DIR/.skill-env"
scripts/wn-compose.sh "$DIR" --profile setup run --rm model-fetch
( umask 077; scripts/wn-compose.sh "$DIR" run --rm --no-deps -T gateway python -m gateway.keyctl issue \
      --owner local:admin --name first-key --expires-days 90 > "$DIR/secrets/first-key" )
test -s "$DIR/secrets/first-key" && echo "first key written" || echo "first key is EMPTY: shred -u it and stop"
```

**With sign-in, make no key here.** The account service creates the key store when it starts (the
bundle README's Option B, step 4), and the gateway, which refuses a missing store, restarts until it
exists. So start the account service first:

```bash
DIR=$HOME/whispernib-server; . "$DIR/.skill-env"
scripts/wn-compose.sh "$DIR" up -d accounts        # sign-in only: skip this line without sign-in
scripts/wn-compose.sh "$DIR" up -d                 # the whole stack
scripts/wn-compose.sh "$DIR" ps --format '{{.Name}}|{{.Status}}'   # healthy after about a minute
```

## 6. First administrator and first key

- **Without sign-in:** the first key was made in step 5, before the stack started, and sits in
  `secrets/first-key` (mode 600, never printed). A key made once the stack runs uses `exec` on the
  gateway, as the smoke key of step 7 does.
- **With sign-in:** nobody is an administrator until named. The user signs in once at `PUBLIC_URL`;
  the keys page says `Signed in as <provider>:<subject>`, and the part after the colon is their
  `sub` (the user reads it to you; it is an identifier, not a secret). Then
  ```bash
  scripts/wn-compose.sh "$DIR" exec accounts python -m accounts.bootstrap_admin \
      --provider entra --subject <sub>
  ```
  The user can then see and revoke every key at `/admin`. Browser sign-in is the user's to do:
  you cannot complete it for them and must not try to script the identity provider's login.
- Keys that exist only for your own checks (below) are created with `--expires-days 1`, and
  **revoked** (`keyctl revoke <id>`) and their file shredded (`shred -u`) when you are done.

## 7. Verify (paste real output to the user)

1. `scripts/wn-compose.sh "$DIR" ps --format '{{.Name}}|{{.Status}}'`: every service `healthy`
   (the front has no health check; `Up` is enough).
2. `curl -s http://127.0.0.1:18180/health`: `status: ok`, `ready: true`, `version` equal to
   `WHISPERNIB_VERSION`, and with sign-in an `accounts` block whose `url` equals `PUBLIC_URL`.
   `ready: false` only means the model is still loading.
3. The backend's device (a GPU host must say `cuda`): `scripts/wn-compose.sh "$DIR" logs backend |
   grep whispernib-backend` shows `device=cuda cuda_devices=1` (or `device=cpu` on purpose).
4. With sign-in, the page and the redirect (the query carries one-time values, so redact them
   before you show it):
   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' http://localhost:18182/       # 200, the sign-in page
   curl -s -D - -o /dev/null http://localhost:18182/login/entra \
     | sed -E 's/(state|nonce|code_challenge)=[^&]*/\1=REDACTED/g' \
     | grep -iE '^(HTTP|location)'            # 302 to login.microsoftonline.com, the right client_id
   ```
   The `Set-Cookie` header of that response is a session value: do not print it.
5. The contract smoke test, from the release's source zip, with a short-lived key and the public
   domain sample `jfk.wav` (whisper.cpp tag `v1.9.6`, `samples/jfk.wav`, sha256
   `59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e`). The block makes the key,
   downloads the sample into a directory of its own and checks its hash before it runs anything:
   ```bash
   DIR=$HOME/whispernib-server; . "$DIR/.skill-env"
   ( umask 077; scripts/wn-compose.sh "$DIR" exec -T gateway python -m gateway.keyctl issue \
         --owner local:admin --name smoke-check --expires-days 1 > "$DIR/secrets/smoke-key" )
   test -s "$DIR/secrets/smoke-key" && JFK_DIR=$(mktemp -d) \
     && curl -fsSL -o "$JFK_DIR/jfk.wav" https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.6/samples/jfk.wav \
     && test "$(sha256sum "$JFK_DIR/jfk.wav" | cut -d' ' -f1)" = 59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e \
     && scripts/contract-smoke.sh "$VER" http://127.0.0.1:18180 "$DIR/secrets/smoke-key" "$JFK_DIR/jfk.wav"
   ```
   The last line must be `12 passed, 0 failed, 0 errors, 0 skipped`. Then revoke the smoke key
   (`keyctl revoke <id>`, the id from `keyctl list`, which shows ids and prefixes, never keys) and
   `shred -u` its file.
6. Only the app can finish the check: the user enters the Base URL (and, without sign-in,
   the key), presses 「套用」 and dictates one sentence; with sign-in, 「登入」 first. Say what they
   should see (their text; the browser opening the identity provider; "Signed in" in the settings
   page). The app has no connection-test button.

## Optional: telemetry

Off unless asked for. The bundle's `README.md`, "Telemetry", is the whole procedure
(`compose.otel.yaml`, optionally `compose.aspire.yaml`; the Aspire login link is a one-time secret:
do not print it). `compose.otel.yaml` mounts `./otel/collector.yaml`, and the 0.3.0-rc.10 bundle
does **not** contain the `otel/` directory (the release workflow copies only `*.yaml` and the
README): take `deploy/compose/otel/` from the release's source zip. This skill did not exercise
telemetry in 0.3.0.

## Write the connection file (the last step of a successful setup)

When the checks of step 7 passed, write the file the app can import, so that the user does not
have to type the Base URL. Run it in the current directory (or where the user said):

```bash
scripts/write-connection.sh https://whisper.example.com/v1 sign-in Systran/faster-whisper-tiny
# without sign-in: scripts/write-connection.sh http://127.0.0.1:18180/v1 no-sign-in
```

The arguments are the Base URL from "Hand back", `sign-in` or `no-sign-in` (the server has the
account service), and optionally the model names the server serves. It writes
`whispernib-connection.json` (`--out FILE` for another place):

```json
{"format": "whispernib-connection", "version": 1, "server_url": "https://whisper.example.com/v1",
 "sign_in": true, "models": ["Systran/faster-whisper-tiny"], "created": "2026-12-14T10:00:00Z"}
```

**The file never holds a key, token, secret or password**, so it is safe to move around, and the
app refuses a file that has a key named like one (`key`, `token`, `secret`, `password`, in any
case, at any depth) or a URL with `user:password@` in it. Never add one: the user types or signs in
for the key in the app. The URL is `https`, or `http` only for this machine or a private network
(the app warns about plain http). Unknown keys are ignored, so do not rely on the app reading any
other field. Tell the user the file's full path and say: in the app, **Settings, API,
「匯入連線設定」 (Import connection)**, choose the file, then press Apply or OK. Importing only
fills the Base URL in the form; it saves nothing by itself.

## Hand back

Tell the user, in their language: the **Base URL** to enter in Settings, API (`http://localhost:18182/v1`
or `https://<host>/v1`; without sign-in `http://127.0.0.1:18180/v1` plus the key file's path, which
they read themselves) or the connection file to import instead, what runs where (`$DIR`, the
Compose project name `whisper-server`), the files with secrets and their modes (never their
contents), when the client secret expires, the checks you ran with their raw output, and what you
could not do (the browser sign-in; anything you skipped and why).

## Upgrade: server first

`docs/api/compatibility.md`: a new app may need a new server, never the reverse. Back up first
(`README.md`, "Backups": key store and `secrets/`), then:

```bash
# set the new WHISPERNIB_VERSION in $DIR/.env; replace the compose files with those of the NEW bundle,
# keeping the local ones (compose.cpu.yaml, compose.front.yaml, front.nginx.conf, overlays.txt, .env)
scripts/wn-compose.sh "$DIR" pull
scripts/wn-compose.sh "$DIR" up -d
curl -s http://127.0.0.1:18180/health        # the new version, before anyone updates their app
```

The key store, the model cache and the proxy's certificate account are on volumes and survive;
`down` keeps them, `down -v` deletes them. A re-run of the skill on a directory that exists is
an upgrade, not a fresh install.

## Troubleshooting (every one of these was met)

| Symptom | Cause and fix |
|---|---|
| `docker run --gpus device=0 ...`: `failed to discover GPU vendor from CDI: no known GPU vendor found` | The NVIDIA Container Toolkit is not installed (no `nvidia-ctk`, no `nvidia` runtime, no `/etc/cdi`). A host fix and a system package: ask; otherwise use the CPU variant. Backend log `no CUDA device is visible in the container; refusing to decode on the CPU` is the same cause seen from inside; the bundle's README, "The GPU is not used", has the device-cgroup variant |
| The backend exits at once on a host without a GPU | By design, the CUDA image does not fall back silently. Use `assets/compose.cpu.yaml` instead of `compose.cuda.yaml` (it sets `WHISPERNIB_ALLOW_CPU=1`, device cpu, int8) |
| `compose.cpu-ci.yaml` fails with a build error | It builds from a repository checkout (`context: ../..`). In a deployment directory use `assets/compose.cpu.yaml` |
| In the app: sign-in unavailable, or no 「登入」 button | The Base URL's origin differs from `accounts.url` in `/health`: another port, or `127.0.0.1` against `localhost` (a path such as `/v1` does not count). Use the one-origin front and `http://localhost:18182/v1` |
| Account service starts, then cannot read the client secret | The file is 0600 owned by you: UID 10001 cannot read it. `chmod 0644` inside the 0700 `secrets/` directory |
| `FILES` or `cd` "forgotten" between commands | Agent shells keep neither. Use `scripts/wn-compose.sh <dir>` and `overlays.txt` |
| `SHA256SUMS.txt` has no line for the Compose bundle | True for 0.3.0-rc.10. Compare with the GitHub asset digest (step 2) |
| Contract suite: `ImportError ... circular import ... tests` | `tests/__init__.py` imports `tests/user_dirs_sandbox.py`; unpack both (the script does), plus `tests/contract/` and `docs/api/openapi.yaml`. The zip's top folder is `whisper-nib-<ver>`, the file `whisper-nib-<ver>-src.zip` |
| Microsoft page shows `AADSTS700016` (application not found in the directory) | The app registration exists but has no service principal in the tenant: `az ad sp create --id "$APP"`. Create it right after `az ad app create` (the portal does this for you, `az` does not); the first run's completed sign-in (2026-12-14) had it |
| `AADSTS50011` redirect URI mismatch | The URI at the provider differs from `<PUBLIC_URL>/callback/<id>` in scheme, host, port or path |
| Sign-in loops back to the sign-in page | The session cookie is `Secure` and prefixed `__Host-`, and the page is plain http. Browsers treat `localhost` as a secure context, so this works over plain http there (confirmed by the first run's completed sign-in, 2026-12-14); any other host name needs HTTPS (Traefik overlay) |
| `Port is already allocated` / `address already in use` | Another program owns 18180 or 18182 (`detect-host.sh` warns): set `PORT`, `ACCOUNTS_PORT` or `FRONT_PORT` and `PUBLIC_URL` together, and re-register the redirect URI |
| `/health` shows `ready: false` | The model is still loading, or `model-fetch` was skipped (the backend runs offline) |
| Images do not pull | They are public on `ghcr.io/iblislin/`; a host with a Docker Hub mirror policy sets `FRONT_IMAGE` for nginx. A candidate version needs its exact tag (`0.3.0-rc.10`) |
| The gateway restarts with `KeyConfigError: refusing to start: the key database … does not exist` | Without sign-in, the first key was not made before `up -d` (step 5): make it with `run --rm --no-deps`, then start. With sign-in, the account service creates the store: `up -d accounts` first |
| `curl` exits 22 on the bundle (a 404) | The pinned release is not published yet: the 404 procedure of step 2 (the newest tag, told to the user) |
