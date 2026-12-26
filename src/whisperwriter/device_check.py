# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Is the processor faster than the integrated graphics of this computer (#307)?

Whisper on an integrated GPU can be slower than on the processor, and nothing tells in advance: some
are faster. So the program measures, and asks the user (device_advice.py). It changes nothing itself.

- Only for a server that computes on a Vulkan device with `uma: 1`. On every other computer nothing of
  this runs.
- WORTH IT: the last TAKES dictations of one 30 s window took WORTH_S or more (the median). The backend
  leaves out the first one after a start of the server, which waits for the shaders.
- WHEN: `quiet()`: not on battery, the processor idle, memory for a second model. The caller adds that
  nothing is recorded, transcribed or loaded, and that the last dictation was QUIET_S ago.
- HOW: both devices get the same request, one second of silence, each in a second server of its own, one
  after the other. The encoder reads 30 s whatever comes, so that is most of the work of a short
  dictation. The server that runs is left alone: a dictation would have to wait for a pass on it.
- The processor has to be FASTER times as fast.

`Measurement.stop()` ends it at once, from any thread. Nothing here touches Qt.

The numbers WORTH_S, FASTER, ROOM and ROOM_BYTES are guesses: no integrated GPU has been measured yet
(tools/device_speed.py is there for that).
"""
import collections
import datetime
import http.client
import os
import statistics
import threading
import time

WINDOW_S = 30.0
TAKES, WORTH_S = 5, 3.0
FASTER = 1.3
NEAR = (1.1, 1.5)                   # a result in between is worth a second pass on the processor
SAME = 0.2                          # a speed this close to the one before is nothing new for the user
AGAIN_DAYS = 180                    # the log names the driver of the graphics, not its version
QUIET_S = 120
IDLE_PERCENT, IDLE_LOOK_S = 25.0, 10.0
ROOM, ROOM_BYTES = 1.5, 1_000_000_000
PASSES = 2                          # on the GPU, after one that waits for the shaders

KEPT, CHANGED = 'kept', 'changed'   # what the user answered

# What a measurement needs of the engine that runs; taken on the GUI thread, read by the worker.
Engine = collections.namedtuple('Engine', 'opts model flash_attn')


def of_engine(engine):
    """The Engine of a running WhisperCppBackend."""
    return Engine(dict(engine.opts), engine.running_model or engine.opts['model_path'], engine.flash_attn)


def _stat(path):
    try:
        found = os.stat(path)
    except (OSError, TypeError):
        return None
    return [found.st_size, int(found.st_mtime)]


def subject(engine, device):
    """What a measurement is about; another one is needed when any of it changes. `device`: the GPU's
    name, None when the engine computes on the processor."""
    model = engine.running_model or engine.opts['model_path']
    return {'model': [os.path.basename(model or ''), (_stat(model) or [None])[0]],
            'server': _stat(engine.opts.get('server_path')),
            # (platform.processor() starts a program on Linux)
            'cpu': [os.environ.get('PROCESSOR_IDENTIFIER', ''), os.cpu_count()], 'threads': engine.opts.get('threads'),
            'gpu': device}


def about(record, wanted):
    """Whether `record` (of ui-state.json) is a measurement of the subject `wanted`."""
    return (isinstance(record, dict) and isinstance(record.get('speed'), (int, float))
            and isinstance(record.get('subject'), dict)
            and all(record['subject'].get(key) == value for key, value in wanted.items() if value is not None))


def too_old(record, today):
    try:
        return (today - datetime.date.fromisoformat(record['day'])).days >= AGAIN_DAYS
    except (KeyError, TypeError, ValueError):
        return True


def usual(takes):
    """The usual time of a dictation, or None before there are enough."""
    return statistics.median(takes) if len(takes) >= TAKES else None


def worth_it(takes):
    took = usual(takes)
    return took is not None and took >= WORTH_S


def new_record(speed, wanted, today, before):
    """The record of a new measurement. `before`: the old one, whatever it was about. Who said 「維持 GPU」
    is not asked again for nearly the same speed."""
    kept = (isinstance(before, dict) and before.get('answer') == KEPT
            and isinstance(before.get('speed'), (int, float)) and before['speed'] > 0
            and abs(speed / before['speed'] - 1) <= SAME)
    return {'subject': wanted, 'speed': round(speed, 3), 'day': today.isoformat(),
            'answer': KEPT if kept else None, 'told': kept}


def quiet(size, stopped, psutil=None):
    """Whether a measurement with a model of `size` bytes would be fair and in nobody's way. Takes
    IDLE_LOOK_S; for a worker."""
    if psutil is None:
        try:
            import psutil
        except ImportError:
            return False
    try:
        battery = psutil.sensors_battery()
        if battery is not None and battery.power_plugged is False:
            return False
        if psutil.virtual_memory().available < size * ROOM + ROOM_BYTES:
            return False
        psutil.cpu_percent(interval=None)       # from here on
        if stopped.wait(IDLE_LOOK_S):
            return False
        return psutil.cpu_percent(interval=None) < IDLE_PERCENT
    except (OSError, AttributeError, RuntimeError, psutil.Error):
        return False


def options(engine, use_gpu):
    """The options of a server that measures: as the real one's would be on that device, with nothing that
    goes by the sound."""
    from whisperwriter import whispercpp_backend as backend
    flash = engine.flash_attn if use_gpu else backend.resolve_flash_attn(engine.opts['flash_attn'], 'cpu')
    return dict(engine.opts, model_path=engine.model, vad_model_path=None, vad=False, stream_adapter=None,
                hotwords='', initial_prompt='', temperature=0.0, use_gpu=use_gpu, flash_attn=flash)


def request(opts):
    """(fields, WAV) of one pass: a second of silence, decoded once."""
    import numpy as np
    from whisperwriter import whispercpp_backend as backend
    fields = [(name, '0.00' if name == 'temperature_inc' else value)
              for name, value in backend.build_request_fields(opts, 0)]
    return fields, backend.wav_bytes(np.zeros(16000, dtype=np.int16), 16000)


class Measurement:
    """How fast the processor is, as a multiple of the GPU. `run()` on a worker, `stop()` from anywhere."""

    def __init__(self, engine, log=print, server_factory=None, clock=time.monotonic):
        self.engine, self._log, self._clock = engine, log, clock
        self._factory = server_factory
        self.stopped = threading.Event()
        self._server = None

    def stop(self):
        """End it now: whoever calls wants to work."""
        self.stopped.set()
        proc = getattr(self._server, 'proc', None)
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def run(self):
        """The speed, or None when it was stopped or could not be measured. Raises nothing."""
        from whisperwriter import whispercpp_backend as backend
        begun = self._clock()
        try:
            gpu = self._time(backend, True, lambda passes: len(passes) < PASSES)
            cpu = gpu and self._time(backend, False, lambda passes: len(passes) < 2 and (
                not passes or NEAR[0] <= gpu / passes[0] <= NEAR[1]))
        except (backend.EarlyRestart, backend.WhisperCppError, OSError, http.client.HTTPException) as error:
            if not self.stopped.is_set():
                self._log(f'device check: not measured ({type(error).__name__})')
            return None
        if not cpu or self.stopped.is_set():
            return None
        self._log(f'device check: GPU {gpu:.2f} s, CPU {cpu:.2f} s for one window; '
                  f'{self._clock() - begun:.0f} s in all')
        return gpu / cpu

    def _time(self, backend, use_gpu, more):
        """The mean of the passes on one device, as long as `more(passes)`; None when the server took
        another device than the one that is meant."""
        opts = options(self.engine, use_gpu)
        fields, silence = request(opts)
        factory = self._factory or backend.WhisperCppServer
        self._server = server = factory(opts, log=self._log)
        server.request_timeout = backend.take_limit_s(1.0, use_gpu)
        try:
            server.start(abort_if=lambda _server: self.stopped.is_set())
            if use_gpu and not server.device_log.integrated():
                return None
            if use_gpu:
                server.infer(fields, silence)
            passes = []
            while more(passes) and not self.stopped.is_set():
                begun = self._clock()
                server.infer(fields, silence)
                passes.append(self._clock() - begun)
            return None if self.stopped.is_set() else statistics.mean(passes)
        finally:
            server.stop()
            self._server = None
