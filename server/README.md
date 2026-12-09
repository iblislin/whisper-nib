# WhisperNib API server (snapshot)

The self-hosted, OpenAI-compatible transcription server that WhisperNib's API mode talks to.
These files were copied on 2026-12-05 (unchanged until the 2026-12-09 security fixes, #17) from `~/whisper-server/` on the remote GPU machine, where the
server has run since 2026-09-23 (Docker image `whisper-server:cuda12.4`, managed by `serve.sh`).
This snapshot exists so the code has history; the redesign is planned for 0.3.0 — see
[`DESIGN.md`](DESIGN.md).

| File | Role |
|---|---|
| `server.py` | FastAPI app: `GET /health`, `POST /v1/audio/transcriptions` (OpenAI fields + WhisperNib extension fields `hotwords`, `vad_filter`, `condition_on_previous_text`, `temperature_fallback`), bearer key read from `/work/.api_key` |
| `keyauth.py` | Key-file loading (fail closed) and constant-time key check, imported by `server.py` |
| `Dockerfile` | python:3.11-slim + faster-whisper 1.0.2 / CTranslate2 4.2.1 + cuBLAS/cuDNN 8 wheels |
| `serve.sh` | start / stop / status on the shared host: binds 127.0.0.1 only, GPU 1 by default, key kept out of argv; `ensure-key` creates the key file (0600) and announces its path |

**Deployment (0.3.0): Compose replaces `serve.sh`.** The gateway, a backend image and the key store
run as the Compose project in [`deploy/compose/`](../deploy/compose/README.md): one published
port on `127.0.0.1`, the backend on an internal network, keys as files, one named GPU
(`GPU_ID`) on a shared host, `docker compose down -v` to remove everything. `serve.sh` and the
snapshot `Dockerfile` stay until 0.3.x so the running server can be moved over without a gap, then
they are deleted (the repository-layout rule: an obsolete script is removed, not parked).

**Authentication.** The key file holds one key per line. The server refuses to start when the file
is missing or has no key, unless the environment variable `ALLOW_NO_AUTH=1` is set — then it runs
without authentication and logs a warning at start-up. `serve.sh` always provisions a key, so this
only matters when running the image by hand.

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

**Gateway limits (0.3.0).** Settings are environment variables with the prefix `WHISPERNIB_`:

| Setting | Default | Effect |
|---|---|---|
| `MAX_CONCURRENT` | `1` | decodes running at once (one per GPU) |
| `QUEUE_MAX` | `8` | requests allowed to wait for a slot; the next one gets `503` + `Retry-After` at once |
| `QUEUE_TIMEOUT_S` | `60` | longest a request waits for a slot; then `503` + `Retry-After` |
| `MAX_UPLOAD_BYTES` | 25 MiB | upload cap; a body past it (plus 1 MiB for the other form parts) is cut off while it streams in, `413` |
| `RATE_LIMIT_PER_MINUTE` | `0` (off) | per key: a burst of this many requests, refilled evenly over the minute; then `429` + `Retry-After` |
| `DAILY_AUDIO_SECONDS` | `0` (off) | per key: audio seconds per UTC day; then `429` + `Retry-After` until 00:00 UTC |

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
refunded only when the work provably never reached the decoder: the queue refused it, it was
cancelled while waiting, or the upstream failed in a way that shows nothing started (connection
never made, the gateway's key, the model or the upload size refused). A timeout, a dropped
connection, a 5xx or a malformed reply stays charged, because the decode may have finished.

**Gateway accounting (0.3.0).** For every request made with a key from the key store the gateway
adds one row-increment to `usage_daily(key_id, day, requests, audio_s, decode_s, errors)` (UTC day;
`errors` counts statuses of 400 and above, `audio_s` only audio that was decoded, `decode_s` the
time the decoder spent). The write happens after the response is sent, so a slow database never
slows a transcription; a write that fails is logged by exception class and lost. The table lives
in the key database, or in `WHISPERNIB_ACCOUNTING_DB` (created `0600`); the static key file and an
open server have no key id and are not recorded. This table is the durable record; the in-memory
quota above is what enforces the limit and still resets on restart. An `audit` table (`sign_in`,
`key_issued`, `key_revoked`, `key_expired`, `limit_changed`, `admin_action`) is written by the
account service; its detail keys are an allow-list and a value that looks like a whole API key is
refused. Neither table ever holds transcript text, audio, prompts, hotwords, post-processing rules
or a key.

Not in the repository (see `.gitignore`):

- `.api_key`, `.port`, `hf-cache/`, `logs/` — runtime state and the secret.
- `nvlibs/` — the host's NVIDIA driver libraries (580.105.08) copied into the image because the
  host's nvidia-container-cli 1.2.0 does not inject them. They are proprietary, tied to that host's
  driver version, and must be copied from the host at build time; never commit or publish them.

Licence: written for this fork — Copyright 2026 Iblis Lin, Apache-2.0. It is a separate program
that talks to WhisperNib over HTTP, so the app's licence (Apache-2.0 from 0.2.0-rc.8, GPL-3.0
before) does not extend to it.
