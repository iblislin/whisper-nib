# WhisperWriter API server (snapshot)

The self-hosted, OpenAI-compatible transcription server that WhisperWriter's API mode talks to.
These files were copied **unchanged** on 2026-12-05 from `~/whisper-server/` on the remote GPU machine, where the
server has run since 2026-09-23 (Docker image `whisper-server:cuda12.4`, managed by `serve.sh`).
This snapshot exists so the code has history; the redesign is planned for 0.3.0 — see
[`DESIGN.md`](DESIGN.md).

| File | Role |
|---|---|
| `server.py` | FastAPI app: `GET /health`, `POST /v1/audio/transcriptions` (OpenAI fields + WhisperWriter extension fields `hotwords`, `vad_filter`, `condition_on_previous_text`, `temperature_fallback`), optional bearer key read from `/work/.api_key` |
| `Dockerfile` | python:3.11-slim + faster-whisper 1.0.2 / CTranslate2 4.2.1 + cuBLAS/cuDNN 8 wheels |
| `serve.sh` | start / stop / status on the shared host: binds 127.0.0.1 only, GPU 1 by default, key kept out of argv |

Not in the repository (see `.gitignore`):

- `.api_key`, `.port`, `hf-cache/`, `logs/` — runtime state and the secret.
- `nvlibs/` — the host's NVIDIA driver libraries (580.105.08) copied into the image because the
  host's nvidia-container-cli 1.2.0 does not inject them. They are proprietary, tied to that host's
  driver version, and must be copied from the host at build time; never commit or publish them.

Licence: written for this fork — Copyright 2026 Iblis Lin, Apache-2.0. It is a separate program
that talks to WhisperWriter over HTTP, so the app's licence (Apache-2.0 from 0.2.0-rc.8, GPL-3.0
before) does not extend to it.
