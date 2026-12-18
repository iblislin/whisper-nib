#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment, stage (a): export the block-causal round 1 model ("blockcausal1") or r6 to an
ONNX model folder that ortstream.py reads.

  export.py blockcausal --base <HF large-v3-turbo folder> --encoder <round 1 encoder.pt> --out DIR
  export.py full        --base <HF r6 folder> --out DIR
  [--dtype float16|float32]

The graphs are written from the HF modules' weights by small torch modules that do exactly what
src/whisperwriter/whisper_stream_engine.py does (Blocks.run, Model.greedy's decoder call), so the
exported graph has no transformers cache classes in it. The block-causal mask is never a mask
tensor here, as in the app: a block's queries attend to the cached keys of the finished blocks
plus the block and its look-ahead, which is exactly the block-causal pattern.
"""
import argparse
import json
import os
import shutil
import sys

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


def heads_split(t, heads):
    b, s, d = t.shape
    return t.view(b, s, heads, d // heads).transpose(1, 2)


class Front(nn.Module):
    """Blocks.front: conv1, conv2, positions. mel (1, 128, 3000) -> (1, 1500, 1280)."""

    def __init__(self, enc):
        super().__init__()
        self.enc = enc

    def forward(self, mel):
        e = self.enc
        x = F.gelu(e.conv2(F.gelu(e.conv1(mel)))).permute(0, 2, 1)
        return x + e.embed_positions.weight[None, :x.shape[1]].to(x.dtype)


class Block(nn.Module):
    """Blocks.run for one block: block (1, n, d), look (1, m, d), past_kv (L, 2, H, P, 64) ->
    hidden (1, n, d) after the final LayerNorm, present_kv (L, 2, H, P + n, 64)."""

    def __init__(self, enc):
        super().__init__()
        self.enc = enc

    def forward(self, block, look, past_kv):
        n = block.shape[1]
        h = torch.cat([block, look], 1)
        keep = past_kv.shape[3] + n
        new = []
        for j, layer in enumerate(self.enc.layers):
            a = layer.self_attn
            y = layer.self_attn_layer_norm(h)
            q, k, v = (heads_split(p(y), a.num_heads) for p in (a.q_proj, a.k_proj, a.v_proj))
            k = torch.cat([past_kv[j, 0][None], k], 2)
            v = torch.cat([past_kv[j, 1][None], v], 2)
            o = F.scaled_dot_product_attention(q, k, v).transpose(1, 2).reshape(h.shape)
            h = h + a.out_proj(o)
            h = h + layer.fc2(F.gelu(layer.fc1(layer.final_layer_norm(h))))
            new.append(torch.stack([k[0, :, :keep], v[0, :, :keep]]))
        return self.enc.layer_norm(h)[:, :n], torch.stack(new)


class FixedBlock(nn.Module):
    """Blocks.run with a cache of constant size, one key and one value tensor per layer
    (past_k_j, past_v_j: (H, 1500, 64)), the finished blocks in their first past_len frames (the
    rest is ignored). The block's queries attend to those frames and to the block and its
    look-ahead. present_k_j/present_v_j are the same buffers with the block's n frames written at
    past_len.

    masked=False (default): the first past_len frames are gathered (Range + Gather), then plain
    attention, the same arithmetic as the app. masked=True: attention over all 1500 frames with an
    additive mask that hides the unused ones, the form a fused attention op takes the
    block-causal pattern in; in fp16 it moved block 0's output by up to 0.10 against the app
    (torch, same weights), so it is a stage (b) variant only.

    Why a constant size: with the growing cache (Block) every call asks ONNX Runtime's CUDA arena
    for a size it has not seen, and the outputs that outlive a run fragment it until it runs out
    (measured, CUDA EP, 4.6 GB free: out of memory within the first 50 clips, with arena shrinkage
    on). One stacked (L, 2, H, 1500, 64) tensor ran out too: its final Concat is one more 245 MB
    copy."""

    def __init__(self, enc, frames=1500, masked=False):
        super().__init__()
        self.enc, self.frames, self.masked = enc, frames, masked

    def forward(self, block, look, past_len, *past):
        past_kv = [(past[2 * j], past[2 * j + 1]) for j in range(len(past) // 2)]
        n = block.shape[1]
        h = torch.cat([block, look], 1)
        idx = torch.arange(self.frames, device=h.device)
        valid = idx < past_len
        mask = torch.zeros(self.frames, dtype=h.dtype, device=h.device).masked_fill(~valid, -65504.0)
        mask = torch.cat([mask, torch.zeros(h.shape[1], dtype=h.dtype, device=h.device)])
        write = (idx >= past_len) & (idx < past_len + n)
        pick = torch.clamp(idx - past_len, 0, n - 1)
        used = torch.arange(past_len, device=h.device)
        new = []
        for j, layer in enumerate(self.enc.layers):
            a = layer.self_attn
            y = layer.self_attn_layer_norm(h)
            q, k, v = (heads_split(p(y), a.num_heads) for p in (a.q_proj, a.k_proj, a.v_proj))
            pk, pv = past_kv[j]
            if self.masked:
                kk, vv = torch.cat([pk[None], k], 2), torch.cat([pv[None], v], 2)
                o = F.scaled_dot_product_attention(q, kk, vv, attn_mask=mask[None, None, None])
            else:
                kk = torch.cat([pk.index_select(1, used)[None], k], 2)
                vv = torch.cat([pv.index_select(1, used)[None], v], 2)
                o = F.scaled_dot_product_attention(q, kk, vv)
            h = h + a.out_proj(o.transpose(1, 2).reshape(h.shape))
            h = h + layer.fc2(F.gelu(layer.fc1(layer.final_layer_norm(h))))
            new.append(torch.where(write[None, :, None], k[0].index_select(1, pick), pk))
            new.append(torch.where(write[None, :, None], v[0].index_select(1, pick), pv))
        return (self.enc.layer_norm(h)[:, :n], *new)


class FullEncoder(nn.Module):
    """r6: the stock Whisper encoder. mel (1, 128, 3000) -> memory (1, 1500, d)."""

    def __init__(self, enc):
        super().__init__()
        self.enc = enc

    def forward(self, mel):
        return self.enc(input_features=mel).last_hidden_state


class Cross(nn.Module):
    """Cross-attention keys and values of every decoder layer: memory (1, T, d) -> (L, 2, H, T, 64)."""

    def __init__(self, dec):
        super().__init__()
        self.dec = dec

    def forward(self, memory):
        out = []
        for layer in self.dec.layers:
            a = layer.encoder_attn
            k, v = heads_split(a.k_proj(memory), a.num_heads), heads_split(a.v_proj(memory), a.num_heads)
            out.append(torch.stack([k[0], v[0]]))
        return torch.stack(out)


class Decoder(nn.Module):
    """One call of Model.greedy's decoder: input_ids (1, S), past_kv (L, 2, H, P, 64), cross_kv ->
    logits of the last position (1, V) float32, present_kv (L, 2, H, P + S, 64), align (T,) float32:
    the mean over `align_heads` of the last position's cross-attention weights (character time)."""

    def __init__(self, dec, proj, align_heads):
        super().__init__()
        self.dec, self.proj, self.align_heads = dec, proj, align_heads

    def forward(self, input_ids, past_kv, cross_kv):
        d = self.dec
        s, p = input_ids.shape[1], past_kv.shape[3]
        pos = torch.arange(s, device=input_ids.device) + p
        h = d.embed_tokens(input_ids) + d.embed_positions.weight[pos][None].to(d.embed_tokens.weight.dtype)
        allowed = pos[:, None] >= torch.arange(p + s, device=input_ids.device)[None, :]
        # an additive mask in the model's dtype: a boolean one made the legacy exporter's attention
        # come out in float32, which the next LayerNorm (fp16 weights) rejects
        mask = torch.zeros(allowed.shape, dtype=h.dtype, device=h.device).masked_fill(~allowed, -65504.0)
        new, align = [], []
        for j, layer in enumerate(d.layers):
            a = layer.self_attn
            y = layer.self_attn_layer_norm(h)
            # as transformers does it: q scaled before the product, the attention itself unscaled
            q = heads_split(a.q_proj(y) * a.scaling, a.num_heads)
            k, v = heads_split(a.k_proj(y), a.num_heads), heads_split(a.v_proj(y), a.num_heads)
            k = torch.cat([past_kv[j, 0][None], k], 2)
            v = torch.cat([past_kv[j, 1][None], v], 2)
            new.append(torch.stack([k[0], v[0]]))
            o = torch.matmul(torch.softmax(torch.matmul(q, k.transpose(-1, -2)) + mask, dim=-1), v)
            h = h + a.out_proj(o.transpose(1, 2).reshape(h.shape))
            c = layer.encoder_attn
            y = layer.encoder_attn_layer_norm(h)
            q = heads_split(c.q_proj(y) * c.scaling, c.num_heads)
            w = torch.softmax(torch.matmul(q, cross_kv[j, 0][None].transpose(-1, -2)), dim=-1)
            for hl, hh in self.align_heads:
                if hl == j:
                    align.append(w[0, hh, -1].float())
            o = torch.matmul(w, cross_kv[j, 1][None])
            h = h + c.out_proj(o.transpose(1, 2).reshape(h.shape))
            h = h + layer.fc2(F.gelu(layer.fc1(layer.final_layer_norm(h))))
        h = d.layer_norm(h)
        logits = self.proj(h[:, -1]).float()
        return logits, torch.stack(new), torch.stack(align).mean(0)


def load(base, encoder, dtype):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..', 'src'))
    from transformers import WhisperForConditionalGeneration, WhisperProcessor
    model = WhisperForConditionalGeneration.from_pretrained(base, torch_dtype=dtype, attn_implementation='sdpa',
                                                            low_cpu_mem_usage=True).eval()
    if encoder:
        w = torch.load(encoder, map_location='cpu', weights_only=True)
        both = any(k.startswith('encoder.') for k in w)
        target = model.model if both else model.model.encoder
        got = target.load_state_dict({k: v.to(dtype) for k, v in w.items()}, strict=False)
        assert w and not got.unexpected_keys, got.unexpected_keys[:3]
    return model, WhisperProcessor.from_pretrained(base)


def meta_for(model, processor, kind, dtype):
    tok = processor.tokenizer
    t = tok.convert_tokens_to_ids
    eot = t('<|endoftext|>')
    gen = model.generation_config
    suppress = sorted(set(list(gen.suppress_tokens or []) + list(range(eot + 1, model.config.vocab_size))) - {eot})
    heads = list(getattr(gen, 'alignment_heads', None) or [])
    align = [h for h in heads if h[0] == 2] or heads
    files = ['front', 'block', 'cross', 'decoder'] if kind == 'blockcausal' else ['encoder', 'cross', 'decoder']
    return {'kind': kind, 'dtype': 'float16' if dtype == torch.float16 else 'float32',
            'prompt': [t('<|startoftranscript|>'), t('<|zh|>'), t('<|transcribe|>'), t('<|notimestamps|>')],
            'eot': eot, 'suppress': suppress, 'begin_suppress': list(gen.begin_suppress_tokens or [220, eot]),
            'align_heads': align, 'heads': model.config.encoder_attention_heads,
            'encoder_layers': model.config.encoder_layers, 'decoder_layers': model.config.decoder_layers,
            'files': files}


def export(module, args, path, in_names, out_names, dynamic):
    torch.onnx.export(module, args, path, input_names=in_names, output_names=out_names,
                      dynamic_axes=dynamic, opset_version=18, dynamo=False, do_constant_folding=True)


def consolidate(folder):
    """A graph over 2 GB (the fp32 encoder) is written by the exporter with one external file per
    tensor, hundreds of them in the folder. Re-save every graph that has external data with all of
    it in one <name>.onnx.data file and delete the loose files, so the folder can be copied."""
    import onnx
    from onnx.external_data_helper import _get_all_tensors, uses_external_data
    loose = set()
    for name in sorted(os.listdir(folder)):
        if not name.endswith('.onnx'):
            continue
        path = os.path.join(folder, name)
        m = onnx.load(path, load_external_data=False)
        # initializers and Constant-node attributes alike (the exporter writes both out)
        files = {e.value for t in _get_all_tensors(m) if uses_external_data(t)
                 for e in t.external_data if e.key == 'location'}
        if not files or files == {name + '.data'}:
            continue
        m = onnx.load(path)
        onnx.save(m, path, save_as_external_data=True, all_tensors_to_one_file=True, location=name + '.data')
        loose |= files
    for f in loose:
        os.remove(os.path.join(folder, f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('kind', choices=('blockcausal', 'full', 'consolidate'))
    ap.add_argument('--base', default='')
    ap.add_argument('--encoder', default='')
    ap.add_argument('--out', required=True)
    ap.add_argument('--dtype', default='float16', choices=('float16', 'float32'))
    ap.add_argument('--cache', default='fixed', choices=('fixed', 'fixed-mask', 'growing'),
                    help='blockcausal encoder cache: fixed 1500 frames + past_len, the used frames gathered '
                         '(default) or masked; or growing as in the app (runs out of CUDA arena memory)')
    a = ap.parse_args()
    if a.kind == 'consolidate':         # an existing model folder (export.py consolidate --out DIR)
        return consolidate(a.out)
    if not a.base:
        ap.error('--base is required')
    dtype = torch.float16 if a.dtype == 'float16' else torch.float32
    if a.kind == 'blockcausal' and not a.encoder:
        ap.error('blockcausal needs --encoder')
    # fp16 export traces on CUDA (CPU has no fp16 kernels for every op); fp32 on CPU
    device = 'cuda' if dtype == torch.float16 else 'cpu'
    model, processor = load(a.base, a.encoder, dtype)
    model = model.to(device)
    os.makedirs(a.out, exist_ok=True)
    meta = meta_for(model, processor, a.kind, dtype)
    enc, dec = model.model.encoder, model.model.decoder
    d, H, L, Ld = model.config.d_model, meta['heads'], meta['encoder_layers'], meta['decoder_layers']
    z = lambda *s: torch.zeros(*s, dtype=dtype, device=device)
    with torch.inference_mode():
        if a.kind == 'blockcausal':
            export(Front(enc), (z(1, 128, 3000),), os.path.join(a.out, 'front.onnx'), ['mel'], ['conv'], None)
            path = os.path.join(a.out, 'block.onnx')
            if a.cache == 'growing':
                export(Block(enc), (z(1, 100, d), z(1, 100, d), z(L, 2, H, 200, 64)), path,
                       ['block', 'look', 'past_kv'], ['hidden', 'present_kv'],
                       {'block': {1: 'n'}, 'look': {1: 'm'}, 'past_kv': {3: 'p'}, 'hidden': {1: 'n'},
                        'present_kv': {3: 'p_plus_n'}})
            else:
                kv = [f'past_{x}_{j}' for j in range(L) for x in 'kv']
                export(FixedBlock(enc, masked=a.cache == 'fixed-mask'), (z(1, 100, d), z(1, 100, d), torch.tensor(200, device=device),
                                         *[z(H, 1500, 64) for _ in kv]), path,
                       ['block', 'look', 'past_len'] + kv, ['hidden'] + [p.replace('past', 'present') for p in kv],
                       {'block': {1: 'n'}, 'look': {1: 'm'}, 'hidden': {1: 'n'}})
            meta['cache'] = 'growing' if a.cache == 'growing' else 'fixed'
        else:
            export(FullEncoder(enc), (z(1, 128, 3000),), os.path.join(a.out, 'encoder.onnx'), ['mel'], ['memory'], None)
        export(Cross(dec), (z(1, 300, d),), os.path.join(a.out, 'cross.onnx'), ['memory'], ['cross_kv'],
               {'memory': {1: 't'}, 'cross_kv': {3: 't'}})
        ids = torch.tensor([meta['prompt'] + [100, 200]], device=device)
        export(Decoder(dec, model.proj_out, [tuple(h) for h in meta['align_heads']]),
               (ids, z(Ld, 2, H, 3, 64), z(Ld, 2, H, 300, 64)), os.path.join(a.out, 'decoder.onnx'),
               ['input_ids', 'past_kv', 'cross_kv'], ['logits', 'present_kv', 'align'],
               {'input_ids': {1: 's'}, 'past_kv': {3: 'p'}, 'cross_kv': {3: 't'}, 'present_kv': {3: 'p_plus_s'},
                'align': {0: 't'}})
    consolidate(a.out)
    np.save(os.path.join(a.out, 'mel_filters.npy'), np.asarray(processor.feature_extractor.mel_filters, np.float32).T)
    shutil.copy(os.path.join(a.base, 'tokenizer.json'), os.path.join(a.out, 'tokenizer.json'))
    with open(os.path.join(a.out, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f)
    print('wrote', a.out, sorted(os.listdir(a.out)))


if __name__ == '__main__':
    main()
