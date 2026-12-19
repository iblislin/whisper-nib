# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#72 option D, first experiment: a CTC head on the frozen blockcausal1 encoder.

Shared by train_ctc.py (GPU box), eval_ctc.py (workstation) and score_ctc.py:

  units      the output vocabulary: one unit per Han (or other non-ASCII) character, Whisper's own
             byte-level BPE pieces for ASCII words (a piece that starts a word carries Whisper's
             "\u0120" space mark), single letters and digits as a fallback. No punctuation: the
             preview shows letters and digits only, as the CER counts them.
  log_mel    the app's log-mel with the causal floor (whisper_stream_engine.Model.log_mel), so the
             head is trained on the features it will see.
  encoder    the masked forward of tools/streaming-c/chunk_whisper.py (branch cp-71-live): 2 s blocks
             with 2 s of look-ahead as copies, which gives every finished frame exactly what the
             app's incremental encoder gives it, and the look-ahead frames ("edge") for free.
  CTCHead    LayerNorm + Linear down + a few Transformer layers whose attention is block causal
             (a frame sees its own 2 s block and the blocks before it, never a later one), + Linear.
             So a finished block's output never changes when more sound comes: committed preview
             text is final by construction. `layers=0` is a plain linear probe.
"""
import json
import math
import unicodedata

import numpy as np

SR = 16000
FPS = 50
CHUNK = 100              # encoder frames per block (2 s), the app's whisper_stream.CHUNK
LOOK = 100               # look-ahead frames (2 s), the app's whisper_stream.LOOK
MAX_FRAMES = 1500
N_FFT, HOP = 400, 160
SPACE = '\u0120'         # Whisper's byte-level mark for a leading space
BLANK = '<blank>'


# ---------------------------------------------------------------------------------------------- text
def is_ascii_word_char(ch):
    return ch.isascii() and ch.isalnum()


def norm_text(text):
    """NFKC, lower case, letters, digits and single spaces only (spaces matter only between ASCII words)."""
    folded = unicodedata.normalize('NFKC', text or '').lower()
    out = []
    for ch in folded:
        cat = unicodedata.category(ch)[0]
        out.append(ch if cat in 'LN' else ' ')
    return ' '.join(''.join(out).split())


def score_key(text):
    """What the CER compares: NFKC, lower case, letters and digits only (build_train_mix_r6.sentence_key)."""
    folded = unicodedata.normalize('NFKC', text or '').lower()
    return ''.join(ch for ch in folded if unicodedata.category(ch)[0] in 'LN')


def split_units(text, pieces_of):
    """Units of a text before vocabulary lookup: each non-ASCII character alone, each ASCII word as
    pieces_of(word) (Whisper BPE pieces of ' ' + word)."""
    units, word = [], []

    def flush():
        if word:
            units.extend(pieces_of(''.join(word)))
            word.clear()
    for ch in norm_text(text):
        if is_ascii_word_char(ch):
            word.append(ch)
        else:
            flush()
            if ch != ' ':
                units.append(ch)
    flush()
    return units


class Vocab:
    """id 0 is the CTC blank."""

    def __init__(self, units):
        self.units = [BLANK] + [u for u in units if u != BLANK]
        self.index = {u: i for i, u in enumerate(self.units)}

    def __len__(self):
        return len(self.units)

    @staticmethod
    def fallback(word):
        return [SPACE + word[0]] + list(word[1:])

    def encode_units(self, units):
        """ids; an ASCII piece not in the vocabulary falls back to letters; an unknown character is dropped."""
        out = []
        for u in units:
            if u in self.index:
                out.append(self.index[u])
            elif all(is_ascii_word_char(c) for c in u.lstrip(SPACE)) and u.lstrip(SPACE):
                bare = u.lstrip(SPACE)
                letters = ([SPACE + bare[0]] if u.startswith(SPACE) else [bare[0]]) + list(bare[1:])
                out.extend(self.index[c] for c in letters if c in self.index)
        return out

    def decode(self, ids):
        text = ''.join(self.units[i] for i in ids if i)
        return ' '.join(text.replace(SPACE, ' ').split()) if SPACE in text else text

    def save(self, path):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(self.units[1:], f, ensure_ascii=False, indent=0)

    @classmethod
    def load(cls, path):
        with open(path, encoding='utf-8') as f:
            return cls(json.load(f))


def build_vocab(texts, pieces_of, min_piece=2):
    """Every character seen; ASCII pieces seen at least min_piece times; all letters and digits in
    both forms (word start and inside) so any ASCII word can be spelt."""
    from collections import Counter
    chars, pieces = Counter(), Counter()
    for t in texts:
        for u in split_units(t, pieces_of):
            (pieces if (u.startswith(SPACE) or is_ascii_word_char(u[0])) else chars)[u] += 1
    letters = [c for c in 'abcdefghijklmnopqrstuvwxyz0123456789']
    units = sorted(chars) + letters + [SPACE + c for c in letters]
    units += sorted(p for p, n in pieces.items() if n >= min_piece and p not in set(units))
    return Vocab(units)


def greedy_ctc(ids_per_frame, prev=0):
    """Collapse repeats and drop blanks. `prev` is the id of the frame before the first one (a
    repeat across a step border is not emitted twice). Returns (ids, frame index of each id)."""
    out, at = [], []
    for t, i in enumerate(ids_per_frame):
        i = int(i)
        if i and i != prev:
            out.append(i)
            at.append(t)
        prev = i
    return out, at


# ---------------------------------------------------------------------------------------------- scoring
def edit_distance(a, b):
    """Levenshtein distance, plain DP over the shorter row."""
    if len(a) < len(b):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            cur = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
            prev = cur
    return row[-1]


def prefix_distance(shown, ref):
    """min over j of edit_distance(shown, ref[:j]), and that j: how wrong a partial text is against the
    best-matching start of the reference (the shown text may stop anywhere in the sentence)."""
    row = list(range(len(shown) + 1))       # distances of shown[:i] to ref[:0]
    best, best_j = row[-1], 0
    for j, cr in enumerate(ref, 1):
        prev, row[0] = row[0], j
        for i, cs in enumerate(shown, 1):
            cur = row[i]
            row[i] = min(row[i] + 1, row[i - 1] + 1, prev + (cs != cr))
            prev = cur
        if row[-1] <= best:         # on a tie the longer start: a wrong character still covers its place
            best, best_j = row[-1], j
    return best, best_j


# ---------------------------------------------------------------------------------------------- features
def mel_filters(n_mels=128):
    """Whisper's mel filter bank as the app reads it (WhisperFeatureExtractor.mel_filters), (n_mels, 201)."""
    from transformers import WhisperFeatureExtractor
    fe = WhisperFeatureExtractor(feature_size=n_mels)
    return np.asarray(fe.mel_filters, dtype=np.float32).T


def log_mel(x, filters):
    """(128, 3000) float32: whisper_stream_engine.Model.log_mel without the device move. The floor of a
    mel frame is the loudest frame up to it less 8, never the loudest of the whole clip."""
    import torch
    x = np.pad(x[:30 * SR], (0, max(0, 30 * SR - len(x)))).astype(np.float32)
    stft = torch.stft(torch.from_numpy(x), N_FFT, HOP, window=torch.hann_window(N_FFT), return_complex=True)
    power = stft[..., :-1].abs() ** 2
    feats = torch.clamp(torch.from_numpy(filters) @ power, min=1e-10).log10().numpy()
    peak = np.maximum.accumulate(feats.max(axis=0))
    feats = (np.maximum(feats, peak[None, :] - 8.0) + 4.0) / 4.0
    return np.asarray(feats, dtype=np.float32)


def frames_of(seconds):
    """Encoder frames the CTC head reads for a clip: its sound and half a second after it."""
    return min(MAX_FRAMES, int(math.ceil((seconds + 0.5) * FPS)))


def block_layout(frames, chunk=CHUNK, look=LOOK):
    """(idx, mask) of chunk_whisper.block_layout with left=None: the first `frames` slots are the real
    frames, then for every block the next `look` frames as copies that only their block sees."""
    import torch
    pos = torch.arange(frames)
    owner = pos // chunk
    idx, own, copy = [pos], [owner], [torch.zeros(frames, dtype=torch.bool)]
    for k in range(int(owner.max()) + 1):
        extra = torch.arange(min((k + 1) * chunk, frames), min((k + 1) * chunk + look, frames))
        idx.append(extra)
        own.append(torch.full_like(extra, k))
        copy.append(torch.ones_like(extra, dtype=torch.bool))
    idx, own, copy = torch.cat(idx), torch.cat(own), torch.cat(copy)
    key_real = ~copy[None, :] & (own[None, :] <= own[:, None])
    return idx, key_real | (copy[None, :] & (own[None, :] == own[:, None]))


def encoder_forward(enc, mel, frames):
    """Finished-frame outputs (B, frames, d) of the block-wise encoder (chunk_whisper.encoder_forward,
    one layout for the batch). Needs SDPA attention: other kernels do not apply a boolean mask.

    The layout reaches one whole block past the last one asked for, so the last block gets its full
    look-ahead (the padding after the sound), as in the app's last step, which encodes the padded mel."""
    import torch
    import torch.nn.functional as F
    used = enc.layers[0].self_attn.config._attn_implementation
    if used != 'sdpa':
        raise RuntimeError(f'the encoder uses {used} attention, which does not apply a boolean mask')
    idx, mask = block_layout(min(MAX_FRAMES, (math.ceil(frames / CHUNK) + 1) * CHUNK))
    x = F.gelu(enc.conv1(mel))
    x = F.gelu(enc.conv2(x)).permute(0, 2, 1)
    x = x + enc.embed_positions.weight[None, :x.shape[1]].to(x.dtype)
    h = x[:, idx.to(x.device)]
    mask = mask[None, None].to(x.device)
    for layer in enc.layers:
        h = layer(h, attention_mask=mask, layer_head_mask=None)[0]
    return enc.layer_norm(h)[:, :frames]


# ---------------------------------------------------------------------------------------------- head
def head_mask(frames, valid=None, device=None):
    """(B or 1, 1, T, T) bool: a frame sees its own block and the blocks before it; `valid` (B,) hides
    the frames after each clip's end as keys."""
    import torch
    blk = torch.arange(frames, device=device) // CHUNK
    m = blk[None, :] <= blk[:, None]
    m = m[None, None]
    if valid is not None:
        keys = torch.arange(frames, device=device)[None, :] < valid[:, None]
        m = m & keys[:, None, None, :]
    return m


def make_head(d_in, vocab, layers=4, d=512, heads=8, ff=2048, dropout=0.1):
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class Layer(nn.Module):
        def __init__(self):
            super().__init__()
            self.n1, self.n2 = nn.LayerNorm(d), nn.LayerNorm(d)
            self.qkv, self.out = nn.Linear(d, 3 * d), nn.Linear(d, d)
            self.ff1, self.ff2 = nn.Linear(d, ff), nn.Linear(ff, d)
            self.drop = nn.Dropout(dropout)

        def forward(self, h, mask):
            b, t, _ = h.shape
            q, k, v = self.qkv(self.n1(h)).view(b, t, 3, heads, d // heads).permute(2, 0, 3, 1, 4)
            a = F.scaled_dot_product_attention(q, k, v, attn_mask=mask, dropout_p=0.0)
            h = h + self.drop(self.out(a.transpose(1, 2).reshape(b, t, d)))
            return h + self.drop(self.ff2(self.drop(F.gelu(self.ff1(self.n2(h))))))

    class CTCHead(nn.Module):
        def __init__(self):
            super().__init__()
            self.config = dict(d_in=d_in, vocab=vocab, layers=layers, d=d, heads=heads, ff=ff, dropout=dropout)
            self.norm = nn.LayerNorm(d_in)
            if layers:
                self.down = nn.Linear(d_in, d)
                self.layers = nn.ModuleList(Layer() for _ in range(layers))
                self.final = nn.LayerNorm(d)
                self.proj = nn.Linear(d, vocab)
            else:
                self.proj = nn.Linear(d_in, vocab)

        def forward(self, feats, valid=None):
            """feats (B, T, d_in) -> log-probabilities (B, T, vocab)."""
            h = self.norm(feats)
            if self.config['layers']:
                h = self.down(h)
                mask = head_mask(h.shape[1], valid, h.device)
                for layer in self.layers:
                    h = layer(h, mask)
                h = self.final(h)
            return F.log_softmax(self.proj(h).float(), -1)

    return CTCHead()


def load_head(path, device='cpu'):
    import torch
    saved = torch.load(path, map_location='cpu', weights_only=True)
    head = make_head(**saved['config'])
    head.load_state_dict(saved['state'])
    return head.to(device).eval()
