# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
import os
import tempfile
import threading
import time

from fastapi import FastAPI, Form, Header, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from faster_whisper import WhisperModel

import keyauth

MODEL_SIZE = os.environ.get("WHISPER_MODEL", "medium")
COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "float16")
API_KEY_FILE = os.environ.get("API_KEY_FILE", "/work/.api_key")

# Fail closed: no key (missing or empty file) means no start, unless the operator
# asks for an open server explicitly. Checked before the model loads.
try:
    _api_keys = keyauth.load_keys(API_KEY_FILE, allow_no_auth=os.environ.get("ALLOW_NO_AUTH") == "1")
except keyauth.KeyConfigError as exc:
    raise SystemExit(str(exc))  # the message is written to stderr, exit status 1

app = FastAPI()
_decode_lock = threading.Lock()
_model = WhisperModel(MODEL_SIZE, device="cuda", compute_type=COMPUTE_TYPE)


def _check_auth(authorization):
    if not _api_keys:  # only reachable with ALLOW_NO_AUTH=1
        return
    if not keyauth.key_matches(authorization, _api_keys):
        raise HTTPException(status_code=401, detail="invalid api key")


@app.get("/health")
def health():
    # No auth on purpose, mirrors llama-server's public /health -- keeps the
    # start-up poll from ever needing to put the key in curl's argv.
    return {"status": "ok", "model": MODEL_SIZE, "compute_type": COMPUTE_TYPE}


# A plain `def` (not async): FastAPI runs it in a worker thread, so a decode in
# progress no longer blocks the event loop and /health stays responsive.
#
# Fields after `response_format` are extensions beyond OpenAI's audio API, all
# optional, so an unmodified OpenAI client still works. They carry the decoding
# options WhisperWriter's local mode already uses, so API mode matches it.
@app.post("/v1/audio/transcriptions")
def transcriptions(
    file: UploadFile,
    model: str = Form(None),
    language: str = Form(None),
    prompt: str = Form(None),
    temperature: float = Form(0.0),
    response_format: str = Form("json"),
    hotwords: str = Form(None),
    vad_filter: bool = Form(False),
    condition_on_previous_text: bool = Form(True),
    temperature_fallback: str = Form(None),
    authorization: str = Header(None),
):
    _check_auth(authorization)
    received = time.monotonic()
    data = file.file.read()

    # faster-whisper only retries a repetitive or low-confidence segment when
    # temperature is a sequence; a scalar silently disables that guard.
    temps = temperature
    if temperature_fallback:
        temps = tuple(float(t) for t in temperature_fallback.split(",") if t.strip())

    with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
        tmp.write(data)
        tmp.flush()
        with _decode_lock:
            waited = time.monotonic() - received
            segments, _info = _model.transcribe(
                tmp.name,
                language=language or None,
                initial_prompt=prompt or None,
                temperature=temps,
                hotwords=hotwords or None,
                vad_filter=vad_filter,
                condition_on_previous_text=condition_on_previous_text,
            )
            text = "".join(segment.text for segment in segments)

    # Timing only, never the text: this lands in `docker logs`.
    print(
        f"transcribe bytes={len(data)} lock_wait={waited:.2f}s total={time.monotonic() - received:.2f}s "
        f"vad={vad_filter} hotwords={'yes' if hotwords else 'no'} temps={len(temps) if isinstance(temps, tuple) else 1}",
        flush=True,
    )
    if response_format == "text":
        return PlainTextResponse(text)
    return {"text": text}
