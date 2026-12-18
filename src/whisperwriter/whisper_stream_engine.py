# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The PyTorch engine of the live Whisper preview (#71 stage 1; whisper_stream.py runs it).

Brought over from the prototype in tools/streaming-c (chunk_whisper.py, live_eval.py's `Blocks`,
live_mic.py's `Piece`), reduced to what the preview needs: Whisper large-v3-turbo in fp16 on CUDA
with the trained encoder weights, an encoder that keeps the keys and values of finished 2 s blocks,
and greedy decoding with local agreement.

Only whisper_stream imports this module, on its worker thread, and only when the setting is on and
the capability is present: torch and transformers are never imported at start-up.

What the encoder sees: a block's output depends on its own frames, the earlier blocks and LOOK
frames after it (the look-ahead is encoded with the block and thrown away). The log-mel floor is
causal too (`causal_floor`): it comes from the loudest frame up to the end of each block, never
from sound still to come.
"""
import logging

import numpy as np
import torch
import torch.nn.functional as F

from whisperwriter.whisper_stream import (
    CHUNK, EDGE, FPS, LOOK, SAMPLE_RATE, Cancelled, need,
)

log = logging.getLogger('whisper_stream')

MAX_FRAMES = 1500           # 30 s of encoder frames
N_FFT, HOP = 400, 160


def loop_period(tokens, repeats=4, longest=12):
    """p when the tokens end in `repeats` equal runs of p tokens, else 0. One token alone must come
    8 times: a person may well say the same character four times."""
    for p in range(1, longest + 1):
        n = p * (2 * repeats if p == 1 else repeats)
        if len(tokens) >= n and tokens[-n:-p] == tokens[p - n:]:
            return p
    return 0


def eager_cross_attention(decoder):
    """Cross-attention returns its weights (the local agreement's character times). Each layer gets
    its OWN config: encoder and decoder share one object, and setting "eager" there would turn the
    encoder to a path that does not apply the block mask."""
    import copy
    for layer in decoder.layers:
        layer.encoder_attn.config = copy.deepcopy(layer.encoder_attn.config)
        layer.encoder_attn.config._attn_implementation = 'eager'


class Model:
    """Whisper with the trained encoder, on one device. `base` is a transformers model folder."""

    def __init__(self, base, device='cuda', dtype=torch.float16):
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        self.device, self.dtype = device, dtype
        self.model = WhisperForConditionalGeneration.from_pretrained(
            base, torch_dtype=dtype, attn_implementation='sdpa', low_cpu_mem_usage=True).to(device).eval()
        processor = WhisperProcessor.from_pretrained(base)
        self.fe, self.tok = processor.feature_extractor, processor.tokenizer
        self.encoder, self.decoder = self.model.model.encoder, self.model.model.decoder
        eager_cross_attention(self.decoder)
        t = self.tok.convert_tokens_to_ids
        self.prompt = [t('<|startoftranscript|>'), t('<|zh|>'), t('<|transcribe|>'), t('<|notimestamps|>')]
        self.eot = t('<|endoftext|>')
        gen = self.model.generation_config
        suppress = list(gen.suppress_tokens or []) + list(range(self.eot + 1, self.model.config.vocab_size))
        self.suppress = torch.tensor(sorted(set(suppress) - {self.eot}), device=device)
        self.begin_suppress = torch.tensor(list(gen.begin_suppress_tokens or [220, self.eot]), device=device)
        heads = list(getattr(gen, 'alignment_heads', None) or [])
        # Of turbo's six alignment heads only the two of decoder layer 2 follow the audio token by token.
        self.heads = [h for h in heads if h[0] == 2] or heads
        self.window = torch.hann_window(N_FFT)
        self.filters = torch.from_numpy(np.asarray(self.fe.mel_filters, dtype=np.float32)).T

    def load_encoder(self, path):
        """The trained encoder weights, read to the CPU first: a GPU copy of the fp32 file would
        not fit beside the model."""
        w = torch.load(path, map_location='cpu', weights_only=True)
        both = any(k.startswith('encoder.') for k in w)
        target = self.model.model if both else self.encoder
        got = target.load_state_dict({k: v.to(self.dtype) for k, v in w.items()}, strict=False)
        if not w or got.unexpected_keys:
            raise ValueError(f'not encoder weights: {got.unexpected_keys[:3]}')
        del w

    def log_mel(self, x):
        """(1, 128, 3000) with a causal floor per mel frame: the floor is the loudest frame so far
        less 8, never the loudest of the whole clip."""
        x = np.pad(x[:30 * SAMPLE_RATE], (0, max(0, 30 * SAMPLE_RATE - len(x))))
        stft = torch.stft(torch.from_numpy(x), N_FFT, HOP, window=self.window, return_complex=True)
        power = stft[..., :-1].abs() ** 2
        feats = torch.clamp(self.filters @ power, min=1e-10).log10().numpy()
        peak = np.maximum.accumulate(feats.max(axis=0))
        feats = (np.maximum(feats, peak[None, :] - 8.0) + 4.0) / 4.0
        return torch.from_numpy(np.asarray(feats, dtype=np.float32))[None].to(self.device, self.dtype)

    def new_cache(self):
        from transformers import DynamicCache, EncoderDecoderCache
        return EncoderDecoderCache(DynamicCache(config=self.model.config), DynamicCache(config=self.model.config))

    @torch.inference_mode()
    def greedy(self, memory, prefix, max_new, last, cancelled):
        """Greedy tokens after prompt + prefix over `memory` (1, T, d): (tokens, frames). A repetition
        loop is cut to one copy. `cancelled()` true raises Cancelled before the next token."""
        ids = torch.tensor([self.prompt + list(prefix)], device=self.device)
        cache, out, frames = self.new_cache(), [], []
        fresh = not prefix
        for _ in range(max_new):
            if cancelled():
                raise Cancelled()
            r = self.decoder(input_ids=ids, encoder_hidden_states=memory, past_key_values=cache,
                             use_cache=True, output_attentions=True)
            logits = self.model.proj_out(r.last_hidden_state[:, -1])[0].float()
            logits[self.suppress] = -torch.inf
            if fresh and not out:
                logits[self.begin_suppress] = -torch.inf
            token = int(logits.argmax())
            w = torch.stack([r.cross_attentions[layer][0, head, -1] for layer, head in self.heads]).mean(0)
            if token == self.eot:
                break
            out.append(token)
            frames.append(int(w.argmax()))
            period = loop_period(out)
            if period:
                return out[:-3 * period], frames[:-3 * period]
            ids = torch.tensor([[token]], device=self.device)
        return out, frames

    def text(self, tokens):
        """Text of the tokens; a character whose bytes are not complete yet is left out."""
        return self.tok.decode(list(tokens), skip_special_tokens=True).rstrip('\ufffd')


class Blocks:
    """The block-wise encoder with cached keys and values."""

    def __init__(self, encoder):
        self.enc, self.cache, self.states = encoder, None, []

    def front(self, mel):
        e = self.enc
        x = F.gelu(e.conv2(F.gelu(e.conv1(mel)))).permute(0, 2, 1)
        return x + e.embed_positions.weight[None, :x.shape[1]].to(x.dtype)

    def run(self, conv, i, cache):
        h, n, new = conv[:, i * CHUNK:(i + 1) * CHUNK + LOOK], min(CHUNK, conv.shape[1] - i * CHUNK), []
        for j, layer in enumerate(self.enc.layers):
            a, y = layer.self_attn, layer.self_attn_layer_norm(h)

            def split(t, a=a):
                return t.view(1, -1, a.num_heads, t.shape[-1] // a.num_heads).transpose(1, 2)
            q, k, v = split(a.q_proj(y)), split(a.k_proj(y)), split(a.v_proj(y))
            if cache:
                k, v = torch.cat([cache[j][0], k], 2), torch.cat([cache[j][1], v], 2)
            h = h + a.out_proj(F.scaled_dot_product_attention(q, k, v).transpose(1, 2).reshape(h.shape))
            h = h + layer.fc2(F.gelu(layer.fc1(layer.final_layer_norm(h))))
            keep = k.shape[2] - y.shape[1] + n
            new.append((k[:, :, :keep], v[:, :, :keep]))
        return self.enc.layer_norm(h)[:, :n], new

    def add(self, conv, upto):
        """Encodes the blocks up to frame `upto` for good; conv must reach LOOK frames further."""
        while len(self.states) * CHUNK < upto:
            h, self.cache = self.run(conv[:, :upto + LOOK], len(self.states), self.cache)
            self.states.append(h)

    def ahead(self, conv):
        """What comes after the finished blocks, encoded to the end of conv and not kept."""
        out, cache, i = [], self.cache, len(self.states)
        while i * CHUNK < conv.shape[1]:
            h, cache = self.run(conv, i, cache)
            out.append(h)
            i += 1
        return out


class Piece:
    """One piece of at most 30 s, decoded step by step (live_mic.py's Piece)."""

    def __init__(self, model, rule):
        self.model, self.rule = model, rule
        self.enc = Blocks(model.encoder)
        self.committed, self.previous = [], []
        self.heard_to = 0.0          # s in the piece where the last committed token was heard

    @torch.inference_mode()
    def step(self, x, k, last, cancelled):
        """Step k over the piece's sound x (all of it so far): (final text, provisional text)."""
        m, rule = self.model, self.rule
        at = min(need(k), len(x) / SAMPLE_RATE)
        conv = self.enc.front(m.log_mel(x[:int(round(at * SAMPLE_RATE))]))
        if last:
            memory = torch.cat(self.enc.states + self.enc.ahead(conv), 1)
        else:
            self.enc.add(conv, k * CHUNK)
            memory = torch.cat(self.enc.states, 1)
            if rule['pad'] is not None:
                edge = k * CHUNK + LOOK
                upto = min(MAX_FRAMES, edge + int(rule['pad'] * FPS))
                memory = torch.cat([memory] + self.enc.ahead(conv[:, :upto]), 1)
        cap = int(15 + 10 * (at - self.heard_to))
        usual = m.begin_suppress
        m.begin_suppress = usual[usual != m.eot] if rule['empty'] else usual
        try:
            toks, frames = m.greedy(memory, self.committed, cap, last, cancelled)
        finally:
            m.begin_suppress = usual
        new = len(toks)
        if not last:
            new = 0
            while new < min(len(toks), len(self.previous)) and toks[new] == self.previous[new]:
                new += 1
        self.previous = toks[new:] if not last else []
        self.committed += toks[:new]
        if new:
            self.heard_to = frames[new - 1] / FPS
        final = m.text(self.committed)
        return final, m.text(self.committed + self.previous)[len(final):]


class Engine:
    def __init__(self, model, rule):
        self.model, self.rule = model, rule

    def new_piece(self):
        return Piece(self.model, self.rule)


def load(paths, gpu_gb=3.0):
    """The engine of a model folder (whisper_stream.find_model), on CUDA in fp16, warmed up.
    Raises when there is no CUDA device or less than `gpu_gb` GB of GPU memory is free, and caps
    this process's use of the GPU at `gpu_gb` GB."""
    if not torch.cuda.is_available():
        raise RuntimeError('no CUDA device')
    free, total = torch.cuda.mem_get_info()
    if free < gpu_gb * 2 ** 30:
        raise RuntimeError(f'{free / 2 ** 30:.1f} GB of GPU memory free, {gpu_gb:g} GB needed')
    torch.cuda.set_per_process_memory_fraction(min(1.0, gpu_gb * 2 ** 30 / total))
    model = Model(paths['base'])
    model.load_encoder(paths['encoder'])
    engine = Engine(model, paths['rule'])
    warm = engine.new_piece()                 # the first step on a fresh GPU context is slow
    silence = np.zeros(int(need(1) * SAMPLE_RATE), np.float32)
    warm.step(silence, 1, False, lambda: False)
    warm.step(silence, 2, True, lambda: False)
    torch.cuda.synchronize()
    log.info('whisper stream: model loaded, %.2f GB of GPU memory allocated',
             torch.cuda.memory_allocated() / 2 ** 30)
    return engine
