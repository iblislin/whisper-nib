#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 / #72: try the streaming preview live from the microphone, outside the app, on ONNX Runtime, in
one of two modes chosen in the window:
  blockcausal1  every 2 s of sound one step of the app's rule (pad1-e, local agreement:
                ortstream.Piece): block encoder + decoder (#71 option C)
  CTC           the block encoder and the CTC head only (u2stream.Piece(ctc_only=True), #72 option D):
                no decoder is loaded at all, and the text at Stop is the CTC head's too
A small window with Start / Stop, Copy and the two mode buttons: while Start is pressed the default
microphone is read at 16 kHz. Final text is drawn in the normal colour, provisional text in grey; the
status line shows the mode, the last step time (with a warning when a step took longer than the 2 s of
sound it covers) and the GPU memory where it can be read.

The model runs in a child process (ProcessEngine), and switching the mode ends that process before
the other mode's starts: only that gives the GPU memory back. Dropping a runner inside one process
does not: the WebGPU EP keeps its buffers for the process (measured on the workstation: after the
blockcausal1 runner was freed the process still held 1842 MiB, and the CTC runner loaded on top of
it reached 2389 MiB, against 1731-1792 MiB for CTC alone).

  live_try.py [--model DIR] [--mode bc1|ctc] [--ep webgpu|cpu] [--backend D3D12|Vulkan]
              [--wav FILE [--fast] [--quit]]

The model folder is an export_u2.py / quantize.py folder (default: models/u2-q8 next to this file):
it holds both modes' sessions (blockcausal1 uses front, block, cross, decoder; CTC uses front, block,
head). An export.py blockcausal1 folder works too, without the CTC mode. The EP is WebGPU
(onnxruntime-ep-webgpu; on Windows its D3D12 backend); when it cannot be used the window says so
and the CPU runs instead.

--wav feeds a 16 kHz mono 16-bit file through the same path as the microphone (in real time, or as
fast as the steps allow with --fast) and presses Stop when it ends; --quit then prints the text, the
step times and the GPU memory, and exits. With --wav, --mode may list both modes (bc1,ctc): the file
is fed once per mode, switching in between as the mode buttons do. With QT_QPA_PLATFORM=offscreen no
window is shown (how it is tested). Nothing is recorded unless Start is pressed; the sound is never
written anywhere unless the box 「保存這次的聲音與文字」 (off by default, not remembered) is ticked when
Start is pressed. Then, when the take ends, takes/<timestamp>-<mode>.wav (16 kHz mono 16-bit: the sound
the model received, after any resampling) and takes/<timestamp>-<mode>.json (the mode, engine, model
folder, every step's numbers and texts, the final text) are written next to this file (--takes DIR
elsewhere). They are the user's own recordings, for analysis only: takes/ is git-ignored and never
goes into the repository.

GPU memory: nvidia-smi's number for the model's process where it has one (Linux); else (Windows,
whose WDDM driver reports none per process) the whole card's use less what it was when this program
started, so other programs' changes count too. Without nvidia-smi nothing is shown.

Threads and processes: in the model's process the model loads and every step runs on worker threads;
events come back through a queue that the window reads on a timer, and no worker touches a Qt object
(.claude/rules/pyside-pitfalls.md rule 3).
A take longer than 30 s is cut into pieces by the app's causal rule (whisper_stream.closes and
quiet_cut, copied here so the folder needs nothing of the app; tests/test_live_try.py checks they
are the same).
"""
import argparse
import functools
import logging
import os
import queue
import subprocess
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', '..', 'streaming-d'))     # in the repository; the package is flat
import ortstream as osr  # noqa: E402
import u2stream  # noqa: E402

log = logging.getLogger('live_try')

MODES = ('bc1', 'ctc')
MODE_NAMES = {'bc1': 'blockcausal1', 'ctc': 'CTC'}

SAMPLE_RATE = osr.SAMPLE_RATE
CUT_AFTER = 24.0                        # whisper_stream.CUT_AFTER
STEP_BUDGET_S = osr.CHUNK / osr.FPS     # one step per 2 s of sound
PACKET_S = 0.1                          # seconds of sound per microphone / file packet
_FINISH = object()


def closes(k, cut_after=CUT_AFTER):
    """whisper_stream.closes: step k closes the piece instead of decoding it."""
    return osr.need(k) >= cut_after + 2.0 or osr.need(k) > 29.5


def quiet_cut(x, k, cut_after=CUT_AFTER):
    """whisper_stream.quiet_cut: the middle of the quietest 100 ms between cut_after and need(k)."""
    lo, hi, w = int(cut_after * SAMPLE_RATE), min(len(x), int(round(osr.need(k) * SAMPLE_RATE))), SAMPLE_RATE // 10
    region = x[lo:hi]
    energy = [float(np.mean(region[i:i + w] ** 2)) for i in range(0, max(1, len(region) - w + 1), w)]
    return lo + int(np.argmin(energy)) * w + w // 2


# -- the model ---------------------------------------------------------------------------------

BC1_FILES = ('front', 'block', 'cross', 'decoder')     # blockcausal1's sessions; never the CTC head


def has_ctc(model):
    """Whether the folder can run the CTC mode (an export_u2.py folder: it has the head)."""
    return os.path.exists(os.path.join(model, 'head.onnx'))


def runner_for(mode):
    """The runner class of a mode with only that mode's sessions: CTC never makes a decoder session,
    blockcausal1 never makes the head's."""
    if mode == 'ctc':
        return functools.partial(u2stream.Runner, names=u2stream.CTC_FILES)
    return functools.partial(osr.Runner, names=BC1_FILES)


def piece_for(mode):
    """mode -> a function runner -> a new piece. CTC: the last step encodes up to one block past the
    sound (eval_ctc.py --short-last; the same text as the whole window, docs/research/streaming-d-ctc.md
    section 4.1, and much less to encode)."""
    if mode == 'ctc':
        return lambda r: u2stream.Piece(r, short=True, ctc_only=True)
    return lambda r: osr.Piece(r)


def open_runner(model, ep='webgpu', backend=None, inplace=False, mode='bc1'):
    """(runner, description, note), warmed up. note is '' on the requested EP, else why the CPU runs.
    A GPU that fails the warm-up counts as unusable too: a WebGPU device that is lost (seen with too
    little GPU memory left, and with the in-place cache on D3D12) fails every later step as well."""
    import onnxruntime as ort
    import bench
    make = runner_for(mode)
    note = ''
    if ep == 'webgpu':
        r = None
        try:
            name = 'WebGpuExecutionProvider'
            so = ort.SessionOptions()
            if name in ort.get_available_providers():          # a build with WebGPU inside
                r = make(model, 'webgpu', session_options=so, inplace=inplace)
                what = 'WebGPU'
            else:
                name = bench.register_plugin('webgpu')
                devs = sorted((d for d in ort.get_ep_devices() if d.ep_name == name), key=bench.software_adapter)
                if not devs:
                    raise RuntimeError('WebGPU found no GPU')
                so.add_provider_for_devices(devs[:1], {'dawnBackendType': backend} if backend else {})
                on_device = bench.device_values_work('webgpu')
                r = make(model, 'webgpu' if on_device else 'cpu', session_options=so,
                         keep_on_device=on_device, provider_override=[name], inplace=inplace)
                gpu = dict(devs[0].device.metadata).get('Description', '') or devs[0].device.vendor
                what = f'WebGPU {backend or ""} {gpu}'.replace('  ', ' ').strip()
            fell = bench.fallback('webgpu', r.active)
            if fell:
                raise RuntimeError(f'sessions on the CPU: {sorted(fell)}')
            warm_up(r, mode)
            return r, what, ''
        except Exception as e:      # noqa: BLE001 -- any failure: say so and use the CPU
            log.exception('WebGPU could not be used')
            del r
            note = (f'WebGPU 無法使用（{str(e)[-160:]}）。若 WhisperNib 正在執行，顯示卡記憶體可能不夠：'
                    '請從系統匣結束 WhisperNib 後再開一次。現在改用 CPU：每一步會比 2 秒慢很多。')
    r = make(model, 'cpu', inplace=inplace)
    warm_up(r, mode)
    return r, 'CPU', note


def warm_up(r, mode='bc1'):
    """One live and one last step on silence, as the app does after loading (the first steps on a
    fresh GPU context are slow)."""
    silence = np.zeros(int(osr.need(2) * SAMPLE_RATE), np.float32)
    warm = piece_for(mode)(r)
    warm.step(silence[:int(osr.need(1) * SAMPLE_RATE)], 1, False)
    warm.step(silence, 2, True)


# -- GPU memory --------------------------------------------------------------------------------

def gpu_query(pid=None):
    """(MiB process `pid` (default: this one) holds or None, MiB the whole card holds or None), from
    nvidia-smi. Windows' WDDM driver gives no per-process number ("[N/A]"); no nvidia-smi gives
    (None, None). No console window is opened for it (the window runs under pythonw on Windows)."""
    pid = os.getpid() if pid is None else pid
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

    def ask(*args):
        try:
            return subprocess.run(['nvidia-smi', *args, '--format=csv,noheader,nounits'], capture_output=True,
                                  text=True, timeout=10, creationflags=flags).stdout
        except (OSError, subprocess.SubprocessError):
            return ''
    mine = None
    for line in ask('--query-compute-apps=pid,used_memory').splitlines():
        parts = [p.strip() for p in line.split(',')]
        if len(parts) == 2 and parts[0] == str(pid) and parts[1].isdigit():
            mine = int(parts[1])
    card = ask('--query-gpu=memory.used').strip().splitlines()
    return mine, (int(card[0]) if card and card[0].strip().isdigit() else None)


class GpuMeter:
    """The model's GPU memory, sampled on a thread every `interval` s: `now` and `peak` (MiB or
    None) and `per_process` (True: nvidia-smi's own number for the watched process; False: the whole
    card less `base`, its use when the meter started). watch(pid) names the model's process (None:
    this one); reset() starts a new peak (a mode switch). query(pid) -> (process MiB, card MiB).
    The thread touches no Qt object; the window reads the numbers on its timer."""

    def __init__(self, interval=0.5, query=None):
        self.query, self.interval, self.pid = query or gpu_query, interval, None
        self.base = self.query(None)[1]
        self.now = self.peak = self.per_process = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name='live-try-gpu', daemon=True)
        self._thread.start()

    def watch(self, pid):
        self.pid = pid

    def sample(self):
        mine, card = self.query(self.pid)
        if mine is not None:
            value, per_process = mine, True
        elif card is not None and self.base is not None:
            value, per_process = card - self.base, False
        else:
            return
        with self._lock:
            self.now, self.per_process = value, per_process
            self.peak = value if self.peak is None else max(self.peak, value)

    def reset(self):
        """The next sample starts the peak (call it after the old mode's sessions are dropped)."""
        with self._lock:
            self.peak = None

    def _run(self):
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()
        self._thread.join(5)

    def text(self):
        with self._lock:
            now, peak, per_process = self.now, self.peak, self.per_process
        if now is None:
            return ''
        peak = now if peak is None else peak
        if per_process:
            return f'顯示卡記憶體：本程式 {now} MiB（峰值 {peak} MiB）'
        return f'顯示卡記憶體：整張卡比開始時多 {now:+d} MiB（峰值 {peak:+d} MiB）'


# -- where the model runs ------------------------------------------------------------------------
# An engine loads one mode's model and runs its takes. The window talks to it with begin(), feed(),
# finish() and close(); its events ('loaded', what, note, mode), ('error', message) and Take's come
# back through the window's queue (ThreadEngine) or through drain() (ProcessEngine).

def resolve(spec):
    """'module:name' -> that object (the test fakes of a child process)."""
    import importlib
    mod, name = spec.split(':')
    return getattr(importlib.import_module(mod), name)


def engine_config(a):
    """What an engine needs of the arguments, as a picklable dict."""
    return dict(model=a.model, ep=a.ep, backend=a.backend, inplace=a.inplace, cut_after=a.cut_after,
                log=getattr(a, 'log', None), opener=None, pieces=None)


class ThreadEngine:
    """The model in this process: it loads on a worker thread and each take runs on Take's thread;
    events go straight to the window's queue. Closing it drops the runner, but the GPU memory stays
    with the process (module text), so the window uses ProcessEngine; this one is for the tests."""
    pid = None

    def __init__(self, cfg, mode, events):
        self.cfg, self.mode, self.events = cfg, mode, events
        self.runner = self.take = None
        threading.Thread(target=self._load, args=(cfg, mode, events, self), name='live-try-load', daemon=True).start()

    @staticmethod
    def _load(cfg, mode, events, engine):
        """Worker: open the sessions and warm up; holds no widget."""
        try:
            t = time.perf_counter()
            r, what, note = open_runner(cfg['model'], cfg['ep'], cfg['backend'], cfg['inplace'], mode)
            log.info('%s loaded on %s in %.1f s; sessions %s', mode, what, time.perf_counter() - t, r.active)
            engine.runner = r
            events.put(('loaded', what, note, mode))
        except Exception as e:      # noqa: BLE001
            log.exception('the model could not be loaded')
            events.put(('error', f'模型載入失敗：{type(e).__name__}: {e}'))

    def begin(self):
        self.take = Take(self.runner, self.events, self.cfg['cut_after'], piece_for(self.mode))

    def feed(self, packet):
        self.take.feed(packet)

    def finish(self):
        self.take.finish()

    def drain(self):
        return []

    def close(self):
        self.runner = self.take = None


class ProcessEngine:
    """The model in a child process (multiprocessing, spawn: the same on Linux and Windows). close()
    ends the process, which gives its GPU memory back. Commands and sound packets go in through one
    queue, events come out through another, which the window reads on its timer (drain)."""

    def __init__(self, cfg, mode, events=None):
        import multiprocessing as mp
        ctx = mp.get_context('spawn')
        self.inq, self.outq = ctx.Queue(), ctx.Queue()
        self.proc = ctx.Process(target=engine_main, args=(cfg, mode, self.inq, self.outq), name=f'live-try-{mode}',
                                daemon=True)
        self.proc.start()
        self.pid = self.proc.pid

    def begin(self):
        self.inq.put(('begin',))

    def feed(self, packet):
        self.inq.put(('packet', packet))

    def finish(self):
        self.inq.put(('finish',))

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.outq.get_nowait())
            except queue.Empty:
                return out

    def close(self, timeout=10.0):
        """End the child: ask, then wait; terminate it if it does not end in `timeout` s."""
        try:
            self.inq.put(('quit',))
        except (OSError, ValueError):
            pass
        self.proc.join(timeout)
        if self.proc.is_alive():
            log.warning('the %s process did not end in %.0f s: terminating it', self.proc.name, timeout)
            self.proc.terminate()
            self.proc.join(5)
        for q in (self.inq, self.outq):
            q.close()
            q.cancel_join_thread()


def engine_main(cfg, mode, inq, outq):
    """ProcessEngine's child: load the mode, then run the commands from the window until 'quit'."""
    if cfg.get('log'):
        logging.basicConfig(filename=cfg['log'], level=logging.INFO, encoding='utf-8',
                            format='%(asctime)s %(levelname)s %(name)s[%(process)d] %(message)s')
    outq.cancel_join_thread()       # an unread event never holds the child's exit
    opener = resolve(cfg['opener']) if cfg.get('opener') else open_runner
    pieces = resolve(cfg['pieces']) if cfg.get('pieces') else piece_for
    try:
        t = time.perf_counter()
        r, what, note = opener(cfg['model'], cfg['ep'], cfg['backend'], cfg['inplace'], mode)
        log.info('%s loaded on %s in %.1f s (process %d)', mode, what, time.perf_counter() - t, os.getpid())
    except Exception as e:      # noqa: BLE001
        log.exception('the model could not be loaded')
        outq.put(('error', f'模型載入失敗：{type(e).__name__}: {e}'))
        return
    outq.put(('loaded', what, note, mode))
    take = None
    while True:
        cmd = inq.get()
        if cmd[0] == 'begin':
            take = Take(r, outq, cfg['cut_after'], pieces(mode))
        elif cmd[0] == 'packet' and take is not None:
            take.feed(cmd[1])
        elif cmd[0] == 'finish' and take is not None:
            take.finish()
        elif cmd[0] == 'quit':
            return


# -- one take ----------------------------------------------------------------------------------

class Take:
    """One Start..Stop on a worker thread: the app's step loop (whisper_stream.PreviewWorker._steps)
    plus, at Stop, one last step over what is left, so the text ends as the offline run's does.

    feed(float32 packet) and finish() may be called from any thread. Events go to `events`:
    ('text', final, provisional), ('step', seconds, last, behind_s, audio_s), ('done', text, steps),
    ('error', message). behind_s: seconds of the current piece's sound received but not yet stepped
    over (it starts again with each piece: after a cut it is the rest the cut left). audio_s: where in
    the whole take's sound the step read up to.
    new_piece: runner -> a new piece (piece_for(mode)); default blockcausal1's ortstream.Piece."""

    def __init__(self, runner, events, cut_after=CUT_AFTER, new_piece=None):
        self.r, self.events, self.cut_after = runner, events, cut_after
        self.new_piece = new_piece or piece_for('bc1')
        self.q = queue.SimpleQueue()
        self.steps = []
        self._thread = threading.Thread(target=self._run, name='live-try-take', daemon=True)
        self._thread.start()

    def feed(self, packet):
        self.q.put(packet)

    def finish(self):
        self.q.put(_FINISH)

    def join(self, timeout=None):
        self._thread.join(timeout)

    def _run(self):
        try:
            self._loop()
        except Exception as e:      # noqa: BLE001 -- reported in the window and the log
            log.exception('a step failed')
            self.events.put(('error', f'{type(e).__name__}: {e}'))

    def _loop(self):
        piece, chunks, have, k, done, base = self.new_piece(self.r), [], 0, 1, '', 0
        while True:
            item, finishing = self.q.get(), False
            while True:                         # take everything already waiting
                if item is _FINISH:
                    finishing = True
                else:
                    chunks.append(item)
                    have += len(item)
                try:
                    item = self.q.get_nowait()
                except queue.Empty:
                    break
            x = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
            chunks = [x]
            while have >= osr.need(k) * SAMPLE_RATE:
                t = time.perf_counter()
                if closes(k, self.cut_after):
                    cut = quiet_cut(x, k, self.cut_after)
                    final, _ = piece.step(x[:cut], k, True)
                    done += final
                    x = x[cut:]
                    chunks, have, k, piece = [x], len(x), 1, self.new_piece(self.r)
                    # the new piece has read nothing yet: all of what is left of the sound waits
                    shown, last, behind, upto = (done, ''), True, len(x) / SAMPLE_RATE, base + cut
                    base += cut
                else:
                    upto = int(round(osr.need(k) * SAMPLE_RATE))
                    final, prov = piece.step(x[:upto], k, False)
                    k += 1
                    shown, last, behind, upto = (done + final, prov), False, (have - upto) / SAMPLE_RATE, base + upto
                self._stepped(t, last, behind, shown, upto / SAMPLE_RATE)
            if finishing:
                if have:
                    t = time.perf_counter()
                    final, _ = piece.step(x, k, True)
                    done += final
                    self._stepped(t, True, 0.0, (done, ''), (base + len(x)) / SAMPLE_RATE)
                self.events.put(('done', done, list(self.steps)))
                return

    def _stepped(self, t, last, behind, shown, audio):
        sec = time.perf_counter() - t
        self.steps.append({'seconds': round(sec, 3), 'last': last})
        log.info('step %d: %.3f s%s, %.1f s of sound waiting', len(self.steps), sec, ' (last)' if last else '', behind)
        self.events.put(('step', sec, last, behind, audio))
        self.events.put(('text',) + shown)


class TakeRecorder:
    """The opt-in save of one take (the window makes one only when 「保存這次的聲音與文字」 is ticked
    at Start). feed(packet) is the sound sources' sink: it keeps the sound as the 16-bit samples the
    wav will hold (half the memory, and the same samples as converting the whole at once) and passes
    the packet on to `sink` (the engine's feed). event(ev) sees every event of the take and pairs each
    ('step', ...) with the ('text', ...) that follows it. save() writes the two files. It holds no Qt
    object, so a sound thread may hold feed."""

    def __init__(self, sink, mode, info):
        self.sink, self.mode, self.info = sink, mode, info
        self.packets, self.steps, self._step = [], [], None
        self.started = time.localtime()

    @staticmethod
    def to_int16(packet):
        """float32 in [-1, 1] -> int16, the inverse of ortstream.read_wav's / 32768."""
        return np.clip(np.round(np.asarray(packet, np.float64) * 32768.0), -32768, 32767).astype('<i2')

    def feed(self, packet):
        self.packets.append(self.to_int16(packet))
        self.sink(packet)

    def event(self, ev):
        if ev[0] == 'step':
            self._step = ev
        elif ev[0] == 'text' and self._step is not None:
            step = self._step
            self._step = None
            self.steps.append(dict(index=len(self.steps) + 1, audio_seconds=round(step[4], 3),
                                   step_seconds=round(step[1], 3), last=step[2],
                                   committed=ev[1], provisional=ev[2]))

    def save(self, folder, final_text):
        """Write <timestamp>-<mode>.wav and .json into `folder` (made if needed); (wav path, json path)."""
        import json
        import wave
        os.makedirs(folder, exist_ok=True)
        stem = f'{time.strftime("%Y%m%d-%H%M%S", self.started)}-{self.mode}'
        n = 1
        while any(os.path.exists(os.path.join(folder, stem + ext)) for ext in ('.wav', '.json')):
            n += 1
            stem = f'{time.strftime("%Y%m%d-%H%M%S", self.started)}-{self.mode}-{n}'
        wav_path, json_path = os.path.join(folder, stem + '.wav'), os.path.join(folder, stem + '.json')
        samples = np.concatenate(self.packets) if self.packets else np.zeros(0, '<i2')
        with wave.open(wav_path, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(samples.tobytes())
        doc = dict(self.info, mode=self.mode, mode_name=MODE_NAMES[self.mode],
                   started=time.strftime('%Y-%m-%d %H:%M:%S', self.started), wav=stem + '.wav',
                   audio_seconds=round(len(samples) / SAMPLE_RATE, 3), steps=self.steps, final_text=final_text)
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write('\n')
        return wav_path, json_path


# -- sound sources -----------------------------------------------------------------------------

class Resampler:
    """Linear resampling of a stream given in packets, to SAMPLE_RATE: the packets together give
    the same samples as the whole signal resampled at once."""

    def __init__(self, rate):
        self.step = rate / SAMPLE_RATE      # input samples per output sample
        self.next = 0.0                     # position of the next output sample, in input samples
        self.seen = 0                       # input samples before `tail`
        self.tail = np.zeros(0, np.float32)

    def __call__(self, x):
        buf = np.concatenate([self.tail, x])
        end = self.seen + len(buf) - 1      # the last input position that can be interpolated
        n = int(np.floor((end - self.next) / self.step)) + 1 if end >= self.next else 0
        pos = self.next + self.step * np.arange(n)
        out = np.interp(pos - self.seen, np.arange(len(buf)), buf).astype(np.float32)
        self.next += self.step * n
        # input samples still needed: from floor(next), which may lie past this packet when downsampling
        keep = min(len(buf), int(np.floor(self.next)) - self.seen)
        self.seen += keep
        self.tail = buf[keep:]
        return out


class Microphone:
    """The default input device, mono, open only between Start and Stop. 16 kHz when the device
    takes it, else its own rate resampled to 16 kHz."""

    def __init__(self, sink, device=None):
        import sounddevice as sd
        try:
            self.stream = self._open(sd, device, SAMPLE_RATE, sink)
        except Exception:       # noqa: BLE001 -- e.g. a WASAPI device that takes only its own rate
            rate = int(sd.query_devices(device, 'input')['default_samplerate'])
            log.info('the microphone does not take %d Hz; recording at %d Hz and resampling', SAMPLE_RATE, rate)
            resample = Resampler(rate)
            self.stream = self._open(sd, device, rate, lambda x: sink(resample(x)))
        self.stream.start()

    @staticmethod
    def _open(sd, device, rate, sink):
        return sd.InputStream(samplerate=rate, channels=1, dtype='float32', device=device,
                              blocksize=int(PACKET_S * rate),
                              callback=lambda data, frames, t, status: sink(data[:, 0].copy()))

    def stop(self):
        self.stream.stop()
        self.stream.close()


class WavFile:
    """A file fed in packets of PACKET_S, in real time unless fast; on_end() when it is all sent."""

    def __init__(self, path, sink, on_end, fast=False):
        self.x, self.sink, self.on_end, self.fast = osr.read_wav(path), sink, on_end, fast
        self._stop = threading.Event()
        threading.Thread(target=self._feed, name='live-try-wav', daemon=True).start()

    def _feed(self):
        n, t0 = int(PACKET_S * SAMPLE_RATE), time.monotonic()
        for i in range(0, len(self.x), n):
            if not self.fast:
                time.sleep(max(0.0, t0 + (i + n) / SAMPLE_RATE - time.monotonic()))
            if self._stop.is_set():
                return
            self.sink(self.x[i:i + n])
        if not self._stop.is_set():
            self.on_end()

    def stop(self):
        self._stop.set()


# -- the window --------------------------------------------------------------------------------

def make_window(a, meter=None, engine=None):
    """a: the parsed arguments (a.modes: the modes in order, the first is loaded at once; more than
    one only with --wav --quit). meter: a GpuMeter (default: a new one). engine: the engine class
    (default ProcessEngine)."""
    engine_class = engine or ProcessEngine
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QGuiApplication
    from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QPushButton, QRadioButton,
                                   QTextEdit, QVBoxLayout, QWidget)

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle('串流預覽即時試用：blockcausal1 / CTC（ONNX int8）')
            self.resize(780, 440)
            self.events = queue.SimpleQueue()
            self.engine = self.source = None
            self.ready = self.running = False       # a model is loaded / a take runs
            self.final = self.prov = ''
            self.results = []           # per finished take: dict(mode, text, steps, gpu)
            self.recorder = None        # the running take's TakeRecorder, only when the box was ticked at Start
            self.what = ''              # the loaded engine's description
            self.takes_dir = getattr(a, 'takes', '') or os.path.join(HERE, 'takes')
            self.later = list(a.modes[1:])
            self.mode = a.modes[0]
            self.ctc_ok = has_ctc(a.model)
            self.meter = meter if meter is not None else GpuMeter()
            layout = QVBoxLayout(self)
            row = QHBoxLayout()
            layout.addLayout(row)
            self.start_button = QPushButton('開始', self)
            self.copy_button = QPushButton('複製', self)
            self.start_button.setEnabled(False)
            row.addWidget(self.start_button)
            row.addWidget(self.copy_button)
            row.addSpacing(24)
            row.addWidget(QLabel('模式：', self))
            self.mode_group = QButtonGroup(self)
            self.mode_buttons = {}
            for m in MODES:
                b = QRadioButton(MODE_NAMES[m], self)
                self.mode_group.addButton(b)
                row.addWidget(b)
                self.mode_buttons[m] = b
            self.mode_buttons[self.mode].setChecked(True)
            for m, b in self.mode_buttons.items():
                b.toggled.connect(lambda on, m=m: on and self.switch(m))
            row.addSpacing(24)
            self.save_box = QCheckBox('保存這次的聲音與文字', self)     # off at every start of the program
            self.save_box.setToolTip(f'勾選後按「開始」，停止時把聲音與文字存進 {self.takes_dir}')
            row.addWidget(self.save_box)
            row.addStretch(1)
            self.ep_label = QLabel('', self)
            self.ep_label.setWordWrap(True)
            layout.addWidget(self.ep_label)
            self.text = QTextEdit(self)
            self.text.setReadOnly(True)
            font = QFont(self.text.font())
            font.setPointSizeF(font.pointSizeF() * 1.4)
            self.text.setFont(font)
            layout.addWidget(self.text, 1)
            status = QHBoxLayout()
            layout.addLayout(status)
            self.step_label = QLabel('', self)
            self.step_label.setWordWrap(True)
            status.addWidget(self.step_label, 1)
            self.mem_label = QLabel('', self)
            status.addWidget(self.mem_label)
            self.start_button.clicked.connect(self.toggle)
            self.copy_button.clicked.connect(
                lambda: QGuiApplication.clipboard().setText(self.final + self.prov))
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.poll)
            self.timer.start(50)
            self.load()

        def modes_enabled(self, on):
            for m, b in self.mode_buttons.items():
                b.setEnabled(on and (m != 'ctc' or self.ctc_ok))

        def load(self):
            """Start an engine for self.mode; nothing can be pressed until it has loaded."""
            self.start_button.setEnabled(False)
            self.modes_enabled(False)
            self.ep_label.setStyleSheet('')
            if self.mode == 'ctc' and not self.ctc_ok:
                self.events.put(('error', f'這個模型資料夾沒有 CTC head（head.onnx）：{a.model}'))
                return
            self.ep_label.setText(f'載入 {MODE_NAMES[self.mode]} 模型中…')
            self.engine = engine_class(engine_config(a), self.mode, self.events)
            self.meter.watch(self.engine.pid)

        def close_engine(self):
            if self.engine is not None:
                self.engine.close()
                self.engine = None
            self.ready = False

        def switch(self, mode):
            """A mode button: end this mode's engine (its process, and with it its GPU memory),
            then start the other mode's."""
            if mode == self.mode or self.running:
                return
            log.info('mode %s -> %s', self.mode, mode)
            self.mode = mode
            self.close_engine()
            self.final = self.prov = ''
            self.draw()
            self.step_label.setText('')
            self.meter.reset()
            self.load()

        def idle(self):
            """No take: Start and the mode buttons work again (once a model is loaded)."""
            self.running = False
            self.save_box.setEnabled(True)
            self.start_button.setText('開始')
            self.start_button.setEnabled(self.ready)
            self.modes_enabled(self.ready)

        def meter_numbers(self):
            return dict(now=self.meter.now, peak=self.meter.peak, per_process=self.meter.per_process)

        def toggle(self):
            if not self.running:
                self.begin()
            else:
                self.end()

        def begin(self):
            self.final = self.prov = ''
            self.draw()
            self.modes_enabled(False)
            self.running = True
            self.save_box.setEnabled(False)         # only the state at Start counts
            sink = self.engine.feed
            self.recorder = None
            if self.save_box.isChecked():
                info = dict(engine=self.what, ep=a.ep, model=os.path.abspath(a.model))
                self.recorder = TakeRecorder(self.engine.feed, self.mode, info)
                sink = self.recorder.feed
            self.engine.begin()
            try:
                # the sound threads get the sink (the engine's feed, or the recorder's) and the
                # queue's bound put, never a closure over the window
                if a.wav:
                    self.source = WavFile(a.wav, sink, functools.partial(self.events.put, ('wav-end',)), a.fast)
                else:
                    self.source = Microphone(sink, a.device)
            except Exception as e:      # noqa: BLE001
                log.exception('the sound source could not be opened')
                self.recorder = None
                self.engine.finish()
                self.step_label.setText(f'麥克風無法開啟：{e}')
                return
            log.info('take started (%s, %s)', 'file' if a.wav else 'microphone', self.mode)
            self.start_button.setText('停止')

        def end(self):
            if self.source is not None:
                self.source.stop()
                self.source = None
                self.engine.finish()
                self.start_button.setText('整理最後一段…')
                self.start_button.setEnabled(False)

        def draw(self):
            from html import escape
            self.text.setHtml(f'<span>{escape(self.final)}</span>'
                              f'<span style="color:#8a8a8a">{escape(self.prov)}</span>')
            bar = self.text.verticalScrollBar()
            bar.setValue(bar.maximum())

        def save_take(self, final_text):
            """The take ended: write it down if the box was ticked at Start, and say where."""
            recorder, self.recorder = self.recorder, None
            if recorder is None:
                return
            try:
                wav_path, json_path = recorder.save(self.takes_dir, final_text)
            except OSError as e:
                log.exception('the take could not be saved')
                self.step_label.setText(f'保存失敗：{e}')
                self.step_label.setStyleSheet('color:#b00000')
                return
            log.info('take saved: %s', wav_path)
            self.step_label.setStyleSheet('')
            self.step_label.setText(f'已保存聲音與文字：{wav_path}（同名的 .json 是文字與每一步的數字）')

        def poll(self):
            mem = self.meter.text()
            if mem != self.mem_label.text():
                self.mem_label.setText(mem)
            pending = self.engine.drain() if self.engine is not None else []
            while True:
                if pending:
                    ev = pending.pop(0)
                else:
                    try:
                        ev = self.events.get_nowait()
                    except queue.Empty:
                        return
                kind = ev[0]
                if self.recorder is not None:
                    self.recorder.event(ev)
                if kind == 'loaded':
                    self.ready = True
                    self.what = ev[1]
                    self.ep_label.setText(f'{MODE_NAMES[ev[3]]}，執行於：{ev[1]}' + (f'\n⚠ {ev[2]}' if ev[2] else ''))
                    if ev[2]:
                        self.ep_label.setStyleSheet('color:#b00000')
                    self.idle()
                    if a.wav:
                        self.begin()
                elif kind == 'text':
                    self.final, self.prov = ev[1], ev[2]
                    self.draw()
                elif kind == 'step':
                    sec, last, behind = ev[1], ev[2], ev[3]
                    msg = f'{MODE_NAMES[self.mode]}｜上一步 {sec:.2f} 秒' + ('（最後一步）' if last else '')
                    if behind >= STEP_BUDGET_S:
                        msg += f'，還有 {behind:.1f} 秒的聲音在排隊'
                    if sec > STEP_BUDGET_S and not last:
                        msg = '⚠ ' + msg + '：比 2 秒的聲音還久，字會越來越慢出來'
                        self.step_label.setStyleSheet('color:#b00000')
                    else:
                        self.step_label.setStyleSheet('')
                    self.step_label.setText(msg)
                elif kind == 'wav-end':
                    self.end()
                elif kind == 'done':
                    self.idle()
                    self.meter.sample()
                    self.results.append(dict(mode=self.mode, text=ev[1], steps=ev[2], gpu=self.meter_numbers()))
                    log.info('take ended (%s): %d steps, %d characters', self.mode, len(ev[2]), len(ev[1]))
                    self.save_take(ev[1])
                    if a.quit:
                        if self.later:
                            self.mode_buttons[self.later.pop(0)].setChecked(True)     # -> switch()
                        else:
                            self.close()
                elif kind == 'error':
                    self.recorder = None            # a take that failed is not saved
                    self.step_label.setText(f'錯誤：{ev[1]}（詳情見 log 檔）')
                    self.step_label.setStyleSheet('color:#b00000')
                    if self.source is not None:
                        self.source.stop()
                        self.source = None
                    self.idle()
                    if a.quit:
                        self.results.append(dict(mode=self.mode, text='', steps=None, gpu=self.meter_numbers()))
                        self.close()

        def closeEvent(self, event):
            if self.source is not None:
                self.source.stop()
                self.source = None
            self.timer.stop()
            self.close_engine()
            self.meter.stop()
            super().closeEvent(event)

    return Window()


def summary(steps):
    live = [s['seconds'] for s in steps if not s['last']]
    last = [s['seconds'] for s in steps if s['last']]
    out = f'steps: {len(steps)} ({len(live)} live)'
    if live:
        out += f'; live median {np.median(live):.3f} s, p90 {np.percentile(live, 90):.3f} s, max {max(live):.3f} s'
    if last:
        out += f'; last {max(last):.3f} s'
    return out


def gpu_line(g):
    if g['now'] is None:
        return 'GPU memory: not readable here'
    what = 'this process' if g['per_process'] else 'whole card above its use at start'
    return f'GPU memory ({what}): peak {g["peak"]} MiB, at the end {g["now"]} MiB'


def parse_modes(text):
    modes = [m.strip() for m in text.split(',') if m.strip()]
    if not modes or any(m not in MODES for m in modes):
        raise argparse.ArgumentTypeError(f'modes are {", ".join(MODES)}; got {text!r}')
    return modes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
    ap.add_argument('--model', default=os.path.join(HERE, 'models', 'u2-q8'))
    ap.add_argument('--mode', type=parse_modes, default=['bc1'],
                    help='bc1 (blockcausal1) or ctc (the CTC head, no decoder) to start with; with --wav --quit '
                         'a list (bc1,ctc) runs the file in each mode in turn')
    ap.add_argument('--ep', default='webgpu', choices=['webgpu', 'cpu'])
    ap.add_argument('--backend', default='D3D12' if os.name == 'nt' else '',
                    help="WebGPU's backend: D3D12 or Vulkan (default: D3D12 on Windows, WebGPU's own choice elsewhere)")
    # In-place encoder cache (ortstream.Blocks): less GPU memory, but on Windows B (GTX 1650, WebGPU
    # D3D12) its first look-ahead call lost the device every time (int8 and int4), while the same int8
    # run without it, which takes more memory, was fine. So it is off on Windows.
    ap.add_argument('--inplace', action=argparse.BooleanOptionalAction, default=os.name != 'nt',
                    help='update the encoder cache in its own buffer (less GPU memory; default: on, '
                         'off on Windows)')
    ap.add_argument('--cut-after', type=float, default=CUT_AFTER)
    ap.add_argument('--device', default=None, help='sounddevice input device (number or name); default: the system one')
    ap.add_argument('--wav', default='', help='feed this 16 kHz mono 16-bit file instead of the microphone')
    ap.add_argument('--fast', action='store_true', help='with --wav: as fast as the steps allow')
    ap.add_argument('--quit', action='store_true', help='with --wav: print the text and step times, then exit')
    ap.add_argument('--takes', default=os.path.join(HERE, 'takes'),
                    help='where 「保存這次的聲音與文字」 writes the take (default: takes next to this file)')
    ap.add_argument('--log', default=os.path.join(HERE, 'live_try.log'))
    a = ap.parse_args(argv)
    a.modes = a.mode
    if len(a.modes) > 1 and not (a.wav and a.quit):
        ap.error('more than one --mode needs --wav and --quit')
    if a.device is not None and a.device.isdigit():
        a.device = int(a.device)
    a.backend = a.backend or None
    logging.basicConfig(filename=a.log, level=logging.INFO, encoding='utf-8',
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    log.info('start: %s; python %s; model %s', ' '.join(sys.argv[1:]), sys.version.split()[0], a.model)
    # started with pythonw (no console) there is no stderr: errors in the window's slots go to the log
    sys.excepthook = lambda *exc: log.error('uncaught exception', exc_info=exc)
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    w = make_window(a)
    w.show()
    code = app.exec()
    if a.quit:
        failed = len(w.results) < len(a.modes)
        for res in w.results:
            print('MODE:', res['mode'])
            if res['steps'] is None:
                print('FAILED; see', a.log)
                failed = True
                continue
            print('TEXT:', res['text'])
            print(summary(res['steps']))
            print(gpu_line(res['gpu']))
        if failed:
            return 1
    return code


if __name__ == '__main__':
    sys.exit(main())
