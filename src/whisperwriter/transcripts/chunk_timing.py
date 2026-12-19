# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Per-chunk and per-file timing lines of the transcripts queue (#101), for diagnosing throughput.

job.run_job sends each sentence of a file (a chunk) to the engine and reports its timing here:
one line per chunk that gets an answer, and one summary line per file when the job ends.
Example lines:

    transcripts: timing kind=chunk file=9f2c41a0 chunk=3 audio_s=4.21 request_ms=812 encode_ms=n/a decode_ms=n/a gap_ms=37 backend=whispercpp device=CPU
    transcripts: timing kind=file file=9f2c41a0 audio_s=312.40 wall_s=44.10 rtf=0.141

- No line carries transcript text: this module never receives a chunk's text.
- The file key is the first 8 hex digits of the SHA-256 of the file's basename. A line can be
  matched to its file without the name itself, since a recording's name may carry personal data.
- encode_ms and decode_ms are always n/a for now: neither whisper.cpp's reply (text or
  verbose_json) nor the CTranslate2 segments carry server-side timing, so there is nothing to log.
- The gap of a chunk runs from the previous chunk's response (for the first chunk, from the start
  of the file) to the start of its request: the time the engine sat idle between two requests,
  the engine gate's wait included.
- The clock and the log are injected, so the tests run on a fake clock. Nothing here touches Qt.
"""
import hashlib
import os

PREFIX = 'transcripts: timing'
NOT_REPORTED = 'n/a'
KEY_HEX_DIGITS = 8


def file_key(source_path):
    """The short key a file's lines carry: the first 8 hex digits of the SHA-256 of its basename."""
    name = os.path.basename(source_path)
    return hashlib.sha256(name.encode('utf-8')).hexdigest()[:KEY_HEX_DIGITS]


def _token(value):
    """A label as one key=value token: whitespace becomes '_' (a GPU's name has spaces)."""
    text = '_'.join(str(value).split()) if value is not None else ''
    return text or 'unknown'


def engine_label(engine):
    """(backend, device) of the engine that answered a chunk, as the line names them.

    The whisper.cpp backend object always has a `device_name` attribute: None until its server
    has started, then the device the server computes on. A CTranslate2 model names its device on
    `model.device`, the attribute transcription._engine_device reads. Anything else, such as a
    test double, is 'unknown'. The backend names are transcription.BACKEND_WHISPERCPP and
    BACKEND_CTRANSLATE2."""
    if hasattr(engine, 'device_name'):
        return 'whispercpp', _token(engine.device_name)
    device = getattr(getattr(engine, 'model', None), 'device', None)
    if device is not None:
        return 'ctranslate2', _token(device)
    return 'unknown', 'unknown'


class FileTiming:
    """The timing lines of one file's run. Created when the job starts; `chunk()` once for each
    chunk that gets an answer, and `summary()` once when the job ends.

    `clock()` is a monotonic clock in seconds, `log(line)` receives each line."""

    def __init__(self, source_path, *, clock, log):
        self.key = file_key(source_path)
        self._clock = clock
        self._log = log
        self.started = clock()
        self._previous_response = self.started

    def now(self):
        return self._clock()

    def chunk(self, index, audio_s, request_started, responded, engine):
        """One chunk's line. `request_started` and `responded` are clock readings taken around the
        request that was answered; `index` counts the chunks this run transcribes, from 0."""
        gap_ms = (request_started - self._previous_response) * 1000.0
        request_ms = (responded - request_started) * 1000.0
        backend, device = engine_label(engine)
        self._log(f'{PREFIX} kind=chunk file={self.key} chunk={index} audio_s={audio_s:.2f} '
                  f'request_ms={request_ms:.0f} encode_ms={NOT_REPORTED} '
                  f'decode_ms={NOT_REPORTED} gap_ms={gap_ms:.0f} backend={backend} device={device}')
        self._previous_response = responded

    def summary(self, audio_s):
        """The file's summary line. `audio_s` is the decoded audio length, or None when the file
        did not finish: the wall time of a part of a file must not be set against all of its
        audio, so the audio and the realtime factor are then n/a."""
        wall_s = self._clock() - self.started
        if audio_s:
            audio, rtf = f'{audio_s:.2f}', f'{wall_s / audio_s:.3f}'
        else:
            audio = rtf = NOT_REPORTED
        self._log(f'{PREFIX} kind=file file={self.key} audio_s={audio} wall_s={wall_s:.2f} '
                  f'rtf={rtf}')
