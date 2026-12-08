# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
whisper.cpp's own prompt token count, computed locally (#49).

The whisper.cpp backend needs N, the number of tokens whisper.cpp makes of the hotwords
prompt, to set `-mc N+1` (whispercpp_backend.max_context_for). It used to learn N by sending
the server a request and reading the warning it logs; whisper.cpp runs a fixed 30 s encoder
window for every request, so that took ~46 s on a CPU. N does not depend on audio, language
or the server's state, only on the prompt bytes and the model's vocabulary, so it is
computed here from the same two things the server uses:

  * the vocabulary: the `vocab` block of the ggml model file itself (whisper_model_load,
    src/whisper.cpp): magic, 11 int32 hyper-parameters, the mel filters, then n_vocab
    length-prefixed byte strings. Reading it from the very file the server loads makes the
    result right for every model, English-only and large-v3 included, with no assumption
    about which Hugging Face tokenizer.json matches;
  * the algorithm: a port of whisper.cpp's `tokenize()`. It is NOT byte-pair encoding. The
    text is split with a GPT-2-style regex into words, and each word is cut greedily into
    the longest vocabulary entry that is a prefix of what is left. (Hugging Face's
    `tokenizers`, which prompt_budget uses for the settings counter, merges by rank and can
    give another number.)

The regex runs on bytes in the C locale (the server never calls setlocale, so std::regex's
[[:alpha:]] is ASCII only): every byte of 0x80 and above is "not a letter, not a digit",
which is why a run of CJK text is one word. The vocabulary holds all 256 single bytes, so
the "unknown token" branch of whisper.cpp never fires on a real model; the port skips a
byte there as it does.

tests/test_whispercpp_tokens.py checks this against whisper_tokenize() of a real v1.9.6
build (counts recorded in tests/fixtures/whispercpp_token_counts.json).
"""
import os
import re
import struct
import threading

GGML_FILE_MAGIC = 0x67676d6c   # "ggml", whisper_model_load
_HPARAMS = 11                  # int32 values after the magic: n_vocab ... ftype
MAX_VOCAB = 1 << 20            # a sane bound; real models have 51864-51866

# whisper.cpp tokenize(): the GPT-2 split pattern, ASCII classes ([[:alpha:]] in the C locale).
_SPLIT = re.compile(
    rb"'s|'t|'re|'ve|'m|'ll|'d"
    rb"| ?[A-Za-z]+"
    rb"| ?[0-9]+"
    rb"| ?[^\sA-Za-z0-9]+"
    rb"|\s+(?!\S)"
    rb"|\s+")


class Vocabulary:
    """token bytes -> id, with the longest entry's length (bounds the greedy search)."""

    def __init__(self, token_to_id):
        self.token_to_id = token_to_id
        self.longest = max((len(t) for t in token_to_id), default=0)


def read_vocabulary(path):
    """
    The vocabulary of a ggml whisper model file.

    Raises:
        ValueError: not a ggml whisper file, or truncated.
        OSError: the file cannot be read.
    """
    with open(path, 'rb') as f:
        def take(n):
            data = f.read(n)
            if len(data) != n:
                raise ValueError('truncated ggml file')
            return data

        magic, = struct.unpack('<I', take(4))
        if magic != GGML_FILE_MAGIC:
            raise ValueError('not a ggml model file (bad magic)')
        take(4 * _HPARAMS)
        n_mel, n_fft = struct.unpack('<ii', take(8))
        if n_mel < 0 or n_fft < 0 or n_mel * n_fft > (1 << 24):
            raise ValueError('implausible mel filter size')
        f.seek(4 * n_mel * n_fft, os.SEEK_CUR)
        n_vocab, = struct.unpack('<i', take(4))
        if not 0 < n_vocab <= MAX_VOCAB:
            raise ValueError(f'implausible vocabulary size {n_vocab}')
        token_to_id = {}
        for i in range(n_vocab):
            length, = struct.unpack('<I', take(4))
            if length > 4096:
                raise ValueError('implausible token length')
            # whisper.cpp assigns in file order, so a repeated string keeps its LAST id.
            token_to_id[take(length) if length else b''] = i
    return Vocabulary(token_to_id)


def count_tokens(vocabulary, text):
    """
    How many tokens whisper.cpp's tokenize() makes of `text` (str, or bytes as sent).

    Returns:
        int: 0 for an empty text.
    """
    data = text if isinstance(text, bytes) else text.encode('utf-8')
    token_to_id, longest = vocabulary.token_to_id, vocabulary.longest
    count = 0
    for word in _SPLIT.findall(data):
        i, n = 0, len(word)
        while i < n:
            j = min(n, i + longest)
            while j > i and word[i:j] not in token_to_id:
                j -= 1
            if j > i:
                count += 1
                i = j
            else:
                i += 1          # "unknown token": whisper.cpp logs it and moves on
    return count


_cache = {}
_cache_lock = threading.Lock()


def vocabulary_for(model_path):
    """
    The vocabulary of `model_path`, read once per (path, size, mtime).

    Returns:
        Vocabulary | None: None when the file is not a readable ggml whisper model; the
            caller then asks the running server instead (whispercpp_backend.PromptTokenProbe).
    """
    try:
        st = os.stat(model_path)
        key = (os.path.abspath(model_path), st.st_size, st.st_mtime_ns)
    except (OSError, TypeError, ValueError):
        return None
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    try:
        vocabulary = read_vocabulary(model_path)
    except (OSError, ValueError, struct.error):
        return None
    with _cache_lock:
        _cache.clear()          # one model at a time is enough
        _cache[key] = vocabulary
    return vocabulary
