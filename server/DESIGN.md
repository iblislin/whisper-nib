# WhisperNib API server — design (draft for 0.3.0)

Status: draft, 2026-12-05. Agreed in discussion; beyond the snapshot only the security fixes below are implemented.

## What the OpenAPI spec covers, and what this document covers

The **contract** — endpoints, fields, types, status codes, which fields are WhisperNib
extensions — will live only in `docs/api/openapi.yaml`, which #19 (0.3.0) creates. This document
does not restate it.
It covers what a contract cannot express: how the server is built, deployed and operated.

## Architecture

The client speaks only the spec; everything behind the front is replaceable per image.

```mermaid
%%{init: {"flowchart": {"defaultRenderer": "elk", "curve": "linear", "padding": 4, "diagramPadding": 4}, "themeVariables": {"fontSize": "14px"}}}%%
flowchart LR
    WW["WhisperNib<br/>src/whispernib/transcription.py"] -->|"HTTP, docs/api/openapi.yaml"| F["FastAPI front<br/>auth · validation · queue · logging"]
    F -->|"load / transcribe / models"| B{"Backend interface"}
    B -->|"cuda image"| C["faster-whisper<br/>CTranslate2 models"]
    B -->|"vulkan image"| V["whisper.cpp<br/>ggml models<br/>(reuses src/whispernib/whispercpp_backend.py)"]
    C -->|"runs on"| G1["NVIDIA GPU"]
    V -->|"runs on"| G2["AMD / Intel GPU<br/>/dev/dri + Mesa"]
```

- **One front, pluggable backends.** The front owns everything in the spec; a backend only
  implements `load(model)`, `transcribe(wav_bytes, options) -> text` and `models() -> [ids]`.
  The extension fields are mapped to backend options in one place per backend (the whisper.cpp
  mapping already exists in `src/whispernib/whispercpp_backend.py`, Apache-2.0, reused).
- **Images:** `cuda` = faster-whisper / CTranslate2 models (e.g. whisper-turbo-zhtw r3.2 float16, formerly breeze-turbo-r32);
  `vulkan` = whisper.cpp / ggml models (q8_0, f16), AMD/Intel via `/dev/dri` + Mesa RADV/ANV.
  NVIDIA hosts use the CUDA image. Windows users use the MSI's local mode, not Docker.
- **Models:** configured per deployment (env / mounted config); `GET /v1/models` (required by our
  spec) lists them. Weights are downloaded or mounted at run time, never baked into the image.

## Behaviour the spec cannot state

- **Concurrency:** one decode at a time per GPU (the snapshot's lock); requests queue, with a
  bounded queue and a 503 + `Retry-After` when full; `/health` stays responsive during a decode.
- **A client that hangs up (#357):** it leaves the queue at once. A decode is given up only when the
  backend really stops then (`stops_on_hang_up` in `server/gateway/backends.py`); otherwise its place
  stays taken until the decode has ended.
- **Limits:** maximum upload size and audio duration; request timeout.
- **Auth:** bearer key(s) read from a mounted file (never argv or image layers); no key means no start unless `ALLOW_NO_AUTH=1`; `/health` public.
- **Privacy:** logs carry timing and sizes only, never transcript text or audio; uploads are
  deleted after decoding.
- **Shared GPU hosts:** bind 127.0.0.1 by default, choose the GPU explicitly (the rule used on the remote GPU machine:
  GPU 1 only, never disturb others).
- **Old hosts:** the nvidia-container-cli 1.2.0 driver-injection workaround (`nvlibs/`) was a local
  build step of the first server's image; it is never part of a published image.

## Prior art (checked 2026-12-05) — evaluate BEFORE building the front

| Project | Licence | Engine / GPU | Our extension fields | Multi-user | Fit |
|---|---|---|---|---|---|
| [speaches](https://github.com/speaches-ai/speaches) (ex faster-whisper-server) | MIT | faster-whisper; CUDA, CPU | `hotwords` per request ✅; `vad_filter` per request ✅, but ON when the request has none (server-config default; corrected 2026-12-09 by the spike, `docs/server-spike-report.md`: the gateway sends `vad_filter=false` for an absent field); no `condition_on_previous_text` / temperature-ladder fields | single API key | closest to the CUDA image; has `/v1/models`, OpenAPI `/docs`, Compose |
| [LocalAI](https://github.com/mudler/LocalAI) | MIT | whisper.cpp (CUDA, ROCm, SYCL, **Vulkan**) + faster-whisper backend | faster-whisper backend passes only language/prompt/temperature and forces `condition_on_previous_text=False` | `LOCALAI_AUTH`: OIDC + GitHub OAuth, per-user keys, roles, usage tracking | covers the Vulkan image AND most of the account design (AAA, part of 0.3.0) |
| [vLLM](https://github.com/vllm-project/vllm) | Apache-2.0 | HF-format Whisper; CUDA, ROCm; batching | none | API key; production metrics | best throughput for many users; no Vulkan; no hotwords |
| [LiteLLM proxy](https://github.com/BerriAI/litellm) | MIT core | gateway only | passes through | virtual keys, budgets, rate limits; SSO free only ≤ 5 users | an AAA layer in front of any of the above |

Verdict (**decided by the user 2026-12-05**; nothing of the from-scratch plan had been built, so
nothing is discarded): **hybrid instead of a from-scratch front** — CUDA: speaches
(upstream a PR for per-request `condition_on_previous_text` and `temperature_fallback`;
`vad_filter` is already per request in v0.8.3); Vulkan: LocalAI's whisper.cpp image; accounts: evaluate LocalAI's
built-in auth before writing `DESIGN-accounts.md`'s service. What stays ours regardless: the
OpenAPI spec + contract tests (they validate whichever server runs). Next-week spike: speaches
with the CT2 Breeze model and LocalAI-Vulkan with ggml q8_0, both through the contract tests and
the eval set.

## Observability: OpenTelemetry (0.3.0, #44; user 2026-12-05, moved into 0.3.0 on 2026-12-10)

**Implemented in 0.3.0 (#44), in the gateway** (`server/gateway/telemetry.py`; operation:
`deploy/compose/README.md` "Telemetry"). Off unless an `OTEL_*_EXPORTER` names `otlp` (the
standard's own default for an unset exporter is `otlp`; here it is `none`, so nothing is sent
unless asked) and then free: with nothing configured the SDK and the exporters are not even
imported. The gateway's request span is the child of the app's `traceparent` (only the ids of it:
`tracestate` is free text from the client and is neither read nor passed on; the privacy test
found exactly that leak), with child spans for the queue wait, the decode and the
post-processing, and the decode span's `traceparent` goes to the backend, so a backend that
traces joins the trace. Metrics: request count by outcome and status, request duration, queue
wait, decode duration, real-time factor, audio seconds decoded, and queue depth and running
decodes as gauges, **with no per-user or per-key label** (per-user usage is the accounting of
#46). Logs: the `whispernib` loggers through the OTel logs pipeline, each record carrying the
trace id of its request. OTLP over HTTP/protobuf only (no gRPC in the image); a plaintext
`http://` endpoint on another host is refused unless `OTEL_EXPORTER_OTLP_INSECURE=true`. A fixed
allow-list of attribute names is enforced where attributes are set, and
`tests/test_gateway_telemetry.py` sends a request full of sentinel text through the real OTLP
exporters and scans every byte on the wire. Deployment: `compose.otel.yaml` (gateway settings +
an OpenTelemetry Collector) and, optional, `compose.aspire.yaml` (the standalone .NET Aspire
Dashboard, MIT, in memory, loopback), both pinned by digest; Grafana LGTM (AGPL-3.0) is
documented, not shipped. The Helm chart (`deploy/helm/`, #42) runs the same Collector with
`telemetry.enabled`. **Not yet**: the app exporting its own spans through the gateway (0.3.x,
opt-in, durations only). The app's side (#47) is in; what follows is the original design.

Both chosen upstreams already speak OTLP, so this is mostly configuration plus a privacy audit:

- **speaches** (`src/speaches/tracing.py`): traces, metrics **and** logs over OTLP gRPC.
- **LocalAI** (`core/telemetry/telemetry.go`): traces over OTLP, opt-in through the standard
  `OTEL_*` environment (`OTEL_TRACES_EXPORTER=otlp`, `OTEL_EXPORTER_OTLP_*`); refuses plaintext
  OTLP to a non-loopback collector unless explicitly allowed. Metrics also via `/metrics`.

What we add:

1. **End-to-end response-time trace.** The WhisperNib app starts a trace per dictation and
   sends `traceparent` (W3C Trace Context) with the request, so one trace shows: record end →
   upload → auth → queue wait → decode → response → post-processing → paste. Spans carry durations,
   byte sizes, audio seconds, model id, status — the "where did the time go" view.
2. **Metrics:** request duration histogram, queue depth and wait, decode time, real-time factor
   (decode s / audio s), audio seconds per key (feeds accounting), errors by status.
3. **Logs:** structured, correlated with trace ids, through the OTel logs pipeline.
4. **Deployment:** an OpenTelemetry Collector in the Compose project / chart (sidecar or
   daemonset), exporting to whatever backend the site runs; all endpoints via standard `OTEL_*`
   variables, no custom knobs.
5. **Privacy audit before enabling export:** verify that no span attribute, metric label or log
   record in speaches / LocalAI / our code contains transcript text, prompts, hotwords, audio or
   API keys; scrub with a Collector processor if an upstream does. A test asserts it on a sample
   trace.

## Fixed: the snapshot's security issues (2026-12-09, Refs #17)

Flagged by an automated security review of the snapshot commit (2026-12-05) and fixed first in
0.3.0, because 127.0.0.1 on a shared host is reachable by every local user. Tests:
`tests/test_server_security.py`. The first server's `server.py` and `serve.sh`, named below, are
deleted (#467): fixes 1 and 2 live on in `keyauth.py`, 3 and 4 went with the script.

1. **Fail-open auth** (`server.py`, `keyauth.py`): a missing or empty key file used to disable
   auth. The server now refuses to start without a key, unless `ALLOW_NO_AUTH=1` is set exactly;
   then it starts open and logs a loud "authentication is OFF" warning. A key file with a real
   key keeps auth on whatever `ALLOW_NO_AUTH` says.
2. **Non-constant-time key comparison** (`keyauth.py`): `hmac.compare_digest` on bytes, against
   every configured key (one per line in the key file) without exiting early, so neither the key
   nor its position leaks through timing.
3. **Key file permission race** (`serve.sh`): the file used to be created world-readable and then
   `chmod 600`. It is now created by `mktemp` (0600 from the first byte, any umask) in a `0700`
   directory (`mkdir -p -m 700`), filled and checked, then renamed into place.
4. **Key provisioning could fail silently** (`serve.sh`): every step now aborts the start on
   failure (a key of the wrong length counts), and a generated key is announced with the key
   FILE's path and how to read it. The key value is never printed or logged.

The live deployment has a non-empty 600 key file, so issue 1 was not open there.

## Verification

- The same contract test suite runs against the client (requests it sends) and the server
  (responses it returns) in CI.
- Backend parity: the eval set compares the CUDA and Vulkan backends on the same clips.

## Licensing notes for published images

Server code Apache-2.0; Python deps MIT/BSD/Apache. Images contain NVIDIA cuBLAS/cuDNN runtime
wheels (NVIDIA licence terms, redistributable as runtime components — carry their notices).
Re-check whether the Debian `ffmpeg` package is still needed (faster-whisper uses PyAV); if it
stays, the image carries GPL ffmpeg and must offer its source. Model weight licences are verified
per model before any image or doc names a default.
