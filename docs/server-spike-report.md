# Server spike report (#18)

Do the candidate upstream servers keep `docs/api/openapi.yaml`, and what must the 0.3.0 gateway
map for each? The CPU arm (server plan Task 7) answers the contract question with tiny models on
CPU; the GPU arm and the backend decision (Task 9) follow in their own sections.

## CPU arm

Run on 2026-12-09 with the harness in `tools/server-spike/` (how to reproduce: its README). No
GPU; each container limited to 8 CPUs and 4 GB; ports on `127.0.0.1` only; one static key per
upstream, set through the upstream's own key setting.

| | speaches | LocalAI |
|---|---|---|
| Version | v0.8.3 (tag commit [`c78b77d5`](https://github.com/speaches-ai/speaches/tree/c78b77d5ce56f8c1042f6bc11209697cca2b2445)) | v5.2.0 (tag commit [`238b1cbd`](https://github.com/mudler/LocalAI/tree/238b1cbdb5d3c60cb33e62f3afef347c520a6921)) |
| Image | `ghcr.io/speaches-ai/speaches@sha256:21e3df06d842fb7802ab470dd77c25f0e8c0d22950e8d8c6ae886e851af53ef8` (tag `0.8.3-cpu`, 2.1 GB) | `docker.io/localai/localai@sha256:a1d7e168f81f4da1ebaf065933c862b0a4377a16cfa5c3e8642c46cafea28a2c` (0.9 GB) + backend `quay.io/go-skynet/local-ai-backends@sha256:2fbed6975b56abba258afc1b7dfd54502699f1ca60f8b9a5bfe06e626c40a241` (tag `v5.2.0-cpu-whisper`, 36 MB installed) |
| Decoder | faster-whisper (CTranslate2), int8 | whisper.cpp at [`19788774`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/backend/go/whisper/Makefile#L11) |
| Model | `Systran/faster-whisper-tiny` (MIT) | `ggml-tiny.bin` (MIT) |
| Key setting | env `API_KEY` (one key) | `api_keys.json` in the config dir (a list of keys) |

The image's speaches sources were compared file by file with the tag (`routers/stt.py`,
`config.py`, `dependencies.py`, `routers/models.py`, `routers/misc.py`, `main.py`: identical),
so the source links below describe the code that ran. LocalAI's `/version` reported
`v5.2.0 (238b1cbdb5d3c60cb33e62f3afef347c520a6921)`.

### Health

Neither upstream has the contract's `/health` (`{status, version, capabilities, ready}`, public).

speaches — `/health` is behind the key like every route (the key check is a global FastAPI
dependency, [`main.py#L65-L69`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/main.py#L65-L69)) and returns a bare `OK`
([`routers/misc.py#L12-L14`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/routers/misc.py#L12-L14)):

```
$ curl -s -i http://127.0.0.1:18001/health                 # no key
HTTP/1.1 403 Forbidden
content-type: application/json
{"detail":"Not authenticated"}
$ curl -s -i -H "Authorization: Bearer $KEY" http://127.0.0.1:18001/health
HTTP/1.1 200 OK
OK
```

LocalAI — `/healthz` and `/readyz` are public with an empty body; `/health` does not exist; the
version is on `/version`, behind the key:

```
GET /health  (no key)    HTTP/1.1 401 Unauthorized
                         {"error":{"code":401,"message":"An authentication key is required","type":"invalid_request_error"}}
GET /healthz (no key)    HTTP/1.1 200 OK   (empty body)
GET /readyz  (no key)    HTTP/1.1 200 OK   (empty body)
GET /health  (key)       HTTP/1.1 404 Not Found
GET /version (key)       {"version":"v5.2.0 (238b1cbdb5d3c60cb33e62f3afef347c520a6921)"}
```

### Contract suite

`tools/contract_check.py --url <upstream> --key-file <key-file> --audio jfk.wav --model <id>`,
straight at each upstream. The per-case lines are the tool's own output (it prints no transcript
text).

speaches (`--model Systran/faster-whisper-tiny`; the field is required, see the matrix):

```
SKIP test_expected_capabilities_listed: no --expect-capability given
SKIP test_extension_fields_accepted: the server lists none of the four extension capabilities in /health
SKIP test_full_post_processing: the server does not list the post_processing capability in /health
FAIL test_health_public_and_versioned: GET /health: expected HTTP 200, got 403
FAIL test_models_requires_auth: GET /v1/models: expected HTTP 401, got 403
PASS test_no_post_processing_returns_raw_text
SKIP test_oversized_upload_413: no --max-upload-bytes given
SKIP test_partial_post_processing: the server does not list the post_processing capability in /health
PASS test_transcription_json
FAIL test_transcription_requires_auth: POST /v1/audio/transcriptions: expected HTTP 401, got 403
PASS test_transcription_text_format
PASS test_unknown_field_ignored
4 passed, 3 failed, 0 errors, 5 skipped
```

LocalAI (`--model whisper-tiny`):

```
SKIP test_expected_capabilities_listed: no --expect-capability given
SKIP test_extension_fields_accepted: the server lists none of the four extension capabilities in /health
SKIP test_full_post_processing: the server does not list the post_processing capability in /health
FAIL test_health_public_and_versioned: GET /health: expected HTTP 200, got 401
FAIL test_models_requires_auth: GET /v1/models 401 does not match the contract: error/code: 401 is not of type 'string'
PASS test_no_post_processing_returns_raw_text
SKIP test_oversized_upload_413: no --max-upload-bytes given
SKIP test_partial_post_processing: the server does not list the post_processing capability in /health
PASS test_transcription_json
FAIL test_transcription_requires_auth: POST /v1/audio/transcriptions 401 does not match the contract: error/code: 401 is not of type 'string'
FAIL test_transcription_text_format: POST /v1/audio/transcriptions: expected HTTP 200, got 400
PASS test_unknown_field_ignored
3 passed, 4 failed, 0 errors, 5 skipped
```

**Post-processing cases: N/A for bare upstreams.** `post_processing` is a gateway feature
(#19); neither upstream post-processes, so `test_partial_post_processing` and
`test_full_post_processing` are not run against them (they skip because neither lists the
capability). The 413 case was not run (no `--max-upload-bytes`; the upload limit is the
gateway's, server plan Task 12).

### Field matrix

Method for each extension field: the suite's `test_extension_fields_accepted` only sends a field
the server lists in `/health` `capabilities`, which neither upstream has, so each field was sent
directly, one request per value, on `jfk.wav` and on 8 s of synthetic white noise, and the text
compared with a baseline request without the field (by length and hash; no transcript text was
recorded). An invalid value (`notabool`, `notalist`) shows whether the field is parsed at all: a
parsed field rejects it, an ignored one does not. `prompt` is the positive control for the
method: both upstreams honour it, and it changes the `jfk.wav` output on both.

Categories: **honoured per request** / **accepted but ignored** (200, no effect) / **rejected
(4xx)** / **server config only**.

| Field / behaviour | speaches v0.8.3 | LocalAI v5.2.0 (whisper.cpp backend) |
|---|---|---|
| `hotwords` | **honoured per request.** `hotwords=JFK` and `hotwords=ASK NOT! COUNTRY!` each change the `jfk.wav` text. Source: form field and pass-through to faster-whisper, [`routers/stt.py#L171`, `#L207`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/routers/stt.py#L155-L208) | **accepted but ignored.** 200, text identical to baseline for both values. Source: the handler reads only `diarize`, `prompt`, `response_format`, `temperature`, `stream`, `language`, `translate` ([`transcription.go#L84-L114`, `#L166-L175`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/endpoints/openai/transcription.go#L84-L175)) |
| `vad_filter` | **honoured per request; default ON (server config).** On noise: default → empty text, `vad_filter=true` → empty, `vad_filter=false` → 223 characters of hallucination. `vad_filter=notabool` → 422. Source: form field, falling back to `_unstable_vad_filter = True` ([`stt.py#L172-L175`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/routers/stt.py#L172-L175), [`config.py#L94`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/config.py#L94)). Note: a request without the field gets VAD here but not on the 0.2.x snapshot (`server/server.py`: `vad_filter: bool = Form(False)`) | **accepted but ignored.** On noise, default / `true` / `false` give the same 23-character text; `notabool` → 200. The backend has a VAD entry point only for a separate VAD model ([`gowhisper.go#L115-L175`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/backend/go/whisper/gowhisper.go#L115-L175)); transcription never uses it |
| `condition_on_previous_text` | **accepted but ignored.** 200, identical text for `false` and for `notabool`. Not a parameter of `transcribe_file` (FastAPI drops unknown form fields), [`stt.py#L155-L173`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/routers/stt.py#L155-L173) | **accepted but ignored.** 200, identical text for `false` and for `notabool`. Not read by the handler; the backend sets only `n_threads`, `language`, `translate`, `tdrz_enable`, `initial_prompt` and logging on whisper.cpp's default params ([`gowhisper.cpp#L146-L160`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/backend/go/whisper/cpp/gowhisper.cpp#L146-L160)) |
| `temperature_fallback` | **accepted but ignored.** 200, identical text for `0.0,0.2,0.4` and for `notalist`. Only a single `temperature: float` exists ([`stt.py#L164`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/routers/stt.py#L164)); `temperature=notafloat` → 422 | **accepted but ignored.** 200, identical text for both values. Even the plain `temperature` is not used: the handler tolerates `notafloat` (200, [`transcription.go#L88-L95`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/http/endpoints/openai/transcription.go#L88-L95)) and the backend call carries no temperature ([`gowhisper.go#L234`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/backend/go/whisper/gowhisper.go#L234)) |
| `model` | **required** (422 without it; the contract says optional, "the server's default when absent"), [`stt.py#L160`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/routers/stt.py#L160). A model not in the local cache → 404 | optional (200 without it) |
| `response_format=text` | honoured (`text/plain`; suite PASS) | **rejected (400)** `invalid response_format`: LocalAI names it `txt` ([`core/schema/openai.go#L180`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/schema/openai.go#L180)); `txt` → 200 `text/plain` |
| `GET /v1/models` | 200 with the key; body matches the contract's `ModelList` (`Systran/faster-whisper-tiny`). Lists every model in the local cache, not a configured set | 200 with the key; body matches `ModelList` (`whisper-tiny`, from the model config files) |
| Auth: no key / wrong key | **403** both (`{"detail":"Not authenticated"}` / `{"detail":"Forbidden"}`), not 401; body is not the contract's `Error` shape (`'error' is a required property`). Single key from env `API_KEY`, compared with `!=` (not constant-time), [`dependencies.py#L68-L76`](https://github.com/speaches-ai/speaches/blob/c78b77d5ce56f8c1042f6bc11209697cca2b2445/src/speaches/dependencies.py#L68-L76) | **401** both, OpenAI-shaped, but `error.code` is the integer `401` where the contract has a string. The key comparison is always constant-time at v5.2.0; `LOCALAI_SUBTLE_KEY_COMPARISON` is parsed but never read (see `docs/server-auth-evaluation.md`) |
| Auth: `/health` public | no (every route needs the key) | `/healthz`, `/readyz` public; no `/health` |
| Version on `/health` | none | none (`/version` reports the LocalAI version, which `DESIGN-deploy.md` forbids exposing as ours) |
| `post_processing` | N/A (gateway feature) | N/A (gateway feature) |

### Other findings

- **A 422 echoes the field value (speaches).** `vad_filter=SENTINEL-VALUE-123` came back with the
  sentinel in the 422 body (1 match). The contract says an error "names the field, never its
  value" (Review Focus 4): the gateway must not pass an upstream 4xx body through.
- **Logs.** After every request above, `docker logs` held no word of the transcript: matches of
  `country|fellow|americans` were 0 for both, against a control of 22 (speaches) and 26 (LocalAI)
  log lines naming the transcription route. speaches was run with `LOG_LEVEL=info` (its default
  is `debug`); LocalAI's whisper backend sets `debug_mode` and `print_progress`
  ([`gowhisper.cpp#L157-L158`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/backend/go/whisper/cpp/gowhisper.cpp#L157-L158)), which on this run did not print text.
  This is a tiny sample, not the S5 check of Task 9.
- **speaches resolves its model through the Hub's `main` ref.** Served offline, the cache must
  hold `refs/main`; the harness writes it pointing at the pinned revision. A deployment that
  pins a model revision needs the same.
- **LocalAI backends are separate images** installed at run time from a gallery whose tags move
  (`latest-cpu-whisper`). The harness installs the backend by digest with
  `local-ai backends install oci://…@sha256:… whisper`; the server logs a warning that the OCI
  backend is installed without signature verification. `LOCALAI_EXTERNAL_BACKENDS` cannot do
  this: it passes no name, and an OCI install needs one
  ([`galleryop/backends.go#L211-L214`](https://github.com/mudler/LocalAI/blob/238b1cbdb5d3c60cb33e62f3afef347c520a6921/core/services/galleryop/backends.go#L211-L214)).
- **LocalAI's entrypoint `chown -R`s `/models`, `/backends`, `/configuration` and `/data`** when it
  starts as root; the harness runs it as the invoking user, which skips that.
- **`server/DESIGN.md` is out of date on speaches**: it says `vad_filter` is "server config
  only"; in v0.8.3 it is a per-request form field with a server-side default.

### What the gateway must map (input to Tasks 10 and 14)

| Contract item | speaches | LocalAI |
|---|---|---|
| `/health` (public, our version, capabilities) | gateway-owned | gateway-owned |
| 401 + `Error` shape for missing / wrong key | gateway-owned (gateway holds the keys; upstream key is a backend secret) | gateway-owned |
| `model` absent | gateway fills the default model id | pass through |
| `response_format=text` | pass through | map to `txt` |
| `hotwords` | pass through; list the capability | not available: do not list it (or fold into `prompt`, a different behaviour; decide in Task 10) |
| `vad_filter` | pass through, and **send `vad_filter=false` when the request has none** so an absent field behaves as the snapshot | not available: do not list it |
| `condition_on_previous_text` | not available without an upstream change (Task 9 S1 remedy: upstream PR or carried patch) | not available |
| `temperature_fallback` | not available without an upstream change (as above) | not available |
| upstream 4xx bodies | never passed through (they echo values) | never passed through |

So neither upstream can be put in front of the app as-is; with the gateway mapping above,
speaches covers `hotwords` and `vad_filter`, and LocalAI covers none of the four extension
fields. Whether that is acceptable is the Task 9 decision (S1).
