#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D: run a clip set through the app's step schedule, with the CTC head or with blockcausal1's
decoder, and write every step's text and time.

  eval_ctc.py --engine ctc --head best-head.pt --vocab vocab.json --base HF --encoder encoder.pt \
              --clips MANIFEST --audio DIR [--long N] --out OUT.jsonl
  eval_ctc.py --engine bc1 --base HF --encoder encoder.pt --clips ... --out OUT.jsonl

Both engines use src/whisperwriter/whisper_stream_engine.py itself (Model, Blocks, Piece), so the encoder
is the app's: live step k reads need(k) s of sound and finishes blocks up to k; the last step reads the
whole clip.
  ctc  committed = the head over the finished blocks (never changes later: the head is block causal);
       provisional = the head over the look-ahead frames of the newest block, which the encoder computes
       anyway and the app throws away. Last step: the head over every frame of the clip.
  bc1  the app's Piece.step (rule pad1-e); the time inside the decoder's greedy loop is measured apart.

--long N: N inputs of 20-28 s, each the next CV clips of the manifest joined with 0.5 s of silence; the
rows then carry where each joined clip starts (for the per-character delays in score_ctc.py).
Times are wall-clock with torch.cuda.synchronize() around each part. Rows hold transcripts: 0600.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', '..', 'src'))
import ctc_common as cc  # noqa: E402

SR = cc.SR


def need(k):
    from whisperwriter.whisper_stream import need as app_need
    return app_need(k)


def schedule(n):
    """tools/streaming-c/onnx/ortstream.schedule: live steps while the clip holds need(k) s, then the last."""
    k, out = 1, []
    while need(k) * SR <= n and need(k) <= 29.5:
        out.append((k, int(round(need(k) * SR)), False))
        k += 1
    out.append((k, n, True))
    return out


def read_wav(path):
    import soundfile as sf
    x, sr = sf.read(path, dtype='float32', always_2d=True)
    assert sr == SR, (path, sr)
    return x[:, 0]


def clip_set(manifest, audio, limit, long_n):
    rows = [json.loads(line) for line in open(manifest, encoding='utf-8') if line.strip()]
    rows = rows[:limit] if limit else rows
    items = [dict(id=os.path.basename(r['audio']), x=read_wav(os.path.join(audio, os.path.basename(r['audio']))),
                  text=r['text']) for r in rows]
    if not long_n:
        return [dict(it, parts=[[0.0, len(it['x']) / SR, it['text']]]) for it in items]
    gap = np.zeros(SR // 2, np.float32)
    out, cur, i = [], [], 0
    while len(out) < long_n and i < len(items):
        length = sum(len(c['x']) for c in cur) / SR + 0.5 * len(cur)
        if cur and length + len(items[i]['x']) / SR > 28.0:
            if length >= 20.0:
                xs, parts, t = [], [], 0.0
                for c in cur:
                    parts.append([t, t + len(c['x']) / SR, c['text']])
                    xs += [c['x'], gap]
                    t += len(c['x']) / SR + 0.5
                x = np.concatenate(xs[:-1])
                out.append(dict(id=f'long_{len(out):02d}', x=x, text=''.join(c['text'] for c in cur), parts=parts))
            cur = []
            continue
        cur.append(items[i])
        i += 1
    return out


class Timer:
    def __init__(self, torch):
        self.torch, self.t = torch, {}

    def __call__(self, name):
        timer = self

        class Span:
            def __enter__(self):
                timer.torch.cuda.synchronize()
                self.t0 = time.perf_counter()

            def __exit__(self, *exc):
                timer.torch.cuda.synchronize()
                timer.t[name] = timer.t.get(name, 0.0) + time.perf_counter() - self.t0
        return Span()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--engine', choices=('ctc', 'bc1'), required=True)
    ap.add_argument('--base', required=True)
    ap.add_argument('--encoder', required=True)
    ap.add_argument('--head', default='')
    ap.add_argument('--vocab', default='')
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--long', type=int, default=0)
    ap.add_argument('--gpu-gb', type=float, default=3.5)
    ap.add_argument('--short-last', action='store_true',
                    help='ctc: the last step encodes only up to one block past the clip, not the padded 30 s window')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    import torch
    from whisperwriter import whisper_stream_engine as wse
    from whisperwriter.whisper_stream import RULE_DEFAULTS
    free, total = torch.cuda.mem_get_info()
    torch.cuda.set_per_process_memory_fraction(min(1.0, a.gpu_gb * 2 ** 30 / total))
    m = wse.Model(a.base)
    m.load_encoder(a.encoder)
    timer = Timer(torch)
    if a.engine == 'ctc':
        head, vocab = cc.load_head(a.head, 'cuda'), cc.Vocab.load(a.vocab)
        del m.model.model.decoder
        torch.cuda.empty_cache()
    else:
        original = m.greedy

        def timed_greedy(*args, **kw):
            with timer('decoder'):
                return original(*args, **kw)
        m.greedy = timed_greedy

    class EdgeBlocks(wse.Blocks):
        """The app's Blocks; run() also keeps the look-ahead frames of the block it encoded last."""

        def run(self, conv, i, cache):
            enc, F = self.enc, torch.nn.functional
            h, n, new = conv[:, i * wse.CHUNK:(i + 1) * wse.CHUNK + wse.LOOK], min(wse.CHUNK, conv.shape[1] - i * wse.CHUNK), []
            for j, layer in enumerate(enc.layers):
                at, y = layer.self_attn, layer.self_attn_layer_norm(h)

                def split(t, at=at):
                    return t.view(1, -1, at.num_heads, t.shape[-1] // at.num_heads).transpose(1, 2)
                q, k, v = split(at.q_proj(y)), split(at.k_proj(y)), split(at.v_proj(y))
                if cache:
                    k, v = torch.cat([cache[j][0], k], 2), torch.cat([cache[j][1], v], 2)
                h = h + at.out_proj(F.scaled_dot_product_attention(q, k, v).transpose(1, 2).reshape(h.shape))
                h = h + layer.fc2(F.gelu(layer.fc1(layer.final_layer_norm(h))))
                keep = k.shape[2] - y.shape[1] + n
                new.append((k[:, :, :keep], v[:, :, :keep]))
            out = enc.layer_norm(h)
            self.edge = out[:, n:]
            return out[:, :n], new

    items = clip_set(a.clips, a.audio, a.limit, a.long)
    fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    out = os.fdopen(fd, 'w', encoding='utf-8')
    warm = True
    for it in items + [items[0]]:          # the first item again at the end: its first pass warms the GPU up
        x = it['x']
        piece = wse.Piece(m, dict(RULE_DEFAULTS)) if a.engine == 'bc1' else None
        blocks = EdgeBlocks(m.encoder) if a.engine == 'ctc' else None
        for k, upto, last in schedule(len(x)):
            timer.t = {}
            t0 = time.perf_counter()
            with torch.inference_mode():
                if a.engine == 'bc1':
                    with timer('step'):
                        final, prov = piece.step(x[:upto] if not last else x, k, last, lambda: False)
                else:
                    with timer('front'):
                        conv = blocks.front(m.log_mel(x[:upto] if not last else x))
                    if not last:
                        with timer('encoder'):
                            blocks.add(conv, k * wse.CHUNK)
                            feats = torch.cat(blocks.states + [blocks.edge], 1)
                        with timer('head'):
                            logp = head(feats.float())[0]
                            ids = logp.argmax(-1).tolist()
                            n = k * wse.CHUNK
                            committed, _ = cc.greedy_ctc(ids[:n])
                            prov_ids, _ = cc.greedy_ctc(ids[n:], ids[n - 1] if n else 0)
                    else:
                        frames = cc.frames_of(len(x) / SR)
                        if a.short_last:     # the training layout: up to one whole block past the clip's frames
                            conv = conv[:, :min(cc.MAX_FRAMES, (-(-frames // cc.CHUNK) + 1) * cc.CHUNK)]
                        with timer('encoder'):
                            feats = torch.cat(blocks.states + blocks.ahead(conv), 1)[:, :frames]
                        with timer('head'):
                            logp = head(feats.float())[0]
                            committed, _ = cc.greedy_ctc(logp.argmax(-1).tolist())
                            prov_ids = []
                    final, prov = vocab.decode(committed), vocab.decode(committed + prov_ids)
                    prov = prov[len(final):] if prov.startswith(final) else prov
            sec = time.perf_counter() - t0
            if warm:
                continue
            out.write(json.dumps(dict(clip=it['id'], k=k, last=last, t_audio=round(upto / SR, 3), final=final, prov=prov,
                                      sec=round(sec, 4), parts=dict((n_, round(v, 4)) for n_, v in timer.t.items()),
                                      ref=it['text'], spans=it['parts'] if k == 1 else None), ensure_ascii=False) + '\n')
        if warm:
            warm = False
            items_done = 0
        else:
            items_done += 1
            if items_done == len(items):
                break
    out.close()
    print(f'{a.engine}: {len(items)} items, peak GPU {torch.cuda.max_memory_allocated() / 2 ** 30:.2f} GB allocated')


if __name__ == '__main__':
    main()
