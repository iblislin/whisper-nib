# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Live preview while recording, made by our whisper.cpp fork's server (#208).

The whisper-server that transcribes the take also serves /stream/* when it was started with the
preview's adapter (whispercpp_backend, whispercpp_preview). `ServerPreviewWorker` sends it the sound
of the take that is being recorded and hands on the text it answers with: the committed part, which
no longer changes, and the provisional part after it. It takes frames through feed(), reset() and
close(), and what it shows is never typed: the recorder still hands the whole take to transcribe().
(The PyTorch preview it was written after is in tools/whisper_stream.py, for research.)

What the server does, and this module does not: the cut at 30 s, the encoder, the decoder, local
agreement. This module only decides WHEN to send: at the moment the next step has its sound, so
about one request per 2 s of sound. After the server cut a piece, the app does not know exactly
where, so it asks every RETRY_S until the next step comes and knows it from then on.

Threading: the recorder only puts frames in a queue. Every request runs on the worker's daemon
thread, except the cancel: close() starts a thread for that one, because the worker may be waiting
for a feed. The takes of one process use the server one after another (`_one_take`).

Take numbers: the server gives every take a number, and feed and cancel carry it, so a cancel that
arrives late cannot end the next take.

Any failure (the server is gone, an error, SLOW_STEPS slow steps in a row) ends the preview for the
recording, with one line in the log. The log never has text from an answer.
"""
import http.client
import json
import logging
import queue
import threading

import numpy as np

from whisperwriter import whispercpp_preview

log = logging.getLogger('whisper_stream')

SAMPLE_RATE = 16000
# The server's schedule: blocks of 2 s with 2 s of look-ahead and EDGE s of sound after them, and a
# piece is closed by the step that reads CUT_AFTER + 2 s of it.
BLOCK_S = 2.0
LOOK_S = 2.0
EDGE_S = 0.03
CUT_AFTER = 24.0
STEP_BUDGET_S = BLOCK_S         # one step per 2 s of sound
SLOW_STEPS = 3                  # steps over budget in a row that end the preview for the take

MAX_FEED = 60 * SAMPLE_RATE     # samples in one request (the server's max_feed_bytes)
RETRY = SAMPLE_RATE // 10       # more sound before asking again for a step that was not due yet
FEED_TIMEOUT_S = 20.0           # a server that does not answer a feed by then hangs
CONTROL_TIMEOUT_S = 10.0        # begin and reset wait for a running encoder block at most
CANCEL_TIMEOUT_S = 2.0

_RESET = object()
_STOP = object()

_one_take = threading.Lock()    # held by the worker that talks to the server


class StreamError(Exception):
    """The server refused a request. The message has its status words and codes, never text."""


class ServerPreviewWorker:
    """One recording's live preview from `engine` (a WhisperCppBackend whose `preview` is ready).

    `emit(committed, provisional)` gets the preview of the whole utterance each time it changes. It is
    called on the worker's thread and never after close().
    """

    def __init__(self, engine, emit, budget_s=STEP_BUDGET_S, slow_steps=SLOW_STEPS):
        self._engine = engine
        self._server = engine.server    # a restarted server is another object: not this recording's
        self._emit = emit
        self._budget_s = budget_s
        self._slow_steps = slow_steps
        self._queue = queue.SimpleQueue()
        self._lock = threading.Lock()   # `_take` against `_cancelled`; never held over a request
        self._cancelled = threading.Event()
        self._take = None               # the server's number of the current take
        self._shown = ('', '')
        self.failed = False
        self.step_seconds = []
        self._thread = threading.Thread(target=self._run, name='whisper-stream-server', daemon=True)
        self._thread.start()

    # -- called by the recorder ---------------------------------------------------------------

    def feed(self, frame):
        """One int16 frame of the take (not copied: the recorder never writes to it again)."""
        if not self.failed:
            self._queue.put(frame)

    def reset(self):
        """The next frames start a new utterance (continuous mode: a segment was cut)."""
        self._queue.put(_RESET)

    def close(self, wait_s=0.0):
        """End the recording's preview: nothing is emitted from now on and the server is told to stop.
        Returns at once; the engine's next request waits a moment for the server's answer, so the
        stream is cancelled before the take is transcribed. `wait_s` (tests) waits for the worker's
        thread."""
        with self._lock:
            self._cancelled.set()
            take = self._take
        self._queue.put(_STOP)
        if take is not None:
            answered = threading.Event()

            def cancel():
                self._cancel(take)
                answered.set()
            self._engine.stream_ending = answered
            threading.Thread(target=cancel, name='whisper-stream-cancel', daemon=True).start()
        if wait_s:
            self._thread.join(wait_s)

    def is_alive(self):
        return self._thread.is_alive()

    # -- requests -----------------------------------------------------------------------------

    def _post(self, route, body=b'', timeout=CONTROL_TIMEOUT_S):
        """The JSON object the server answers a POST with. Directly to 127.0.0.1, never by a proxy."""
        connection = http.client.HTTPConnection('127.0.0.1', self._server.port, timeout=timeout)
        try:
            connection.request('POST', f'/stream/{route}', body, {
                'Content-Type': 'application/octet-stream', 'Connection': 'close'})
            response = connection.getresponse()
            try:
                answer = json.loads(response.read())
            except ValueError:
                answer = None
        finally:
            connection.close()
        if not isinstance(answer, dict):
            raise StreamError(f'HTTP {response.status}, not JSON')
        if response.status != 200:
            raise StreamError(f'HTTP {response.status}, status {answer.get("status")}, '
                              f'code {answer.get("code")}')
        return answer

    def _begin(self, route):
        """Start a take (`begin`, or `reset` when there is one)."""
        take = self._post(route)['take']
        with self._lock:
            self._take = take
            late = self._cancelled.is_set()     # close() did not know this number
        if late:
            self._cancel(take)

    def _cancel(self, take):
        try:
            self._post(f'cancel?take={take}', timeout=CANCEL_TIMEOUT_S)
        except Exception as e:      # noqa: BLE001 -- the server is gone or busy: nothing to end
            log.info('whisper stream: the preview could not be cancelled (%s)', type(e).__name__)

    # -- the worker's thread --------------------------------------------------------------------

    def _run(self):
        with _one_take:
            try:
                self._serve()
            except Exception as e:      # noqa: BLE001 -- any failure means: no preview
                if not self._cancelled.is_set():
                    # the type, and our own words: an answer's text must not reach the log
                    self._give_up(str(e) if isinstance(e, StreamError) else type(e).__name__)

    def _serve(self):
        self._start_over()
        while True:
            item = self._queue.get()
            while item is not None:     # everything that waits, so a backlog is one request
                if self._cancelled.is_set():
                    return
                if item is _RESET:
                    if not self._send():
                        return
                    self._next_utterance()
                else:
                    self._waiting.append(item)
                    self._have += len(item)
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    item = None
            if not self._send():
                return

    def _start_over(self):
        # All in samples from the start of the utterance.
        self._waiting = []      # frames not sent yet
        self._have = 0          # received
        self._sent = 0
        self._piece = 0         # the current piece starts here or later (exactly here before a cut)
        self._step = 1          # the piece's next step
        self._due = _need(1)    # with this much sound the next request makes sense

    def _next_utterance(self):
        self._start_over()
        if self._shown != ('', ''):
            self._shown = ('', '')
            self._say('', '')
        if self._take is not None:      # else nothing of the segment was sent
            self._begin('reset')

    def _send(self):
        """Send the sound received so far if a step may be due. False when the preview is over."""
        while self._have >= self._due:
            if self._cancelled.is_set():
                return False
            if self._take is None:
                self._begin('begin')
                if self._cancelled.is_set():
                    return False
            sound = np.concatenate(self._waiting)
            now, later = sound[:MAX_FEED], sound[MAX_FEED:]
            self._waiting = [later] if later.size else []
            answer = self._post(f'feed?take={self._take}', now.astype('<i2').tobytes(), FEED_TIMEOUT_S)
            self._sent += now.size
            steps = answer['steps']
            self._schedule(steps)
            if not self._fast_enough(steps):
                return False
            shown = (answer['committed'], answer['provisional'])
            if shown != self._shown:
                self._shown = shown
                self._say(*shown)
        return True

    def _schedule(self, steps):
        """When to send next, from the steps the server ran on what it has."""
        for step in steps:
            if step['event'] == 'cut':
                self._piece += int(CUT_AFTER * SAMPLE_RATE)     # the earliest place it may have cut at
                self._step = 1
            else:
                self._step = step['step'] + 1
        # the next step did not run on the sound sent, so its piece starts late enough for that
        self._piece = max(self._piece, self._sent - _need(self._step))
        self._due = max(self._piece + _need(self._step), self._sent + RETRY)

    def _fast_enough(self, steps):
        """Note the steps' times; False (and the preview ended) after `slow_steps` slow ones in a row."""
        self.step_seconds += [(s['block_ms'] + s['decoder_ms']) / 1000.0 for s in steps]
        recent = self.step_seconds[-self._slow_steps:]
        if len(recent) == self._slow_steps and all(s > self._budget_s for s in recent):
            self._give_up(f'{self._slow_steps} steps in a row took longer than {self._budget_s:.1f} s')
            return False
        return True

    def _give_up(self, why):
        self.failed = True
        log.warning('whisper stream: %s; no preview for this take', why)
        self._waiting = []
        if self._shown != ('', ''):
            self._say('', '')
        with self._lock:
            take, self._take = self._take, None
        if take is not None:
            self._cancel(take)

    def _say(self, committed, provisional):
        if not self._cancelled.is_set():
            self._emit(committed, provisional)


def need(step):
    """Seconds of a piece's sound that its step `step` (1-based) reads."""
    return step * BLOCK_S + LOOK_S + EDGE_S


def _need(step):
    return int(round(need(step) * SAMPLE_RATE))


def state(engine):
    """The whispercpp_preview.State for the recording about to start with `engine`. Never raises."""
    try:
        from whisperwriter.utils import ConfigManager
        if not ConfigManager.get_config_value('misc', 'whisper_stream_preview'):
            return whispercpp_preview.State(False, whispercpp_preview.OFF)
        return whispercpp_preview.state(ConfigManager.get_config_section('model_options'), True, engine)
    except Exception:
        log.exception('whisper stream: could not check the setting / engine')
        return whispercpp_preview.State(False, whispercpp_preview.OFF)


def start_for_take(engine, emit):
    """A worker for the recording about to start, for an `engine` whose state() is ready.
    `emit(take, committed, provisional)`: `take` is the app's own take id, which the label checks
    (streaming_partials.begin_take), not the server's number."""
    from whisperwriter import streaming_partials
    take = streaming_partials.begin_take()
    return ServerPreviewWorker(
        engine, lambda committed, provisional: emit(take, committed, provisional))
