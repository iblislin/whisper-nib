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


def write_model(path, vocabulary, seed):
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
        tensor('decoder.positional_embedding', 20 * words[text])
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
