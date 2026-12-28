# WhisperNib API server

The self-hosted, OpenAI-compatible transcription server that WhisperNib's API mode talks to. It is
a gateway in front of a decoding backend. Install it with the Compose project in
[`deploy/compose/`](../deploy/compose/README.md); its design is in [`DESIGN.md`](DESIGN.md).

| Folder or file | Role |
|---|---|
| `gateway/` | the API: keys, limits, `/health`, server-side post-processing |
| `keyauth.py` | loads the static key file (fail closed) and checks a key in constant time |
| `accounts/` | the optional web app where people sign in and issue their own keys |
| `skill/` | the agent skill that sets a server up |

## If you still run the first server

The first server (`server.py`, started by `serve.sh`, image `whisper-server:cuda12.4`) is deleted.
Nobody updates its packages. Move to the Compose project.

1. Install the Compose project with [its guide](../deploy/compose/README.md). Set these in `.env`:
   - `GPU_ID`: the first server used GPU 1 by default, the guide's example is 0.
   - `MODEL_ID` and `MODEL_REVISION`: the model you ran. The example is a small test model.
     `serve.sh` used `deepdml/faster-whisper-large-v3-turbo-ct2` unless you named another one.
   - `PORT`: another port than the first server's, while both run. Both start at 18180.
2. Make a first key with `keyctl` (step 5 of the guide). The Compose gateway needs a key store.
3. Test the new server with a real recording. Stop the first one only then
   (`docker rm -f whisper-server-srv`).

**Your old keys stay usable.** The gateway still reads a key file with one key per line. The
Compose project does not mount one by itself. In `deploy/compose/`, copy the file, so that the
gateway (UID 10001) can read it in your private `secrets/` folder:

```bash
install -m 0644 ~/whisper-server/.api_key secrets/client-keys
```

Put this in `compose.local.yaml`, and add `-f compose.local.yaml` to `$FILES`:

```yaml
services:
  gateway:
    volumes:
      - ./secrets/client-keys:/run/secrets/whisper-api-keys:ro
```

A key from this file has no end date and no model limit. A file that the gateway cannot read stops
it at start.

**What changes for the program's settings:**

- **API address:** `http://<host>:<PORT>/v1`. The program stores a key for each address, so enter
  the key again when the address changes.
- **Model:** keep `whisper-1`, which means the server's default model. The first server ignored the
  name. The gateway refuses a name that it does not serve.
- **Two settings have no effect with the CUDA backend:** "condition on previous text" and the
  temperature steps for a retry. The hotwords and the voice activity filter work as before.

**An old GPU host.** The first image copied the host's NVIDIA driver libraries (`nvlibs/`) for a
very old `nvidia-container-cli`. The released images do not. Whether your host needs them is not
tested: keep the first server until the new one has used the GPU
([The GPU is not used](../deploy/compose/README.md#the-gpu-is-not-used)).

## Keys and limits

**Authentication.** The gateway takes keys from a key store, a key file (`WHISPERNIB_KEY_FILE`, one
key per line) or both. With neither it refuses to start, unless `ALLOW_NO_AUTH=1` is set. Then it
runs without authentication and logs a warning at start-up.

**Gateway API keys (0.3.0).** The gateway (`gateway/`) also reads a SQLite key store
(`WHISPERNIB_KEY_DB`) next to, or instead of, the key file. A key is `wn_` plus 43 random
characters; the store keeps only its SHA-256 hash and an 8-character visible prefix, so a key is
shown once, when it is created:

```
python -m gateway.keyctl --db keys.db issue --owner github:12345 --name laptop \
    --expires-days 90 --models whisper-tiny > key.txt   # key on stdout, a notice on stderr
python -m gateway.keyctl --db keys.db list              # ids and prefixes, never keys
python -m gateway.keyctl --db keys.db revoke 3
```

A revocation reaches a running gateway within 30 seconds (its lookup cache); an expiry is checked
on every request. A key limited with `--models` gets `403` for any other model, and must name a
model unless the gateway has a default one. The database is created with mode `0600`.

**What a key can use (0.4.0, #181).** `GET /v1/capabilities` answers the server's version and the
transcription models of the key that asks. It needs a key, because it names models. It is also where a
later version announces a live preview over a WebSocket; no version has one yet
([`docs/server-streaming-preview.md`](../docs/server-streaming-preview.md)).

**Gateway limits (0.3.0).** Settings are environment variables with the prefix `WHISPERNIB_`:

| Setting | Default | Effect |
|---|---|---|
| `MAX_CONCURRENT` | `1` | decodes running at once (one per GPU) |
| `QUEUE_MAX` | `8` | requests allowed to wait for a slot; the next one gets `503` + `Retry-After` at once |
| `QUEUE_TIMEOUT_S` | `60` | longest a request waits for a slot; then `503` + `Retry-After` |
| `MAX_UPLOAD_BYTES` | 25 MiB | upload cap; a body past it (plus 1 MiB for the other form parts) is cut off while it streams in, `413` |
| `RATE_LIMIT_PER_MINUTE` | `0` (off) | per key: a burst of this many requests, refilled evenly over the minute; then `429` + `Retry-After` |
| `DAILY_AUDIO_SECONDS` | `0` (off) | per key: audio seconds per UTC day; then `429` + `Retry-After` until 00:00 UTC |

**When a client hangs up (#357).** A request that waits leaves the queue at once and is never
decoded. For a request that is being decoded, it depends on the backend:

| Backend | What it does | When the place is free |
|---|---|---|
| speaches (CUDA image) | decodes to the end, whoever listens | at that end: a place that was free earlier would let two decodes run where one is allowed |
| LocalAI (Vulkan image) | stops after the current run of the encoder or the current token | at once. LocalAI takes one request at a time for a model, so the next one waits there for the rest; a request for another model may overlap with it for that moment |

Both were read in the sources of the pinned versions (v0.8.3, v5.2.0); LocalAI's stop was not
measured. A reverse proxy in front must close its own connection to the gateway when its client
goes, or the gateway cannot know.

The same reading says what a timeout means: after `REQUEST_TIMEOUT_S` (5 minutes) the place is free,
but speaches goes on with the old recording, and a second decode can run beside it. Nothing tells the
gateway when that one ends (#370).

**A reverse proxy must wait as long as the gateway (#357).** The app waits up to 5 minutes for a
server that answers `/health`, but a request sends no byte while it waits or is decoded, and nginx
ends it after 60 s (504): set nginx's
[`proxy_read_timeout`](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_read_timeout)
to `420s` (`QUEUE_TIMEOUT_S` + `REQUEST_TIMEOUT_S` + 60, as `PROXY_TIMEOUT_S` does for Traefik in
`deploy/compose`).

`/health` is never limited. The rate limit and the quota are counted in memory per gateway process
(a restart resets them) and per key id; every key of the static key file shares one bucket, as does
a server run with `ALLOW_NO_AUTH=1`. The quota never trusts a header. An upload costs its size over
32000 bytes a second (the app's 16 kHz 16-bit mono) or, for a WAV with a plain, plausible format
(8-192 kHz, 1-8 channels, 8/16/24/32-bit PCM or 32-bit float, one `fmt ` chunk; for
`WAVE_FORMAT_EXTENSIBLE` a well-formed header with a PCM or float SubFormat), the longer of that
and the duration the format gives for every byte after the `data` header, whatever the header's
own byte rate or data size claim. So no header makes audio cheaper than its size implies, a denser
format (stereo, 44.1 kHz, 24-bit) costs more than it lasts, and a compressed non-WAV upload counts
for less than it lasts (an MP3 at 128 kbit/s at half). A request is
refunded only when the work provably never reached the decoder: the queue refused it, its
client hung up while it waited, or the upstream failed in a way that shows nothing started (connection
never made, the gateway's key, the model or the upload size refused). A timeout, a dropped
connection, a 5xx or a malformed reply stays charged, because the decode may have finished.

**Gateway accounting (0.3.0, per-user and server-wide totals #46).** Every transcription request
adds one increment to `usage_daily` (one row per key per UTC day) and to `usage_server_daily`
(one row per UTC day, model and device). The counters: `requests`; `successes`; the failures by
class, `refused` (401 bad key, 403 model not allowed), `limited` (429 rate or daily quota), `busy`
(503 queue full or timed out, or the client hung up before its text was ready: status 499 in the
log, with `audio_s` only when the recording was decoded to the end), `upstream` (the backend failed or rejected the request) and
`invalid` (a malformed request), so requests = successes + the five classes; `audio_s` (only
audio that was decoded); `decode_s`, the **processing time**: from forwarding the audio to the
backend until its result returned, which with `max_concurrent=1` approximates the GPU (or CPU)
time the request occupied; `queue_s`, the wait for a decode slot; `tokens`, the output tokens,
**estimated** from the text (the backend answers plain text and the gateway has no tokenizer:
1.12 tokens per Han character, 4.7 letters per token of English, measured with the model's own
tokenizer). `errors` (statuses of 400 and above) is kept from before. The model is the one that
decoded (a request that never reached the decoder has none) and the device is the operator's
`WHISPERNIB_BACKEND_DEVICE` (`cuda`, `cpu`, `vulkan`; the Compose overlays set it; `unknown`
otherwise): the gateway cannot see the backend's own device. A request with no key (a refused 401,
the static key file, an open server) is booked in the server-wide table only. A database made
before #46 is migrated when opened: the columns are added, `successes` is backfilled as
requests - errors (the failure classes of old rows were never recorded and stay 0) and the
server-wide table is seeded from the key rows once, without model or device. The write happens
after the response is sent, so a slow database never slows a transcription; a write that fails is
logged by exception class and lost. The tables live in the key database, or in
`WHISPERNIB_ACCOUNTING_DB` (created `0600`). Counts and durations only: never text, audio, a
prompt, a hotword or a key. These tables are the durable record; the in-memory
quota above is what enforces the limit and still resets on restart. An `audit` table (`sign_in`,
`key_issued`, `key_revoked`, `key_expired`, `limit_changed`, `admin_action`, `app_code_issued`,
`app_code_reused`; a table made before the last two existed is rebuilt when opened, rows and ids
kept) is written by the
account service and by `keyctl` (`key_issued` / `key_revoked`, actor `keyctl`, target `key:<id>`,
detail the visible prefix; into the key database, or `--accounting-db` /
`WHISPERNIB_ACCOUNTING_DB`); its detail keys are an allow-list and a value that looks like a whole
API key is refused. Neither table ever holds transcript text, audio, prompts, hotwords,
post-processing rules or a key.

**Account service (0.3.0).** `accounts/` is a small separate web app (not part of the gateway's
process or image) where people sign in with an existing identity and manage their own keys:
OpenID Connect authorization-code flow with PKCE, `state` and `nonce`, ID tokens verified (RS256,
the provider's JWKS, issuer, audience, expiry) and then gated on their claims. An account is
(provider id, `sub`); several providers can be configured at once. A signed-in user lists, issues
and revokes their own keys; the full key appears in the one response that creates it and never
again (the database keeps its hash and the visible prefix). An admin (named with
`python -m accounts.bootstrap_admin`; there is no default admin) also sees every key, per-key
usage and the recent audit events, can revoke any key and set how long new keys may last, and sees the server's usage: a summary
for today, 7 and 30 days, a daily chart (a server-rendered SVG, no script), the users ranked by
processing time over 30 days and the models and devices. A user sees their own totals (all their
keys, revoked ones included) on the keys page. The session cookie is `Secure`,
`HttpOnly`, `SameSite=Lax`; every POST needs the session's CSRF token; TLS terminates at a reverse
proxy in front of it. Its pages are Fomantic-UI 2.9.4 markup styled by CSS, fonts and icons the
service serves itself (`accounts/static/`, nothing from a CDN, no JavaScript, a Content
Security Policy that allows only its own styles, fonts and images), with a light left menu like
the desktop app's. Run it with `PYTHONPATH=src:server python -m accounts.app` in a venv from
`requirements.txt` plus `requirements-accounts.txt` (joserfc, PyYAML, Babel: kept out of the
gateway's lock).

The pages are in Traditional Chinese (Taiwan) and English (#39): the language switch in the menu
(remembered in the `__Host-wn_lang` cookie), else the browser's `Accept-Language`, else English.
The app's JSON endpoints, the logs and the audit log stay English. The source strings are English;
the zh_TW catalogue is `accounts/locale/zh_TW/LC_MESSAGES/accounts.po` with its compiled
`accounts.mo`. After changing a string run `python tools/update_accounts_translations.py`, fill the
new `msgstr`, run it again and commit both files (`tests/test_accounts_i18n.py` fails otherwise).
Below 768 px every table is stacked, each value beside its column's name.

| Setting (`WHISPERNIB_ACCOUNTS_` prefix) | Default | Meaning |
|---|---|---|
| `PUBLIC_URL` | required | `https://` address people reach it at, no path; the redirect URI is `<PUBLIC_URL>/callback/<provider id>`. Loopback exception for a local sign-in test: `http://localhost[:port]`, `http://127.0.0.1[:port]` or `http://[::1][:port]` is accepted (any other `http://` address is refused). The session cookie stays `Secure` on it too: browsers treat `http://localhost` as a secure context and accept `Secure` and `__Host-` cookies there, so nothing downgrades it |
| `PROVIDERS_FILE` | `/etc/whispernib/accounts-providers.yaml` | the provider list (below) |
| `KEY_DB` | required | the key database shared with the gateway (created if absent) |
| `ACCOUNTING_DB` | the key database | where audit events go |
| `SESSION_SECRET_FILE` | unset | file holding the cookie-signing secret (32 bytes or more); unset means a random one per process, so a restart signs everybody out |
| `SESSION_HOURS`, `MAX_KEYS_PER_USER`, `MAX_KEY_DAYS` | `8`, `20`, unset (web page: 365) | session length, most active keys per person (counted and inserted in one transaction), how many days ahead the last day of a key made on the web page may be (see "The end of a key"); `0` allows keys that never expire. Unset (or empty) is not the same as writing `365`: only while it is unset can an administrator change the limit on `/admin`, and only an explicitly set, non-zero value also caps the app keys below |
| `TRUSTED_PROXIES` | empty | proxies (host names or addresses, comma-separated, no `*`) whose `X-Forwarded-For` the per-client rate limit of the app endpoints believes; see below |
| `APP_KEY_DAYS` | `180` | lifetime of a key the app obtains through its browser sign-in (at least 1); the smaller of this and an explicit non-zero `MAX_KEY_DAYS` applies, and `MAX_KEY_DAYS=0` leaves it at this value |
| `TOKEN_KEY_FILE` | unset | file with the key(s) that encrypt the stored refresh tokens, one per line, newest first, each made with `openssl rand -base64 32`; required when a provider has `recheck: true` |
| `RECHECK_INTERVAL_MINUTES`, `RECHECK_GRACE_HOURS`, `RECHECK_FIRST_SIGN_IN_DAYS` | `60`, `72`, `14` | the re-check (below): the longest time between two checks of a person (1 to 1440); how long access lasts after the last good check when the provider cannot be asked (at least two intervals); how long people who already hold keys have to sign in once after it was switched on |
| `HOST`, `PORT` | `127.0.0.1`, `8002` | bind address |

**The end of a key** (#342, `accounts/key_ends.py`). On the web page a person chooses 30 days, 90
days, 1 year or a date in the browser's calendar. The key works until the end of that day in the time
zone chosen in the form (remembered in the `__Host-wn_zone` cookie). The limit counts days: with 90,
the last day may be the 90th day after today, so a key can live for 90 days and the rest of its last
day.

| `MAX_KEY_DAYS` | Longest lifetime | Keys without an end | On `/admin` |
|---|---|---|---|
| unset | what an administrator set, else 365 days | when an administrator allows them (off at first) | can be changed |
| a number of days | that number, at most 3650 | no | shown, cannot be changed |
| `0` | 3650 days for a date | yes | shown, cannot be changed |

The administrators' setting is a row in the key database (table `account_key_policy`, made when the
service starts). A change is written to the audit log (`limit_changed`, with the old and the new
value). It counts for keys made from then on: a key that exists keeps its end, also a key without
one. To end those, revoke them. The setting does not touch app keys (`APP_KEY_DAYS`). The re-check
below suspends and revokes a key without an end like any other.

**The end of a key in a calendar** (#342, `accounts/key_calendar.py`). "Add to calendar" beside a key
downloads an iCalendar file (`GET /keys/<id>/calendar?zone=<zone>`, the owner only). No mail is sent.
The zone is the one the page shows its dates in, and the file names it. The file has
all-day events 30 and 14 days before the last day and on it, each with an alarm at 9 o'clock the day
before. They are separate events because Outlook takes only the first alarm of one. A reminder whose
day is past is left out. The file holds the key's name, its last day and the service's address, never
the key, its prefix or its owner. The events do not follow the key: after a renewal or a revocation
the person deletes them. The app's own notice comes later, 7 days before the end, and only for a key
the app got by signing in.

The provider list is a mounted YAML list; a provider without a `gate` is refused at start-up, and
the client secret is a file, never a value:

```yaml
- id: entra                   # [a-z0-9_-], appears in URLs
  issuer_url: https://<issuer-host>/<tenant-id>/v2.0
  client_id: <client-id>
  client_secret_file: /run/secrets/entra-client-secret
  gate:                        # every entry must hold
    - {claim: tid, equals: <tenant-id>}
    - {claim: groups, contains_any: [<group-object-id>]}     # optional
  recheck: true                # optional (#29), default false: see "The re-check"
- id: gitlab
  issuer_url: https://<gitlab-host>
  client_id: <client-id>
  client_secret_file: /run/secrets/gitlab-client-secret
  gate: {claim: groups_direct, contains_any: [<group-path>]}
```

A gate that cannot be evaluated denies: a missing claim, or a `groups` claim that the provider
replaced with an overage pointer (Entra does that for users in very many groups), is "not a
member". Sessions are stateless cookies, so signing out clears the browser's cookie but a copy of
the cookie stays valid until it expires (`SESSION_HOURS`); a revoked key, by contrast, stops
working at the gateway within 30 seconds. Without the re-check the gate is checked only at sign-in:
to cut off someone who has left the group, run `python -m gateway.keyctl revoke --owner
PROVIDER:SUBJECT` (every active key, one audit row each; it also ends their web sessions and voids
their unredeemed app sign-in codes); otherwise their keys live out their expiry
("The end of a key", or `APP_KEY_DAYS` for a key the app obtained). A key without an end then works
until somebody revokes it.

**Never give a provider `id` to another sign-in service.** Keys, admin rights and suspensions belong
to the pair (`id`, `sub`), and another service's `sub` values are other people, or the same values
for other people. Give a new service a new `id`. The key database remembers the `issuer_url` of each
`id` (from the first start with this check that went well) and the account service refuses to start
when it differs. It cannot know the address of an `id` that you removed before that first start.
If the same service only moved to a new address, with the same ids, add
`previous_issuer_url: <the old issuer_url>` to the provider and start it.

**The re-check** (#29; evidence, bounds, attack side and a live test script in
[`docs/research/accounts-refresh-recheck.md`](../docs/research/accounts-refresh-recheck.md)). Tried
with Microsoft Entra ID on 2026-12-25 (steps 1 to 4 of the script), not with GitLab. With `recheck: true` the service also asks for
`offline_access` (where the provider lists that scope), keeps the refresh token encrypted, and uses
it once an hour to get a new ID token. Proof that the gate is lost (its claim is there and does not
fit, under the gate the person last passed): every key of the owner is revoked (audit: `key_revoked`
per key and `access_ended`, actor `recheck`, detail `reason`) and their web sessions end, about an
hour after the removal at the latest. A sign of it that is no proof (the provider refuses the token,
the claim is missing, the gate was changed): the keys are **suspended** just as fast. Provider not
reachable, our client secret expired, too many groups, or the person must sign in again: nothing
happens for 72 hours after the last good check, then the owner's keys are suspended too. A later good
check, a sign-in that passes the gate, or an administrator (`python -m gateway.keyctl resume --owner
PROVIDER:SUBJECT [--days N]`) lifts a suspension (`access_suspended`, `access_resumed`). The gateway enforces
that time itself, so access also ends when the account service is not running. Signing out ends all
web sessions of the person. To switch it off, remove `recheck: true` and **start the service once**:
that lifts the time limits, except for those who are suspended then (they may have left): they sign
in first.

**The app's browser sign-in** (#48; design in `docs/superpowers/specs/2026-12-11-app-sign-in-design.md`).
The desktop app opens `GET /app/authorize` in the browser with its `redirect_uri`
(`http://127.0.0.1:<port>/callback` or `http://[::1]:<port>/callback`, a port from 1024 up, nothing
else is accepted), `state` (16 to 128 printable characters), `code_challenge` (S256 of its PKCE
verifier; `plain` is refused) and `device_name`. The request is kept in the signed session cookie,
never in a URL; the person signs in (the gate applies as always), lands on a consent page that names
the device and can rename the key, and presses Allow. Only then does the browser go back to the app
with a one-time code (60 seconds, stored as its SHA-256) and the `state`; Cancel goes back with
`error=access_denied`. The app redeems the code with `POST /app/token` (`grant_type`, `code`,
`code_verifier`, `redirect_uri`, as a form): the key is created at that moment and appears only in
that one HTTPS reply (`{key, key_id, prefix, expires}`, `Cache-Control: no-store`). Every refusal
(a wrong verifier, an expired or already used code, another `redirect_uri`, a key limit) is the same
`400 {"error": "invalid_grant"}`; presenting a code a second time also revokes the key its first
redemption made. `POST /app/revoke` with `Authorization: Bearer <key>` revokes exactly that key
(204; 401 for a key that is not valid). None of these answers carries CORS headers, so a web page
cannot read them. Rates, per client address and minute: 10 for `/app/token`, 30 for
`/app/authorize` (429 beyond, with `Retry-After`). Behind a reverse proxy the peer address is the
proxy's, so `TRUSTED_PROXIES` (comma-separated host names or addresses, never `*`; Compose sets the
`traefik` service) names the proxies whose `X-Forwarded-For` is believed: the rightmost entry that
is not a proxy is the client. A host name is looked up again every 30 seconds, so a recreated
proxy container is still recognised; a failed lookup keeps the last good answer, and with no
setting nobody is trusted (uvicorn's own forwarded-header handling is off). A second
`/app/authorize` in the same browser replaces a pending request, but the consent form carries the
id of the request it shows and `/app/authorize/confirm` refuses another one, so a page that was
already open cannot approve the replacement; the new page says it replaced an earlier request. The audit
log records `app_code_issued` (device, port), `key_issued` and `key_revoked` with `via: app`, and
`app_code_reused` (the key that was revoked); never a key or a code. The gateway side is in
`/health`: with `WHISPERNIB_ACCOUNTS_URL` set it adds `accounts: {url, app_sign_in}` so the app
knows where to sign in.

`python -m accounts.app` turns uvicorn's access log off, because the callback's query string
carries the authorization code and state. Repeated refused sign-ins are audited once per person
(once per provider for unverifiable tokens) per ten minutes, and the admin page shows the newest
50 audit events and the newest 200 keys. Not in this version: per-key limits an admin can set (the
gateway's limits are global settings today).

Licence: written for this fork — Copyright 2026 Iblis Lin, Apache-2.0. It is a separate program
that talks to WhisperNib over HTTP, so the app's licence (Apache-2.0 from 0.2.0-rc.8, GPL-3.0
before) does not extend to it.
