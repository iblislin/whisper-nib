<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Live preview from the server, for computers without a GPU (#181)

Status, 2026-12-23: **phase 1 only, the contract.** 0.4.0 has `GET /v1/capabilities`
([`api/openapi.yaml`](api/openapi.yaml)) and the description of the stream
([`api/asyncapi.yaml`](api/asyncapi.yaml)). There is no worker, no image and no client part, so no
server announces a preview and no app asks for one.

## What it is, and what it is not

Somebody whose computer cannot run the live preview (#208) sees preliminary text from the
transcription server while speaking. The **final text does not come from here**: it is the usual
`POST /v1/audio/transcriptions` with the whole recording. The earlier idea, to make the final text
from the streamed encoder output, was given up in #208 on 2026-12-20 because of its text quality.
So the preview can fail, be refused or be switched off, and nothing that is pasted changes.

| Computer | Preview |
|---|---|
| with a GPU the local preview supports | local (#208), as today |
| without one, server with a preview worker | from the server (phase 4) |
| without one, any other server or none | none, as today |

CTranslate2 cannot run the block-causal encoder, so a server that only has the CTranslate2 backend
has no preview. The worker is another engine beside it.

## Decisions of phase 1

**`GET /v1/capabilities` needs an API key.** The answer names the transcription models, and which
ones depends on the key. `GET /health`, the only public route, names at most the default model;
`GET /v1/models` needs a key. A public route would tell a stranger more than today. The cost is small:
the only reader is an app that has a key anyway.

**It is a route of its own**, not a member of `/health`: health checks stay cheap and public, and the
answer depends on the key.

**"No preview" is the default reading.** Whatever a server answers, 404 from an older one included, a
client without a usable `streaming_preview` object has no preview, says nothing about it and does
not ask again during a dictation. The rule is in `openapi.yaml`;
`tests/contract/test_asyncapi_contract.py` has it as a function, with the answers of older and foreign
servers.

**The address is a path, never a URL with a host.** The client sends its API key there, so an answer
must not be able to choose the host.

**The messages are OpenAI's Realtime messages where they mean the same**, below.

**The limit of streams is per key and announced; the server's own limit is not.** One more stream than
`max_streams_per_key` is refused with 429, a full server with 503, both before the WebSocket opens, both
with `Retry-After`. Open streams are not touched.

**A key that ends, ends its streams** within 30 seconds, also when no audio arrives. "Ends" is every
state in which the gateway refuses the key: revoked, expired, or its owner suspended (#29). The error is
the one of the 401, so it does not tell which. 30 seconds is the gateway's existing bound for a
revocation (`CACHE_TTL_S`), so the promise is the same for both interfaces.

**Browsers are refused** (any `Origin` header, 403). A WebSocket is not covered by the browser's
same-origin rule: without this, a web page could try a server on the visitor's network.

## OpenAI's Realtime API: what fits and what does not

Read on 2026-12-23:
[Realtime transcription](https://developers.openai.com/api/docs/guides/realtime-transcription),
[server events](https://developers.openai.com/api/reference/resources/realtime/server-events/),
[client events](https://developers.openai.com/api/reference/resources/realtime/client-events/).

**Can it express provisional against committed text? No.** The text arrives in
`conversation.item.input_audio_transcription.delta`: "Returned when the text value of an input audio
transcription content part is updated with incremental transcription results", with `delta`, "The text
delta", as the only text member. The guide says "A delta event contains newly available transcript text",
and its checklist says "Decide how your UI should revise partial text when later deltas correct earlier
text". But no member says that a delta replaces something, or what. A client can only append. The final
version of an utterance is a second event, `completed`, after a commit.

| Theirs | Here |
|---|---|
| `/v1/realtime?intent=transcription`, `Authorization: Bearer` | the same |
| `session.created`, `session.update` with `type: transcription`, `session.updated` | the same |
| `input_audio_buffer.append` (base64), `.commit`, `.committed` | the same |
| `...input_audio_transcription.delta` | the same, for committed text only, plus `whispernib_provisional` in the same event |
| `...input_audio_transcription.completed` with `usage` by duration | the same, but it is still a preview |
| `error` with `type`, `code`, `message`, `param`, `event_id` | the same shape, our codes |
| audio at 24 kHz ("Only a 24kHz sample rate is supported") | 16 kHz, what the recorder and the model use. Accepting 24 kHz too can be added later without a new protocol id |
| up to 15 MiB of audio in one event | 10 seconds: this is live speech, not an upload |
| `input_audio_buffer.clear`, voice activity detection, noise reduction, `prompt`, `delay`, `logprobs` | not there |
| `...input_audio_transcription.failed`, `.segment` | not there: a failure is an `error`; no timestamps |
| keys for browsers in a subprotocol | not there |

**Why the provisional text rides in the `delta` event** and is no event of its own: when words move from
provisional to committed, both texts change. In two events a client would show those words twice or not
at all for a moment. An OpenAI client ignores the extra member and shows the committed text, which is
correct, only later. An event of our own would also be ignored, so nothing is lost for it.

This is a resemblance of messages. It is not tested against OpenAI's clients, and their audio rate alone
means that they need a changed setting.

## Phases

| Phase | Content | Version |
|---|---|---|
| 1 | The contract: `GET /v1/capabilities`, `asyncapi.yaml`, contract tests, this document | 0.4.0 |
| 2 | The worker and the gateway's part: the WebSocket in the gateway (key, limits, repeated check of the key, no audio or text in a log), a worker with our whisper.cpp fork and the preview adapter; `streaming_preview` announced only while the worker answers | next |
| 3 | Deployment: the worker in an image, the Compose project and the Helm chart, off by default; the proxies let the WebSocket through (Traefik, ingress timeouts) | next |
| 4 | The app: a choice that is off, with the sentence that audio leaves the computer while speaking; the same display and post-processing as the local preview | next |
| 5 | Acceptance by an independent agent, with the criteria below | next |

What phase 2 has to solve first, from what #208 measured:

- **The fork's server has ONE stream** (`/stream/*`, one take at a time, loopback only). Several
  speakers need one stream state each on the same weights: a new patch.
- **A stream is not small.** Measured on a GTX 1650 with Vulkan
  ([`research/streaming-whispercpp-189.md`](research/streaming-whispercpp-189.md) §4.1): block cache
  246 MB, decoder cache 40 MB, compute buffer 25 MB, about **311 MB** for one stream. That is twice the
  150 MB the first criteria asked for.
- **It shares the GPU with the final transcription.** On an RTX 5060 Ti one running stream made the
  median final pass 0.75 s instead of 0.48 s ([`whispercpp-backend.md`](whispercpp-backend.md)). On a
  server this hits other people's final text.
- The adapters are made for Chinese, hence `languages` in the announcement.

Open for phase 2: does preview audio count towards a key's daily audio quota (proposal: no, but it is
booked in its own counter); Opus instead of PCM (raw PCM in base64 is about 43 KB/s); one worker per
GPU or a GPU of its own.

## Acceptance criteria, corrected

These replace the criteria of 2026-12-19 on the issue. The numbers are kept, so A is missing.

**A1 to A3 no longer apply.** They measured a final text made from the streamed encoder output (no
second encoding, 35 % less GPU time, equal accuracy). There is no such final text.

**B. Concurrency**

4. **Weights loaded once per engine.** The fixed part of the server's GPU memory is the transcription
   backend (CTranslate2 or whisper.cpp, unchanged by this feature) plus ONE copy of the preview model
   with its adapter. With 1, 5 and 10 streams the fixed part is constant, and the report states the
   part per stream. *Corrected:* the target of 150 MB per stream was set before anything was measured;
   one stream of the fork takes about 311 MB. Phase 2 sets the target after its first measurement,
   and the limit of the whole server follows from the memory of the card.
5. With **10 simulated streams at once** (recorded public audio, sent at the speed of speech) on the GPU
   named in the report: time per step p90 at most 0.5 s, no audio dropped or reordered, and the committed
   text of every stream identical to its run alone. *Added:* the same run with final transcriptions
   going on, see 7.
6. *Changed from a criterion to a question:* batching steps of several streams. The fork computes one
   stream at a time. It is worth building only if 5 fails without it; the report then shows the
   measurement.

**C. Robustness**

7. Overload (more streams than a limit, a worker that stalls or dies): new streams are refused with the
   answers of `asyncapi.yaml`, running ones stay within their step time or are stopped with an `error`.
   **The text of a transcription is identical with and without streams**, and its waiting time may grow
   by at most a stated amount. *Corrected:* "never affected" cannot be promised for the time when both
   use one GPU. Proposal for the amount: median not more than 1.5 times the median without streams at the
   announced limits; the maintainer decides it with the first measurements.
8. `GET /v1/capabilities` announces the preview only while the worker answers; a client falls back
   to no preview when it is absent. The reading rule and the shape are tested since phase 1; "only while
   the worker answers" is tested in phase 2 with a worker that is stopped.
9. *New:* a key that is revoked, expired or suspended while a stream is open gets no more text 30 seconds
   later at the latest, also when the client sends no audio.
10. *New:* no audio, no text and no key in any log, error, metric or trace of the gateway and the worker.

**Verification** stays as it was: an independent agent that did not write the code, a clean checkout, every
measurement run again, REJECT unless each criterion is shown with raw output.
