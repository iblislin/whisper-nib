#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D, two-pass (U2 shape): export blockcausal1 with the CTC head to an ONNX model folder
that u2stream.py reads.

  export_u2.py --base HF --encoder encoder.pt --head best-head.pt --vocab vocab.json \
               --reuse BC1_FOLDER --out DIR

The folder holds what tools/streaming-c/onnx/export.py writes for blockcausal1, with two changes:
  block.onnx   export.FixedBlock (fixed 1500-frame cache, the used frames gathered) that ALSO returns
               the look-ahead frames ("edge"): the CTC head's provisional text reads them. The encoder
               computes them anyway; the app throws them away.
  head.onnx    one step of the CTC head with its own key/value cache, so a live step runs the head
               over the new block and its edge only, not over the whole piece again:
                 block (1, n, 1280), look (1, m, 1280), past_len, past_k_j/past_v_j (H, 1500, 64)
                 -> ids (1, n + m) int64 (the arg max per frame), present_k_j/present_v_j
               A frame sees the cached frames (all of earlier blocks) and the new frames of its own
               block or an earlier one: the block-causal mask of ctc_common.head_mask. Only the n
               finished frames are written to the cache; the edge belongs to the next block, which
               the next step encodes again with its own look-ahead.
  meta.json    kind "u2", files front, block, head, cross, decoder; the head's vocabulary.
front, cross and decoder are the same graphs as export.py's: --reuse copies them (and the tokenizer
and mel filters) from an export.py blockcausal folder of the same weights instead of exporting
them again. tools/streaming-c/onnx/quantize.py makes int8 / int4 variants of the result.
"""
import argparse
import json
import os
import shutil
import sys

import torch
import torch.nn as nn
import torch.nn.functional as F

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'streaming-c', 'onnx'))
import ctc_common as cc  # noqa: E402

CACHE = cc.MAX_FRAMES


class EdgeBlock(nn.Module):
    """export.FixedBlock with masked=False, returning hidden (1, n, d) and edge (1, m, d)."""

    def __init__(self, enc, frames=CACHE):
        super().__init__()
        self.enc, self.frames = enc, frames

    def forward(self, block, look, past_len, *past):
        n = block.shape[1]
        h = torch.cat([block, look], 1)
        idx = torch.arange(self.frames, device=h.device)
        write = (idx >= past_len) & (idx < past_len + n)
        pick = torch.clamp(idx - past_len, 0, n - 1)
        used = torch.arange(past_len, device=h.device)
        new = []
        for j, layer in enumerate(self.enc.layers):
            a = layer.self_attn
            y = layer.self_attn_layer_norm(h)
            q, k, v = (heads_split(p(y), a.num_heads) for p in (a.q_proj, a.k_proj, a.v_proj))
            pk, pv = past[2 * j], past[2 * j + 1]
            kk = torch.cat([pk.index_select(1, used)[None], k], 2)
            vv = torch.cat([pv.index_select(1, used)[None], v], 2)
            o = F.scaled_dot_product_attention(q, kk, vv)
            h = h + a.out_proj(o.transpose(1, 2).reshape(h.shape))
            h = h + layer.fc2(F.gelu(layer.fc1(layer.final_layer_norm(h))))
            new.append(torch.where(write[None, :, None], k[0].index_select(1, pick), pk))
            new.append(torch.where(write[None, :, None], v[0].index_select(1, pick), pv))
        out = self.enc.layer_norm(h)
        return (out[:, :n], out[:, n:], *new)


def heads_split(t, heads):
    b, s, d = t.shape
    return t.view(b, s, heads, d // heads).transpose(1, 2)


class HeadStep(nn.Module):
    """One step of ctc_common's CTCHead (layers > 0) with a fixed-size key/value cache per layer.

    logits=True returns the log-probabilities (1, n + m, vocab) instead of the arg max (tests)."""

    def __init__(self, head, frames=CACHE, logits=False):
        super().__init__()
        if not head.config['layers']:
            raise ValueError('a linear probe has no attention: export the 4-layer head')
        self.head, self.frames, self.logits = head, frames, logits

    def forward(self, block, look, past_len, *past):
        hd, cfg = self.head, self.head.config
        n = block.shape[1]
        h = hd.down(hd.norm(torch.cat([block, look], 1)))
        t, heads = h.shape[1], cfg['heads']
        pos = past_len + torch.arange(t, device=h.device)
        blk = pos // cc.CHUNK
        allowed = blk[None, :] <= blk[:, None]                       # new keys: own block or earlier
        neg = torch.full((t, t), -1e4, dtype=h.dtype, device=h.device)
        used = torch.arange(past_len, device=h.device)
        # cached keys are all visible; the (t, past_len) zeros are taken from a fixed-size row so the
        # traced graph keeps past_len dynamic
        seen = torch.zeros(t, self.frames, dtype=h.dtype, device=h.device).index_select(1, used)
        mask = torch.cat([seen, torch.where(allowed, torch.zeros_like(neg), neg)], 1)
        idx = torch.arange(self.frames, device=h.device)
        write = (idx >= past_len) & (idx < past_len + n)
        pick = torch.clamp(idx - past_len, 0, n - 1)
        new = []
        for j, layer in enumerate(hd.layers):
            q, k, v = layer.qkv(layer.n1(h)).view(1, t, 3, heads, -1).permute(2, 0, 3, 1, 4)
            pk, pv = past[2 * j], past[2 * j + 1]
            kk = torch.cat([pk.index_select(1, used)[None], k], 2)
            vv = torch.cat([pv.index_select(1, used)[None], v], 2)
            a = F.scaled_dot_product_attention(q, kk, vv, attn_mask=mask[None, None])
            h = h + layer.out(a.transpose(1, 2).reshape(1, t, -1))
            h = h + layer.ff2(F.gelu(layer.ff1(layer.n2(h))))
            new.append(torch.where(write[None, :, None], k[0].index_select(1, pick), pk))
            new.append(torch.where(write[None, :, None], v[0].index_select(1, pick), pv))
        z = hd.proj(hd.final(h))
        out = F.log_softmax(z.float(), -1) if self.logits else z.argmax(-1)
        return (out, *new)


def empty_cache(head, dtype=torch.float32, device='cpu', frames=CACHE):
    """past_k_j / past_v_j of HeadStep, all zeros."""
    cfg = head.config
    shape = (cfg['heads'], frames, cfg['d'] // cfg['heads'])
    return [torch.zeros(shape, dtype=dtype, device=device) for _ in range(2 * cfg['layers'])]


def export(module, args, path, in_names, out_names, dynamic):
    torch.onnx.export(module, args, path, input_names=in_names, output_names=out_names,
                      dynamic_axes=dynamic, opset_version=18, dynamo=False, do_constant_folding=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', required=True)
    ap.add_argument('--encoder', required=True)
    ap.add_argument('--head', required=True)
    ap.add_argument('--vocab', required=True)
    ap.add_argument('--reuse', required=True, help='an export.py blockcausal folder of the same weights (float16)')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    import export as bc1_export
    if os.path.exists(a.out) and os.listdir(a.out):
        raise SystemExit(f'{a.out} is not empty; give a new folder')
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.reuse, 'meta.json'), encoding='utf-8') as f:
        meta = json.load(f)
    if meta.get('dtype') != 'float16' or meta.get('cache') != 'fixed' or 'weights' in meta:
        raise SystemExit('--reuse must be a float16 export.py blockcausal folder with the fixed cache')
    for name in sorted(os.listdir(a.reuse)):
        if name.split('.onnx')[0] in ('front', 'cross', 'decoder') or name in ('tokenizer.json', 'mel_filters.npy'):
            shutil.copy2(os.path.join(a.reuse, name), a.out)
    device, dtype = 'cuda', torch.float16
    model, _ = bc1_export.load(a.base, a.encoder, dtype)
    enc = model.model.encoder.to(device)
    del model.model.decoder
    H, L, d = meta['heads'], meta['encoder_layers'], enc.config.d_model
    head = cc.load_head(a.head, device).to(dtype)
    z = lambda *s: torch.zeros(*s, dtype=dtype, device=device)
    with torch.inference_mode():
        kv = [f'past_{x}_{j}' for j in range(L) for x in 'kv']
        export(EdgeBlock(enc), (z(1, 100, d), z(1, 100, d), torch.tensor(200, device=device), *[z(H, CACHE, 64) for _ in kv]),
               os.path.join(a.out, 'block.onnx'), ['block', 'look', 'past_len'] + kv,
               ['hidden', 'edge'] + [p.replace('past', 'present') for p in kv],
               {'block': {1: 'n'}, 'look': {1: 'm'}, 'hidden': {1: 'n'}, 'edge': {1: 'm'}})
        hkv = [f'past_{x}_{j}' for j in range(head.config['layers']) for x in 'kv']
        export(HeadStep(head), (z(1, 100, d), z(1, 100, d), torch.tensor(200, device=device),
                                *empty_cache(head, dtype, device)),
               os.path.join(a.out, 'head.onnx'), ['block', 'look', 'past_len'] + hkv,
               ['ids'] + [p.replace('past', 'present') for p in hkv],
               {'block': {1: 'n'}, 'look': {1: 'm'}, 'ids': {1: 'n_plus_m'}})
    bc1_export.consolidate(a.out)
    meta.update(kind='u2', files=['front', 'block', 'head', 'cross', 'decoder'],
                head={k: v for k, v in head.config.items() if k != 'dropout'}, vocab=cc.Vocab.load(a.vocab).units[1:])
    with open(os.path.join(a.out, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False)
    print('wrote', a.out, sorted(os.listdir(a.out)))


if __name__ == '__main__':
    main()
