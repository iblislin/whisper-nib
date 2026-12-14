---
name: whisper-server-setup
description: Set up a WhisperNib transcription server (gateway, decoding backend, optional sign-in and key page) on the user's own machine with Docker Compose, check it, and tell the user what to enter in the WhisperNib app (Settings, API). Use when the user asks to set up, install, deploy, upgrade or troubleshoot a WhisperNib / WhisperWriter zh-TW server, a "whisper server", the API address and key for the app, or sign-in with Microsoft Entra ID or GitLab for it.
license: Apache-2.0
metadata:
  whispernib-version: "0.3.0"
---

# Set up a WhisperNib server

This skill sets up server **0.3.0** (`metadata.whispernib-version`): the skill that ships with app
X.Y.Z installs server X.Y.Z, and a gateway, backend and account service of different releases are
not supported. Use that version unless the user names another, and spell it exactly as the release
tag does (`0.3.0`, or `0.3.0-rc.10` for a candidate).

Paths such as `scripts/...` and `assets/...` are relative to this skill's folder.

The result: a gateway (API keys, limits, `/health`) in front of one decoding backend, optionally an
account service (people sign in with Microsoft Entra ID or another OpenID Connect provider and get
their own keys), all bound to the loopback address unless the user decides otherwise.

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
   address. Never `0.0.0.0` by accident.
3. **Ask before** installing a system package (NVIDIA Container Toolkit, Docker), touching a host
   other people use, using a GPU that other programs use, opening a port beyond loopback, or
   creating anything at the identity provider. Say what it will change.
4. **Touch only what you created.** Other containers, volumes and services on the host are not
   yours: do not stop, remove or inspect them. `docker compose down -v` deletes the key store
   and the model cache of THIS project: only with the user's yes.
5. **Do not edit the user's app configuration.** The user types the address and signs in in the
   app. You hand over the Base URL (the last step).

## What to ask the user first (one batch)

- Where will people reach the server: only this machine (loopback, plain http), this network, or
  the internet with a DNS name (needs the Traefik overlay and HTTPS: `README.md` of the bundle,
  step 4)?
- Keys: issued by an administrator with `keyctl`, or people sign in with an identity provider
  (Microsoft Entra ID is the exercised path; see "Identity provider")? Which tenant / group may
  sign in?
- Which GPU, if there are several and the host is shared? Which model (default: the small
  `Systran/faster-whisper-tiny`, which proves the setup; say that the real model is a later,
  separate choice and check its licence)?
- Where to install (a new directory, mode 700; default `~/whispernib-server`).

## 1. Look at the host

```bash
scripts/detect-host.sh            # read-only; ports default to 18180 18182
```

Read the lines: `BLOCK` (no Docker, no Compose plugin, daemon not reachable) stops you until the
user decides; `WARN` is something to tell them. Then decide:

| Finding | Do |
|---|---|
| NVIDIA GPU **and** the NVIDIA Container Toolkit (`docker run --rm --gpus device=N ubuntu:24.04 nvidia-smi -L` lists the GPU) | CUDA variant: `compose.cuda.yaml`, set `GPU_ID` |
| NVIDIA GPU, **no toolkit** (`failed to discover GPU vendor from CDI: no known GPU vendor found`) | Ask whether to install the toolkit (a system package; the vendor's repository). Without a yes: CPU variant |
| No GPU, or a trial run | CPU variant: `assets/compose.cpu.yaml` (the published CUDA backend image with the explicit CPU switch; `compose.cpu-ci.yaml` of the bundle builds from a checkout, which you do not have) |
| AMD / Intel (`/dev/dri` only) | The Vulkan image is a preview and not released in 0.3.0: CPU variant |
| Kubernetes | The Helm chart is not published in 0.3.0: Compose on one host |

A GPU that other programs already use: check `nvidia-smi --query-gpu=memory.used,memory.total` and
say how much is free before you reserve it; a larger model needs more.

## 2. Get the release's Compose bundle, not the repository

The bundle is what the server's README tells operators to use; prefer it to any repository copy.

```bash
VER=0.3.0                                  # or the exact candidate, e.g. 0.3.0-rc.10
DIR=$HOME/whispernib-server                # the user's choice
mkdir -m 700 "$DIR"                        # fails if it exists: do not reuse a directory you did not make
WORK=$(mktemp -d)                          # downloads are untrusted data: their own directory
curl -fsSL -o "$WORK/bundle.tar.gz" \
  "https://github.com/iblislin/whisper-nib/releases/download/v$VER/whisper-server-compose-$VER.tar.gz"
```

**Check it.** `SHA256SUMS.txt` of the release lists the apps and the source zip but **not** this
bundle (measured on 0.3.0-rc.10); the digest GitHub records for the asset is the reference:

```bash
gh release view "v$VER" -R iblislin/whisper-nib --json assets \
  --jq '.assets[] | select(.name | startswith("whisper-server-compose")) | .digest'
sha256sum "$WORK/bundle.tar.gz"           # the two must be equal (without gh: the asset's digest on the releases page)
tar -xzf "$WORK/bundle.tar.gz" -C "$WORK"
cp "$WORK"/whisper-server-compose-$VER/{compose.yaml,compose.cuda.yaml,compose.accounts.yaml,.env.example,README.md} "$DIR"/
cp "$DIR/.env.example" "$DIR/.env"
```

Add what this skill ships next to them: `assets/compose.cpu.yaml` (CPU variant) and, for plain
http on loopback or a private network with sign-in, `assets/compose.front.yaml` +
`assets/front.nginx.conf` (see "One origin"). Copy `scripts/wn-compose.sh` somewhere stable too.

`.env.example` already names the images (`IMAGE_PREFIX=ghcr.io/iblislin/`, the release's version);
they pull without a login. Read the bundle's `README.md` once: it is the authority for every
parameter; this skill is the order of work and the snags.

Write the chosen files into `$DIR/overlays.txt`, in order, space-separated. Agent shells do not keep
variables (`FILES=...`) or the working directory between commands, so every Compose command
below goes through the wrapper, which reads that file and passes `--project-directory`:

```bash
echo 'compose.yaml compose.cuda.yaml compose.accounts.yaml' > "$DIR/overlays.txt"   # or compose.cpu.yaml
scripts/wn-compose.sh "$DIR" ps
```

## 3. Configure

Edit `$DIR/.env` (nothing in it is a secret): `WHISPERNIB_VERSION`, `MODEL_ID`, `GPU_ID`, and for
sign-in `PUBLIC_URL`. `PUBLIC_URL` must be what people type: `https://whisper.example.com` behind
the proxy, and for loopback `http://localhost:18182` (http is accepted for loopback hosts only, by
design; `localhost` and `127.0.0.1` are different origins to the app, see "One origin").

Local secret files (modes matter: the containers run as **UID 10001** and the mount carries the
host file's mode; the private `$DIR` keeps other users out):

```bash
cd "$DIR"                                   # its own command: the shell forgets it afterwards
mkdir -p -m 0700 secrets
( umask 022; head -c 32 /dev/urandom | base64 | tr -d '=+/\n' > secrets/backend-key )
mkdir -p secrets/accounts && chmod 0755 secrets/accounts          # only with sign-in
( umask 022; head -c 48 /dev/urandom | base64 | tr -d '=+/\n' > secrets/accounts-session-secret )
wc -c < secrets/backend-key; wc -c < secrets/accounts-session-secret    # 32+ and 32+ bytes
```

These two are 0644 on purpose: UID 10001 must read them, and `secrets/` is 0700, so only the
owner and the container runtime reach them. Say this to the user when you report.

## 4. Identity provider (only with sign-in)

The account service needs: the provider's issuer URL, a client id, a client secret **file**, and a
**gate** (claims a person must have; a provider without one is refused at start-up). The redirect
URI to register is `<PUBLIC_URL>/callback/<provider id>`, e.g. `http://localhost:18182/callback/entra`.
The app asks for the `openid` scope only: **no API permissions and no admin consent** are needed.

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

## 5. Model, start, wait

```bash
scripts/wn-compose.sh "$DIR" pull                                  # may take minutes
scripts/wn-compose.sh "$DIR" --profile setup run --rm model-fetch  # the only step that needs the internet
scripts/wn-compose.sh "$DIR" up -d
scripts/wn-compose.sh "$DIR" ps --format '{{.Name}}|{{.Status}}'   # healthy after about a minute
```

## 6. First administrator and first key

- **Without sign-in:** the gateway refuses to start without a key store, and the first key is made
  with `keyctl`. The key is shown once on stdout: capture it straight into a 600 file.
  ```bash
  ( umask 077; scripts/wn-compose.sh "$DIR" exec -T gateway python -m gateway.keyctl issue \
        --owner local:admin --name first-key --expires-days 90 > "$DIR/secrets/first-key" )
  wc -c < "$DIR/secrets/first-key"
  ```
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
   `59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e`; check the hash):
   ```bash
   scripts/contract-smoke.sh "$VER" http://127.0.0.1:18180 "$DIR/secrets/smoke-key" /path/to/jfk.wav
   ```
   The last line must be `12 passed, 0 failed, 0 errors, 0 skipped`. Revoke the key afterwards.
6. Only the app can finish the check: the user enters the Base URL, presses 「測試連線」, and, with
   sign-in, 「登入…」. Say what they should see (the version on the connection test; the browser
   opening the identity provider; "Signed in" in the settings page).

## Optional: telemetry

Off unless asked for. The bundle's `README.md`, "Telemetry", is the whole procedure
(`compose.otel.yaml`, optionally `compose.aspire.yaml`; the Aspire login link is a one-time secret:
do not print it). `compose.otel.yaml` mounts `./otel/collector.yaml`, and the 0.3.0-rc.10 bundle
does **not** contain the `otel/` directory (the release workflow copies only `*.yaml` and the
README): take `deploy/compose/otel/` from the release's source zip. This skill did not exercise
telemetry in 0.3.0.

## Hand back

Tell the user, in their language: the **Base URL** to enter in Settings, API (`http://localhost:18182/v1`
or `https://<host>/v1`; without sign-in `http://127.0.0.1:18180/v1` plus the key file's path, which
they read themselves), what runs where (`$DIR`, the Compose project name `whisper-server`), the
files with secrets and their modes (never their contents), when the client secret expires, the
checks you ran with their raw output, and what you could not do (the browser sign-in; anything you
skipped and why).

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
| In the app: sign-in unavailable, or no 「登入…」 button | The Base URL's origin differs from `accounts.url` in `/health`: another port, or `127.0.0.1` against `localhost` (a path such as `/v1` does not count). Use the one-origin front and `http://localhost:18182/v1` |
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
