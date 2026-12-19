#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D, first experiment: train CTC heads on the FROZEN blockcausal1 encoder.

The encoder (stock large-v3-turbo + round 1 weights, #71) runs without gradients in fp16 under the
app's block layout (2 s blocks, 2 s look-ahead), on the app's causal log-mel. Two heads learn from the
same features at once, so the encoder pass is paid once:
  probe   LayerNorm + Linear (a linear probe: how much the frozen features carry by themselves)
  head    LayerNorm + Linear 1280->512 + 4 block-causal Transformer layers + Linear
Targets: ctc_common.split_units (characters; Whisper BPE pieces for ASCII words), built from the
training texts.

Data: the rows of r6's checked mix that round 1 used (rows of the maintainer's own voice left out),
joined to windows of 2 to 28 s; any row whose sentence is in an evaluation manifest (--exclude) is
dropped. Dev: r6's dev clips, one by one, greedy CTC CER.

Stops at --max-minutes, at the stop file (checkpoint, no DONE), or when two dev evaluations in a row
do not lower the head's CER by --min-points. Keeps best-<name>.pt per head, last.pt to resume.
Prints numbers only, never texts.
"""
import argparse
import json
import math
import os
import random
import sys
import time

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctc_common as cc  # noqa: E402

GAP = np.zeros(int(0.3 * cc.SR), dtype=np.float32)


def read_jsonl(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def load_audio(path):
    import soundfile as sf
    x, sr = sf.read(path, dtype='float32', always_2d=True)
    x = x[:, 0]
    if sr != cc.SR:
        import librosa
        x = librosa.resample(x, orig_sr=sr, target_sr=cc.SR)
    return x


def windows(rows, rng, lo=2.0, hi=28.0):
    rows = rows[:]
    rng.shuffle(rows)
    out, cur, length, target = [], [], 0.0, rng.uniform(lo, hi)
    for r in rows:
        if cur and length + r['duration'] + 0.3 > target:
            out.append(cur)
            cur, length, target = [], 0.0, rng.uniform(lo, hi)
        cur.append(r)
        length += r['duration'] + 0.3
    return out + ([cur] if cur else [])


class Windows(torch.utils.data.Dataset):
    def __init__(self, groups, vocab, pieces_of, filters, remap):
        self.groups, self.vocab, self.pieces_of, self.filters, self.remap = groups, vocab, pieces_of, filters, remap

    def __len__(self):
        return len(self.groups)

    def __getitem__(self, i):
        parts, units = [], []
        for r in self.groups[i]:
            parts += [load_audio(r['audio'].replace(*self.remap)), GAP]
            units += cc.split_units(r['text'], self.pieces_of)
        x = np.concatenate(parts[:-1])[:29 * cc.SR]
        return cc.log_mel(x, self.filters), len(x) / cc.SR, self.vocab.encode_units(units)


def collate(batch):
    mel = torch.from_numpy(np.stack([b[0] for b in batch]))
    secs = torch.tensor([b[1] for b in batch])
    targets = [torch.tensor(b[2], dtype=torch.long) for b in batch]
    return mel, secs, targets


def greedy_text(vocab, logp):
    ids, _ = cc.greedy_ctc(logp.argmax(-1).tolist())
    return vocab.decode(ids)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True, help='stock large-v3-turbo HF folder')
    ap.add_argument('--encoder', required=True, help='round 1 encoder.pt')
    ap.add_argument('--root', required=True, help='what /work/ in the manifests stands for')
    ap.add_argument('--mix', required=True)
    ap.add_argument('--dev', required=True)
    ap.add_argument('--exclude', action='append', default=[], help='manifest whose sentences are never trained on')
    ap.add_argument('--out', required=True)
    ap.add_argument('--max-minutes', type=float, default=240)
    ap.add_argument('--dev-minutes', type=float, default=30)
    ap.add_argument('--batch', type=int, default=12)
    ap.add_argument('--lr', type=float, default=1e-3)
    ap.add_argument('--warmup', type=int, default=500)
    ap.add_argument('--est-steps', type=int, default=12000, help='steps the cosine schedule runs over')
    ap.add_argument('--min-points', type=float, default=0.3)
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--stop-file', default='')
    ap.add_argument('--limit-rows', type=int, default=0)
    ap.add_argument('--dev-limit', type=int, default=300)
    ap.add_argument('--seed', type=int, default=72)
    a = ap.parse_args()
    from transformers import WhisperModel, WhisperTokenizer
    os.makedirs(a.out, exist_ok=True)
    def path(name):
        return os.path.join(a.out, name)
    if os.path.exists(path('DONE')):
        print('already done:', open(path('DONE'), encoding='utf-8').read().strip())
        return
    torch.manual_seed(a.seed)
    dev_name = 'cuda'
    remap = ('/work/', a.root.rstrip('/') + '/')

    tok = WhisperTokenizer.from_pretrained(a.base)
    def pieces_of(word):
        return tok.tokenize(' ' + word)
    excluded = set()
    for m in a.exclude:
        excluded |= {cc.score_key(r['text']) for r in read_jsonl(m)}
    rows = [r for r in read_jsonl(a.mix) if r['src'] != 'user']
    n_all = len(rows)
    rows = [r for r in rows if cc.score_key(r['text']) not in excluded]
    print(f'rows {len(rows)} of {n_all} non-user rows ({n_all - len(rows)} dropped: sentence among the '
          f'{len(excluded)} of the evaluation sets); {sum(r["duration"] for r in rows) / 3600:.1f} h', flush=True)
    if os.path.exists(path('vocab.json')):
        vocab = cc.Vocab.load(path('vocab.json'))
    else:
        vocab = cc.build_vocab([r['text'] for r in rows], pieces_of)
        vocab.save(path('vocab.json'))
    rows = rows[:a.limit_rows] if a.limit_rows else rows
    print(f'vocabulary {len(vocab)} units', flush=True)
    filters = cc.mel_filters()

    whisper = WhisperModel.from_pretrained(a.base, torch_dtype=torch.float16, attn_implementation='sdpa',
                                           low_cpu_mem_usage=True)
    enc = whisper.encoder
    w = torch.load(a.encoder, map_location='cpu', weights_only=True)
    got = enc.load_state_dict({k: v.half() for k, v in w.items()}, strict=False)
    assert w and not got.unexpected_keys, got.unexpected_keys[:3]
    del w, whisper.decoder
    enc = enc.to(dev_name).eval().requires_grad_(False)
    d_in = enc.config.d_model

    heads = {'probe': cc.make_head(d_in, len(vocab), layers=0), 'head': cc.make_head(d_in, len(vocab), layers=4)}
    for h in heads.values():
        h.to(dev_name).train()
    params = [p for h in heads.values() for p in h.parameters()]
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    print('parameters ' + ', '.join(f'{n} {sum(p.numel() for p in h.parameters()) / 1e6:.1f} M'
                                    for n, h in heads.items()), flush=True)
    state = dict(step=0, minutes=0.0, history={n: [] for n in heads}, best={n: None for n in heads}, starts=0, dev_at=0.0)
    if os.path.exists(path('last.pt')):
        saved = torch.load(path('last.pt'), map_location=dev_name, weights_only=True)
        for n, h in heads.items():
            h.load_state_dict(saved['heads'][n])
        opt.load_state_dict(saved['opt'])
        state = saved['state']
        print(f'goes on from step {state["step"]}, {state["minutes"]:.1f} min', flush=True)
    state['starts'] += 1
    rng = random.Random(a.seed + 1000 * state['starts'])
    dev_rows = read_jsonl(a.dev)[:a.dev_limit]
    begun, before = time.time(), state['minutes']
    def minutes():
        return before + (time.time() - begun) / 60
    log = open(path('dev.jsonl'), 'a', encoding='utf-8')

    def checkpoint():
        state['minutes'] = minutes()
        tmp = path('last.pt.tmp')
        torch.save(dict(heads={n: h.state_dict() for n, h in heads.items()}, opt=opt.state_dict(), state=state), tmp)
        os.replace(tmp, path('last.pt'))

    @torch.no_grad()
    def features(mel, secs):
        frames = max(cc.frames_of(float(s)) for s in secs)
        with torch.autocast('cuda', torch.float16):
            feats = cc.encoder_forward(enc, mel.to(dev_name, torch.float16), frames)
        valid = torch.tensor([cc.frames_of(float(s)) for s in secs], device=dev_name)
        return feats, valid

    @torch.no_grad()
    def evaluate():
        for h in heads.values():
            h.eval()
        bad, total = {n: 0 for n in heads}, 0
        for r in dev_rows:
            x = load_audio(r['audio'].replace(*remap))
            mel = torch.from_numpy(cc.log_mel(x, filters))[None]
            feats, valid = features(mel, [len(x) / cc.SR])
            ref = cc.score_key(r['text'])
            total += len(ref)
            for n, h in heads.items():
                with torch.autocast('cuda', torch.float16):
                    logp = h(feats[:, :int(valid[0])])[0]
                bad[n] += min(cc.edit_distance(ref, cc.score_key(greedy_text(vocab, logp))), len(ref))
        res = {n: round(100 * b / total, 2) for n, b in bad.items()}
        for h in heads.values():
            h.train()
        state['dev_at'] = minutes()
        log.write(json.dumps(dict(step=state['step'], minutes=round(minutes(), 1), **res)) + '\n')
        log.flush()
        print(f'dev step {state["step"]} min {minutes():.1f}: CER {res}', flush=True)
        for n, h in heads.items():
            state['history'][n].append(res[n])
            if state['best'][n] is None or res[n] < state['best'][n]['cer']:
                state['best'][n] = dict(cer=res[n], step=state['step'])
                torch.save(dict(config=h.config, state=h.state_dict(), step=state['step'], dev_cer=res[n]), path(f'best-{n}.pt'))
        checkpoint()
        return res

    def no_gain_twice(hist):
        if len(hist) < 4:
            return False
        best, misses = hist[0], 0
        for v in hist[1:]:
            misses = 0 if v <= best - a.min_points else misses + 1
            best = min(best, v)
        return misses >= 2

    def batches():
        while True:
            data = Windows(windows(rows, rng), vocab, pieces_of, filters, remap)
            yield from torch.utils.data.DataLoader(data, a.batch, shuffle=False, num_workers=a.workers, drop_last=True,
                                                   collate_fn=collate, persistent_workers=False)

    if not state['history']['head']:
        evaluate()
    stream, reason, acc, done, saved_at = batches(), 'time', {}, 0, time.time()
    t_enc = t_head = 0.0
    while True:
        if a.stop_file and os.path.exists(a.stop_file):
            checkpoint()
            print('STOPPED by the stop file; last.pt is up to date', flush=True)
            return
        s = state['step']
        lr = a.lr * min(1.0, (s + 1) / a.warmup) * max(0.05, 0.5 * (1 + math.cos(math.pi * min(1.0, s / a.est_steps))))
        for g in opt.param_groups:
            g['lr'] = lr
        mel, secs, targets = next(stream)
        t0 = time.time()
        feats, valid = features(mel, secs)
        torch.cuda.synchronize()
        t1 = time.time()
        flat = torch.cat(targets).to(dev_name)
        tlen = torch.tensor([len(t) for t in targets], device=dev_name)
        loss = 0.0
        for n, h in heads.items():
            with torch.autocast('cuda', torch.float16):
                logp = h(feats.float(), valid)
            l_ = F.ctc_loss(logp.transpose(0, 1), flat, valid, tlen, blank=0, reduction='mean', zero_infinity=True)
            acc[n] = acc.get(n, 0.0) + l_.item()
            loss = loss + l_
        if not torch.isfinite(loss):
            raise SystemExit(f'loss is not finite at step {s}')
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 5.0)
        opt.step()
        torch.cuda.synchronize()
        t_enc, t_head = t_enc + t1 - t0, t_head + time.time() - t1
        state['step'] += 1
        done += 1
        if state['step'] % 50 == 0 or state['step'] <= 3:
            print(f'step {state["step"]} ' + ' '.join(f'{k}={v / done:.3f}' for k, v in acc.items())
                  + f' lr={lr:.2e} enc_s={t_enc / done:.2f} head_s={t_head / done:.2f} min={minutes():.1f}', flush=True)
            acc, done, t_enc, t_head = {}, 0, 0.0, 0.0
        late = minutes() > a.max_minutes
        if minutes() - state['dev_at'] >= a.dev_minutes or late:
            evaluate()
            if no_gain_twice(state['history']['head']):
                reason = 'two evaluations in a row without a gain'
                break
        elif time.time() - saved_at > 900:
            checkpoint()
            saved_at = time.time()
        if late:
            break
    checkpoint()
    with open(path('DONE'), 'w', encoding='utf-8') as f:
        f.write(f'{reason}; step {state["step"]}, {minutes():.1f} min, {state["starts"]} start(s); best {state["best"]}\n')
    print('DONE', reason, flush=True)


if __name__ == '__main__':
    main()
