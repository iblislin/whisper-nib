# Server spike report (#18)

Do the candidate upstream servers keep `docs/api/openapi.yaml`, and what must the 0.3.0 gateway
map for each? The CPU arm (server plan Task 7) answers the contract question with tiny models on
CPU. The CUDA half of the GPU arm (Task 9, #41) follows with a recommendation; the decision and the
Vulkan half are open.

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

## GPU arm, the CUDA half (#41)

Run on 2026-12-23 on one Tesla V100 (16 GB, driver 580.105.08), one job at a time on an otherwise
empty card; the host's CPUs were shared with other work. Tools and how to repeat it:
[`tools/server-spike/gpu/`](../tools/server-spike/gpu/README.md).

| Arm | What | Model file (round r7.1) |
|---|---|---|
| baseline | the 0.2.x snapshot `server/server.py`, faster-whisper 1.0.2, CTranslate2 4.2.1; no gateway | CTranslate2 float16 |
| (a) shipped | `whisper-server:0.3.6-cuda` (speaches 0.8.3, faster-whisper 1.1.1, CTranslate2 4.5.0) behind `whisper-server-gateway:0.3.6` | the same file |
| (b) whisper.cpp | our patched v1.9.6 (`packaging/whisper.cpp`), its `whisper-server` behind the same gateway image with a prototype backend | ggml q8_0, and f16 |

(c), a faster-whisper backend of our own behind the gateway, was not built: the baseline has the same
decoder and honours every field, so it stands for (c) here, without the gateway's share.

**Audio: only Common Voice zh-TW (CC0).** `cv300`: 300 test clips, all under 8 s. `mid`: 200 clips of
5 to 15 s from the test split. `joined`: 80 recordings of 16 to 28 s, and `long`: 29 of 40 to 70 s, each
joined from clips of one speaker. Clips and sentences in the training lists are left out of the last
three. This is read speech, not dictation, and the joined sets have cuts that real speech has not.

### Result

| Criterion | (a) shipped | (b) whisper.cpp q8_0 |
|---|---|---|
| S1 contract | PASS: 11 passed, 0 failed, 1 skipped; two extension fields not honoured (not listed, so not claimed) | PASS: 11 passed, 0 failed, 1 skipped, with the prototype; see "What (b) lacks" |
| S2 latency, p95 of 5-15 s clips at 1 client, limit 1.2 times the baseline | PASS: 0.74 to 0.84 times in three runs by turns; one earlier run was 1.27 times, see "Latency" | PASS: 0.56 to 0.65 times |
| S3 text error, limit +0.5 points | PASS | PASS; the interval of `joined` reaches +0.66 |
| S4 4 clients, and overflow | PASS: 400 of 400; with 16 clients 503 for 71 of 80, no other error | PASS: the same |
| S5 no text in the logs | PASS: 0 Chinese characters in 12,145 lines | PASS: 0 in 35,388 lines |

The contract suite ran on the CPU (it does not depend on the device), with `--max-upload-bytes`.

### Text error

CER in percent, and the difference from the baseline in points with a 95 % interval (paired bootstrap
over the clips). Two runs of the baseline on `mid` gave the same error counts.

| Set | baseline | (a) | (b) q8_0 | (b) f16 |
|---|---|---|---|---|
| cv300 | 5.08 | +0.00 [+0.00, +0.00] | +0.08 [−0.38, +0.55] | +0.12 [−0.34, +0.61] |
| mid | 6.72 | +0.09 [+0.00, +0.29] | −0.05 [−0.37, +0.23] | −0.09 [−0.38, +0.18] |
| joined | 4.81 | +0.03 [+0.00, +0.10] | +0.30 [−0.03, +0.66] | +0.30 [−0.07, +0.68] |
| long | 5.52 | +0.00 [+0.00, +0.00] | +0.13 [−0.12, +0.42] | −0.04 [−0.18, +0.09] |

The same with the fields the app sends (`vad_filter=true`, `condition_on_previous_text=false`, the
temperature ladder). (a) drops the last two:

| Set | baseline, stands for (c) | (a) | (b) q8_0 | (b) q8_0 against (a) |
|---|---|---|---|---|
| cv300 | 5.79 | −0.21 [−0.78, +0.41] | −0.25 [−0.74, +0.21] | −0.04 [−0.47, +0.38] |
| mid | 6.72 | −0.14 [−0.68, +0.37] | −0.09 [−0.64, +0.41] | +0.05 [−0.60, +0.69] |
| joined | 4.57 | +0.27 [−0.07, +0.61] | +0.17 [−0.32, +0.63] | −0.10 [−0.63, +0.38] |
| long | 5.26 | **+0.67 [+0.13, +1.25]** | −0.17 [−0.71, +0.34] | **−0.84 [−1.43, −0.30]** |

Recordings longer than one 30 s window are the one place where (a) loses text quality. The likely reason
is the two fields: it cannot turn off the text of the window before, and never retries a bad window. The
set is small (29 recordings). (b)'s first run of this table used whisper.cpp's own VAD values and was
worse (cv300 6.79); the numbers above are with the app's values, which a real backend must send too.

### Latency and throughput

`mid`, seconds, p50 / p95; every request is a new connection. One decode at a time, as shipped.

| Clients | baseline | (a) | (b) q8_0 | (b) f16 |
|---|---|---|---|---|
| 1 | 0.40 / 0.46 | 0.47 / 0.58 | 0.21 / 0.27 | 0.23 / 0.28 |
| 1, second run | 0.43 / 0.48 | 0.39 / 0.46 | | |
| 1, by turns, first | 0.31 / 0.39 | 0.31 / 0.33 | 0.20 / 0.25 | |
| 1, by turns, second | 0.39 / 0.45 | 0.32 / 0.37 | 0.22 / 0.27 | |
| 1, by turns, third | 0.42 / 0.50 | 0.32 / 0.37 | 0.23 / 0.28 | |
| 4 | 1.65 / 1.76 | 1.57 / 1.69 | 0.84 / 1.02 | 0.88 / 1.02 |
| 8 | 3.27 / 3.43 | 3.03 / 3.19 | 1.67 / 1.91 | 1.77 / 2.02 |
| audio seconds per second, 8 clients | 14.5 | 15.6 | 28.1 | 26.8 |

The two faster-whisper servers differ by up to a third between runs of the same clips; other work on the
host's CPUs changed during the day, and that is the likely reason. So compare within the rows by turns, where
the three ran directly after each other: there (b) needs 0.66 to 0.71 of (a)'s median time. In the long runs
of the first rows it was 0.45. **"1.5 to 2 times as fast" is what these numbers support.** (a)'s first run
missed S2 (p95 0.58 s, 1.27 times); the four later comparisons did not.

Longer recordings at 1 client, p50 of the baseline, (a) and (b) q8_0: `joined` 0.66, 0.75 and 0.46 s; `long`
1.26, 1.32 and 0.98 s. **With the app's fields (b)'s lead shrinks with the length and is gone at 40 s**:
`cv300` 0.44, 0.41 and 0.26 s; `mid` 0.46, 0.43 and 0.30 s; `joined` 0.83, 0.76 and 0.74 s; `long` 1.69, 1.46 and
1.85 s. Its voice detection and, on `long`, the retries of bad windows, which (a) never does, take time.

### GPU memory, start, size

| | baseline | (a) | (b) q8_0 | (b) f16 |
|---|---|---|---|---|
| GPU memory after the first request / peak, MiB | 2,448 / 2,738 | 2,440 / 2,728 | 1,522 / 1,634 | 2,226 / 2,238 |
| Container start to the first text, s | 4 to 6 | 5 to 10 | 132 to 140; 3 to 5 with a remedy, below | 71 to 116 |
| Image, unpacked / to download | 3.39 GB / not measured | 6.93 GB / 4.01 GB | 1.49 GB / 0.80 GB | the same |
| Model file | 1.62 GB | 1.62 GB | 0.87 GB | 1.62 GB |

- **(b)'s first start compiles the GPU kernels.** ggml's list for a distributed build has machine code
  for two GPU generations only (8.6 and 8.9); for every other card the driver compiles the kernels, 69
  to 137 s here, in every new container. Two remedies, both measured: a kept folder for the compiled
  kernels (`CUDA_CACHE_PATH` on a volume, 43 MB) makes every start after the first one take 4.8 s; machine
  code for Pascal to Hopper in the image makes the first one take 4.4 s, for 1.83 GB instead of 1.49 GB on
  the disk and the same 0.80 GB to download. The second is the better one: nothing to configure. The runs
  by turns used that image.
- **(a) unloads the model after 300 s without a request** (speaches' `WHISPER__TTL`; our Compose project
  does not set it), and `/health` says `ready` before a model is loaded. On the CPU a request after 320 s
  of silence took 10.2 s instead of 6.5 s; on the GPU the first request took 2.9 to 3.3 s instead of
  0.4 s. In dictation, with pauses of minutes, a person feels that. `WHISPER__TTL=-1` keeps the model
  loaded, and its 2.4 GB of GPU memory with it.

**For an operator**, (b) against (a): at 100 Mbit/s the image downloads in about 1 minute instead of more
than 5 (calculated). An upgrade keeps two versions on the disk for a while: 3 to 4 GB instead of 14 GB. The
size does not change the start of an image that is already there; it matters where machines pull often
(Kubernetes, a new node), and for the amount of third-party software to watch: (a) carries 335 packages
with a Debian copyright file and 121 Python packages, (b) 130 Debian packages and no Python.

### Licences

| | (a) | (b) |
|---|---|---|
| Server and decoder | MIT (speaches, faster-whisper, CTranslate2) | MIT (whisper.cpp, ggml), our patches included |
| NVIDIA | CUDA runtime, cuBLAS, cuDNN, NCCL, NPP: CUDA EULA | cudart, cuBLAS: CUDA EULA |
| FFmpeg | Ubuntu's build, with x264 and x265: GPL-2+ | none |

### What (b) lacks

1. **Upload formats.** Tried with one recording in seven files: whisper.cpp's server reads WAV, MP3 and
   FLAC, and refuses M4A, WebM/Opus and Ogg/Opus (422); (a) reads all of them. Our app is not affected: it
   sends WAV. Affected are other clients of the OpenAI API: a web page's `MediaRecorder` gives WebM or Ogg
   with Opus in Chrome and Firefox and [MP4 with AAC](https://webkit.org/blog/11353/mediarecorder-api/) in
   Safari, phone recorders usually give M4A, and OpenAI
   [lists](https://developers.openai.com/api/docs/guides/speech-to-text) all of these as input (read
   2026-12-23). `openapi.yaml` names only what the app sends, but a 0.3.x server takes the others, so
   losing them breaks users.

   Decoding them in the gateway:

   | | Added to the gateway image (194 MB) | Licence |
   |---|---|---|
   | PyAV 19.1.0 from PyPI | 30 MB to download, 107 MB unpacked | PyAV is BSD-3-Clause and its FFmpeg reports LGPL-3+, but its libavcodec links the x264 and x265 (GPL-2+) that the wheel carries: treat it as GPL when distributing |
   | Debian's `ffmpeg` package | 133 MB / 467 MB, 205 packages | GPL-2+ |
   | an FFmpeg of our own with the audio decoders only | not built; a guess is a few MB | LGPL-2.1+ |

   The work itself is small: PyAV decoded and resampled 11 s of M4A in 11 ms and of WebM/Opus in 14 ms on a
   workstation's CPU. The real cost is the licence question, and that the gateway, which holds the keys
   and faces the network, would parse untrusted media. That happens in the backend today, a container on an
   internal network. A small decoder belongs there, in (b)'s image, and the gateway stays as it is.
2. **No API key of its own, and `Access-Control-Allow-Origin: *` on every answer.** It must stay on the
   internal network, as the backend of the Compose project is.
3. **It prints the name of every uploaded file.** The prototype sends a fixed name.
4. **One model per process**, loaded at start. (a) loads any model of its cache on request.
5. **`hotwords`** goes into the prompt, as in the app's own whisper.cpp engine. With a prompt, an exact
   `condition_on_previous_text=false` needs the prompt's token count, for which the server has no route.
6. **An image of our own to build and keep**: a CUDA compile of about 25 minutes with 24 jobs, and tests on
   more than one GPU generation. Everything here was measured on a V100 only.

### (b) and the live preview (#181)

The preview needs the block-causal encoder, which CTranslate2 cannot run. With (a), a server with a
preview runs two engines and holds two models. With (b) it is one engine and one copy of the weights: the
same process serves `/inference` and `/stream/*`. With the r7.1 adapter loaded and its one stream allocated, but idle, the card held 2,042 MiB
instead of 1,522, and transcriptions were not slower (p50 0.20 s, `mid`, the same text error). A stream in
use beside transcriptions was not measured here. Not there yet: the server has ONE stream and
answers it on loopback only; several speakers need a new patch in any case.

### Recommendation (the decision is the maintainer's)

- **0.4.0: keep (a)**, and set `WHISPER__TTL=-1` in the Compose project and the Helm chart, or document it.
  It meets the contract and the text criterion.
- **After that, move the CUDA image to (b).** It is 1.5 to 2 times as fast on short recordings, takes 40 % less
  GPU memory and about a quarter of the disk, honours all four extension fields, does better than (a) on recordings
  over 30 s, and is the engine #181 needs. Conditions before a release: a decoder for M4A, WebM and Ogg;
  machine code for the common cards in the image; a real backend class in the
  gateway instead of the prototype; a run on a second, newer GPU.
- **Do not build (c).** It would repair only (a)'s two missing fields, which (b) has. If (b) is rejected,
  the smaller step is a patch to speaches for those two fields.

### Not measured

- **The Vulkan half of #41** needs an AMD or Intel GPU, and we have none. NVIDIA through Vulkan would
  not answer the question. The Vulkan image stays unreleased.
- Another NVIDIA generation, several decodes at once on one card (`MAX_CONCURRENT` above 1), spontaneous
  speech, `hotwords`, English and mixed speech, noise.
