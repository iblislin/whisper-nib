# Multi-user operation: accounts, API keys, limits (part of 0.3.0)

Status: draft, 2026-12-05. **Folded into 0.3.0 by the user**: the server is not released without
AAA. Per the prior-art decision in `DESIGN.md`, this is the list of requirements to check
LocalAI's built-in auth (and speaches / a gateway) against — build only what they lack.

Implementation status: the account service (`server/accounts/`, OIDC sign-in, gate on claims,
self-service keys, admin page, audit) and the gateway's key store, limits and accounting are
built and tested against an in-process provider; see `server/README.md`. Not built yet: per-key
limit overrides an admin can set (the gateway's limits are global settings), and the live check
against a real tenant (server plan Task 16).

## Goal

Let a defined group of people use a shared GPU transcription server safely: they sign in with an
existing identity, issue their own API keys, and stay within fair limits — while the operator can
see who uses how much, without ever seeing what anyone said.

## Production knobs (configuration, not code)

| Knob | Scope | Purpose |
|---|---|---|
| `max_concurrent_decodes` | per GPU | one decode per GPU today; configurable for larger cards |
| `queue_max`, `queue_timeout_s` | server | bounded queue; 503 + `Retry-After` when full or timed out |
| `rate_limit` (requests/min) | per key | burst protection |
| `quota_audio_seconds_per_day` | per key | fair share of GPU time |
| `max_upload_bytes`, `max_audio_seconds` | server | reject oversized input early |
| `request_timeout_s` | server | bound a stuck decode |
| `allowed_models` | per key | e.g. restrict large models |
| `/metrics` | server | Prometheus: queue depth, decode time, GPU utilisation, 4xx/5xx |
| graceful drain | server | on shutdown finish running decodes, refuse new ones |

## AAA

**Authentication.** Standard **OIDC** login in a web page; the identity provider is configuration.
- GitHub is not an OIDC provider for user sign-in (its OIDC tokens are for Actions); GitHub
  login is OAuth2. Use **Dex** in front to present GitHub as OIDC — Dex can also restrict sign-in
  to members of a GitHub organization.
- Other providers by configuration only: Microsoft Entra ID, Google, Keycloak.
- After sign-in a user issues **API keys** for WhisperNib: random, shown once, stored only as
  a hash (with a short visible prefix for identification), revocable, optional expiry, named.

**Authorization.**
- Who may register: an allow-list of organizations / groups / email domains from the OIDC claims.
- Per key: allowed models, rate limit, daily quota (defaults per group; admin may override).
- Roles: `user` (own keys and usage), `admin` (all users, limits, revocation, audit view).

**Accounting.** Worth doing because the GPU is shared; light, no billing.
- Usage per key per day, and server-wide per day, model and device (#46): requests, successes,
  failures by class (refused, over limit, busy, upstream, invalid), audio seconds, processing
  seconds (≈ GPU/CPU time with one decode at a time), queue wait seconds and output tokens
  (estimated) — the basis for quotas and fair share, shown on the admin page (server summary,
  ranking, daily chart) and, for their own keys, to each user. Counts and durations only.
- Audit log: sign-ins, key issued / revoked / expired, limit changes, admin actions.
- **Never** stored or logged: transcript text, audio, prompts, hotwords, the key itself.

## Architecture

People sign in to the account service once; WhisperNib only ever presents an API key to the
transcription server, which checks it and records usage.

```mermaid
%%{init: {"flowchart": {"defaultRenderer": "elk", "curve": "linear", "padding": 4, "diagramPadding": 4}, "themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    U["User<br/>browser"] -->|"sign in (OIDC)"| A["Account service<br/>login · key issuance · limits · usage UI"]
    A -->|"redirect / ID token"| IDP["Identity provider<br/>Entra ID · self-hosted GitLab"]
    A -->|"issue key (shown once)"| U
    A -->|"read / write"| DB[("SQLite<br/>users · key hashes · limits · usage · audit")]
    WW["WhisperNib"] -->|"API key + audio"| T["Transcription server<br/>(0.3.0)"]
    T -->|"key check (cached)"| DB
    T -. "usage record (after decode)" .-> DB

    classDef boundary stroke:#2185D0,stroke-width:2px
    class IDP boundary
```

Dotted edge: written asynchronously after the response, so accounting never delays a
transcription. Blue outline: the external identity provider (not ours).

- The transcription server stays minimal: validate the key (cached lookup), enforce limits, record
  usage. No web login, no user tables of its own.
- The account service is a small separate app (FastAPI + SQLite), so the GPU process carries as
  little security surface as possible.
- TLS terminates at a reverse proxy; both services bind to localhost or a private network.

## What the sign-in gate does and does not guarantee

**With the re-check** (`recheck: true` for the provider, #29, off by default) the gate is evaluated
again every hour with a refresh token, and losing it stops the owner's keys and ends their
sessions. The principle: access stops equally fast in every case, but keys are **revoked** only on
proof (the claim is there and does not satisfy the gate the owner last passed). A refused token, a
missing claim or a changed gate **suspends** them, and only a passed gate or an administrator lifts
that, not switching the re-check off. The windows are then about one hour, or 72 hours when the provider cannot be asked; the
table of answers, the bounds, the threat notes and what still needs a live test are in
[`docs/research/accounts-refresh-recheck.md`](../docs/research/accounts-refresh-recheck.md).

**Without it** the gate (tenant, group, ...) is evaluated **once, when a person signs in**. Nothing
re-asks the identity provider afterwards, so removing someone from the gated group does not by itself
end their access. The windows that remain, from the moment of removal:

| What they still hold | For how long | How to close it sooner |
|---|---|---|
| a signed-in browser session | up to `SESSION_HOURS` (8 h by default); it can issue and revoke keys but has no other power | none needed beyond waiting; sessions are stateless cookies. `revoke --owner` (next row) ends them at once |
| web keys they already issued | up to the limit (`MAX_KEY_DAYS`, else what an administrator set on `/admin`, else 365 days) and the rest of the last day; a key without an end, which exists only where `MAX_KEY_DAYS=0` or an administrator allows it, until it is revoked (#342) | `python -m gateway.keyctl revoke --owner PROVIDER:SUBJECT` revokes every active key of that account, audited per key; the gateway honours it within its 30 s lookup cache |
| app keys they already obtained by signing in from the app (#48) | up to `APP_KEY_DAYS` (180 days by default); an explicit, smaller `MAX_KEY_DAYS` wins, and `MAX_KEY_DAYS=0` does not lift it | the same `revoke --owner` command |
| a new key | none: signing in again re-evaluates the gate, and they are refused | n/a |

So the worst case for an ordinary removal is a year of web-key use (180 days of app-key use,
by default) plus 8 hours of session, and no bound at all where keys without an end are allowed, unless the
operator runs the `revoke --owner` command, which makes it about 30 seconds for keys and ends the
sessions and unredeemed app sign-in codes at once. Choosing a shorter `MAX_KEY_DAYS` (which also caps app
keys) or `APP_KEY_DAYS` trades that window against how often people have to re-issue or sign in
again; the app reminds the person 7 days before an app key ends. Whoever allows long keys or keys
without an end should switch the re-check on.

## Open questions

1. ~~Who are the users?~~ **Decided 2026-12-05:** first provider **Microsoft Entra ID** (the
   operator's tenant): standard OIDC; gate on the tenant id (`tid`) and, for finer control, group
   claims. Second provider for other users: a **self-hosted GitLab**, which is a
   native OIDC provider — gate on its `groups_direct` claim. Both are native OIDC, so **Dex is
   not needed**; it would only come back if GitHub sign-in is ever wanted. Multiple providers at
   once, one account per (provider, subject).
2. Quotas: fixed per group, or requested and approved by an admin?
3. Retention of usage and audit records (proposal: usage 13 months aggregated daily, audit 2
   years).
4. ~~Is a WhisperNib-side "sign in to get a key" flow wanted, or is copying a key from the web
   page enough?~~ **Decided 2026-12-11, in 0.3.0 (#48):** the app signs in through the browser
   (loopback redirect + PKCE, a consent page, a one-time code, `POST /app/token`) and keeps the
   key in the operating system's credential store; copying a key from the web page stays as the
   fallback for servers that do not advertise `accounts` on `/health` and for other hosts. The
   design is `docs/superpowers/specs/2026-12-11-app-sign-in-design.md`; the endpoints are in
   `server/README.md`.
