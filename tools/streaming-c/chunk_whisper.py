# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Whisper with a block-wise (chunked) encoder, for the streaming probes of #71.

Only the encoder's self-attention changes; weights, positions, the convolutions and the decoder stay
as they are. A block configuration is three numbers in encoder frames (50 per second):

  chunk   size of a block; a frame sees its whole block. 0 = full context (stock Whisper)
  look    look-ahead after the block
  left    how far before the block a frame may look; None = everything

Look-ahead and stacked layers. Letting a frame see the next block in every layer does not give one
block of look-ahead: 32 layers reach 32 blocks ahead, which is the whole clip. So the next `look`
frames are appended as COPIES that belong to one block (Emformer's right context): a copy sees what
its block sees, and only its block sees it. The output of a block then depends on exactly `look`
frames after it. `naive_look=True` gives the leaking mask, for comparison.

What still leaks past a block's end: the two convolutions (2 mel frames) and half an STFT window
(12.5 ms), about 30 ms together; and the log-mel floor, which is `maximum of the clip - 8`. The floor
can be made causal with `causal_floor`.
"""
import copy
import json
import os

import numpy as np
import soundfile as sf
import torch
import torch.utils.checkpoint

SR = 16000
FPS = 50                 # encoder frames per second
MAX_FRAMES = 1500


def stop_asked():
    """The evaluations end after the current clip when the file named in C71_STOP exists."""
    return bool(os.environ.get("C71_STOP")) and os.path.exists(os.environ["C71_STOP"])


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_audio(path):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    x = x[:, 0]
    if sr != SR:
        import librosa
        x = librosa.resample(x, orig_sr=sr, target_sr=SR)
    return x


def split_long(x, limit=30.0, search_from=20.0):
    """Pieces of at most `limit` seconds, cut at the quietest 100 ms between 20 and 30 s.

    The cuts depend on the audio only, so every condition gets the same pieces."""
    out, n = [], int(limit * SR)
    win = SR // 10
    while len(x) > n:
        lo = int(search_from * SR)
        region = x[lo:n]
        energy = [float(np.mean(region[i:i + win] ** 2)) for i in range(0, len(region) - win, win)]
        cut = lo + int(np.argmin(energy)) * win + win // 2
        out.append(x[:cut])
        x = x[cut:]
    out.append(x)
    return out


def block_layout(frames, chunk, look=0, left=None, naive_look=False):
    """(idx, mask): which conv frame each sequence slot holds, and who may attend to whom (True = may).

    The first `frames` slots are the real frames, in order; any further slots are look-ahead copies."""
    pos = torch.arange(frames)
    if not chunk or chunk >= frames:
        return pos, torch.ones(frames, frames, dtype=torch.bool)
    owner = pos // chunk
    if naive_look:
        reach = (owner + 1) * chunk + look
        mask = pos[None, :] < reach[:, None]
        if left is not None:
            mask &= pos[None, :] >= (owner * chunk - left)[:, None]
        return pos, mask
    idx, own, copy = [pos], [owner], [torch.zeros(frames, dtype=torch.bool)]
    if look:
        for k in range(int(owner.max()) + 1):
            extra = torch.arange(min((k + 1) * chunk, frames), min((k + 1) * chunk + look, frames))
            idx.append(extra)
            own.append(torch.full_like(extra, k))
            copy.append(torch.ones_like(extra, dtype=torch.bool))
    idx, own, copy = torch.cat(idx), torch.cat(own), torch.cat(copy)
    key_real = ~copy[None, :] & (own[None, :] <= own[:, None])
    if left is not None:
        key_real &= idx[None, :] >= (own * chunk - left)[:, None]
    return idx, key_real | (copy[None, :] & (own[None, :] == own[:, None]))


def eager_cross_attention(decoder):
    """Cross-attention returns its weights. Each layer gets its OWN config: encoder and decoder share one object, and
    setting "eager" there turned the encoder to a path that ADDS a boolean mask (+1) instead of applying it, so the
    blocks were not masked at all. Every block-wise streaming number before 2026-12-17 had that fault."""
    for layer in decoder.layers:
        layer.encoder_attn.config = copy.deepcopy(layer.encoder_attn.config)
        layer.encoder_attn.config._attn_implementation = "eager"


def encoder_forward(enc, mel, frames, layouts, checkpointing=False):
    """The stock encoder layers over the slots of block_layout. Keeps the graph, so part 2 trains with it."""
    used = enc.layers[0].self_attn.config._attn_implementation
    if used != "sdpa":
        raise RuntimeError(f"the encoder uses {used} attention, which does not apply a boolean mask")
    x = torch.nn.functional.gelu(enc.conv1(mel))
    x = torch.nn.functional.gelu(enc.conv2(x)).permute(0, 2, 1)
    x = x + enc.embed_positions.weight[None, :x.shape[1]].to(x.dtype)
    if len(layouts) == 1:
        h = x[:, layouts[0][0].to(x.device)]
    else:
        h = torch.stack([x[0, idx.to(x.device)] for idx, _ in layouts])
    masks = torch.stack([m for _, m in layouts])[:, None].to(x.device)
    masks = None if bool(masks.all()) else masks
    for layer in enc.layers:
        if checkpointing:
            h = torch.utils.checkpoint.checkpoint(lambda t, layer=layer: layer(
                t, attention_mask=masks, layer_head_mask=None)[0], h, use_reentrant=False)
        else:
            h = layer(h, attention_mask=masks, layer_head_mask=None)[0]
    return enc.layer_norm(h)[:, :frames]


def loop_period(tokens, repeats=4, longest=12):
    """p when the tokens end in `repeats` equal runs of p tokens, else 0. One token alone must come 8 times:
    a person may well say the same character four times."""
    for p in range(1, longest + 1):
        n = p * (2 * repeats if p == 1 else repeats)
        if len(tokens) >= n and tokens[-n:-p] == tokens[p - n:]:
            return p
    return 0


class ChunkWhisper:
    def __init__(self, model_dir, processor_dir=None, device="cpu", dtype=torch.float32, attentions=False):
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        self.device, self.dtype = device, dtype
        self.model = WhisperForConditionalGeneration.from_pretrained(
            model_dir, torch_dtype=dtype, attn_implementation="sdpa", low_cpu_mem_usage=True).to(device).eval()
        self.processor = WhisperProcessor.from_pretrained(processor_dir or model_dir)
        self.fe, self.tok = self.processor.feature_extractor, self.processor.tokenizer
        self.encoder, self.decoder = self.model.model.encoder, self.model.model.decoder
        if attentions:
            eager_cross_attention(self.decoder)
        t = self.tok.convert_tokens_to_ids
        self.prompt = [t("<|startoftranscript|>"), t("<|zh|>"), t("<|transcribe|>"), t("<|notimestamps|>")]
        self.eot = t("<|endoftext|>")
        gen = self.model.generation_config
        suppress = list(gen.suppress_tokens or []) + list(range(self.eot + 1, self.model.config.vocab_size))
        self.suppress = torch.tensor(sorted(set(suppress) - {self.eot}), device=device)
        self.begin_suppress = torch.tensor(list(gen.begin_suppress_tokens or [220, self.eot]), device=device)
        # Of turbo's six alignment heads only the two of decoder layer 2 follow the audio token by token. The mean of
        # all six points into the silence after the clip for 1 to 20 % of the tokens in the middle of a sentence.
        heads = list(getattr(gen, "alignment_heads", None) or [])
        self.heads = [h for h in heads if h[0] == 2] or heads

    # ---- encoder -----------------------------------------------------------------------------
    def log_mel(self, x, causal_floor=0):
        """(1, 128, 3000). causal_floor = block size in mel frames: the floor of a block is taken from the
        loudest frame up to the end of that block, not of the clip."""
        feats = self.fe(x, sampling_rate=SR, return_tensors="np").input_features[0]
        if causal_floor:
            # undo (log + 4) / 4; the extractor already clipped at max - 8, so take the spectrum again
            feats = self._unclipped(x)
            peak = np.maximum.accumulate(feats.max(axis=0))
            ends = np.minimum((np.arange(feats.shape[1]) // causal_floor + 1) * causal_floor, feats.shape[1]) - 1
            feats = (np.maximum(feats, peak[ends][None, :] - 8.0) + 4.0) / 4.0
        return torch.from_numpy(np.asarray(feats, dtype=np.float32))[None].to(self.device, self.dtype)

    def _unclipped(self, x):
        x = np.pad(x[:30 * SR], (0, max(0, 30 * SR - len(x))))
        window = torch.hann_window(400)
        stft = torch.stft(torch.from_numpy(x), 400, 160, window=window, return_complex=True)
        power = stft[..., :-1].abs() ** 2
        filters = torch.from_numpy(np.asarray(self.fe.mel_filters, dtype=np.float32)).T
        return torch.clamp(filters @ power, min=1e-10).log10().numpy()

    @torch.inference_mode()
    def encode(self, mel, frames, layouts):
        """Encoder output (N, frames, d): one clip under N layouts of equal length, or N clips under one."""
        return encoder_forward(self.encoder, mel, frames, layouts)

    # ---- decoder -----------------------------------------------------------------------------
    def new_cache(self):
        from transformers import DynamicCache, EncoderDecoderCache
        return EncoderDecoderCache(DynamicCache(config=self.model.config), DynamicCache(config=self.model.config))

    @torch.inference_mode()
    def greedy(self, memory, prefix=(), max_new=200, stop=None, attentions=False, last=True):
        """Greedy tokens after prompt + prefix. memory (1, T, d). `stop(token, frame)` true for two tokens in
        a row ends it and neither is returned; nor is a doubtful one before the end when not `last`. Returns (tokens, frames, capped); capped = the decoder
        was stopped in a loop (4 equal runs of up to 12 tokens; the repeats are dropped) or at max_new."""
        ids = torch.tensor([self.prompt + list(prefix)], device=self.device)
        cache, out, frames = self.new_cache(), [], []
        fresh, doubt = not prefix, False
        # r6bc: never past the decoder's 448 positions (an untrained block layout made r6 loop over a dev window)
        room = self.model.config.max_target_positions - len(self.prompt) - len(prefix)
        for _ in range(max(0, min(max_new, room))):
            r = self.decoder(input_ids=ids, encoder_hidden_states=memory, past_key_values=cache, use_cache=True,
                             output_attentions=attentions)
            logits = self.model.proj_out(r.last_hidden_state[:, -1])[0].float()
            logits[self.suppress] = -torch.inf
            if fresh and not out:
                logits[self.begin_suppress] = -torch.inf
            token = int(logits.argmax())
            frame = None
            if attentions:
                w = torch.stack([r.cross_attentions[l][0, h, -1] for l, h in self.heads]).mean(0)
                frame = int(w.argmax())
            if token == self.eot:
                return (out[:-1], frames[:-1], False) if doubt and not last else (out, frames, False)
            flagged = stop is not None and stop(token, frame)
            if flagged and doubt:              # two tokens in a row: one alone is often a slip of the attention
                return out[:-1], frames[:-1], False
            doubt = flagged
            out.append(token)
            frames.append(frame)
            period = loop_period(out)
            if period:                         # keep one copy of what it repeats
                return out[:-3 * period], frames[:-3 * period], True
            ids = torch.tensor([[token]], device=self.device)
        return out, frames, True

    def text(self, tokens):
        """Text of the tokens; a character whose bytes are not complete yet is left out."""
        return self.tok.decode(list(tokens), skip_special_tokens=True).rstrip("�")


def load_weights(model, path):
    """Trained weights: of the encoder alone (round 1) or of encoder and decoder (round 2; names start with encoder./decoder.)."""
    w = torch.load(path, map_location=model.device, weights_only=True)
    both = any(k.startswith("encoder.") for k in w)
    got = (model.model.model if both else model.encoder).load_state_dict({k: v.to(model.dtype) for k, v in w.items()}, strict=False)
    assert w and not got.unexpected_keys, got.unexpected_keys[:3]


def data_sets(root):
    """name -> (manifest, audio root). Only clips of at most 30 s are used from formosa."""
    return {
        "own": (os.path.join(root, "eval/v3t87/own/records.jsonl"), os.path.join(root, "eval/v3t87/own/wav")),
        "formosa": (os.path.join(root, "eval/formosaspeech/manifest.jsonl"), os.path.join(root, "eval/formosaspeech")),
        "cv": (os.path.join(root, "eval/cv-zhtw-test/manifest.jsonl"), os.path.join(root, "data/cv-zhtw/test")),
    }


def load_set(root, name):
    manifest, audio_root = data_sets(root)[name]
    rows = read_jsonl(manifest)
    if name == "formosa":
        rows = [r for r in rows if r["duration"] <= 30.0]
    if name == "cv":
        # the clips whose speaker and sentence are in no training set of r4, v3t2b, M0/M1 or r6
        clean = set(json.load(open(os.path.join(root, "eval/r6111/cv300_clean.json"), encoding="utf-8")))
        rows = [r for r in rows if r["audio"] in clean]
    return [dict(r, path=os.path.join(audio_root, r["audio"])) for r in rows]
