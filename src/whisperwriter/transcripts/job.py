# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The offline transcriber's job pipeline (#14, plan Task 8): one media file in, timed cues out.

`run_job` is the body of the worker thread. It decodes the file to a temp PCM file, cuts it into
sentences (segmenter), sends each sentence to the engine through the engine gate, shapes the
answer into cues (subtitles.shape_cue) and reports everything through `JobEvents`. It never
touches the transcript store, recordings/index.tsv or the correction files: the queue
(queue.TranscriptQueue, on the GUI thread) is the only writer, which is the single-writer rule
(plan Review Focus 1).

The WAV of a recording (#216) gets no temp file: FFmpeg's output is cut as it comes, and the sound of
each sentence is read from the WAV itself.

A job survives the engine going away: when `engine()` has nothing to give (API mode, no model,
a rebuild in flight) the job waits and retries the same sentence, telling the window why
(`waiting`), instead of failing (spec 5.3.1, plan open question 9).

Reasons `waiting` carries, as the `unavailable()` callable names them:

    api         the settings use the API, a transcript needs the local engine
    no_model    no model file yet
    reloading   the engine is being rebuilt (also what a bare None without a reason means)
    error       the engine failed to start
    ''          the engine is back: clears the notice
"""
import os
import time

import numpy as np
from PySide6.QtCore import QObject, Signal

from whisperwriter import engine_gate
from whisperwriter.transcripts import (chunk_timing, failure, media, segmenter, session_audio, store,
                                       subtitles)

SAMPLE_RATE = media.SAMPLE_RATE
WAIT_RETRY_S = 0.5          # how long a job waits for the engine before asking again
WAIT_POLL_S = 0.05          # how often that wait looks at `cancelled()`

PHASE_DECODING = 'decoding'
PHASE_TRANSCRIBING = 'transcribing'


class JobEvents(QObject):
    """What a job reports. Emitted from the worker thread; a slot that is a method of a
    QObject on the GUI thread is therefore called queued, on the GUI thread."""

    phase = Signal(str)                 # PHASE_DECODING, PHASE_TRANSCRIBING
    progress = Signal(float, float)     # processed_s, total_s (0.0 when the length is unknown)
    waiting = Signal(str)               # a reason from the module docstring; '' = engine is back
    engineChanged = Signal()            # the engine in use is not the one of the last sentence
    cues = Signal(object, float)        # list[TranscriptCue] of one sentence, processed_s
    finished = Signal(str, object)      # store.DONE / FAILED / CANCELLED, error text or None


class _Cancelled(Exception):
    pass


def _wait(seconds, cancelled):
    """Sleep `seconds`, looking at `cancelled()` often; raises _Cancelled when it turns true."""
    deadline = time.monotonic() + seconds
    while True:
        if cancelled():
            raise _Cancelled()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(WAIT_POLL_S, left))


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def shape_pieces(pieces, span, last_end):
    """Absolute, monotonic, at-most-seven-second cues of one sentence's engine answer.

    `pieces` are TimedText relative to the start of the sentence's audio. Each is moved by the
    span start, clamped to the span and to `last_end` (the end of the previous cue), and cut by
    subtitles.shape_cue. Returns (list[TranscriptCue], new last_end).
    """
    lo = span.start / SAMPLE_RATE
    hi = span.end / SAMPLE_RATE
    out = []
    for piece in pieces:
        text = piece.text.strip()
        if not text:
            continue
        start = min(max(piece.start + lo, lo, last_end), hi)
        end = min(max(piece.end + lo, start), hi)
        for cue in subtitles.shape_cue(start, end, text):
            out.append(store.TranscriptCue(cue.start, cue.end, cue.text))
        last_end = end
    return out, last_end


def _attempt(audio, engine, unavailable, transcribe, context):
    """One try at a sentence, with the gate held. Returns (pieces, model, None) when it
    worked and (None, None, reason) when the engine is not there."""
    from whisperwriter import models
    model = engine()
    if model is None:
        return None, None, unavailable() or 'reloading'
    try:
        return transcribe(audio, model, context=context or None), model, None
    except models.NoModel:
        return None, None, unavailable() or 'no_model'
    except Exception:
        # The engine changed under the call (API mode switched on, a rebuild): that is a pause,
        # like any other loss of the engine. Anything else is a real failure of the sentence.
        reason = unavailable()
        if reason is None and engine() is model:
            raise
        return None, None, reason or 'reloading'


class SentenceSender:
    """Sends one sentence after another to the engine, each as often as it takes to get an answer.

    Shared by the job of a file and the job of a running recording (live_job, #218). `enter` is
    the gate's level of the caller (`gate.transcript` or `gate.recording`), `events` has the
    signals `waiting(str)` and `engineChanged()`, `now()` is the clock of the two readings that
    `send` returns, `wait(seconds, cancelled)` sleeps until the engine is asked again.
    """

    def __init__(self, *, enter, engine, unavailable, transcribe, events, now, wait=_wait):
        self._enter = enter
        self._engine = engine
        self._unavailable = unavailable
        self._transcribe = transcribe
        self._events = events
        self._now = now
        self._wait = wait
        self._model = None              # the engine of the last answer
        self._reason_shown = ''

    def send(self, audio, context, cancelled):
        """(pieces, model, request started, responded) of one sentence; raises _Cancelled when
        `cancelled()` turns true before the request, and what the engine raised when it failed."""
        while True:
            if cancelled():
                raise _Cancelled()
            with self._enter(cancelled) as entered:
                if not entered:
                    raise _Cancelled()
                request_started = self._now()
                pieces, model, reason = _attempt(audio, self._engine, self._unavailable,
                                                 self._transcribe, context)
                responded = self._now()
            if pieces is not None:
                break
            self._show(reason)
            self._wait(WAIT_RETRY_S, cancelled)
        self._show('')
        if self._model is not None and model is not self._model:
            self._events.engineChanged.emit()
        self._model = model
        return pieces, model, request_started, responded

    def _show(self, reason):
        if reason != self._reason_shown:
            self._reason_shown = reason
            self._events.waiting.emit(reason)


def run_job(source_path, *, ffmpeg, engine, unavailable, transcribe=None, gate=None, events,
            cancelled, resume_after_s=0.0, low_priority=False, clock=time.monotonic, log=None,
            recording=False):
    """Transcribe `source_path`, reporting through `events`; always ends with `finished`.

    `engine()` returns the running engine or None, `unavailable()` says why it is None (see the
    module docstring). `transcribe(audio, model, context=...)` defaults to
    transcription.transcribe_timed, `gate` to engine_gate.GATE. `cancelled()` is polled
    everywhere the job waits. `resume_after_s` skips the sentences that end at or before it
    (a resumed, interrupted job): the whole file is still decoded and cut, so the sentences
    are exactly those of the first run. `low_priority` (#79) runs the FFmpeg probe and decode
    at low CPU priority (the thread's own priority is the caller's: queue._thread_main).
    `clock` (monotonic seconds) and `log` (one line per call) are the timing lines' clock and
    sink (#101, chunk_timing): time.monotonic and ConfigManager.console_print by default.
    `recording`: `source_path` is the closed WAV of a session_audio.SessionWriter; no temp file.

    The error in `finished` is a MediaError's text (`no_audio`, `decode_failed: <ffmpeg's last
    line>`, `no_ffmpeg: ...`), a SessionAudioError's (`io: ...`, `bad_file: ...`), `engine_lost` or
    `<ExceptionName>: <message>` (see `failure`).
    """
    if transcribe is None:
        from whisperwriter import transcription
        transcribe = transcription.transcribe_timed
    if gate is None:
        gate = engine_gate.GATE
    if log is None:
        from whisperwriter.utils import ConfigManager
        log = ConfigManager.console_print
    timing = chunk_timing.FileTiming(source_path, clock=clock, log=log)
    status, error = store.DONE, None
    pcm_path = None
    samples = None
    audio_s = None
    try:
        events.phase.emit(PHASE_DECODING)
        if recording:
            samples, spans = _cut_recording(source_path, ffmpeg, events, cancelled, low_priority)
            audio_s = len(samples) / SAMPLE_RATE
            _transcribe(samples, engine, unavailable, transcribe, gate, events, cancelled,
                        resume_after_s, timing, spans)
            return                      # `finished` comes from the finally clause
        total = media.probe_duration(source_path, ffmpeg, low_priority=low_priority) or 0.0
        events.progress.emit(0.0, total)
        pcm_path = media.temp_pcm_path()
        count = media.decode_to_pcm(
            source_path, ffmpeg, pcm_path,
            lambda seconds: events.progress.emit(min(seconds, total) if total else seconds, total),
            cancelled, low_priority=low_priority)
        if count > 0:
            audio_s = count / SAMPLE_RATE
            samples = np.memmap(pcm_path, dtype=np.int16, mode='r')
            _transcribe(samples, engine, unavailable, transcribe, gate, events, cancelled,
                        resume_after_s, timing)
    except (_Cancelled, media.MediaError, session_audio.SessionAudioError) as e:
        if isinstance(e, _Cancelled) or e.kind == 'cancelled':
            status = store.CANCELLED
        else:
            status, error = store.FAILED, failure.Stored(str(e), e)
            log(f'transcripts: the sound could not be read: {e.kind}')      # the rest can hold a path
    except Exception as e:
        status, error = store.FAILED, failure.error_of(e)
        if error == failure.ENGINE_LOST:
            log(f'transcripts: the engine was lost: {failure.detail(e)}')
        else:
            import traceback
            traceback.print_exc()
    finally:
        samples = None              # release the mapping first: Windows cannot delete a mapped file
        if pcm_path:
            _remove(pcm_path)
        timing.summary(audio_s if status == store.DONE else None)
        events.finished.emit(status, error)


def _after(start_at, spans):
    """The spans without the sound before `start_at`, which has its text already.

    A no-op for a file: it is cut the same way each time, so no span lies across that place. The text
    of a recording can begin with live_segmenter, which cuts at other places (#218). What is left of
    such a span is dropped when it is too short to be speech."""
    shortest = segmenter.MIN_SPEECH_MS * SAMPLE_RATE // 1000
    out = []
    for span in spans:
        if span.start < start_at:
            span = segmenter.Span(start_at, span.end)
            if span.end - span.start < shortest:
                continue
        out.append(span)
    return out


def _cut_recording(path, ffmpeg, events, cancelled, low_priority):
    """(the sound, its sentences) of a recording. The whole sound is read once, for its levels: from
    FFmpeg, which is about ten times faster than our own exact resampler, or without FFmpeg from the
    WAV. After that only the sentence that goes to the engine is read."""
    sound = session_audio.RecordingSound(path)
    total = len(sound) / SAMPLE_RATE
    events.progress.emit(0.0, total)

    def on_read(end):
        if cancelled():
            raise _Cancelled()
        events.progress.emit(end / SAMPLE_RATE, total)
    try:
        with media.PcmStream(path, ffmpeg, len(sound), cancelled, on_read, low_priority) as stream:
            return sound, segmenter.split_sentences(stream)
    except media.MediaError:
        pass                            # after a cancel on_read() raises at once
    return sound, segmenter.split_sentences(session_audio.RecordingSound(path, on_read))


def _transcribe(samples, engine, unavailable, transcribe, gate, events, cancelled,
                resume_after_s, timing, spans=None):
    total = len(samples) / SAMPLE_RATE
    events.phase.emit(PHASE_TRANSCRIBING)
    events.progress.emit(resume_after_s, total)
    # round(): int() can give one sample less (32480 / 16000), and the last sentence comes twice
    start_at = round(resume_after_s * SAMPLE_RATE)
    if spans is None:
        spans = segmenter.split_sentences(samples, start_at=start_at)
    spans = _after(start_at, spans)
    sender = SentenceSender(enter=gate.transcript, engine=engine, unavailable=unavailable,
                            transcribe=transcribe, events=events, now=timing.now)
    context = ''
    last_end = 0.0
    for index, span in enumerate(spans):
        audio = np.array(samples[span.start:span.end])      # a copy: no view of the mapping lives on
        pieces, model, request_started, responded = sender.send(audio, context, cancelled)
        timing.chunk(index, (span.end - span.start) / SAMPLE_RATE, request_started, responded,
                     model)
        cues, last_end = shape_pieces(pieces, span, last_end)
        if cues:
            context = cues[-1].text
        processed_s = span.end / SAMPLE_RATE
        events.cues.emit(cues, processed_s)
        events.progress.emit(processed_s, total)
