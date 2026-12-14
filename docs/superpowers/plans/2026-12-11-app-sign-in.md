# App Sign-in and OS Credential Store Implementation Plan (#48)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Each task is one TDD loop at a time: write ONE failing test, run it and see it fail for the expected reason, make it pass, then write the next test. Do not batch several tests before implementing.

**Goal:** From Settings › API, 「登入…」 opens the browser, the person signs in at our account service, and a per-device API key lands in the OS credential store without ever being shown, copied or written in plain text. A manually entered key goes to the same store, and the existing plaintext `.env` key is moved there on first start.

**Design (decided 2026-12-11, read it first):** `docs/superpowers/specs/2026-12-11-app-sign-in-design.md`. Issue #48 (`gh issue view 48 -R iblislin/whisper-nib`). Related: #67 (the 「還沒有自己的伺服器？」 block on the same page; not built here), `server/DESIGN-accounts.md`.

**Architecture:** RFC 8252 loopback redirect + PKCE S256. The gateway advertises the account service on `/health` (`accounts.url`). The account service gains `/app/authorize` → consent page → `/app/authorize/confirm` (one-time code, 60 s) → the app's `http://127.0.0.1:<port>/callback` → `POST /app/token` (code + verifier → key, created only now) and `POST /app/revoke` (Bearer). The app keeps keys in `keyring` (Windows Credential Manager / Secret Service), one entry per server origin, with a 0600 file fallback.

**Tech stack:** server: FastAPI, SQLite (`keys.db`), the existing session signer and fake IdP (`tests/accounts_fake_idp.py`). App: PySide6, httpx, stdlib `http.server`, `keyring` (MIT). Tests: `unittest`.

## Global constraints (every task)

- **Public repository.** No real host names, tenant ids, client ids, home paths or secrets in code, tests, docs or commit messages. Placeholders: `whisper.example.com`, `<tenant-id>`.
- **Never print, log or commit a secret.** That includes a key, a one-time code, `state` and `code_verifier`. A test that needs a value uses a sentinel string and asserts that the sentinel does NOT appear in captured logs, stderr or the audit table.
- New source files start with the two-line Apache-2.0 header (`tests/test_licensing.py`).
- `docs/api/openapi.yaml` changes are additive only; `tests.test_api_compat_gate` stays green.
- File placement follows `.claude/rules/repo-layout.md`.
- Commit messages start with `#48` (repo convention, see `git log`), are GPG-signed, and stage only the files the task names.
- Verification is pasted runner output, not a claim.

**Run commands** (used below as `APP_TEST` and `SRV_TEST`):

```bash
# app side
QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest <modules> -v
# server side
REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest <modules> -v
```

## Task map and parallelism

| Task | Side | Depends on | Can run in parallel with |
|---|---|---|---|
| S1 App-key lifetime settings | server | — | S3, A1, A3 |
| S2 `/health` advertises the account service | server | S1 (same Compose file) | S3, A1, A3 |
| S3 One-time code store | server | — | S1, S2, A1, A3 |
| S4 `/app/authorize`, consent, confirm | server | S3 | A1–A3 |
| S5 `/app/token`, `/app/revoke`, rate limit, audit | server | S1, S4 | A1–A3 |
| A1 `credentials` module | app | — | S1–S5, A3 |
| A2 Move the key out of `.env` | app | A1 | S*, A3 |
| A3 Loopback callback listener | app | — | S*, A1, A2 |
| A4 Sign-in client | app | A1, A3 | S* (it uses a mock transport) |
| A5 Settings › API account panel | app | A2, A4 | P1 |
| A6 Expired or revoked key, expiry reminder | app | A5 | P1 |
| P1 Packaging, licences, MSI keyring smoke | app | A1 | A2–A6, S* |
| X1 End-to-end: app client ↔ real account service | both | S5, A4 | A5, A6, P1 |
| D1 Documentation follow-through | both | all | — |

Two agents working in parallel must not edit the same file. The only shared files are `deploy/compose/compose.accounts.yaml` (S1, S2: run them in sequence) and `tests/test_accounts.py` (only S1 edits it; S3–S5 use new test modules).

---

## Server side

### Task S1: App-key lifetime settings (decision 7)

**Files:** Modify `server/accounts/config.py`, `server/accounts/app.py` (`keys_page`, `parse_expiry`), `deploy/compose/compose.accounts.yaml`, `deploy/compose/.env.example`; Test `tests/test_accounts.py` (`ConfigTest`, `KeysTest`), `tests/test_compose_static.py`.

The rule: `app_key_days` (env `WHISPERNIB_ACCOUNTS_APP_KEY_DAYS`, default 180, must be ≥ 1). `max_key_days` becomes `int | None`, where None means "not set". The web form treats None as 90, exactly as today. The lifetime of an app key is `min(app_key_days, max_key_days)` when `max_key_days` is set and > 0; otherwise it is `app_key_days`. Today Compose always passes `${ACCOUNTS_MAX_KEY_DAYS:-90}`, so the service could never see "not set".

- [ ] Test: with no env, `Settings().max_key_days is None` and the web form still says `Keys last at most 90 days.` and refuses 91.
- [ ] Test: an empty-string env value (`WHISPERNIB_ACCOUNTS_MAX_KEY_DAYS=''`) also gives None. Implement it with a `field_validator(..., mode='before')` that maps `''` to None.
- [ ] Test: `app_key_lifetime_days(settings)`, a new module-level function in `config.py`, returns 180 / 90 / 180 / 30 for (unset) / (`max_key_days=90`) / (`max_key_days=0`) / (`app_key_days=30`, `max_key_days=90`).
- [ ] Test: `app_key_days=0` and negative values are refused at start (`KeyConfigError`).
- [ ] Compose: `WHISPERNIB_ACCOUNTS_MAX_KEY_DAYS: ${ACCOUNTS_MAX_KEY_DAYS:-}` and `WHISPERNIB_ACCOUNTS_APP_KEY_DAYS: ${ACCOUNTS_APP_KEY_DAYS:-180}`. In `.env.example`, comment out the `ACCOUNTS_MAX_KEY_DAYS=90` line (`# ACCOUNTS_MAX_KEY_DAYS=90   # web keys; unset = 90, and app keys are not capped by it`) and add `ACCOUNTS_APP_KEY_DAYS=180`. Update whatever `tests/test_compose_static.py` asserts about these lines.
- [ ] Verify: `SRV_TEST tests.test_accounts` and `APP_TEST tests.test_compose_static`, both green; paste the summary lines.
- [ ] Commit `#48 accounts: app-key lifetime setting, unset MAX_KEY_DAYS distinguishable`.

### Task S2: `/health` advertises the account service (decision 2)

**Files:** Modify `server/gateway/config.py`, `server/gateway/app.py` (`health`), `docs/api/openapi.yaml` (`Health` schema), `deploy/compose/compose.accounts.yaml` (gateway environment); Test `tests/test_gateway_core.py`, the contract suite under `tests/contract/`.

- [ ] Test: without `WHISPERNIB_ACCOUNTS_URL`, `/health` has neither an `accounts` key nor the `accounts` capability (the body is byte-for-byte what it is today).
- [ ] Test: with `WHISPERNIB_ACCOUNTS_URL=https://whisper.example.com`, the body has `"accounts": {"url": "https://whisper.example.com", "app_sign_in": true}` and `accounts` in `capabilities`.
- [ ] Test: the gateway refuses to start when the value is not https or has a path. Copy `accounts/app.py::_public_url_allowed` semantics (http only for a loopback host) by importing the function, not by duplicating it.
- [ ] openapi: an optional `accounts` object (`url`: string, uri; `app_sign_in`: boolean) and `accounts` in the list of known capability values.
- [ ] Compose: the gateway service gets `WHISPERNIB_ACCOUNTS_URL: ${PUBLIC_URL}` in `compose.accounts.yaml` only (without the accounts overlay nothing is advertised).
- [ ] Verify: `SRV_TEST tests.test_gateway_core`; `poetry run python -m unittest discover -s tests/contract -t . -v`; `REQUIRE_OASDIFF=1 python -m unittest tests.test_api_compat_gate -v`. Paste the three summary lines.
- [ ] Commit `#48 gateway: advertise the account service on /health`.

### Task S3: One-time code store

**Files:** Create `server/accounts/app_codes.py`; Test: create `tests/test_accounts_app_codes.py` (same skip-at-class-level pattern as `tests/test_accounts.py`).

API: `AppCodes(db_path, clock)` with `issue(owner, challenge, redirect_uri, device_name) -> code` and `redeem(code, verifier, redirect_uri) -> Grant | Refusal`. A `Grant` carries the owner and device name. A `Refusal` carries a fixed word (`invalid_grant`) plus, on reuse, `reused_key_id`. Then `attach_key(code_hash, key_id)` and `purge()`. Table `app_codes(hash TEXT PRIMARY KEY, challenge, redirect_uri, owner_provider, owner_subject, device_name, created, expires, used INTEGER, key_id INTEGER NULL)`, kept in `keys.db`. Open the database the way `gateway/keys.py::connect` does.

- [ ] Test: issue then redeem with the right verifier returns a Grant. The code is `secrets.token_urlsafe(32)` and only its SHA-256 is stored (assert that the raw code is absent from the database file's bytes).
- [ ] Test: a second redeem is refused, and the refusal names the `key_id` attached after the first redeem (the caller revokes it).
- [ ] Test: redeem at `expires + 1` (injected clock, 60 s TTL) is refused.
- [ ] Test: a wrong verifier is refused, and the code is then burnt (a later correct redeem is refused too). Compare the challenge with `hmac.compare_digest`.
- [ ] Test: a `redirect_uri` that differs in any character from the stored one is refused.
- [ ] Test: two threads redeeming the same code: exactly one Grant. Use a single `UPDATE … SET used=1 WHERE hash=? AND used=0 AND expires>?` and check `rowcount`.
- [ ] Test: `purge()` deletes rows that expired more than a day ago and keeps newer ones.
- [ ] Verify: `SRV_TEST tests.test_accounts_app_codes`.
- [ ] Commit `#48 accounts: one-time code store for app sign-in`.

### Task S4: `/app/authorize`, consent page, confirm

**Files:** Modify `server/accounts/app.py`; Create `server/accounts/templates/app_consent.html`; Test: create `tests/test_accounts_app_sign_in.py` (reuse the `AccountsCase` fixtures by importing them from `tests.test_accounts`; do not copy them).

- [ ] Test (one test per bullet): `redirect_uri` is accepted only as `http://127.0.0.1:<1024-65535>/callback` or `http://[::1]:<port>/callback`. Refused, with 400: `localhost`, `https`, another path, a query string, a fragment, userinfo, port < 1024, `127.0.0.1.nip.io`. Write the check as one pure function `loopback_redirect_ok(uri)` and test it directly as well.
- [ ] Test: `code_challenge_method` other than `S256` → 400; a challenge that is not 43 base64url characters → 400; `state` outside 16–128 characters → 400; a `device_name` that is not printable or longer than `MAX_NAME` → 400.
- [ ] Test: signed out → the response is the provider choice. After the fake IdP sign-in, the callback redirects to `/app/consent`, not `/keys`, because the session cookie holds the `app` transaction. Store it as `session['app']` with `exp`; never put anything of it in a URL.
- [ ] Test: the consent page shows the device name (HTML-escaped) and the port, and has 「允許」 and 「取消」 as POST forms with the CSRF token.
- [ ] Test: a POST to `/app/authorize/confirm` without CSRF → 403. Without an `app` transaction → 400. A transaction older than `LOGIN_TTL_S` → 400.
- [ ] Test: Allow → 303 to `redirect_uri?code=…&state=…` with the original `state`, and the transaction is gone from the cookie. Cancel → 303 with `error=access_denied&state=…`.
- [ ] Test: a gate refusal during the sign-in still ends in 403 and no code is issued.
- [ ] Verify: `SRV_TEST tests.test_accounts_app_sign_in tests.test_accounts` (the existing suite must stay green).
- [ ] Commit `#48 accounts: app authorize and consent`.

### Task S5: `/app/token`, `/app/revoke`, rate limit, audit

**Files:** Modify `server/accounts/app.py`; Test `tests/test_accounts_app_sign_in.py`.

- [ ] Test: a full flow returns JSON `{key, key_id, prefix, expires}`, with `Cache-Control: no-store` and no `Access-Control-Allow-Origin` header. The key's expiry is `app_key_lifetime_days` (S1) from now, and its name is `WhisperNib – <device name>` truncated to `MAX_NAME`. The key works: `store.lookup(key)` returns its record.
- [ ] Test: a reused code → `{"error": "invalid_grant"}`, 400, and the first key is revoked (audit row `app_code_reused`).
- [ ] Test: the error body is the same fixed body for an expired code, a PKCE mismatch, a different `redirect_uri` and a wrong `grant_type`.
- [ ] Test: at redemption the owner is re-checked. The `max_keys_per_user` cap gives `invalid_grant` and no key.
- [ ] Test: `POST /app/revoke` with `Authorization: Bearer <key>` revokes exactly that key → 204. A missing or unknown key → 401. Audit `key_revoked` carries `via=app`.
- [ ] Test: the 11th `/app/token` from one client IP within a minute → 429; the 31st `/app/authorize` → 429. Use the injected clock, and reuse the `first_in_window` shape for the counters.
- [ ] Test (privacy): run the whole flow with `secrets.token_urlsafe` patched to return sentinels. Then assert that no sentinel appears in `caplog`, in any audit row's `detail`, or in any response other than the one `/app/token` reply that carries the key.
- [ ] Verify: `SRV_TEST tests.test_accounts_app_sign_in tests.test_accounts_app_codes tests.test_accounts`.
- [ ] Add the two new modules to the `gateway-unit` job's unittest list in `.github/workflows/server.yml`.
- [ ] Commit `#48 accounts: app token and revoke endpoints`.

---

## App side

### Task A1: `credentials` module

**Files:** Create `src/whisperwriter/credentials.py`; Modify `pyproject.toml` (add `keyring`; run `poetry lock` and commit the lock change); Test: create `tests/test_credentials.py`.

API: `origin(base_url)` (lowercase scheme and host, default port dropped, path dropped); `get(base_url) -> str | None`; `store(base_url, key) -> Backend`; `delete(base_url)`; `backend() -> Backend` (`name` is one of `'windows'`, `'secret_service'`, `'file'`, and `path` is set for the file); `effective_key(base_url, environ) -> (key, source)` (order: a real `OPENAI_API_KEY` in `environ`, then the store, then none). Service name `WhisperNib`, user name `api:<origin>`.

- [ ] Test: `origin('HTTPS://Whisper.Example.com:443/v1/')` is `https://whisper.example.com`; `http://127.0.0.1:8000/v1` keeps its port.
- [ ] Test, with an in-memory fake `keyring` backend (`keyring.set_keyring(Fake())`): store, get and delete round-trip; two origins are kept apart.
- [ ] Test: when the backend is `keyring.backends.fail.Keyring` (or raises `NoKeyringError`), the module uses `<user_data_dir>/credentials.json`. The file is created with `os.open(tmp, O_CREAT|O_EXCL|O_WRONLY, 0o600)` and then `os.replace`, so `stat` shows mode `0600` (POSIX only; skip with a printed reason on Windows). `backend().name == 'file'`.
- [ ] Test: a backend whose `get_password` blocks longer than `KEYRING_TIMEOUT_S` (5 s; patch it to 0.2 s in the test) → the file fallback is used and the call returns within the timeout plus a margin. Every keyring call runs on a daemon thread with `join(timeout)`.
- [ ] Test: `store()` reads the value back and compares SHA-256 digests. A mismatch raises `CredentialWriteError` (nothing is reported as stored).
- [ ] Test: `effective_key` prefers `environ['OPENAI_API_KEY']` when it is non-empty and reports source `'env'`.
- [ ] Test: when the system store becomes available while `credentials.json` holds entries, `adopt_file_entries()` moves them, verifies them, and then deletes the file.
- [ ] Test: the module never logs a value (sentinel key; assert on `assertLogs` output and captured stderr).
- [ ] Verify: `APP_TEST tests.test_credentials`.
- [ ] Commit `#48 app: credentials module over keyring with a 0600 file fallback`.

### Task A2: Move the key out of `.env`

**Files:** Modify `src/whisperwriter/ui/settings_window.py` (drop `load_dotenv()` at import; Apply writes through `credentials.store()`), `src/whisperwriter/transcription.py:686` (`credentials.effective_key(base_url)`), `src/whisperwriter/diagnostics.py` (report the source: `windows` / `secret_service` / `file` / `env`, value redacted as today), `src/whisperwriter/credentials.py` (`migrate_dotenv()`), `src/whisperwriter/main.py` (call `migrate_dotenv()` before the configuration is read), `src/whisperwriter/config_models.py` and `src/whisperwriter/i18n_config_strings.py` (the api_key description), `docs/rewrite-specs/settings_window.md` §8; Test `tests/test_credentials.py`, `tests/rewrite_specs/test_settings_window_spec.py`, `tests/test_diagnostics.py`.

Context: today `set_key('.env', …)` uses a path relative to the cwd. The frozen app `chdir`s to the bundle dir (`app_paths.py:374`), so the MSI's key is in `%LOCALAPPDATA%\Programs\WhisperNib\.env`; in development it is in the repo root. `load_dotenv()` copies it into `os.environ`, which is why the environment override must now read the REAL environment only.

- [ ] Test `migrate_dotenv(candidates, base_url)`: the key in the first `.env` that has one is stored under `origin(base_url)` and its line is removed (`dotenv.unset_key`). Other lines stay. A file left empty is deleted.
- [ ] Test: when the store write fails or the read-back differs, every `.env` is unchanged and the function returns a reason the settings page can show.
- [ ] Test: a leftover `model_options.api.api_key` in the configuration is migrated the same way and then set to None.
- [ ] Test: the candidates are `[bundle_dir/.env]` when frozen and `[repo root/.env]` in development (use `app_paths` with an injected `frozen`).
- [ ] Spec test change (repo rule: a behaviour pinned by `tests/rewrite_specs/` changes together with its spec): replace the `set_key('.env', …)` assertions (`test_settings_window_spec.py:1873-1939`) with assertions on a patched module-level `credentials` seam. The key goes to `credentials.store(base_url, key)`; an emptied field calls `credentials.delete(base_url)`; the ordering test keeps "store before save". Update `docs/rewrite-specs/settings_window.md` §8 and the module docstring to match, and keep `credentials` in the list of test seams.
- [ ] Test: `transcription` takes the key from `credentials.effective_key` (patch it; assert the OpenAI client received it). `os.environ['OPENAI_API_KEY']` set by the test still wins.
- [ ] Verify: `APP_TEST tests.test_credentials tests.rewrite_specs.test_settings_window_spec tests.test_diagnostics tests.test_server_version`, then the whole app suite with `~/venv/whisper-writer/bin/python tools/run_tests_parallel.py`. Paste both summaries.
- [ ] Commit `#48 app: keep API keys in the credential store and migrate .env`.

### Task A3: Loopback callback listener

**Files:** Create `src/whisperwriter/sign_in_loopback.py`; Test: create `tests/test_sign_in_loopback.py`.

API: `Listener(expected_state, timeout_s=300)` with `.redirect_uri` (`http://127.0.0.1:<port>/callback`), `.wait() -> Result` (`code` or `error`; it blocks, so callers run it on a worker thread), and `.cancel()`.

- [ ] Test: it binds `127.0.0.1` with port 0. Assert `server_address[0] == '127.0.0.1'` and that a connection to the machine's non-loopback address on that port is refused (skip when the machine has none).
- [ ] Test: `GET /callback?code=C&state=S` with the right state → `wait()` returns code `C`, the browser gets a small static HTML page (no external resources; 「登入完成，可以關閉這個分頁。」), and the socket is closed afterwards.
- [ ] Test: a wrong `state` → 400 for that request, and the listener **keeps listening**; a later correct request still succeeds. Compare `state` with `hmac.compare_digest`.
- [ ] Test: any path other than `/callback`, or a method other than GET → 404 or 405, and it keeps listening.
- [ ] Test: `error=access_denied&state=S` → `wait()` returns the error.
- [ ] Test: the timeout and `cancel()` both make `wait()` return and free the port.
- [ ] Test (the logging finding): with stderr captured, a callback carrying a sentinel code writes nothing containing the sentinel. `BaseHTTPRequestHandler.log_message` writes the request line, query string included, to stderr, and the frozen app's stderr is `whisperwriter.log`; the handler overrides `log_message` to do nothing. Write this test first and watch it fail against an un-overridden handler.
- [ ] Verify: `APP_TEST tests.test_sign_in_loopback`.
- [ ] Commit `#48 app: loopback listener for the sign-in callback`.

### Task A4: Sign-in client

**Files:** Create `src/whisperwriter/app_sign_in.py`; Modify `src/whisperwriter/server_version.py` (keep the parsed `accounts` object of `/health` beside `capabilities`; expose `accounts(base_url) -> dict | None`); Test: create `tests/test_app_sign_in.py`, extend `tests/test_server_version.py`.

API: `sign_in_url(base_url, device_name) -> Attempt` (holds `state`, `verifier = secrets.token_urlsafe(64)`, the listener and the URL to open); `finish(attempt, http) -> Account` (waits, redeems, stores, then revokes the previous app key of this origin); `sign_out(base_url, revoke_on_server=True, http)`. Account metadata (`key_id`, `prefix`, `expires`, `via='app'`) is kept in the configuration under a non-secret section; the key itself is never in it.

- [ ] Test (server_version): a `/health` body with `accounts` is parsed and cached; a body without it gives None; a malformed `accounts` (not an object, url not a string) gives None and no exception.
- [ ] Test: same origin (decision 1). An `accounts.url` whose origin differs from `origin(base_url)` → `SignInUnavailable('other_origin')`; an http url that is not loopback → `SignInUnavailable('insecure')`.
- [ ] Test: the authorize URL carries `redirect_uri`, `state`, `code_challenge` (S256 of the verifier, checked against `accounts.oidc.pkce_challenge` vectors copied into the test as constants: the app must not import server code), `code_challenge_method=S256` and `device_name`, and nothing else.
- [ ] Test, with `httpx.MockTransport`: `finish` posts `grant_type`, `code`, `code_verifier` and `redirect_uri` to `/app/token`, stores the key through `credentials.store`, and only after that store succeeds posts `/app/revoke` with the OLD key (decision 3). When the store fails, the old key is kept and no revoke is sent.
- [ ] Test: a token error, a non-JSON reply or a reply without `key` raises `SignInFailed` whose text is fixed and never contains the response body.
- [ ] Test: `sign_out(revoke_on_server=True)` posts `/app/revoke` and then deletes the local copy. When offline (transport error), it deletes the local copy and returns `revoked=False`, so the UI can tell the user to revoke on the web page (decision 4).
- [ ] Verify: `APP_TEST tests.test_app_sign_in tests.test_server_version`.
- [ ] Commit `#48 app: sign-in client (PKCE, token redemption, sign-out)`.

### Task A5: Settings › API account panel

**Files:** Create `src/whisperwriter/ui/api_account.py` (the panel); Modify `src/whisperwriter/ui/setting_actions.py` (a new action `api_account`, attached through `ui(action='api_account')` on `Api.api_key` in `config_models.py`; the settings window keeps not naming settings), `translations/` (zh-TW strings); Test: create `tests/test_settings_api_account.py`.

The UI texts and states are in the design's 〈設定 › API 頁的介面草稿〉 section; use those strings as the zh-TW translations of English source strings marked with `QT_TRANSLATE_NOOP`.

- [ ] Test: a server whose `/health` has `accounts` and no key is stored → 「登入…」 and 「手動輸入 API key」 are shown. A server without `accounts` → only the key field.
- [ ] Test: clicking 「登入…」 calls `QDesktopServices.openUrl` (patched) with the attempt URL and switches to the waiting state with 「取消」 and 「複製登入連結」. The sign-in runs on a worker thread; the test asserts the GUI thread is never blocked (`finish` is patched to wait on an Event).
- [ ] Test: success → 「已登入：金鑰 wn_…（WhisperNib – <裝置>），<日期> 到期」 and 「存放在：<後端>」. The key field never shows the key, and there is no "show" control.
- [ ] Test: the 「登出…」 dialog has 「同時在伺服器撤銷這把金鑰（建議）」 checked by default; the offline result shows the "revoke on the web page" hint.
- [ ] Test: `OPENAI_API_KEY` in the real environment → the note 「目前使用環境變數 OPENAI_API_KEY 的值，這頁的金鑰不會生效。」 is visible.
- [ ] Test: file backend → the no-keyring notice with the file path; a failed `.env` migration (A2) → its reason is shown.
- [ ] Test: `other_origin` → the same-origin message, and the manual key field is offered.
- [ ] Verify: `APP_TEST tests.test_settings_api_account tests.test_settings_widgets tests.rewrite_specs.test_settings_window_spec`.
- [ ] Commit `#48 settings: API account panel (sign in, sign out, storage)`.

### Task A6: Expired or revoked key; expiry reminder

**Files:** Modify `src/whisperwriter/transcription.py` (classify a 401 from our server), `src/whisperwriter/ui/api_account.py`, `src/whisperwriter/tray.py`; Test `tests/test_app_sign_in.py`, `tests/test_settings_api_account.py`.

- [ ] Test: a 401 from the server first triggers one fresh `/health` probe. Only when the server answers and the key still gets 401 is the account marked invalid: the panel says 「這把金鑰已失效（被撤銷或已到期），請重新登入。」 and the tray notifies once per invalidation. The browser is never opened automatically.
- [ ] Test: when an app key expires within 7 days (decision 7), the panel shows the date in a warning style and the tray notifies once per day at most. Use an injected clock.
- [ ] Verify: `APP_TEST tests.test_app_sign_in tests.test_settings_api_account`.
- [ ] Commit `#48 app: handle an expired or revoked key`.

### Task P1: Packaging, licences, MSI keyring smoke

**Files:** Modify `packaging/windows/requirements.txt` (hash-pinned `keyring`, `pywin32-ctypes`, `jaraco.classes`, `jaraco.functools`, `jaraco.context`; regenerate it the way its header says), `packaging/windows/whisperwriter.spec` (`copy_metadata('keyring')` and `hiddenimports` for `keyring.backends.Windows`), `packaging/windows/licenses/` and `packaging/windows/notices.py`, `src/whisperwriter/selftest.py`, `packaging/windows/smoke-expect.json`, `packaging/windows/ci.py` (`check_selftest_report`); Test `tests/test_selftest_*.py` as fits, and the licence tests.

Why this task exists: keyring finds its backends through entry-point metadata. When PyInstaller leaves that metadata out, the frozen app falls back to the `fail` backend **without any error**, and our module then quietly uses the 0600 file. Only an assertion on the backend name catches it.

- [ ] Confirm each new wheel's licence from its METADATA (`License-Expression` or the classifier), and paste the lines into the task report. `pywin32-ctypes` was not verified while writing the design.
- [ ] Selftest: the report gains `keyring_backend` (the class name of `keyring.get_keyring()`) and `keyring_roundtrip` (set, get, compare, delete a throwaway entry `WhisperNib-selftest`/`probe`; the value is random and never printed, and the report holds only `true`/`false`).
- [ ] `smoke-expect.json`: `"keyring_backend": "WinVaultKeyring"`, `"keyring_roundtrip": true`. `ci.py` fails the smoke step when either differs. Name the expected and the actual backend class in the failure message.
- [ ] Measure on the first CI run whether the GitHub Windows runner account has a usable Credential Manager. If `keyring_roundtrip` cannot be true there for a runner reason, keep the `keyring_backend` assertion, make the roundtrip expectation `null` with a comment saying why, and report it. Do not drop the backend assertion.
- [ ] Verify: the licence tests and the selftest unit tests locally (`APP_TEST tests.test_licensing tests.test_selftest_resources tests.test_selftest_load_only`), then push the branch only when the maintainer says so and read the `windows-msi` smoke step's output for the two new lines.
- [ ] Commit `#48 packaging: keyring in the MSI, smoke asserts WinVault`.

---

## Both sides

### Task X1: End-to-end, app client against the real account service

**Files:** Create `tests/test_app_sign_in_e2e.py` (gateway-deps skip pattern); Modify `.github/workflows/server.yml` (add it to `gateway-unit`).

- [ ] Test: start the account service in-process with the fake IdP. Drive `app_sign_in.sign_in_url` → follow the redirects with an httpx client acting as the browser (sign in at the fake IdP, POST Allow with the CSRF token from the consent page) → the redirect reaches the real `Listener` on 127.0.0.1 → `finish()` redeems → the key is in a fake keyring backend → the gateway (in-process, same `keys.db`) answers `GET /v1/models` with that key → `sign_out(revoke_on_server=True)` → the gateway answers 401 within its lookup cache (clock advanced past 30 s).
- [ ] Test: with all secrets as sentinels (patched token generators), the combined log capture, the listener's stderr and the audit table contain none of them.
- [ ] Verify: `SRV_TEST tests.test_app_sign_in_e2e`.
- [ ] Commit `#48 test: app sign-in end to end with the fake IdP`.

### Task D1: Documentation follow-through

**Files:** `server/DESIGN-accounts.md` (open question 4 → decided, link to the design; the gate table gains a row: app keys up to `APP_KEY_DAYS`, 180 by default), `docs/superpowers/plans/2026-12-09-server-0.3.0.md:429` (remove the sign-in item from 0.4.0; list #48 under 0.3.0), `deploy/compose/README.md` (`ACCOUNTS_APP_KEY_DAYS`, unset `ACCOUNTS_MAX_KEY_DAYS`, the gateway now receives `PUBLIC_URL`, the 「在 App 登入」 path for users), `server/README.md` (the new endpoints), `CHANGELOG.md`.

- [ ] Search for stale text: `rg -n -i "\.env|OPENAI_API_KEY|sign in to get a key|0\.4\.0" /home/iblis/git/whisper-nib/docs /home/iblis/git/whisper-nib/server /home/iblis/git/whisper-nib/deploy /home/iblis/git/whisper-nib/README.md`. Run a control search for a string known to be present first. Paste both, and fix or justify each remaining hit.
- [ ] Commit `#48 docs: app sign-in and the credential store`.

## Maintainer steps (not for agents)

- [ ] One live sign-in against Entra ID on Windows and on Linux: dictate once, see 「WhisperNib – <device>」 on the keys page, sign out in the app, and see it revoked on the page.
- [ ] Decide when to push `v030-signin` and open the PR.
