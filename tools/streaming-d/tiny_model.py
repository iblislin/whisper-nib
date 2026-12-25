# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A tiny synthetic whisper model for the sanitizer runs of the whisper.cpp fork (#269).

    tiny_model.py --vocabulary <whisper.cpp>/models/for-tests-ggml-large.bin --out DIR

writes model.bin (about 10 MB), adapter.gguf, wrong.gguf (an adapter made for another base model) and clip.wav
(14 s of tones and noise): all that wcpp_server_test.py and `whisper-stream-decode --api-test` ask for.

No released tiny model fits: the stream API wants large-v3-turbo's decoder (4 layers, 20 heads, as wide as the
encoder). This one has that, with 2 encoder layers and a width of 80. The vocabulary and the mel filters come from
a file of the whisper.cpp checkout that has no weights, so nothing is downloaded.

It understands nothing. Its layers have small random weights, so every kernel runs, and the decoder's positional
embedding of place i points at the embedding of a chosen token: the text is the same for every sound, TEXT_PLACES
tokens and then the end. The places count the prompt too, so a request with a prompt still gets some text.
"""
import argparse
import os
import struct
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wcpp_adapter  # noqa: E402

WIDTH, HEADS, AUDIO_LAYERS, TEXT_LAYERS = 80, 20, 2, 4
AUDIO_CTX, TEXT_CTX = 1500, 448
END_OF_TEXT, TEXT_PLACES = 50257, 40        # the multilingual vocabulary
ADAPTER_RANK = 64                           # large enough for its allocations to be told from small ones
MODEL_SEED, OTHER_SEED = 1, 2


def read_vocabulary(path):
    """(n_vocab, n_mels, the bytes of the mel filters and the vocabulary) of a ggml model file."""
    with open(path, 'rb') as f:
        magic, n_vocab = struct.unpack('<Ii', f.read(8))
        if magic != wcpp_adapter.GGML_MAGIC:
            raise ValueError(f'{path}: not a whisper.cpp ggml file')
        f.seek(48)                          # behind the 11 hyperparameters
        n_mels, n_fft = struct.unpack('<2i', f.read(8))
        f.seek(4 * n_mels * n_fft, 1)
        words, = struct.unpack('<i', f.read(4))
        for _ in range(words):
            size, = struct.unpack('<i', f.read(4))
            f.seek(size, 1)
        end = f.tell()
        f.seek(48)
        return n_vocab, n_mels, f.read(end - 48)


def write_model(path, vocabulary, seed, said=None):
    """`said`: what the model writes in every window in place of random words, a list of (token, token held second most
    likely or None), from the first place after the three start tokens on. Then comes the end."""
    n_vocab, n_mels, head = vocabulary
    r, w = np.random.default_rng(seed), WIDTH

    def noise(*shape, scale=0.1):
        return r.normal(0, scale, shape)

    with open(path, 'wb') as f:
        def tensor(name, value, f16=False):
            ne = value.shape[::-1]
            f.write(struct.pack('<3i', len(ne), len(name), 1 if f16 else 0) + struct.pack(f'<{len(ne)}i', *ne))
            f.write(name.encode() + np.ascontiguousarray(value).astype('<f2' if f16 else '<f4').tobytes())

        f.write(struct.pack('<I11i', wcpp_adapter.GGML_MAGIC, n_vocab, AUDIO_CTX, w, HEADS, AUDIO_LAYERS, TEXT_CTX, w,
                            HEADS, TEXT_LAYERS, n_mels, 1))
        f.write(head)
        words = noise(n_vocab, w, scale=1)
        words /= np.linalg.norm(words, axis=1, keepdims=True)
        text = r.choice(np.arange(5000, 20000), TEXT_CTX, replace=False)        # ordinary words
        text[TEXT_PLACES:] = END_OF_TEXT
        places = 20 * words[text]
        for i, (token, second) in enumerate(said or []):
            places[2 + i] = 20 * words[token] + (0 if second is None else 11 * words[second])
        if said:
            places[2 + len(said):] = 20 * words[END_OF_TEXT]
        tensor('decoder.positional_embedding', places)
        tensor('encoder.positional_embedding', noise(AUDIO_CTX, w))
        tensor('decoder.token_embedding.weight', 2 * words, f16=True)
        tensor('encoder.conv1.weight', noise(w, n_mels, 3), f16=True)
        tensor('encoder.conv1.bias', noise(w, 1))
        tensor('encoder.conv2.weight', noise(w, w, 3), f16=True)
        tensor('encoder.conv2.bias', noise(w, 1))
        for side, layers, parts in (('encoder', AUDIO_LAYERS, ('attn',)), ('decoder', TEXT_LAYERS, ('attn', 'cross_attn'))):
            for block in (f'{side}.blocks.{i}.' for i in range(layers)):
                for part in parts:
                    tensor(f'{block}{part}_ln.weight', np.ones(w))
                    tensor(f'{block}{part}_ln.bias', np.zeros(w))
                    for name in ('query', 'key', 'value', 'out'):
                        # small outputs: the positional embedding decides
                        tensor(f'{block}{part}.{name}.weight', noise(w, w, scale=0.01 if name == 'out' else 0.1), f16=True)
                        if name != 'key':
                            tensor(f'{block}{part}.{name}.bias', np.zeros(w))
                tensor(block + 'mlp_ln.weight', np.ones(w))
                tensor(block + 'mlp_ln.bias', np.zeros(w))
                tensor(block + 'mlp.0.weight', noise(4 * w, w), f16=True)
                tensor(block + 'mlp.0.bias', np.zeros(4 * w))
                tensor(block + 'mlp.2.weight', noise(w, 4 * w, scale=0.01), f16=True)
                tensor(block + 'mlp.2.bias', np.zeros(w))
        for name in ('encoder.ln_post', 'decoder.ln'):
            tensor(name + '.weight', np.ones(w))
            tensor(name + '.bias', np.zeros(w))


def write_voice_detection(path, always):
    """A synthetic Silero file for whisper.cpp. `always`: everything is speech. Else a window of 512 samples is speech when
    the first 256 samples that the model is given, 64 of the window before and 192 of its own, are not silent."""
    k, bins, hidden = 256, 129, 128
    with open(path, 'wb') as f:
        def tensor(name, value, f16=False):
            ne = value.shape[::-1]
            f.write(struct.pack('<3i', len(ne), len(name), 1 if f16 else 0) + struct.pack(f'<{len(ne)}i', *ne))
            f.write(name.encode() + value.astype('<f2' if f16 else '<f4').tobytes())

        kind = b'silero-16k'
        convolutions = [(bins, 128), (128, 64), (64, 64), (64, 128)]
        f.write(struct.pack('<2i', wcpp_adapter.GGML_MAGIC, len(kind)) + kind + struct.pack('<5i', 0, 0, 0, 512, 64))
        f.write(struct.pack('<i', len(convolutions)) + b''.join(struct.pack('<3i', *c, 3) for c in convolutions))
        f.write(struct.pack('<4i', hidden, hidden, hidden, 1))
        for i, (n_in, n_out) in enumerate(convolutions):        # hands on channel 0
            weight = np.zeros((n_out, n_in, 3))
            weight[0, 0, 1] = 1
            tensor(f'_model.encoder.{i}.reparam_conv.weight', weight, f16=True)
            tensor(f'_model.encoder.{i}.reparam_conv.bias', np.zeros(n_out))
        # gates: in, forget, cell, out. The cell takes the new value and forgets the old one
        weight, bias = np.zeros((4 * hidden, hidden)), np.repeat([10.0, -10.0, 0.0, 10.0], hidden)
        weight[2 * hidden, 0] = 1
        tensor('_model.decoder.rnn.weight_ih', weight)
        tensor('_model.decoder.rnn.weight_hh', np.zeros((4 * hidden, hidden)))
        tensor('_model.decoder.rnn.bias_ih', bias)
        tensor('_model.decoder.rnn.bias_hh', np.zeros(4 * hidden))
        last = np.zeros(hidden)
        last[0] = 20
        tensor('_model.decoder.decoder.2.weight', last, f16=True)
        tensor('_model.decoder.decoder.2.bias', np.array(5.0 if always else -5.0))
        basis = np.zeros((2 * bins, 1, k))
        basis[0] = 1            # the sum of the samples
        tensor('_model.stft.forward_basis_buffer', basis, f16=True)


def write_adapter(path, base, seed):
    r, w = np.random.default_rng(seed), WIDTH
    wide = {'fc1': (w, 4 * w), 'fc2': (4 * w, w)}
    lora = {}
    for layer in range(AUDIO_LAYERS):
        for part in wcpp_adapter.TARGETS:
            n_in, n_out = wide.get(part, (w, w))
            lora[f'layers.{layer}.{part}.lora_A.default.weight'] = r.normal(0, 0.05, (ADAPTER_RANK, n_in))
            lora[f'layers.{layer}.{part}.lora_B.default.weight'] = r.normal(0, 0.05, (n_out, ADAPTER_RANK))
    wcpp_adapter.convert(lora, {'r': ADAPTER_RANK, 'lora_alpha': 8}, [base], path, name='tiny test adapter')


def write_clip(path, seconds=14, rate=16000):
    t = np.arange(seconds * rate) / rate
    sound = 0.2 * np.sin(2 * np.pi * (200 + 80 * np.sin(6 * np.pi * t)) * t) * (np.sin(4 * np.pi * t) > -0.3)
    sound += np.random.default_rng(3).normal(0, 0.01, len(t))
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((sound * 32767).astype('<i2').tobytes())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--vocabulary', required=True)
    p.add_argument('--out', required=True)
    a = p.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    vocabulary = read_vocabulary(a.vocabulary)
    model, other = (os.path.join(a.out, name) for name in ('model.bin', 'other.bin'))
    write_model(model, vocabulary, MODEL_SEED)
    write_model(other, vocabulary, OTHER_SEED)
    write_adapter(os.path.join(a.out, 'adapter.gguf'), model, 5)
    write_adapter(os.path.join(a.out, 'wrong.gguf'), other, 6)
    os.remove(other)
    write_clip(os.path.join(a.out, 'clip.wav'))
    print(f'{a.out}: a model of {os.path.getsize(model) >> 20} MB, {vocabulary[1]} mel bands, {vocabulary[0]} tokens')


if __name__ == '__main__':
    main()
