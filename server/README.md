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

Not in the repository (see `.gitignore`):

- `.api_key`, `.port`, `hf-cache/`, `logs/` — runtime state and the secret.
- `nvlibs/` — the host's NVIDIA driver libraries (580.105.08) copied into the image because the
  host's nvidia-container-cli 1.2.0 does not inject them. They are proprietary, tied to that host's
  driver version, and must be copied from the host at build time; never commit or publish them.

Licence: written for this fork — Copyright 2026 Iblis Lin, Apache-2.0. It is a separate program
that talks to WhisperNib over HTTP, so the app's licence (Apache-2.0 from 0.2.0-rc.8, GPL-3.0
before) does not extend to it.
