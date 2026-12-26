# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The PyTorch live preview (#71 stage 1, docs/research/streaming-integration.md): the reference that the
one in whisper.cpp was written after, kept for research. Until 0.4 it was a part of the program, which
has the preview of whisper-server alone since #272 (src/whisperwriter/whisper_stream_wcpp.py;
tests/test_whisper_stream.py holds the two schedules together).

A Whisper model with a block-wise encoder (whisper_stream_engine.py, PyTorch on an NVIDIA GPU)
listens to 30 ms frames. Every 2 s of sound one step runs: the new 2 s block is encoded once with its
2 s look-ahead, the decoder reads the finished blocks, and local agreement makes text final. The
preview has two parts, sent together: the FINAL text (it no longer changes) and the PROVISIONAL text
after it (it may still change).

The model folder is `<models dir>/whisper-stream/` (see `find_model`): `encoder.pt`, the trained
encoder weights (a state dict of the encoder, as `tools/streaming-c` trains it), and `base/`, the
stock Whisper large-v3-turbo in the transformers format (config, weights, tokenizer and
preprocessor files). An optional `stream.json` holds the decoding rule (see RULE_DEFAULTS).

Threading: the caller only calls `PreviewWorker.feed()` (one queue put). Everything else runs on the
worker's daemon thread. An exception on the worker is logged once and ends the preview for that take;
it never reaches the caller. A step that takes longer than the 2 s of sound it covers SLOW_STEPS times in a row ends the preview for the
take as well: it would only fall further behind. `close()` never waits, and stops a step that is
running at its next token.

The cut of a long take into pieces of at most 30 s is causal (the prototype's rule): the step that
reads CUT_AFTER + 2 s of a piece closes it at the quietest 100 ms between CUT_AFTER s and the end of
what that step reads, never later sound.
"""
import json
import logging
import os
import queue
import threading
import time

import numpy as np

log = logging.getLogger('whisper_stream')

MODEL_FOLDER = 'whisper-stream'
ENCODER_FILE = 'encoder.pt'
BASE_FOLDER = 'base'
RULE_FILE = 'stream.json'
SAMPLE_RATE = 16000

# The block layout the encoder was trained for (tools/streaming-c): 50 encoder frames per second,
# blocks of 2 s, 2 s of look-ahead; the convolutions and the STFT need EDGE s of sound after a block.
FPS = 50
CHUNK = 100
LOOK = 100
EDGE = 0.03
CUT_AFTER = 24.0
# The decoding rule pad1-e: the decoder also reads the look-ahead and 1 s of silence after it, and
# may say nothing at all.
RULE_DEFAULTS = {'pad': 1.0, 'empty': True, 'cut_after': CUT_AFTER}

STEP_BUDGET_S = CHUNK / FPS     # one step per 2 s of sound
SLOW_STEPS = 3                  # steps over budget in a row that end the preview for the take
CLOSE_WAIT_S = 0.0              # the caller never waits for the worker

_RESET = object()
_STOP = object()


class Cancelled(Exception):
    """The take ended while a step was running: the step was abandoned at a token."""


# -- the step schedule (pure; the engine only decodes) ------------------------------------------

def need(k):
    """Seconds of a piece's sound that its step k (1-based, not the last) reads: k blocks, the
    look-ahead and the edge."""
    return (k * CHUNK + LOOK) / FPS + EDGE


def closes(k, cut_after=CUT_AFTER):
    """Whether step k of a piece closes it instead of decoding: the sound it reads reaches
    cut_after + 2 s, or 30 s."""
    return need(k) >= cut_after + 2.0 or need(k) > 29.5


def quiet_cut(x, k, cut_after=CUT_AFTER):
    """Where step k closes the piece x (samples from its start): the middle of the quietest 100 ms
    between cut_after and need(k). It reads only what step k reads anyway, never later sound."""
    lo, hi, w = int(cut_after * SAMPLE_RATE), min(len(x), int(round(need(k) * SAMPLE_RATE))), SAMPLE_RATE // 10
    region = x[lo:hi]
    energy = [float(np.mean(region[i:i + w] ** 2)) for i in range(0, max(1, len(region) - w + 1), w)]
    return lo + int(np.argmin(energy)) * w + w // 2


# -- the model folder ----------------------------------------------------------------------------

def model_dir(environ=None):
    from whisperwriter import models        # src/ is on the caller's path
    return os.path.join(models.models_dir(environ), MODEL_FOLDER)


def find_model(folder):
    """{'encoder', 'base', 'rule'} of a complete model folder, else None. 'rule' is RULE_DEFAULTS
    updated with the folder's stream.json (an unreadable one is no model)."""
    if not folder:
        return None
    encoder = os.path.join(folder, ENCODER_FILE)
    base = os.path.join(folder, BASE_FOLDER)
    if not os.path.isfile(encoder) or not os.path.isfile(os.path.join(base, 'config.json')):
        return None
    rule = dict(RULE_DEFAULTS)
    path = os.path.join(folder, RULE_FILE)
    if os.path.isfile(path):
        try:
            with open(path, encoding='utf-8') as f:
                given = json.load(f)
            rule.update({k: given[k] for k in RULE_DEFAULTS if k in given})
        except (OSError, ValueError, TypeError):
            log.warning('whisper stream: %s cannot be read; no model', RULE_FILE)
            return None
    return {'encoder': encoder, 'base': base, 'rule': rule}


# -- one take ----------------------------------------------------------------------------------

class PreviewWorker:
    """One take's live preview on a daemon thread.

    `engine_source()` returns the engine (it may block while the model loads); it is called on the
    worker thread. The engine's `new_piece()` gives a piece whose `step(x, k, last, cancelled)`
    decodes step k over the piece's sound x (float32, 16 kHz, from the piece's start) and returns
    (final text, provisional text); `cancelled()` true makes it raise Cancelled at its next token.
    `emit(final, provisional)` gets the whole take's preview each time it changes.
    """

    def __init__(self, engine_source, emit, cut_after=CUT_AFTER, budget_s=STEP_BUDGET_S,
                 slow_steps=SLOW_STEPS, clock=time.monotonic):
        self._source = engine_source
        self._emit = emit
        self._cut_after = cut_after
        self._budget_s = budget_s
        self._slow_steps = slow_steps
        self._clock = clock
        self._queue = queue.SimpleQueue()
        self._cancelled = threading.Event()
        self.failed = False
        self.step_seconds = []      # how long each step took (for the log and the tests)
        self._thread = threading.Thread(target=self._run, name='whisper-stream', daemon=True)
        self._thread.start()

    # -- called by the recorder -------------------------------------------------------------

    def feed(self, frame):
        """One int16 frame of the take (not copied: the recorder never writes to it again)."""
        self._queue.put(frame)

    def reset(self):
        """The next frames start a new utterance (continuous mode: a segment was cut)."""
        self._queue.put(_RESET)

    def close(self, wait_s=CLOSE_WAIT_S):
        """End the take by CANCELLING it: the backlog is dropped, a running step stops at its next
        token, and nothing is emitted from now on. Waits at most `wait_s` (default: not at all)."""
        self._cancelled.set()
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
        self._queue.put(_STOP)
        if wait_s:
            self._thread.join(wait_s)

    def is_alive(self):
        return self._thread.is_alive()

    # -- the worker thread ------------------------------------------------------------------

    def _run(self):
        try:
            engine = self._source()
        except Exception:
            log.exception('whisper stream: the model could not be loaded; no preview for this take')
            self.failed = True
            return
        self._engine = engine
        self._start_utterance()
        while True:
            item = self._queue.get()
            if item is _STOP or self._cancelled.is_set():
                return
            if self.failed:
                continue
            try:
                for kind in self._take_more(item):
                    if kind is _RESET:
                        self._start_utterance(say=True)
                    elif not self._steps():
                        return
            except Cancelled:
                return
            except Exception:
                log.exception('whisper stream: a step failed; no preview for this take')
                self.failed = True

    def _start_utterance(self, say=False):
        self._piece = self._engine.new_piece()
        self._chunks, self._have, self._k, self._done = [], 0, 1, ''
        if say and self._shown != ('', ''):
            self._say('', '')
        self._shown = ('', '')

    def _take_more(self, first):
        """Append `first` and every frame already waiting to the utterance; a reset met on the way
        is yielded in order (the frames before it are stepped first). Yields None for 'step now'."""
        item = first
        while True:
            if item is _RESET:
                yield None
                yield _RESET
            elif item is not _STOP:
                self._chunks.append(item)
                self._have += len(item)
            if self._cancelled.is_set():
                return
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is _STOP:
                break
        yield None

    def _sound(self):
        if len(self._chunks) != 1:
            joined = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.int16)
            self._chunks = [joined]
        return self._chunks[0]

    def _steps(self):
        """Run every step the sound received so far allows. False when the preview ended."""
        cut_after = self._cut_after
        while self._have >= need(self._k) * SAMPLE_RATE:
            if self._cancelled.is_set():
                return False
            x = self._sound().astype(np.float32) / 32768.0
            started = self._clock()
            if closes(self._k, cut_after):
                cut = quiet_cut(x, self._k, cut_after)
                final, _ = self._piece.step(x[:cut], self._k, True, self._cancelled.is_set)
                rest = self._sound()[cut:]
                self._done += final
                self._piece = self._engine.new_piece()
                self._chunks, self._have, self._k = [rest], len(rest), 1
                shown = (self._done, '')
            else:
                # never more than the step reads, so no later sound can reach what it shows
                upto = int(round(need(self._k) * SAMPLE_RATE))
                final, provisional = self._piece.step(x[:upto], self._k, False, self._cancelled.is_set)
                self._k += 1
                shown = (self._done + final, provisional)
            if not self._timed(self._clock() - started):
                return False
            if shown != self._shown:
                self._shown = shown
                self._say(*shown)
        return True

    def _timed(self, seconds):
        """Note a step's time; False (and the preview cleared) after SLOW_STEPS slow ones in a row."""
        self.step_seconds.append(seconds)
        recent = self.step_seconds[-self._slow_steps:]
        if len(recent) == self._slow_steps and all(s > self._budget_s for s in recent):
            log.warning('whisper stream: %d steps in a row took longer than %.1f s; no preview for '
                        'this take', self._slow_steps, self._budget_s)
            self.failed = True
            self._say('', '')
            return False
        return True

    def _say(self, final, provisional):
        """Emit unless the take was cancelled meanwhile (a cancelled take never speaks again)."""
        if not self._cancelled.is_set():
            self._emit(final, provisional)
