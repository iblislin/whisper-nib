# LocalAI built-in auth against the account requirements (#20)

Does LocalAI's own authentication add anything behind the 0.3.0 gateway, conflict with it, or
should it be off? This evaluation checks LocalAI v5.2.0 against every requirement row of
[`server/DESIGN-accounts.md`](../server/DESIGN-accounts.md), by measurement where it could be
measured and by source at the tag commit where it could not. It feeds server plan Task 14 and the
decision whether Task 15 (the account service) is built.

## Result

**Keep LocalAI's account system off (`LOCALAI_AUTH` unset, no OIDC settings); the gateway's key
store is the one model for both images. Do not run LocalAI with no authentication at all, though:
keep its single static API key, read from a mounted `api_keys.json`, as a secret shared only with
the gateway, and publish no LocalAI port.** Task 15 is still built.

Why not use LocalAI's accounts: they meet 2 of the 11 rows, partly meet 5 and miss 4 (table below).
The misses are the ones that matter for a shared GPU: no claim gate on sign-in (a user from the
wrong tenant was admitted, and when first, became admin), limits and model lists per user instead
of per key, no audio-seconds quota, no error count, no audit log. And it protects only the LocalAI
process: it cannot cover the CUDA (speaches) image, so it would be a second key store with a
second test suite for half of the deployment.

Why not "auth off": with no authentication LocalAI answered `200` without credentials on
`/api/settings`, `/api/backends`, `/api/models`, `/system` and `/api/traces`, which are its
management routes (settings, model and backend install). A static key costs one mounted file and
makes a port published by mistake fail closed.

The gateway's key model is therefore not mapped onto LocalAI's keys at all: LocalAI sees one
caller (the gateway) with one internal key. See [Recommendation](#recommendation-for-our-deployment).

## What was measured

| | |
|---|---|
| Server | LocalAI v5.2.0, tag commit [`238b1cbd`](https://github.com/mudler/LocalAI/tree/238b1cbdb5d3c60cb33e62f3afef347c520a6921); `/version` reported `v5.2.0 (238b1cbdb5d3c60cb33e62f3afef347c520a6921)` |
| Image | `docker.io/localai/localai@sha256:a1d7e168f81f4da1ebaf065933c862b0a4377a16cfa5c3e8642c46cafea28a2c`, the digest pinned by `tools/server-spike/compose.localai-cpu.yaml` (server plan Task 7) |
| Backend / model | whisper.cpp backend image and `ggml-tiny.bin`, exactly as in the Task 7 harness; audio `jfk.wav` |
| Host | the Task 7 compose file plus a test-only override: `network_mode: host` with `LOCALAI_ADDRESS=127.0.0.1:18003` (loopback only; host networking so the container can reach a throwaway OIDC provider on loopback), `depends_on` and `ports` reset, the backend pre-installed in the cache |
| Identity provider | a throwaway OIDC provider written for this run (about 100 lines of Python: discovery, JWKS, `/authorize` that auto-approves as the current persona, `/token` with client-secret check, RS256 ID tokens signed by a fresh key). Personas: `alice` and `bob` with `tid=tenant-allowed`, `groups=[grp-allowed]`; `mallory` with `tid=tenant-OTHER`, `groups=[]`. It is test-only and is not part of the repository |
| Runs | (1) `LOCALAI_AUTH=true`, local accounts, plus an `api_keys.json`; (2) the same with OIDC (`LOCALAI_DISABLE_LOCAL_AUTH=true`), registration `open`, then `invite`; (3) no authentication, then `api_keys.json` added and rotated while the server ran |

Every key, password and client secret was generated into a file readable only by its owner and
passed to `curl` as a header file or body file, never on the command line or in this document;
the files were shredded at the end. Counts below that use "control" are searches that must find
something known to be present before a zero means anything.

## What LocalAI v5.2.0 supports

LocalAI has two independent mechanisms, both evaluated here, and they can run together
(`Middleware` tries accounts first, then the static keys:
[`middleware.go#L43-L136`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/middleware.go#L43-L136)).

### Static API keys ("legacy")

| Aspect | Behaviour |
|---|---|
| Key sources | env `LOCALAI_API_KEY` / `API_KEY` (comma-separated, [`run.go#L142`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/cli/run.go#L142)); the dynamic config file `api_keys.json` (a JSON list), watched at run time ([`config_file_watcher.go#L136-L152`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/application/config_file_watcher.go#L136-L152)); runtime settings. There is no `*_FILE` variant of the env setting |
| Where the key may be sent | `Authorization: Bearer`, `x-api-key`, `xi-api-key`, or a `token` cookie ([`middleware.go#L664-L688`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/middleware.go#L664-L688)) |
| Scope | **Full admin.** A static key becomes a synthetic admin user; there is no role or per-key scope ([`middleware.go#L88-L113`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/middleware.go#L88-L113)). Measured: `GET /api/settings` with a static key returned the key list itself (the key value was in the body; checked by substring, not printed) |
| Constant time | **Yes, always.** `subtle.ConstantTimeCompare` against each configured key ([`middleware.go#L690-L697`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/middleware.go#L690-L697)). `LOCALAI_SUBTLE_KEY_COMPARISON` is parsed ([`run.go#L150`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/cli/run.go#L150)) but read nowhere else in the tree (`rg` over `core/`, `pkg/`, `cmd/`, `internal/` at the tag: only its definition and the option setter; control: `ConstantTimeCompare` found in `middleware.go`). **This corrects the spike report**, which says the comparison is constant-time only with that flag set. `ConstantTimeCompare` returns early on a length mismatch, so the key length is not secret |
| Rotation | Rewriting `api_keys.json` took effect within the 6 s the test waited, without a restart (old key `401`, new key `200`) |
| Accounting | Requests are recorded under the synthetic user `legacy-api-key`, source `legacy` (measured, one row per successful transcription) |

### Account system (`LOCALAI_AUTH=true`, or any OIDC / GitHub client id)

| Aspect | Behaviour |
|---|---|
| Sign-in | Local email and password; one GitHub OAuth app; **one** OIDC provider (`LOCALAI_OIDC_ISSUER`, client id and secret from env only, no file option; [`run.go#L240-L246`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/cli/run.go#L240-L246)). Scopes `openid profile email`; the authorization request is `AuthCodeURL(state)`, so it carries no `nonce` ([`oauth.go#L187`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/oauth.go#L187)). The state cookie is compared in constant time ([`oauth.go#L203`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/oauth.go#L203)) |
| Claims used | Only `sub`, `email`, `email_verified`, `name`, `picture` ([`oauth.go#L395-L401`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/oauth.go#L395-L401)). No tenant, group or domain claim is read |
| Who may register | `open`, `approval` or `invite` ([`run.go#L249`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/cli/run.go#L249)). **The first account to sign in is admin**, whoever it is ([`roles.go#L25-L36`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/roles.go#L25-L36)) |
| Roles | `admin` and `user`. `admin` is host-level: model and backend install, settings, traces, user management ([docs](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/docs/content/administration/authentication.md#L466-L496)). A user key inherits its owner's role |
| User keys | `lai-` plus 64 hex characters from 32 random bytes; stored as HMAC-SHA256 under a secret that LocalAI generates into its data directory (`LOCALAI_AUTH_HMAC_SECRET` overrides); 12-character display prefix; named; optional `expiresIn` / `expiresAt` or a server default; pausable ([`apikeys.go#L21-L66`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/apikeys.go#L21-L66), [`#L98-L122`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/apikeys.go#L98-L122)). Lookup is by hash in the database, so no plaintext comparison happens |
| Per-user controls | Model allowlist per user ([`middleware.go#L426-L486`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/middleware.go#L426-L486)); quota rules per user and model: max requests and/or max tokens in a window of `1m` to `30d` or any Go duration ([`quota.go#L13-L22`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/quota.go#L13-L22), [`#L319-L343`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/quota.go#L319-L343)); a feature switch per modality (`audio_transcription` is on for a new user) |
| Accounting | One `usage_records` row per successful inference request: user, source (`web`, `apikey`, `legacy`), key id and name, model, endpoint, tokens, `duration` in milliseconds ([`usage.go#L32-L70`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/usage.go#L32-L70)). Transcription stamps `0` tokens and records only on success ([`transcription.go#L250-L253`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/endpoints/openai/transcription.go#L250-L253)) |

### Which routes are protected, and the error shapes

With either mechanism configured, every route needs credentials except a fixed list
([docs](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/docs/content/administration/authentication.md#L36-L84)).
Measured on the running server, without credentials:

| Request | Result |
|---|---|
| `GET /healthz`, `GET /readyz` | `200`, empty body (public) |
| `GET /health`, `/version`, `/v1/models`, `/metrics`, `/api/settings`, `POST /v1/audio/transcriptions` | `401` |
| `GET /api/auth/status` | `200`, public; reveals `authEnabled`, `hasUsers`, provider list, `registrationMode` |

| Case | Status and body |
|---|---|
| no key, wrong key, expired key, revoked key | all identical: `401` `{"error":{"code":401,"message":"An authentication key is required","type":"invalid_request_error"}}` plus `WWW-Authenticate: Bearer` ([`middleware.go#L711-L736`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/auth/middleware.go#L711-L736)). No oracle on why a key failed. `error.code` is an integer, where the contract's `Error` has a string, so the gateway maps it |
| user key on an admin route | `403` `{"error":{"code":403,"message":"Admin access required","type":"authorization_error"}}` |
| model not on the user's allowlist | `403` `access denied to model: <name>`, type `authorization_error`; `GET /v1/models` then lists only the allowed models (an empty list in the test) |
| quota exceeded | `429` `Request quota exceeded for model whisper-tiny: 3/2 requests in 1h window`, type `quota_exceeded`, `Retry-After: 3600` |
| undecodable upload (2000 random bytes) | `500` whose message **echoes ffmpeg's banner and command output**; the gateway must never pass an upstream error body through (the same conclusion as the spike report for speaches) |

## Requirement matrix

Rows are the requirements of `server/DESIGN-accounts.md`. **met** = does what the row says;
**partial** = part of it, or a different granularity; **missing** = not there.

| # | Requirement | Verdict | Evidence |
|---|---|---|---|
| 1 | AuthN: OIDC login, provider by configuration; Entra and a self-hosted GitLab **at once** | **partial** | One OIDC provider plus GitHub, not two OIDC providers. Sign-in worked against the throwaway provider (discovery, code exchange, RS256 ID-token check). The client secret is env-only ([`run.go#L240-L246`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/cli/run.go#L240-L246)), which breaks the plan's "never env" constraint for it |
| 2 | AuthN: self-issued keys: random, shown once, stored hashed with a visible prefix, revocable, optional expiry, named | **met** | Created through the session: response held the key once; `GET /api/auth/api-keys` returned only `keyPrefix` (`lai-ffe03e90`), name, `expiresAt`, `lastUsed`. The SQLite file held a 64-character hash per key; **0** occurrences of the plaintext in the database and its WAL (control: the key's name, 31). Revoke took effect on the next request (`200` before, `401` after). A key with `expiresAt` 25 s ahead was refused after 25 s. An admin session could neither list nor revoke another user's key (`404`) |
| 3 | AuthZ: who may register, from org / group claims | **missing** | No claim other than `sub`/`email`/`name` is read. Open-registration run: `mallory` (`tid=tenant-OTHER`, no groups) signed in **first** and became **admin**; `alice` (allowed tenant) then signed in as an active `user`. Invite run: `alice` first (admin, bootstrap); `mallory` without a code was refused (`/login?error=invite_required`, `/api/auth/me` `401`); with a single-use code from an admin she was admitted as `user` despite the wrong tenant, issued a key and transcribed (`200`). Replaying the used code was refused (`invalid_invite`). So the nearest substitute is an operator-curated invite list, not a claim gate |
| 4 | AuthZ: allowed models, **per key** | **partial** | Per user, not per key: `PUT /api/auth/admin/users/<id>/models` with `{"enabled":true,"models":["other"]}` made the user's transcription with `whisper-tiny` return `403`. Every key of that user shares it |
| 5 | AuthZ: rate limit (requests/min), **per key** | **partial** | Per user and model: `PUT .../quotas` with `{"model":"whisper-tiny","max_requests":2,"window":"1h"}` returned `429` with `Retry-After`. Windows of `1m` and up exist, so a per-minute limit is possible, but per user, not per key |
| 6 | AuthZ: daily quota in audio seconds | **missing** | Quotas count requests and tokens. A transcription stamps `0` tokens, so a token quota never triggers on it and `GET /api/auth/usage` showed `total_tokens: 0` for every transcription (source: [`transcription.go#L250-L253`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/endpoints/openai/transcription.go#L250-L253)) |
| 7 | AuthZ: roles `user` (own keys, usage) and `admin` (all users, limits, revocation, audit view) | **partial** | `user` fits. `admin` can list users, change roles, delete users, set allowlists and quotas, and read all usage, but cannot see or revoke other users' keys (`404`, above) and there is no audit view. It is also host-level: the same role installs backends and edits settings |
| 8 | Accounting: per key requests, audio seconds, GPU seconds, errors | **partial** | Requests: **met**, per key (`GET /api/auth/admin/usage/sources` listed key `wn-laptop` with 3 requests). Audio seconds: **missing** (`0` tokens, no duration of audio). GPU seconds: `duration` is request wall time in milliseconds (2625, 519, 354 for the three runs), which includes queueing, not decode time alone. Errors: **missing**: the undecodable upload (`500`) and the unknown model (`404`) wrote no row |
| 9 | Accounting: audit events (sign-ins, key issued / revoked / expired, limit changes, admin actions) | **missing** | No audit table: the schema's tables are `users`, `sessions`, `user_api_keys`, `usage_records`, `user_permissions`, `quota_rules` and add-on tables; the probes `/api/auth/admin/audit`, `/api/auth/audit`, `/api/audit`, `/api/auth/admin/events` all returned `404` |
| 10 | Never stored or logged: transcript text, audio, prompts, hotwords, the key | **met** (for what was tested) | One transcription with `prompt=ZZ-SENTINEL-PROMPT` and three more: the database and WAL held **0** matches for the sentinel and for `country`, `fellow`, `Americans` from the transcript (control: `whisper-tiny` 30, `wn-laptop` 31). The container log held 0 matches for the sentinel and the transcript words (control: 7 lines naming the route) and **0** occurrences of the static key, the rotated key and the OIDC client secret (control: 2). The `usage_records.metadata` column was empty for transcriptions. This is a small sample, not a log audit |
| 11 | Architecture: protects the CUDA image too | **missing, by construction** | LocalAI's auth lives inside the LocalAI process. It cannot cover speaches, so for the CUDA image the gateway's key store is needed regardless |

Totals: **met 2** (rows 2 and 10), **partial 5** (rows 1, 4, 5, 7, 8), **missing 4** (rows 3, 6, 9, 11).

## Other findings

- **Registration is open by default, and the first account is admin.** `GET /api/auth/status` on
  a fresh `LOCALAI_AUTH=true` server answered `"registrationMode":"open"`, and the first
  `POST /api/auth/register` returned `"role":"admin"`; a second, unauthenticated registration
  was immediately an active `user` with inference rights. The documentation table says the default
  is `approval`; the CLI default and the measured behaviour are `open`
  ([`run.go#L249`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/cli/run.go#L249)
  against the [docs table](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/docs/content/administration/authentication.md#L420-L426)).
  Turning the account system on without setting a registration mode on a reachable port is an
  open door.
- **With auth off, the management routes are open.** Measured: no credentials, `200` on
  `/api/settings`, `/api/backends`, `/api/models`, `/system`, `/api/traces`. This is why the
  recommendation keeps a static key.
- **A static key is an admin key.** It can read `/api/settings` (including the configured keys) and
  install models and backends. Whoever holds it owns the LocalAI process, so it must be known to
  the gateway only.
- **The docs list `/metrics` as available to every authenticated user; the measured behaviour is
  admin only** (`403` for a user key). No metric carries a key or user label: the series are
  labelled by method and path.
- **Dependencies of the account system**: a SQLite file (WAL mode), a generated HMAC secret in the
  data directory, and, for OIDC, outbound access from the LocalAI container to the identity
  provider. None of that exists in the static-key setup.
- **Docs and source disagree** on three small things (registration default, `/metrics`, the
  `SUBTLE` flag). The measurements above and the source at the tag are the reference for this
  repository's decisions.

## Recommendation for our deployment

1. **Account system off.** Set neither `LOCALAI_AUTH` nor any OIDC or GitHub setting. Build Task 15
   (OIDC sign-in, self-service keys, limits, audit) as planned; its key store covers both images.
2. **Static key on, shared only with the gateway.**
   - One random key, generated by the deployment tooling into a file of mode `0400` that is
     mounted into LocalAI as `api_keys.json` (a JSON list with one entry) and into the gateway as
     a plain file. Never in an environment variable, argv or an image layer (the Global Constraints
     for keys).
   - The gateway sends it as `Authorization: Bearer` on every upstream call, and uses the public
     `/readyz` for readiness.
   - Rotation: write the new file, then reload the gateway. LocalAI picks the file up within
     seconds without a restart (measured); during the overlap the gateway must send the new key
     only after LocalAI has it, so rotate by adding the new key to the list first, then switching
     the gateway, then removing the old one.
   - No `ports:` on the LocalAI service: the Compose project's internal network only. The key is
     the second layer if that is ever undone.
3. **Mapping.** Gateway keys (named, hashed, expiring, `allowed_models`, rate, quota, roles
   `user` and `admin`) are never translated into LocalAI keys. LocalAI sees one caller. Our per-key
   accounting is the gateway's (`usage_daily` and `audit`, Task 13), because LocalAI's accounting
   cannot hold audio seconds, errors or audit events, and its `legacy` bucket would lump every user
   together anyway.

**The trade-off.** The alternative that would limit the blast radius is the account system with a
**user-role** service key for the gateway: a user key cannot read settings or install backends, and
requests would be attributed to it. It costs a bootstrap that is awkward to automate (the first
account is admin and must be registered through the HTTP API with a password, then a second account
and its key created, then registration locked, with OIDC or local sign-in left enabled or the
first step is impossible), an SQLite database and a generated HMAC secret to keep, and a reachable
registration surface; and it protects only the Vulkan image. Against a backend that only the gateway
can reach on an internal network, that cost is not worth the narrower key. If a deployment ever
exposes LocalAI to people directly, that is the point to revisit this, with the claim-gate and
per-key gaps above as the reasons it would still not be enough alone.

The plan's expected recommendation was "LocalAI auth disabled". This evaluation keeps that for the
account system and adds the static key because the unauthenticated management routes were measured
open.

## Reproducing

```bash
CACHE=<cache-dir>   # as in tools/server-spike/README.md, with models and the whisper backend
export SPIKE_CACHE="$CACHE"
# override.auth.yaml: services.localai gets network_mode: host, ports and depends_on reset,
# environment LOCALAI_ADDRESS=127.0.0.1:18003, LOCALAI_BASE_URL, LOCALAI_AUTH=true
# override.oidc.yaml adds LOCALAI_OIDC_ISSUER / _CLIENT_ID / _CLIENT_SECRET and
# LOCALAI_DISABLE_LOCAL_AUTH=true (+ LOCALAI_REGISTRATION_MODE=invite for the invite run)
docker compose -p wn-spike-localai-auth \
  -f tools/server-spike/compose.localai-cpu.yaml -f override.auth.yaml up -d localai
curl -s http://127.0.0.1:18003/api/auth/status
# first account (admin), then a user key; keys and bodies live in mode-600 files
curl -s -c admin.jar -X POST -H 'Content-Type: application/json' --data @register.json \
  http://127.0.0.1:18003/api/auth/register
curl -s -b admin.jar -X POST -H 'Content-Type: application/json' -d '{"name":"k","expiresIn":"30d"}' \
  http://127.0.0.1:18003/api/auth/api-keys          # the key is in the response, once
curl -s -H @key.hdr -F file=@jfk.wav -F model=whisper-tiny http://127.0.0.1:18003/v1/audio/transcriptions
docker compose -p wn-spike-localai-auth \
  -f tools/server-spike/compose.localai-cpu.yaml -f override.auth.yaml down -v
```

The OIDC runs need an identity provider that the container can reach; the test provider described
under "What was measured" is not shipped. Run it on loopback and sign in with
`curl -L -c jar -b jar http://127.0.0.1:18003/api/auth/oidc/login[?invite_code=<code>]`, which
follows the redirects through the provider and back to the callback.
