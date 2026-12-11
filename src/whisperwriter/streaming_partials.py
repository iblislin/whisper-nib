# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Partial text while recording (issue #66 option B, milestone M0 prototype).

A small streaming transducer (our own weights, sherpa-onnx's `OnlineRecognizer`, CPU) listens to
the same 30 ms frames the recorder keeps and says what it has heard so far. The text goes to the
floating label only, greyed (`RecIndicator.set_partial`); it is never typed. The final text is
untouched: the recorder still hands the whole take to `transcription.transcribe()` when the take
ends, exactly as without this module (docs/superpowers/specs/2026-12-11-streaming-partials-design.md).

Off by default (`misc.streaming_partials`), and the setting is shown only when sherpa_onnx can be
imported AND a model folder is in place (the `streaming_partials` capability, `available()`).
`sherpa_onnx` itself is imported only by the worker thread of a take that uses it, never at start-up.

The model folder is `<models dir>/streaming-partials/`, holding icefall's streaming export:
`tokens.txt` and one `encoder-*.onnx`, `decoder-*.onnx`, `joiner-*.onnx` each (the `.int8.onnx`
variants are preferred when present).

Threading: the recorder's loop only calls `PartialsWorker.feed()` (one queue put). Everything else
runs on the worker's own daemon thread: building the recognizer (once per process, then cached),
feeding it, decoding and emitting. An exception there is logged once and ends the partials for
that take; it never reaches the recorder.
"""
import glob
import importlib.util
import logging
import os
import queue
import threading

import numpy as np

log = logging.getLogger('streaming_partials')

MODEL_FOLDER = 'streaming-partials'
PARTS = ('encoder', 'decoder', 'joiner')
SAMPLE_RATE = 16000
NUM_THREADS = 1                 # M0 measured RTF 0.05-0.06 on one desktop thread
MAX_FRAMES_PER_DECODE = 32      # frames drained from the queue before one decode (~1 s)
CLOSE_WAIT_S = 0.0              # the recorder never waits for the worker (the final text first)

_RESET = object()
_STOP = object()


def model_dir(environ=None):
    from whisperwriter import models
    return os.path.join(models.models_dir(environ), MODEL_FOLDER)


def find_model(folder):
    """{'tokens', 'encoder', 'decoder', 'joiner'} paths of a complete model folder, else None."""
    if not folder or not os.path.isfile(os.path.join(folder, 'tokens.txt')):
        return None
    paths = {'tokens': os.path.join(folder, 'tokens.txt')}
    for part in PARTS:
        found = sorted(glob.glob(os.path.join(glob.escape(folder), f'{part}-*.onnx')))
        int8 = [p for p in found if p.endswith('.int8.onnx')]
        if not found:
            return None
        paths[part] = (int8 or found)[0]
    return paths


def sherpa_importable():
    return importlib.util.find_spec('sherpa_onnx') is not None


def available(environ=None):
    """sherpa_onnx can be imported and a complete model folder is in place (cheap: no import)."""
    return sherpa_importable() and find_model(model_dir(environ)) is not None


def setting_on():
    from whisperwriter.utils import ConfigManager
    return bool(ConfigManager.get_config_value('misc', 'streaming_partials'))


# -- the recognizer -------------------------------------------------------------------------

_recognizer_lock = threading.Lock()
_recognizer_cache = {}


def sherpa_recognizer(paths):
    """A sherpa-onnx OnlineRecognizer for `paths`, built once per process (loading takes ~1 s)."""
    key = tuple(sorted(paths.items()))
    with _recognizer_lock:
        rec = _recognizer_cache.get(key)
        if rec is None:
            import sherpa_onnx
            rec = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=paths['tokens'], encoder=paths['encoder'], decoder=paths['decoder'],
                joiner=paths['joiner'], num_threads=NUM_THREADS, sample_rate=SAMPLE_RATE,
                feature_dim=80, decoding_method='greedy_search', provider='cpu')
            _recognizer_cache[key] = rec
        return rec


class PartialsWorker:
    """One take's partial recognition on a daemon thread.

    `recognizer_factory()` returns an object with sherpa-onnx's OnlineRecognizer interface
    (create_stream, is_ready, decode_stream, get_result); it is called on the worker thread.
    `emit(text)` gets the partial text each time it changes ('' after `reset()`).
    """

    def __init__(self, recognizer_factory, emit, sample_rate=SAMPLE_RATE):
        self._factory = recognizer_factory
        self._emit = emit
        self._sample_rate = sample_rate
        self._queue = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name='streaming-partials', daemon=True)
        self.failed = False
        self._thread.start()

    # -- called by the recorder -------------------------------------------------------------

    def feed(self, frame):
        """One int16 frame of the take (not copied: the recorder never writes to it again)."""
        self._queue.put(frame)

    def reset(self):
        """The next frames start a new utterance (continuous mode: a segment was cut)."""
        self._queue.put(_RESET)

    def close(self, wait_s=CLOSE_WAIT_S):
        """End the take: the worker stops after what it is doing. Waits at most `wait_s`
        (default: not at all, so the take's transcription never waits for the partials)."""
        self._queue.put(_STOP)
        if wait_s:
            self._thread.join(wait_s)

    def is_alive(self):
        return self._thread.is_alive()

    # -- the worker thread ------------------------------------------------------------------

    def _run(self):
        try:
            recognizer = self._factory()
            stream = recognizer.create_stream()
        except Exception:
            log.exception('streaming partials: the recognizer could not be built')
            self.failed = True
            self._drain_until_stop()
            return
        last = ''
        while True:
            item = self._queue.get()
            if item is _STOP:
                return
            if self.failed:
                continue
            try:
                if item is _RESET:
                    stream = recognizer.create_stream()
                    if last:
                        last = ''
                        self._emit('')
                    continue
                frames, stop, reset = self._take_more(item)
                audio = np.concatenate(frames).astype(np.float32) / 32768.0
                stream.accept_waveform(self._sample_rate, audio)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                text = recognizer.get_result(stream)
                if text != last:
                    last = text
                    self._emit(text)
                if stop:
                    return
                if reset:       # the reset came right after these frames: apply it now, in order
                    stream = recognizer.create_stream()
                    if last:
                        last = ''
                        self._emit('')
            except Exception:
                log.exception('streaming partials: decoding failed; no partials for this take')
                self.failed = True

    def _take_more(self, first):
        """`first` plus the frames already waiting (up to MAX_FRAMES_PER_DECODE), so a worker
        that fell behind catches up with one decode instead of one per frame. A control item
        met on the way ends the batch: (frames, stop seen, reset seen)."""
        frames = [first]
        while len(frames) < MAX_FRAMES_PER_DECODE:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is _STOP:
                return frames, True, False
            if item is _RESET:
                return frames, False, True
            frames.append(item)
        return frames, False, False

    def _drain_until_stop(self):
        while self._queue.get() is not _STOP:
            pass


def start_for_take(emit):
    """A PartialsWorker for the take about to start, or None when the setting is off or the
    capability is missing (then nothing is imported and no thread is started)."""
    try:
        if not setting_on():
            return None
        paths = find_model(model_dir())
        if paths is None or not sherpa_importable():
            return None
    except Exception:
        log.exception('streaming partials: could not check the setting / model')
        return None
    return PartialsWorker(lambda: sherpa_recognizer(paths), emit)
