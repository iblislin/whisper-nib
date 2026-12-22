# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Live Whisper preview while recording (#71 stage 1, docs/research/streaming-integration.md).

A Whisper model with a block-wise encoder (whisper_stream_engine.py, PyTorch on an NVIDIA GPU)
listens to the same 30 ms frames the recorder keeps. Every 2 s of sound one step runs: the new 2 s
block is encoded once with its 2 s look-ahead, the decoder reads the finished blocks, and local
agreement makes text final. The preview has two parts, sent together: the FINAL text (it no longer
changes) and the PROVISIONAL text after it (it may still change). The transcript box beside the REC
label draws the first in its normal colour and the second in grey.

The preview is only a preview (option A of the design's section 1.3): it is never typed. The
recorder still hands the whole take to `transcription.transcribe()` when the take ends, exactly as
without this module, so the pasted text is unchanged.

With `misc.whisper_stream_preview` on (the default since #235) it runs only on Linux when torch and
transformers can be imported, an NVIDIA GPU is present and the model folder is complete
(`available()`: no import, a few stat calls), and whisper-server does not make the preview itself
(#208). The preview then replaces the small CPU model of `streaming_partials` for the take.

The model folder is `<models dir>/whisper-stream/` (see `find_model`): `encoder.pt`, the trained
encoder weights (a state dict of the encoder, as `tools/streaming-c` trains it), and `base/`, the
stock Whisper large-v3-turbo in the transformers format (config, weights, tokenizer and
preprocessor files). An optional `stream.json` holds the decoding rule (see RULE_DEFAULTS).

Threading, as in streaming_partials: the recorder's loop only calls `PreviewWorker.feed()` (one
queue put). Everything else runs on the worker's daemon thread. The model is loaded once per process
(`shared_engine`), by the first take that wants it or by `preload()`; a failed load is remembered
and not retried, so a GPU that is too full is not tried again on every take. An exception on the
worker is logged once and ends the preview for that take; it never reaches the recorder. A step
that takes longer than the 2 s of sound it covers SLOW_STEPS times in a row ends the preview for the
take as well: it would only fall further behind. `close()` never waits, and stops a step that is
running at its next token.

The cut of a long take into pieces of at most 30 s is causal (the prototype's rule): the step that
reads CUT_AFTER + 2 s of a piece closes it at the quietest 100 ms between CUT_AFTER s and the end of
what that step reads, never later sound.
"""
import gc
import importlib.util
import json
import logging
import os
import queue
import sys
import threading
import time

import numpy as np

from whisperwriter.gc_hold import collector_held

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
GPU_LIMIT_GB = 3.0              # the most GPU memory the preview may take, and the free memory it needs
CLOSE_WAIT_S = 0.0              # the recorder never waits for the worker (the final text first)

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


# -- capability and setting ---------------------------------------------------------------------

def model_dir(environ=None):
    from whisperwriter import models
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


def nvidia_gpu_present():
    """An NVIDIA GPU with its driver loaded (Linux: the driver lists it under /proc). No import."""
    try:
        return bool(os.listdir('/proc/driver/nvidia/gpus'))
    except OSError:
        return False


def torch_importable():
    return all(importlib.util.find_spec(m) is not None for m in ('torch', 'transformers'))


def available(environ=None):
    """Linux, torch and transformers importable, an NVIDIA GPU, a complete model folder (cheap:
    no import, a few stat calls). Whether CUDA really works is known only when the model loads."""
    return (sys.platform.startswith('linux') and torch_importable() and nvidia_gpu_present()
            and find_model(model_dir(environ)) is not None)


def setting_on():
    from whisperwriter.utils import ConfigManager
    return bool(ConfigManager.get_config_value('misc', 'whisper_stream_preview'))


# -- the engine, once per process ---------------------------------------------------------------

_engine_lock = threading.Lock()
_engine = {}            # key -> engine, or the exception its load raised (not retried)


def _load_out_of_collections(load):
    """`load()` with the garbage collector off, and on success every object of the process moved
    to the permanent generation, which later collections do not walk.

    Why: a full collection walks every tracked object while it holds the GIL. torch, transformers
    and the model add about 370 000 of them, and one full collection over them took 0.13 s. The
    recorder's thread could not take its frames meanwhile, and the take lost blocks (1 in 4 real
    runs; a collection forced in the middle of a take made the callback 97 ms late and lost 3
    frames). While the model loads, the collections the load's own allocations set off grew to
    0.18 s each.

    The freeze is one list move, not a collection. It keeps the load's leftover cycles for the life
    of the process; everything else is freed by reference counting as before. A failed load freezes
    nothing, so its leftovers are collected.
    Measured once, in a driver with transcribe() stubbed and no GUI (so no other thread made
    garbage meanwhile): 5 228 small objects, lists, tuples, functions, no tensor, and collecting
    them freed no resident memory. In the app it is more: the GUI and recorder threads run during
    the 8-17 s load with the collector off, so their cyclic garbage of that window is kept too,
    and so is any object alive at the freeze that later dies in a cycle (reviewed 2026-12, not
    measured in the app). One freeze per process, so the cost is bounded, not growing.
    The collector is held with `gc_hold.collector_held`, the same helper
    ui/widgets/widget_lists.py uses on the GUI thread: the two overlap, and each saving and
    restoring `gc.isenabled()` by itself could leave the collector off for good."""
    with collector_held():
        got = load()
        gc.freeze()
        return got


def shared_engine(paths):
    """The engine for `paths`, loaded once per process (about 10 s with the warm-up). Raises the
    load's exception, then the same one again for every later take: a GPU that was too full is not
    tried again until the program restarts. The loaded model is kept out of later garbage
    collections (`_load_out_of_collections`)."""
    key = (paths['encoder'], paths['base'], tuple(sorted(paths['rule'].items())))
    with _engine_lock:
        got = _engine.get(key)
        if got is None:
            try:
                from whisperwriter import whisper_stream_engine
                got = _load_out_of_collections(
                    lambda: whisper_stream_engine.load(paths, gpu_gb=GPU_LIMIT_GB))
            except Exception as e:      # noqa: BLE001 -- any failure means: no preview
                got = e
            _engine[key] = got
    if isinstance(got, Exception):
        raise got
    return got


def preload():
    """Load the engine on a daemon thread when the setting is on and the capability is present, so
    the first take does not wait for it. Called after the transcription engine has loaded, never
    during its load (the two would compete for the disk and the GPU)."""
    try:
        if not setting_on():
            return None
        paths = find_model(model_dir())
        if paths is None or not available():
            return None
    except Exception:
        log.exception('whisper stream: could not check the setting / model')
        return None

    def load():
        try:
            shared_engine(paths)
        except Exception:
            log.exception('whisper stream: the model could not be loaded; no preview')
    thread = threading.Thread(target=load, name='whisper-stream-preload', daemon=True)
    thread.start()
    return thread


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


def start_for_take(emit):
    """A PreviewWorker for the take about to start, or None when the setting is off or the
    capability is missing (then nothing is imported, no thread is started and no take id is used:
    the caller falls back to streaming_partials, which begins the take).

    With a worker, the take's id comes from `streaming_partials.begin_take()`, the one counter the
    label checks: `emit(take, final, provisional)` gets it with each preview."""
    try:
        if not setting_on():
            return None
        paths = find_model(model_dir())
        if paths is None or not available():
            return None
        cut_after = float(paths['rule']['cut_after'])
    except Exception:
        log.exception('whisper stream: could not check the setting / model')
        return None
    from whisperwriter import streaming_partials
    take = streaming_partials.begin_take()
    return PreviewWorker(lambda: shared_engine(paths),
                         lambda final, provisional: emit(take, final, provisional),
                         cut_after=cut_after)
