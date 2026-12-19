# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live Whisper preview (#71) on ONNX Runtime: a torch-free mirror of
src/whisperwriter/whisper_stream_engine.py (Model, Blocks, Piece), plus a full-window r6 decoder.

Needs only numpy, onnxruntime (any build: CPU, GPU, DirectML, Windows ML) and `tokenizers`, so the
same file runs the Linux checks and the Windows bench (windows_bench.py). export.py writes the
model folder it reads:

  front.onnx      mel (1, 128, 3000) -> conv (1, 1500, 1280)             blockcausal only
  block.onnx      one encoder block with the cached keys and values       blockcausal only
  encoder.onnx    the whole 30 s window, full attention                   r6 only
  cross.onnx      memory (1, T, 1280) -> the decoder's cross keys/values
  decoder.onnx    one decoder call with its own key/value cache
  meta.json       prompt, end token, suppressed tokens, dtype
  tokenizer.json

Tensors that stay on the device between calls (the encoder cache, the decoder caches) are
OrtValues bound with IOBinding, as the app would keep torch tensors on the GPU.
"""
import json
import os
import time

import numpy as np
import onnxruntime as ort

SAMPLE_RATE = 16000
FPS = 50
CHUNK = 100
LOOK = 100
EDGE = 0.03
MAX_FRAMES = 1500
N_FFT, HOP = 400, 160
RULE = {'pad': 1.0, 'empty': True}      # pad1-e, RULE_DEFAULTS of whisper_stream.py


def need(k):
    """whisper_stream.need: seconds of sound step k reads."""
    return (k * CHUNK + LOOK) / FPS + EDGE


def loop_period(tokens, repeats=4, longest=12):
    """whisper_stream_engine.loop_period."""
    for p in range(1, longest + 1):
        n = p * (2 * repeats if p == 1 else repeats)
        if len(tokens) >= n and tokens[-n:-p] == tokens[p - n:]:
            return p
    return 0


def mel_filters(path):
    return np.load(path).astype(np.float32)          # (128, 201), saved by export.py


def stft_power(x):
    """|STFT|^2 as torch.stft(center=True, reflect pad, periodic Hann) computes it, last frame dropped."""
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)
    padded = np.pad(x, (N_FFT // 2, N_FFT // 2), mode='reflect')
    n = 1 + (len(padded) - N_FFT) // HOP
    frames = np.lib.stride_tricks.as_strided(padded, (n, N_FFT), (padded.strides[0] * HOP, padded.strides[0]))
    spec = np.fft.rfft(frames * window, axis=1)
    return (np.abs(spec) ** 2).T[:, :-1].astype(np.float32)


def log_mel(x, filters, causal=True):
    """(1, 128, 3000) float32. causal: whisper_stream_engine's floor (loudest frame so far less 8);
    else Whisper's own floor (loudest frame of the window less 8)."""
    x = np.asarray(x, np.float32)[:30 * SAMPLE_RATE]
    x = np.pad(x, (0, max(0, 30 * SAMPLE_RATE - len(x))))
    feats = np.log10(np.maximum(filters @ stft_power(x), 1e-10))
    if causal:
        peak = np.maximum.accumulate(feats.max(axis=0))
        feats = np.maximum(feats, peak[None, :] - 8.0)
    else:
        feats = np.maximum(feats, feats.max() - 8.0)
    return ((feats + 4.0) / 4.0)[None].astype(np.float32)


def providers_for(ep):
    """Provider list for a short EP name: cpu, cuda, dml, webgpu, or a full provider name."""
    names = {'cpu': 'CPUExecutionProvider', 'cuda': 'CUDAExecutionProvider',
             'dml': 'DmlExecutionProvider', 'webgpu': 'WebGpuExecutionProvider'}
    p = names.get(ep, ep)
    return [p, 'CPUExecutionProvider'] if p != 'CPUExecutionProvider' else [p]


def cuda_options(limit_gb=4.0):
    """CUDA EP options: at most limit_gb GB for the arena, which grows only by what is asked for,
    and cuDNN's convolution search without the exhaustive try-everything workspace."""
    return {'gpu_mem_limit': str(int(limit_gb * 2 ** 30)), 'arena_extend_strategy': 'kSameAsRequested',
            'cudnn_conv_algo_search': 'HEURISTIC', 'cudnn_conv_use_max_workspace': '0'}


DEVICE = {'cpu': 'cpu', 'cuda': 'cuda', 'dml': 'dml', 'webgpu': 'webgpu'}


class Runner:
    """Sessions of one model folder on one EP. `keep_on_device`: bind cache outputs to the device."""

    def __init__(self, folder, ep='cpu', threads=0, keep_on_device=True, session_options=None,
                 provider_options=None, names=None, provider_override=None, inplace=False):
        """provider_override: the session options already carry the EP (a plugin EP added with
        add_provider_for_devices); its names are only reported. inplace: the fixed encoder cache
        is updated in its own buffer (see Blocks)."""
        self.folder, self.ep, self.inplace, self._kv_sets = folder, ep, inplace, {}
        with open(os.path.join(folder, 'meta.json'), encoding='utf-8') as f:
            self.meta = json.load(f)
        self.dtype = np.float16 if self.meta['dtype'] == 'float16' else np.float32
        self.device = DEVICE.get(ep, 'cpu') if keep_on_device else 'cpu'
        so = session_options or ort.SessionOptions()
        if threads:
            so.intra_op_num_threads = threads
        provs = providers_for(ep)
        if ep == 'cuda' and hasattr(ort, 'preload_dlls'):
            ort.preload_dlls()      # cuDNN and cuBLAS from the nvidia-* wheels; without it Conv fails
        if provider_options is not None:
            provs = [(provs[0], provider_options)] + provs[1:]
        self.s = {}
        for name in (names or self.meta['files']):
            path = os.path.join(folder, name + '.onnx')
            if os.path.exists(path):
                if provider_override:
                    self.s[name] = ort.InferenceSession(path, so)
                else:
                    self.s[name] = ort.InferenceSession(path, so, providers=provs)
        self.active = {n: s.get_providers()[0] for n, s in self.s.items()}
        # The decoder's caches and the memory change size every call; shrinking returns the freed
        # buffers so they do not pile up in the arena (with the app's growing encoder cache it ran
        # out of a 4 GB limit within the first clip, see export.py FixedBlock).
        self.run_options = ort.RunOptions()
        if self.device == 'cuda':       # ORT names the device "gpu" in this list
            self.run_options.add_run_config_entry('memory.enable_memory_arena_shrinkage', 'gpu:0')
        from tokenizers import Tokenizer
        self.tok = Tokenizer.from_file(os.path.join(folder, 'tokenizer.json'))
        self.filters = mel_filters(os.path.join(folder, 'mel_filters.npy'))
        m = self.meta
        self.prompt, self.eot = m['prompt'], m['eot']
        self.suppress = np.array(m['suppress'], np.int64)
        self.begin_suppress = np.array(m['begin_suppress'], np.int64)

    def run(self, name, inputs, device_outputs=(), bound=None):
        """inputs: name -> numpy array or OrtValue. Returns name -> numpy array (host outputs) or
        OrtValue (names in device_outputs, left on the device for the next call). bound: output
        name -> an existing OrtValue the output is written into (may be the input's own buffer)."""
        bound = bound or {}
        s = self.s[name]
        b = s.io_binding()
        for k, v in inputs.items():
            if isinstance(v, ort.OrtValue):
                b.bind_ortvalue_input(k, v)
            else:
                b.bind_cpu_input(k, np.ascontiguousarray(v))
        outs = [o.name for o in s.get_outputs()]
        for o in outs:
            if o in bound:
                b.bind_ortvalue_output(o, bound[o])
            else:
                b.bind_output(o, self.device if o in device_outputs else 'cpu')
        s.run_with_iobinding(b, self.run_options)
        got = b.get_outputs()
        return {o: (v if o in device_outputs else v.numpy()) for o, v in zip(outs, got)}

    def empty(self, layers, length=0):
        """An empty key/value cache (layers, 2, heads, length, 64) as an OrtValue on the device."""
        return self.ortvalue(np.zeros((layers, 2, self.meta['heads'], length, 64), self.dtype))

    def kv_set(self, which):
        """One of the two encoder caches of the in-place scheme ('kept', 'ahead'): a (H, 1500, 64)
        key and value per layer, reused by every piece. None until Blocks.run_into has made it
        from the block session's first outputs (the session's own allocator; buffers made from
        Python were tried first and were not faster, see Blocks)."""
        return self._kv_sets.get(which)

    def host_zeros(self):
        """The (unread) cache of the very first block call, in host memory."""
        if 'zeros' not in self._kv_sets:
            z = np.zeros((self.meta['heads'], MAX_FRAMES, 64), self.dtype)
            self._kv_sets['zeros'] = {f'past_{x}_{j}': z for j in range(self.meta['encoder_layers']) for x in 'kv'}
        return self._kv_sets['zeros']

    def ortvalue(self, a):
        """A numpy array as an OrtValue on the device."""
        if self.device == 'cpu':
            return ort.OrtValue.ortvalue_from_numpy(a)
        return ort.OrtValue.ortvalue_from_numpy(a, self.device, 0)

    def text(self, tokens):
        return self.tok.decode(list(tokens), skip_special_tokens=True).rstrip('\ufffd')

    def greedy(self, memory, prefix, max_new, fresh_rule_empty=False, timer=None, t0=None):
        """whisper_stream_engine.Model.greedy over memory (1, T, 1280): (tokens, frames).
        timer: list that gets the seconds from t0 (default: now) to the first token appended."""
        t0 = time.perf_counter() if t0 is None else t0
        Ld = self.meta['decoder_layers']
        cross = self.run('cross', {'memory': memory.astype(self.dtype)}, ('cross_kv',))['cross_kv']
        past = self.empty(Ld)
        ids = np.array([self.prompt + list(prefix)], np.int64)
        out, frames, fresh = [], [], not prefix
        begin = self.begin_suppress
        if fresh_rule_empty:
            begin = begin[begin != self.eot]
        for _ in range(max_new):
            r = self.run('decoder', {'input_ids': ids, 'past_kv': past, 'cross_kv': cross}, ('present_kv',))
            past = r['present_kv']
            logits = r['logits'][0].astype(np.float32)
            logits[self.suppress] = -np.inf
            if fresh and not out:
                logits[begin] = -np.inf
            token = int(logits.argmax())
            if timer is not None and not out:
                timer.append(time.perf_counter() - t0)
            if token == self.eot:
                break
            out.append(token)
            frames.append(int(r['align'].argmax()))
            period = loop_period(out)
            if period:
                return out[:-3 * period], frames[:-3 * period]
            ids = np.array([[token]], np.int64)
        return out, frames


class Blocks:
    """whisper_stream_engine.Blocks on block.onnx: each finished block is encoded once.

    In-place scheme (fixed cache, Runner.inplace): the finished blocks' keys/values live in one
    buffer set ('kept') that each new block is written into, as its own output (present_* bound to
    the past_* buffer). The look-ahead blocks, which must not touch it, go to a second set
    ('ahead'): the first one reads 'kept' and writes 'ahead', the rest update 'ahead' in place.
    This is race-free whatever order the graph runs its nodes in: a call reads only frames
    [0, past_len) and writes only [past_len, past_len + n) (the other frames are written back
    unchanged). Without it each call allocates a new 245 MB (fp16) cache next to the old one.

    Measured on CUDA (ORT 1.32, 20 clips): in place peaks at 3188 MiB instead of 3722 MiB, but
    the last step takes 0.88 s instead of 0.39 s (1.17 s when the buffers come from the session's
    own allocator): binding outputs to existing buffers costs about 35 ms per block call. So it is
    off by default (Runner(inplace=True), bench.py --inplace) and kept as a stage (b) result."""

    def __init__(self, r):
        self.r, self.cache, self.states = r, None, []
        self.inplace = r.inplace and r.meta.get('cache') == 'fixed'

    def front(self, mel):
        return self.r.run('front', {'mel': mel.astype(self.r.dtype)})['conv']

    def run_into(self, conv, i, src, dst):
        """Block i over conv, reading the cache set named src and writing the one named dst (may be
        the same). A set that does not exist yet is made from this call's outputs."""
        r = self.r
        n = min(CHUNK, conv.shape[1] - i * CHUNK)
        past = r.kv_set(src) or r.kv_set(dst) or r.host_zeros()     # unread when the set is new (i = 0)
        inputs = {'block': conv[:, i * CHUNK:i * CHUNK + n], 'look': conv[:, i * CHUNK + n:(i + 1) * CHUNK + LOOK],
                  'past_len': np.array(i * CHUNK, np.int64), **past}
        target = r.kv_set(dst)
        if target is not None:
            return r.run('block', inputs, bound={k.replace('past', 'present'): v for k, v in target.items()})['hidden']
        names = tuple(k.replace('past', 'present') for k in past)
        out = r.run('block', inputs, names)
        r._kv_sets[dst] = {k.replace('present', 'past'): out[k] for k in names}
        return out['hidden']

    def run(self, conv, i, cache):
        n = min(CHUNK, conv.shape[1] - i * CHUNK)
        block = conv[:, i * CHUNK:i * CHUNK + n]
        look = conv[:, i * CHUNK + n:(i + 1) * CHUNK + LOOK]
        r = self.r
        if r.meta.get('cache') != 'fixed':       # export.py --cache growing: one stacked tensor
            if cache is None:
                cache = r.empty(r.meta['encoder_layers'])
            out = r.run('block', {'block': block, 'look': look, 'past_kv': cache}, ('present_kv',))
            return out['hidden'], out['present_kv']
        # fixed: one (H, 1500, 64) key and value per layer; the finished blocks before i are full,
        # so i * CHUNK frames are cached
        if cache is None:
            z = np.zeros((r.meta['heads'], MAX_FRAMES, 64), r.dtype)
            cache = {f'past_{x}_{j}': r.ortvalue(z) for j in range(r.meta['encoder_layers']) for x in 'kv'}
        names = tuple(n.replace('past', 'present') for n in cache)
        out = r.run('block', {'block': block, 'look': look, 'past_len': np.array(i * CHUNK, np.int64), **cache},
                    names)
        return out['hidden'], {n.replace('present', 'past'): out[n] for n in names}

    def add(self, conv, upto):
        while len(self.states) * CHUNK < upto:
            if self.inplace:
                self.states.append(self.run_into(conv[:, :upto + LOOK], len(self.states), 'kept', 'kept'))
                continue
            h, self.cache = self.run(conv[:, :upto + LOOK], len(self.states), self.cache)
            self.states.append(h)

    def ahead(self, conv):
        if self.inplace:
            out, src, i = [], 'kept', len(self.states)
            while i * CHUNK < conv.shape[1]:
                out.append(self.run_into(conv, i, src, 'ahead'))
                src, i = 'ahead', i + 1
            return out
        out, cache, i = [], self.cache, len(self.states)
        while i * CHUNK < conv.shape[1]:
            h, cache = self.run(conv, i, cache)
            out.append(h)
            i += 1
        return out


class Piece:
    """whisper_stream_engine.Piece, same step for step."""

    def __init__(self, r, rule=RULE):
        self.r, self.rule = r, rule
        self.enc = Blocks(r)
        self.committed, self.previous = [], []
        self.heard_to = 0.0

    def step(self, x, k, last, timer=None):
        """timer: gets the seconds from the start of the step to its first token."""
        t0 = time.perf_counter()
        r, rule = self.r, self.rule
        at = min(need(k), len(x) / SAMPLE_RATE)
        conv = self.enc.front(log_mel(x[:int(round(at * SAMPLE_RATE))], r.filters))
        if last:
            memory = np.concatenate(self.enc.states + self.enc.ahead(conv), 1)
        else:
            self.enc.add(conv, k * CHUNK)
            parts = list(self.enc.states)
            if rule['pad'] is not None:
                edge = k * CHUNK + LOOK
                upto = min(MAX_FRAMES, edge + int(rule['pad'] * FPS))
                parts += self.enc.ahead(conv[:, :upto])
            memory = np.concatenate(parts, 1)
        cap = int(15 + 10 * (at - self.heard_to))
        toks, frames = r.greedy(memory, self.committed, cap, fresh_rule_empty=rule['empty'], timer=timer, t0=t0)
        new = len(toks)
        if not last:
            new = 0
            while new < min(len(toks), len(self.previous)) and toks[new] == self.previous[new]:
                new += 1
        self.previous = toks[new:] if not last else []
        self.committed += toks[:new]
        if new:
            self.heard_to = frames[new - 1] / FPS
        final = r.text(self.committed)
        return final, r.text(self.committed + self.previous)[len(final):]


def schedule(n_samples):
    """The steps of one clip of at most 30 s as the app's worker runs them: (k, upto, last).
    Steps k = 1, 2, ... while the clip holds need(k) seconds, then the last step over all of it."""
    k, out = 1, []
    while need(k) * SAMPLE_RATE <= n_samples and need(k) <= 29.5:
        out.append((k, int(round(need(k) * SAMPLE_RATE)), False))
        k += 1
    out.append((k, n_samples, True))
    return out


def transcribe_full(r, x, max_new=224, timer=None):
    """r6 control: one 30 s window, Whisper's own log-mel, greedy, no prefix. timer: gets the
    seconds from the sound to the first token (features and encoder included)."""
    t0 = time.perf_counter()
    mel = log_mel(x, r.filters, causal=False)
    memory = r.run('encoder', {'mel': mel.astype(r.dtype)})['memory']
    toks, _ = r.greedy(memory, [], max_new, timer=timer, t0=t0)
    return r.text(toks)


def read_wav(path):
    """16 kHz mono 16-bit PCM wav -> float32 in [-1, 1] (stdlib only)."""
    import wave
    with wave.open(path, 'rb') as w:
        assert w.getframerate() == SAMPLE_RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768.0
