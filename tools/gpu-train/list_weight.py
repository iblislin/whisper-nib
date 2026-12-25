#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#293: a Whisper decoder that trusts the word list of its prompt a little less, without training.

An arm is `plain`, `bias<c>` or `guide<a>`:

  bias c    c is taken off the decoder's self-attention scores before the softmax, in every layer and head, for the tokens
            of the list (columns) as seen from <|startoftranscript|> and everything after it (rows). The rows of the list
            itself, <|startofprev|> and a text before stay as they are.
  guide a   logits = without the list + a x (with it - without it), before any filter. "Without" is the request that has no
            list: a text before stays, and the positions begin where they would begin then. Two decoder passes a token.

The search is that of whisper.cpp v1.9.6 with the program's settings (beam 5, time stamps, suppress_nst, no temperature):
`whisper_process_logits`, the beam loop and the moving window of `whisper_full_with_state`, copied step by step. Its beam search
does not take the likeliest tokens of a beam, it DRAWS five from the distribution; the generators start anew for each request, so
the draws are copied too (std::mt19937 and std::discrete_distribution of libstdc++). Not copied: the second try at a higher
temperature. `fallback` counts the windows in which the engine would have made one.
"""
import dataclasses
import math
import re

import numpy as np
import torch

RATE, HOP, N_FFT, WINDOW = 16000, 160, 400, 3000          # WINDOW: mel frames of 30 s
BEAMS, DELTA_MIN, SHORT_REST = 5, 10, 500                 # the last two in frames of 10 ms
ENTROPY, LOGPROB, NO_SPEECH, INITIAL_STAMP = 2.4, -1.0, 0.6, 50
NON_SPEECH = ('"', '#', '(', ')', '*', '+', '/', ':', ';', '<', '=', '>', '@', '[', '\\', ']', '^', '_', '`', '{', '|', '}', '~',
              '「', '」', '『', '』', '<<', '>>', '<<<', '>>>', '--', '---', '-(', '-[', "('", '("', '((', '))', '(((', ')))', '[[', ']]',
              '{{', '}}', '♪♪', '♪♪♪', '♩', '♪', '♫', '♬', '♭', '♮', '♯')


@dataclasses.dataclass(frozen=True)
class Arm:
    kind: str = 'plain'
    strength: float = 0.0

    @classmethod
    def of(cls, name):
        found = re.fullmatch(r'(bias|guide)(\d+(?:\.\d+)?)', name)
        if name != 'plain' and not found:
            raise ValueError(f'{name}: an arm is plain, bias<c> or guide<a>')
        return cls(found[1], float(found[2])) if found else cls()


@dataclasses.dataclass(frozen=True)
class Tokens:
    """The numbers of the special tokens. `never` can not be written at all, `blank` not at the beginning."""
    prev: int
    start: tuple          # <|startoftranscript|>, language, task
    eot: int
    blank: int
    no_speech: int
    stamp: int            # <|0.00|>; every number from here on is a time stamp
    never: tuple

    @classmethod
    def of(cls, tokenizer, size, language='zh'):
        from transformers.models.gpt2.tokenization_gpt2 import bytes_to_unicode
        byte = {c: b for b, c in bytes_to_unicode().items()}
        t = tokenizer.convert_tokens_to_ids
        eot, stamp = t('<|endoftext|>'), t('<|notimestamps|>') + 1
        names = tokenizer.convert_ids_to_tokens(list(range(eot)))
        number = {bytes(byte[c] for c in name): i for i, name in enumerate(names)}
        never = {number[x] for s in NON_SPEECH for x in (s.encode(), b' ' + s.encode()) if x in number}
        never |= {number[x] for x in (b' -', b" '") if x in number}
        never |= set(range(eot + 1, stamp))                 # start, languages, tasks, prev, no speech, no time stamps
        if tokenizer.decode([stamp], decode_with_timestamps=True) != '<|0.00|>' or stamp + 1501 != size:
            raise ValueError('the time stamps are not where they should be')
        return cls(t('<|startofprev|>'), (t('<|startoftranscript|>'), t(f'<|{language}|>'), t('<|transcribe|>')), eot,
                   number[b' '], stamp - 2, stamp, tuple(sorted(never)))


@dataclasses.dataclass(frozen=True)
class Prompt:
    """What stands before <|startoftranscript|>: the tokens of the list, then those of a text before."""
    listed: tuple = ()
    before: tuple = ()

    def row(self, tokens):
        middle = [*self.listed, *self.before]
        return ([tokens.prev, *middle] if middle else []) + list(tokens.start)

    def start_at(self):
        n = len(self.listed) + len(self.before)
        return n + 1 if n else 0

    def list_at(self):
        """(from, to) of the list in the row."""
        return (1, 1 + len(self.listed)) if self.listed else (0, 0)

    def without_list(self):
        return Prompt((), self.before)


class Pass:
    """The decoder over one prompt, token by token for several beams, with a bias on the list. bias 0 changes no number."""

    def __init__(self, model, memory, prompt, tokens, bias=0.0):
        self.decoder, self.head, self.memory = model.model.decoder, model.proj_out, memory
        self.list_at, self.start_at, self.bias = prompt.list_at(), prompt.start_at(), bias
        self.cache, self.length = None, 0
        self.first = self._feed(torch.tensor([prompt.row(tokens)], device=memory.device))      # (1, tokens, vocabulary)
        self.shared = [(x.keys, x.values) for x in self.cache.cross_attention_cache.layers]

    def mask(self, rows):
        """What is added to the scores: (1, 1, new rows, all columns)."""
        total = self.length + rows
        m = torch.zeros(rows, total, dtype=self.memory.dtype, device=self.memory.device)
        m.masked_fill_(torch.ones_like(m, dtype=torch.bool).triu(self.length + 1), -torch.inf)
        a, b = self.list_at
        m[max(0, self.start_at - self.length):, a:b] -= self.bias
        return m[None, None]

    def _feed(self, ids):
        out = self.decoder(input_ids=ids, attention_mask=self.mask(ids.shape[1]), encoder_hidden_states=self.memory, past_key_values=self.cache,
                           use_cache=True)
        self.cache = out.past_key_values
        self.length += ids.shape[1]
        return self.head(out.last_hidden_state).float()

    def step(self, parents, ids):
        """Logits after one more token `ids[i]` behind beam `parents[i]` of the step before."""
        at = torch.tensor(parents, device=self.memory.device)
        for layer in self.cache.self_attention_cache.layers:
            layer.keys, layer.values = layer.keys.index_select(0, at), layer.values.index_select(0, at)
        for layer, (keys, values) in zip(self.cache.cross_attention_cache.layers, self.shared):       # the sound is the same for all
            layer.keys, layer.values = keys.expand(len(ids), -1, -1, -1), values.expand(len(ids), -1, -1, -1)
        return self._feed(torch.tensor(ids, device=self.memory.device)[:, None])[:, -1]


class Mixed:
    """The logits of an arm: one pass, or two that are put together."""

    def __init__(self, model, memory, prompt, tokens, arm):
        two = arm.kind == 'guide' and prompt.listed
        self.a = arm.strength
        self.passes = [Pass(model, memory, prompt, tokens, arm.strength if arm.kind == 'bias' else 0.0)]
        if two:
            self.passes.append(Pass(model, memory, prompt.without_list(), tokens))
        n = len(tokens.start)
        self.first = self._join([p.first[0, -n:] for p in self.passes])           # rows: start, language, task

    def _join(self, logits):
        return logits[0] if len(logits) == 1 else logits[1] + self.a * (logits[0] - logits[1])

    def step(self, parents, ids):
        return self._join([p.step(parents, ids) for p in self.passes])


class Draws:
    """std::discrete_distribution over std::mt19937(seed), as libstdc++ does it."""

    def __init__(self, seed):
        self.bits = np.random.MT19937()
        self.bits._legacy_seeding(seed)

    def numbers(self, k):
        """k of std::generate_canonical<double, 53>."""
        raw = self.bits.random_raw(2 * k).astype(np.float64)
        return np.minimum((raw[0::2] + raw[1::2] * 2.0**32) / 2.0**64, np.nextafter(1.0, 0.0))


@dataclasses.dataclass
class Beam:
    ids: tuple = ()
    plog: tuple = ()
    total: float = 0.0
    window: int = WINDOW               # seek_delta
    stamped: bool = False              # has_ts
    length: int = 0                    # result_len
    state: str = ''                    # '', done, failed
    parent: int = 0

    def score(self):
        return sum(self.plog[:self.length]) / self.length if self.length else -math.inf

    def entropy(self):
        last = self.ids[:self.length][-32:]
        share = [last.count(x) / len(last) for x in set(last)]
        return -sum(p * math.log(p) for p in share)


class Search:
    """whisper_full_with_state for one sound. `encode(frames from .. to)` gives the memory of a window."""

    def __init__(self, model, tokens, arm):
        self.model, self.tokens, self.arm = model, tokens, arm
        self.device = next(model.parameters()).device
        self.never = torch.tensor(tokens.never, device=self.device)
        self.longest = model.config.max_target_positions // 2 - 4

    def filtered(self, logits, beams):
        """(beams, vocabulary) log probabilities after whisper_process_logits."""
        t, logits = self.tokens, logits.clone()
        logits[:, self.never] = -torch.inf
        for row, b in zip(logits, beams):
            if not b.ids:
                row[[t.eot, t.blank]] = -torch.inf
                row[t.stamp + INITIAL_STAMP + 1:] = -torch.inf
            elif b.ids[-1] >= t.stamp:
                if len(b.ids) < 2 or b.ids[-2] >= t.stamp:
                    row[t.stamp:] = -torch.inf
                else:
                    row[:t.eot] = -torch.inf
            if b.stamped:
                row[t.stamp:t.stamp + b.window // 2] = -torch.inf
        logp = torch.log_softmax(logits, -1)
        stamps = torch.logsumexp(logp[:, t.stamp:], -1) > logp[:, :t.stamp].max(-1).values
        logp[stamps, :t.stamp] = -torch.inf
        return logp

    @staticmethod
    def draw(logp, draws):
        """Five tokens for each row, and their log probabilities. The running sum is a double, as in the engine."""
        sums = logp.double().exp().cumsum(-1)
        u = torch.tensor(np.stack([d.numbers(BEAMS) for d in draws]), device=logp.device)
        ids = torch.searchsorted(sums, u * sums[:, -1:]).clamp(max=logp.shape[1] - 1)
        return ids.tolist(), logp.gather(1, ids).tolist()

    def update(self, b, i, seek, seek_end):
        """The state of a beam after its newest token, number i."""
        t, token = self.tokens, b.ids[-1]
        if token > t.stamp:
            window = 2 * (token - t.stamp)
            if b.stamped and b.window > window and b.length < i:
                b.state = 'failed'
                return
            b.window, b.length, b.stamped = window, i + 1, True
        if token == t.eot or (b.stamped and seek + b.window + DELTA_MIN >= seek_end):
            if b.length == 0:
                if seek + b.window + DELTA_MIN < seek_end:
                    b.state = 'failed'
                    return
                b.length = i + 1
            b.state = 'done'
        elif i == self.longest - 1 and (b.length == 0 or b.window < WINDOW // 2):
            b.state = 'failed'

    def one_window(self, memory, prompt, draws, seek, seek_end):
        """(the best beam, True when the engine would try again at a higher temperature, probability of no speech)."""
        logits = Mixed(self.model, memory, prompt, self.tokens, self.arm)
        silent = float(torch.softmax(logits.first[0], -1)[self.tokens.no_speech])
        beams = [Beam() for _ in range(BEAMS)]
        logp = self.filtered(logits.first[-1:], beams[:1]).expand(BEAMS, -1)
        for i in range(self.longest):
            going = [j for j, b in enumerate(beams) if not b.state]
            ids, plog = self.draw(logp, [draws[j] for j in going])
            new = [(beams[j].total + p, -j, dataclasses.replace(beams[j], ids=(*beams[j].ids, x), plog=(*beams[j].plog, p), total=beams[j].total + p, parent=row if i else 0))
                   for row, j in enumerate(going) for x, p in zip(ids[row], plog[row])]
            new.sort(key=lambda c: c[:2], reverse=True)          # the likeliest first, then the lower beam
            at = 0
            for j in going:
                at = 0 if at >= len(new) else at
                chosen = new[at][2]
                at += 1
                while i and at < len(new) and new[at][2].ids == chosen.ids:
                    at += 1
                beams[j] = dataclasses.replace(chosen)
            for j in going:
                self.update(beams[j], i, seek, seek_end)
            left = [beams[j] for j in going if not beams[j].state]
            if not left:
                break
            logp = self.filtered(logits.step([b.parent for b in left], [b.ids[-1] for b in left]), left)
        best, high = beams[0], -math.inf
        for b in beams:
            if b.state == 'failed':
                continue
            if b.length > 32 and b.entropy() < ENTROPY:
                b.state = 'failed'
            elif b.score() > high:
                best, high = b, b.score()
        return best, best.state == 'failed' or (best.score() < LOGPROB and silent < NO_SPEECH), silent

    @torch.inference_mode()
    def run(self, encode, frames, prompt):
        """{'ids': the tokens of each part of the text, 'windows', 'fallback'} of a sound with `frames` mel frames."""
        t, draws = self.tokens, [Draws(j) for j in range(BEAMS)]
        seek, out = 0, {'parts': [], 'windows': 0, 'fallback': 0}
        if frames < DELTA_MIN:
            return out
        while seek + DELTA_MIN < frames:
            if seek and seek + SHORT_REST >= frames:
                prompt = Prompt()                  # the engine takes the prompt away for a short rest
            best, again, silent = self.one_window(encode(seek), prompt, draws, seek, frames)
            out['windows'] += 1
            out['fallback'] += again
            ids = best.ids[:best.length]
            if ids and not (silent > NO_SPEECH and best.score() < LOGPROB):
                part = []
                for x in ids:
                    if x < t.eot:
                        part.append(x)
                    elif x > t.stamp and part:
                        out['parts'].append(part)
                        part = []
                if part:
                    out['parts'].append(part)
            single = len(ids) > 1 and ids[-2] < t.stamp < ids[-1]
            seek += max(min(frames - seek, WINDOW) if single else best.window, 2)
        return out


class Listener:
    """The model with its mel spectrogram: a sound (int16 or float samples) and a prompt in, tokens out."""

    def __init__(self, model, mel_filters, tokens):
        self.model, self.tokens = model.eval(), tokens
        p = next(model.parameters())
        self.device, self.dtype = p.device, p.dtype
        self.filters = torch.as_tensor(np.asarray(mel_filters), dtype=torch.float32).T            # (mels, bins)
        self.hann = torch.hann_window(N_FFT)

    @classmethod
    def load(cls, folder, device='cuda'):
        from transformers import WhisperFeatureExtractor, WhisperForConditionalGeneration, WhisperTokenizerFast
        dtype = torch.float16 if device.startswith('cuda') else torch.float32
        model = WhisperForConditionalGeneration.from_pretrained(folder, dtype=dtype, attn_implementation='sdpa').to(device)
        tokenizer = WhisperTokenizerFast.from_pretrained(folder)
        me = cls(model, WhisperFeatureExtractor.from_pretrained(folder).mel_filters, Tokens.of(tokenizer, model.config.vocab_size))
        me.tokenizer = tokenizer
        return me

    def mel(self, samples):
        """((mels, frames of the sound + 30 s of nothing), number of frames of the sound) as log_mel_spectrogram of whisper.cpp."""
        x = torch.as_tensor(np.asarray(samples, dtype=np.float32))
        n, half = len(x), N_FFT // 2
        head = x[1:half + 1].flip(0)
        padded = torch.cat([torch.zeros(half - len(head)), head, x, torch.zeros(30 * RATE + half)])
        power = torch.stft(padded, N_FFT, HOP, window=self.hann, center=False, return_complex=True).abs() ** 2
        logs = torch.clamp(self.filters @ power, min=1e-10).log10()[:, :(len(padded) - N_FFT) // HOP]
        return (torch.maximum(logs, logs.max() - 8) + 4) / 4, max(0, 1 + (n + half - N_FFT) // HOP)

    @torch.inference_mode()
    def hear(self, samples):
        """A function seek -> memory (each window is computed once, for all arms), and the number of frames."""
        logs, frames = self.mel(samples)
        known = {}

        def encode(seek):
            if seek not in known:
                part = logs[:, seek:seek + WINDOW]
                part = torch.nn.functional.pad(part, (0, WINDOW - part.shape[1]))
                known[seek] = self.model.model.encoder(part[None].to(self.device, self.dtype)).last_hidden_state
            return known[seek]
        return encode, frames

    def write(self, heard, prompt, arm):
        return Search(self.model, self.tokens, arm).run(*heard, prompt)
