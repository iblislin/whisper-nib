# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D, two-pass (U2 shape) on ONNX Runtime: a torch-free runner for an export_u2.py folder.

While recording (live step k): the app's log-mel, front and block-wise encoder (ortstream.Blocks, block
graph with the edge output), then one step of the CTC head over the newly finished block and its edge.
  committed text    greedy CTC over every finished frame so far (never changes: the head is block causal)
  provisional text  greedy CTC over the edge frames
No decoder runs while recording.

At the end of the piece (the last step, when the take stops or the app's causal cut closes the piece):
the rest of the encoder, then blockcausal1's decoder decodes the whole piece once, from no prefix:
  short=False  the decoder reads the padded 30 s window, as the app's last step does
  short=True   only up to one whole block past the clip (cc.frames_of), as the CTC head was trained

Needs numpy, onnxruntime and tokenizers (ortstream.py) and ctc_common.py (its numpy parts only).
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'streaming-c', 'onnx'))
import ctc_common as cc  # noqa: E402
import ortstream as osr  # noqa: E402


class Runner(osr.Runner):
    """ortstream.Runner that keeps the block graph's last edge output and times every session call
    by its name (self.acc, cleared by the caller). Each call ends with its host outputs copied, so the
    wall-clock time of a call is its time."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.edge, self.acc, self._zeros = None, {}, {}
        self.vocab = cc.Vocab(self.meta['vocab'])

    def zeros(self, which):
        """The empty cache a piece's first block ('block') or head ('head') call reads, made on the
        device once and shared by every piece. A call reads only its first past_len frames (none at
        the start) and writes its present_* to new buffers, so the shared one is never changed.
        Making it per piece uploads 245 MB (fp16 encoder cache) at every piece's first step."""
        if which not in self._zeros:
            if which == 'block':
                shape, layers = (self.meta['heads'], cc.MAX_FRAMES, 64), self.meta['encoder_layers']
            else:
                h = self.meta['head']
                shape, layers = (h['heads'], cc.MAX_FRAMES, h['d'] // h['heads']), h['layers']
            z = self.ortvalue(np.zeros(shape, self.dtype))
            self._zeros[which] = {f'past_{x}_{j}': z for j in range(layers) for x in 'kv'}
        return self._zeros[which]

    def run(self, name, inputs, device_outputs=(), bound=None):
        t0 = time.perf_counter()
        out = super().run(name, inputs, device_outputs, bound)
        if name == 'block':
            self.edge = out.get('edge')
        self.acc[name] = self.acc.get(name, 0.0) + time.perf_counter() - t0
        return out


def ctc_texts(vocab, finished, edge):
    """(committed, provisional) text of a live step: finished = the arg max of every finished frame so far,
    edge = that of the look-ahead frames. A repeat across the border is not emitted twice."""
    committed, _ = cc.greedy_ctc(finished)
    prov_ids, _ = cc.greedy_ctc(edge, finished[-1] if len(finished) else 0)
    final, shown = vocab.decode(committed), vocab.decode(committed + prov_ids)
    return final, (shown[len(final):] if shown.startswith(final) else shown)


def decode_cap(seconds):
    """eval_ctc.u2_cap: Piece.step's 15 + 10 tokens per second, inside the decoder's 448 positions."""
    return min(444, int(15 + 10 * seconds))


def short_frames(seconds):
    """Encoder frames the short last step encodes: one whole block past the clip's frames."""
    frames = cc.frames_of(seconds)
    return min(cc.MAX_FRAMES, (-(-frames // cc.CHUNK) + 1) * cc.CHUNK)


class Piece:
    """One piece of at most 30 s. step() returns (final text, provisional text)."""

    def __init__(self, r, short=False, shared_zeros=True):
        """shared_zeros=False makes the empty caches anew for this piece, as ortstream.Blocks does."""
        self.r, self.short = r, short
        self.enc = osr.Blocks(r)
        self.cache = None               # the head's past_k_j / past_v_j
        if shared_zeros:
            self.cache = r.zeros('head')
            if not self.enc.inplace:    # the in-place scheme has its own buffers (Runner.kv_set)
                self.enc.cache = r.zeros('block')
        self.done = 0                   # finished blocks the head has seen
        self.finished = []              # arg max of every finished frame
        self.tokens = None              # decoder tokens of the last step

    def head_cache(self):
        if self.cache is None:
            h = self.r.meta['head']
            z = np.zeros((h['heads'], cc.MAX_FRAMES, h['d'] // h['heads']), self.r.dtype)
            self.cache = {f'past_{x}_{j}': self.r.ortvalue(z) for j in range(h['layers']) for x in 'kv'}
        return self.cache

    def step(self, x, k, last):
        r = self.r
        at = min(osr.need(k), len(x) / osr.SAMPLE_RATE)
        conv = self.enc.front(osr.log_mel(x[:int(round(at * osr.SAMPLE_RATE))], r.filters))
        if not last:
            self.enc.add(conv, k * osr.CHUNK)
            new = np.concatenate(self.enc.states[self.done:], 1)
            cache = self.head_cache()
            names = tuple(n.replace('past', 'present') for n in cache)
            out = r.run('head', {'block': new, 'look': r.edge, 'past_len': np.array(self.done * osr.CHUNK, np.int64),
                                 **cache}, names)
            self.cache = {n.replace('present', 'past'): out[n] for n in names}
            self.done = len(self.enc.states)
            ids = out['ids'][0].tolist()
            self.finished += ids[:new.shape[1]]
            return ctc_texts(r.vocab, self.finished, ids[new.shape[1]:])
        seconds = len(x) / osr.SAMPLE_RATE
        if self.short:
            conv = conv[:, :short_frames(seconds)]
        memory = np.concatenate(self.enc.states + self.enc.ahead(conv), 1)
        toks, _ = r.greedy(memory, [], decode_cap(seconds), fresh_rule_empty=True)
        self.tokens = len(toks)
        return r.text(toks), ''
