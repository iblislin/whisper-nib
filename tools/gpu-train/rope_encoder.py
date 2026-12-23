#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#195: Whisper's encoder with rotary instead of absolute positions. Needs only torch and transformers.

Whisper adds a table of 1500 sinusoids once, to the input of its encoder, so every cached key and value
carries its absolute position and a window that slides must be encoded again. Here each self-attention
rotates its queries and keys instead (RoFormer, arXiv 2104.09864). The weights keep their names and
shapes: a state dict of the original loads unchanged, and LoRA on q/k/v/out_proj, fc1 and fc2 works.
One set of weights has two modes:

  * full (block 0): every frame sees the whole passage, of any length;
  * streaming (block B): block-causal, a frame sees its own block of B frames and at most `left_blocks`
    blocks before it. The window INCLUDES the present block: by default WINDOW = 1500 frames = 30 s in all,
    which is 14 blocks before the present one at B = 100 (2 s), so no distance is above 1499 frames.

The rotation. Channels i and i + d/2 of a head of d channels are one pair, turned by the angle p * rope_scale
* base^(-2i/d) at position p, in encoder frames (20 ms). This is what ggml_rope_ext computes in the mode
GGML_ROPE_TYPE_NEOX with n_dims = d, freq_base = base, freq_scale = rope_scale, so whisper.cpp needs no
permuted weights. Rope.dims is that n_dims: with a number below the head's size only the first `dims` channels
are turned, in pairs i and i + dims/2, and the rest stay without a position. Shifting all positions by n
changes nothing: the score of a query at p and a key at s depends on p - s only, because a rotation of both by
the same angle keeps their dot product. Values are not rotated, so the encoder's output carries no explicit
position.

From a trained model to this one, for experiments (Rope): `abs_scale` multiplies the old sinusoids (1 = as
they were, 0 = gone), `rope_scale` multiplies all rotation angles (0 = no rotation, 1 = full; between them
the pattern is that of positions counted in steps of rope_scale frames). abs_scale 1 with rope_scale 0 is
the original encoder; both 0 is an encoder without position codes. The table ends at 1500 frames: with
abs_scale > 0 a longer passage is refused.

Streaming (step). The cache has the keys and values of the blocks that the next block may see, at most
left_blocks * B frames for each layer, so time and memory for each step do not grow. The keys are kept
UNROTATED. Each step rotates the window with positions counted from the window's own start (0 to 1499):
  - a window that slides only drops its first block; the projections are never computed again, only the
    rotation, two multiplications for each number of the cached keys;
  - the angles are as exact after ten hours as in the first second, also in an engine that computes them in
    float32 as ggml does. Keys kept rotated at their absolute position would save the rotation, but
    float32 angles are then off by about 0.01 rad after an hour, and need a renumbering now and then.
forward() has no such window; it computes the angles in float64 and rounds only their sine and cosine.

What a step needs. Encoder frame t is made by conv2 from the conv1 frames 2t-1 .. 2t+1, and so from the mel
frames 2t-2 .. 2t+2. The block [a, b) needs mel frames 2a-2 .. 2b: its own 2B, two before it (kept in the
cache) and ONE after it (10 ms), which the caller passes and passes again as the first frame of the next
step. A stream that ends has no such frame and is padded with zeros, as the uncached convolution is.
So sound after mel frame 2b changes no frame before b.

The streaming encoder of the app (whisper_stream_engine.Blocks, tools/streaming-d/wcpp_stream_ref.py)
differs in three ways: it encodes 100 frames of look-ahead together with each block and drops them, it
computes the convolutions of the whole piece again at each step, and it starts again after at most 30 s.
Here there is no look-ahead except that one mel frame. The app's log-mel changes PAST frames when a louder
one arrives (the floor is relative to the maximum); a mel frame passed to step() is final, so the two agree
only for a mel that does not change afterwards.

With several layers the past reaches further than the window: a cached key was itself computed from the
window before it. Only within one layer is what is older than the window without effect.

Memory of forward(). When all clips of a batch have the same block, attention is computed block by block on
views, and no matrix over the whole passage exists. A batch that mixes blocks or modes needs a mask of
frames^2 for each clip: 3 minutes are 9000 frames, 81 MB for each clip as booleans, and torch makes a
float copy of it (162 MB in fp16) and computes all 81 million scores for each head. Mix modes in a batch
only for short clips, and give each batch of long streams one block size. The full mode always costs
frames^2 scores.
"""
from dataclasses import dataclass
from functools import partial

import torch
import torch.nn.functional as F

import short_window

BLOCK = 100              # encoder frames of a streaming block, 2 s
WINDOW = 1500            # encoder frames a streaming frame sees at most, its own block included: 30 s


@dataclass(frozen=True)
class Rope:
    """How positions enter the encoder; see the module docstring."""
    base: float = 10000.0
    abs_scale: float = 0.0
    rope_scale: float = 1.0
    dims: int | None = None          # rotated channels of each head; None: all


@dataclass(frozen=True)
class Cache:
    """What step() keeps between two blocks. `frames`: encoder frames finished since the stream began.
    `mel`: (batch, mels, 2), the last two mel frames. `kv`: for each layer the keys (not rotated) and
    values, (batch, heads, at most left_blocks * block, head_dim)."""
    frames: int
    mel: torch.Tensor
    kv: tuple


def left_blocks_of(block):
    """Blocks before the present one that fit into WINDOW together with it."""
    return max(0, WINDOW // block - 1)


# positions

def rotation(first, frames, head_dim, rope, like):
    """(cos, sin), each (frames, rotated channels / 2), for the positions first .. first + frames - 1, in the
    dtype and on the device of the tensor `like`."""
    dims = head_dim if rope.dims is None else rope.dims
    if dims % 2 or not 0 < dims <= head_dim:
        raise ValueError(f"{dims} of a head's {head_dim} channels cannot be rotated in pairs")
    # float64 on the CPU: float32 loses the fast channels after an hour, and MPS has no float64
    freq = rope.base ** (-torch.arange(0, dims, 2, dtype=torch.float64) / dims)
    angle = torch.arange(first, first + frames, dtype=torch.float64)[:, None] * freq * rope.rope_scale
    return angle.cos().to(like), angle.sin().to(like)


def rotate(x, cos, sin):
    """x (..., frames, head_dim) with the channels i and i + half turned as pairs, half = cos.shape[-1]."""
    half = cos.shape[-1]
    a, b = x[..., :half], x[..., half:2 * half]
    return torch.cat([a * cos - b * sin, a * sin + b * cos, x[..., 2 * half:]], -1)


def add_absolute(encoder, x, first, rope):
    """x plus abs_scale times the rows first, first + 1, ... of the encoder's own table."""
    if rope.abs_scale == 0:
        return x
    end, rows = first + x.shape[1], encoder.embed_positions.num_embeddings
    if end > rows:
        raise ValueError(f"abs_scale {rope.abs_scale} needs an absolute position for frame {end - 1}, "
                         f"but the table has {rows} rows")
    return x + rope.abs_scale * encoder.embed_positions(torch.arange(first, end, device=x.device))


# one layer

def project(attn, y):
    """Queries, keys and values (batch, heads, frames, head_dim), not rotated. The queries carry
    Whisper's scaling, as in transformers' WhisperAttention."""
    def heads(t):
        return t.view(t.shape[0], t.shape[1], attn.num_heads, attn.head_dim).transpose(1, 2)
    return heads(attn.q_proj(y) * attn.scaling), heads(attn.k_proj(y)), heads(attn.v_proj(y))


def score(attn, q, k, v, mask=None):
    return F.scaled_dot_product_attention(q, k, v, attn_mask=mask, scale=1.0,
                                          dropout_p=attn.dropout if attn.training else 0.0)


def run_layer(layer, x, attend):
    """transformers' WhisperEncoderLayer with attend(attn, q, k, v) in the place of its attention."""
    def drop(t, p):
        return F.dropout(t, p=p, training=layer.training)
    attn = layer.self_attn
    y = attend(attn, *project(attn, layer.self_attn_layer_norm(x)))
    x = x + drop(attn.out_proj(y.transpose(1, 2).reshape(x.shape)), layer.dropout)
    y = drop(layer.activation_fn(layer.fc1(layer.final_layer_norm(x))), layer.activation_dropout)
    x = x + drop(layer.fc2(y), layer.dropout)
    if x.dtype == torch.float16:
        limit = torch.finfo(x.dtype).max - 1000
        x = x.clamp(-limit, limit)
    return x


# the whole passage at once (training, and the full mode)

def attend_mask(mask, cos, sin, attn, q, k, v):
    return score(attn, rotate(q, cos, sin), rotate(k, cos, sin), v, mask)


def attend_blocks(windows, cos, sin, attn, q, k, v):
    """The same block for all clips: each block's queries against views of its window, no frames^2."""
    q, k = rotate(q, cos, sin), rotate(k, cos, sin)
    return torch.cat([score(attn, q[:, :, a:end], k[:, :, start:end], v[:, :, start:end], mask)
                      for start, a, end, mask in windows], 2)


def block_windows(frames, block, left, real):
    """(start of the window, start of the block, end of both, mask of the padding or None) for each block."""
    windows = []
    for a in range(0, frames, block):
        start, end, mask = max(0, a - left * block), min(a + block, frames), None
        if real is not None and not bool(real[:, start:end].all()):
            seen = real[:, start:end]
            # a clip that has ended before this window may see anything, but not nothing: a softmax over no
            # key is 0 / 0, and not every attention backend is known to return 0 for it, as torch's CPU ones do
            mask = (seen | ~seen.any(1, keepdim=True))[:, None, None, :]
        windows.append((start, a, end, mask))
    return windows


def window_mask(frames, blocks, left, real):
    """(batch, 1, frames, frames) bool, True where the row's frame sees the column's. blocks and left are
    lists with one number for each clip, block 0 is the full mode."""
    t = torch.arange(frames, device=real.device)
    masks = []
    for i, (block, before) in enumerate(zip(blocks, left)):
        index = t // (block or frames)
        back = index[:, None] - index[None, :]
        # padding is hidden from the clip's frames; its own rows must only not be empty, see block_windows
        masks.append((back >= 0) & (back <= before) & (real[i][None, :] | ~real[i][:, None]))
    return torch.stack(masks)[:, None]


def convolve(encoder, mel, real=None):
    """conv1 and conv2 over a whole passage. real: (batch, frames) bool or None; conv1 looks one
    mel frame ahead and must meet zeros where a clip ends, as when it is alone. (conv2 has stride 2: a clip's
    last frame ends with the clip's last conv1 frame.)"""
    if real is not None:
        mel = mel * real.repeat_interleave(2, 1)[:, None, :].to(mel.dtype)
    return F.gelu(encoder.conv2(F.gelu(encoder.conv1(mel)))).permute(0, 2, 1)


def forward(encoder, mel, rope=Rope(), lengths=None, blocks=0, left_blocks=None, first=0):
    """The last hidden state (batch, frames, d_model) of a transformers WhisperEncoder for mel
    (batch, mels, 2 * frames).

    lengths      encoder frames of each clip, None: all frames. Frames beyond a clip's length are not zeroed;
                 nobody may read them.
    blocks       block size of each clip, or one for all; 0 is the full mode. The caller draws them.
    left_blocks  blocks before the present one, for each clip or one for all; None: left_blocks_of(block)
    first        position of the first frame; it has an effect only through the absolute table"""
    batch, frames = mel.shape[0], mel.shape[2] // 2
    if mel.shape[2] % 2 or not frames:
        raise ValueError(f"{mel.shape[2]} mel frames: an even number is needed, two for each encoder frame")

    def each(value):
        value = torch.as_tensor(value).tolist()
        value = value if isinstance(value, list) else [value] * batch
        if len(value) != batch:
            raise ValueError(f"{len(value)} values for a batch of {batch}")
        return value
    blocks = each(blocks)
    left = [left_blocks_of(b) if b else 0 for b in blocks] if left_blocks is None else each(left_blocks)
    if min(blocks) < 0 or min(left) < 0:
        raise ValueError(f"blocks {blocks}, left_blocks {left}")
    real = None
    if lengths is not None:
        lengths = each(lengths)
        if not 0 < min(lengths) <= max(lengths) <= frames:
            raise ValueError(f"lengths {lengths} in a batch of {frames} frames")
        if min(lengths) < frames:
            real = (torch.arange(frames)[None, :] < torch.tensor(lengths)[:, None]).to(mel.device)

    x = add_absolute(encoder, convolve(encoder, mel, real), first, rope)
    x = F.dropout(x, p=encoder.dropout, training=encoder.training)
    turn = rotation(first, frames, encoder.layers[0].self_attn.head_dim, rope, x)
    if not any(blocks):
        attend = partial(attend_mask, None if real is None else real[:, None, None, :], *turn)
    elif len(set(zip(blocks, left))) == 1:
        attend = partial(attend_blocks, block_windows(frames, blocks[0], left[0], real), *turn)
    else:
        everywhere = torch.ones(batch, frames, dtype=torch.bool, device=mel.device)
        attend = partial(attend_mask, window_mask(frames, blocks, left, everywhere if real is None else real), *turn)
    for layer in encoder.layers:
        if encoder.training and float(torch.rand([])) < encoder.layerdrop:   # the stock encoder's draw
            continue
        if layer.training and layer.gradient_checkpointing:
            x = layer._gradient_checkpointing_func(run_layer, layer, x, attend)
        else:
            x = run_layer(layer, x, attend)
    return encoder.layer_norm(x)


# one block after another

def step(encoder, mel, cache=None, rope=Rope(), block=BLOCK, left_blocks=None, last=False):
    """The next block of a stream: (states (batch, block, d_model), cache for the next step).

    mel    (batch, mels, 2 * block + 1): the block's own mel frames and the one after them, which is also
           the first frame of the next call. With last=True the stream ends here: 2 to 2 * block frames, an
           even number, and the returned cache is None.
    cache  None for the first block, then what the step before returned; block and left_blocks stay the same.

    The states equal those of forward(blocks=block) over the whole stream. No dropout: for inference."""
    left = left_blocks_of(block) if left_blocks is None else left_blocks
    n = mel.shape[2] // 2
    if (mel.shape[2] % 2 or not 0 < n <= block) if last else mel.shape[2] != 2 * block + 1:
        raise ValueError(f"{mel.shape[2]} mel frames for a {'last ' if last else ''}block of {block}")
    done = cache.frames if cache else 0
    if cache and (done % block or cache.kv[0][0].shape[2] != min(done, left * block)):
        raise ValueError(f"the cache is not one of blocks of {block} frames with {left} before")

    before = cache.mel.shape[2] if cache else 0
    x = torch.cat([cache.mel, mel], 2) if cache else mel
    kept = x[:, :, before + 2 * n - 2:before + 2 * n].clone()
    # conv1's first output lacks its left neighbour when there is a cache; only the dropped conv2 frame reads it
    x = F.gelu(encoder.conv1(x))[:, :, :before + 2 * n]
    x = F.gelu(encoder.conv2(x))[:, :, before // 2:].permute(0, 2, 1)
    x = add_absolute(encoder, x, done, rope)

    seen = min(done, left * block) + n                       # frames of this window, the block included
    keep = min(seen, left * block)
    cos, sin = rotation(0, seen, encoder.layers[0].self_attn.head_dim, rope, x)
    kv = []

    def attend(attn, q, k, v):
        if cache:
            old_k, old_v = cache.kv[len(kv)]
            k, v = torch.cat([old_k, k], 2), torch.cat([old_v, v], 2)
        kv.append((k[:, :, seen - keep:], v[:, :, seen - keep:]))
        return score(attn, rotate(q, cos[seen - n:], sin[seen - n:]), rotate(k, cos, sin), v)

    for layer in encoder.layers:
        x = run_layer(layer, x, attend)
    return encoder.layer_norm(x), None if last else Cache(done + n, kept, tuple(kv))


def cache_bytes(cache):
    """Memory the cache holds, with what its views keep alive."""
    tensors = [cache.mel] + [t for pair in cache.kv for t in pair]
    return sum(t.untyped_storage().nbytes() for t in tensors)


class RopeEncoder:
    """Gives a loaded Whisper model the rotary encoder, in place.

    `whisper` is the transformers WhisperModel (`model.model`; peft may have replaced layers inside it). Its
    encoder then takes a mel of any even length. set(...) before a forward pass gives the clips' lengths and
    blocks as in forward(); the decoder's cross-attention does not see the padding. The value must stay until
    the backward pass is done: gradient checkpointing runs the layers again. `rope` may be replaced between
    two passes, to fade the old positions out. It is not part of the state dict: whoever saves the weights must
    save it too."""

    def __init__(self, whisper, rope=Rope()):
        if whisper.config._attn_implementation != "sdpa":
            raise ValueError("the decoder needs the sdpa attention (a boolean mask), not "
                             f"{whisper.config._attn_implementation}")
        self.rope = rope
        self.set()
        encoder = whisper.encoder

        def replaced(input_features, *args, **kwargs):
            from transformers.modeling_outputs import BaseModelOutput
            return BaseModelOutput(last_hidden_state=forward(encoder, input_features, self.rope, self.lengths,
                                                             self.blocks, self.left_blocks))

        encoder.forward = replaced
        for layer in whisper.decoder.layers:
            layer.encoder_attn.register_forward_pre_hook(self._cross_attention, with_kwargs=True)

    def set(self, lengths=None, blocks=0, left_blocks=None):
        self.lengths, self.blocks, self.left_blocks = lengths, blocks, left_blocks

    def _cross_attention(self, _module, args, kwargs):
        if self.lengths is not None:
            states = kwargs["key_value_states"]
            lengths = torch.as_tensor(self.lengths, device=states.device)
            kwargs["attention_mask"] = short_window.attention_mask(lengths, states.shape[1])
        return args, kwargs
