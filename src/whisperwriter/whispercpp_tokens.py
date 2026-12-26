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
  * the algorithm: a port of whisper.cpp's `tokenize()`, in both forms a server may have:

      - tokenize(): the fork (patch 0016, #294), which cuts as the model's own tokenizer does:
        the GPT-2 split pattern on code points, then byte pair encoding, where the order of the
        merges is the order of the ids. The same ids as `tokenizers`, which faster-whisper uses
        for its prompt. prompt_budget counts with it too, with the merges of a tokenizer.json
        (read_merges, #381).
      - count_stock(): an unpatched whisper.cpp (a server the user built or installed). It
        splits the bytes with std::regex in the C locale, so every byte of 0x80 and above is
        "not a letter, not a digit", and cuts each word into the longest vocabulary entry that
        is a prefix of what is left.

    count_tokens() takes the one the running server uses: the fork says so while it loads the
    model (`prompt tokenizer = bpe`, whispercpp_backend.DeviceLog); a server that does not say
    it is unpatched. With another count than the server's, -mc N + 1 could cut the start of the
    hotwords.

The vocabulary holds all 256 single bytes, so the "unknown token" branch of whisper.cpp never
fires on a real model; the port skips a byte there as it does. A model file holds no special
tokens, so no merge can produce one.

tests/test_whispercpp_tokens.py checks tokenize() against the model's tokenizer (ids in
tests/fixtures/whispercpp_token_ids.json) and count_stock() against whisper_tokenize() of a
real v1.9.6 build (tests/fixtures/whispercpp_token_counts.json).
"""
import heapq
import json
import math
import os
import re
import struct
import threading
import time
import unicodedata

GGML_FILE_MAGIC = 0x67676d6c   # "ggml", whisper_model_load
_HPARAMS = 11                  # int32 values after the magic: n_vocab ... ftype
MAX_VOCAB = 1 << 20            # a sane bound; real models have 51864-51866

# \s of the split pattern (Unicode White_Space)
_SPACES = frozenset('\t\n\v\f\r \x85\xa0\u1680\u2028\u2029\u202f\u205f\u3000'
                    + ''.join(map(chr, range(0x2000, 0x200b))))
_APOSTROPHES = ("'s", "'t", "'re", "'ve", "'m", "'ll", "'d")

# Unpatched whisper.cpp: the GPT-2 split pattern, ASCII classes ([[:alpha:]] in the C locale).
_SPLIT_STOCK = re.compile(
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


def read_vocabulary(path, gently=False):
    """
    The vocabulary of a ggml whisper model file. `gently`: with pauses for the window (_Breaths).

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
        token_to_id, breathe = {}, _Breaths(n_vocab)
        for i in range(n_vocab):
            if gently:
                breathe(i)
            length, = struct.unpack('<I', take(4))
            if length > 4096:
                raise ValueError('implausible token length')
            # whisper.cpp assigns in file order, so a repeated string keeps its LAST id.
            token_to_id[take(length) if length else b''] = i
    return Vocabulary(token_to_id)


# tokenizer.json writes each byte of a token as one character (the byte level alphabet of GPT-2): the printable
# ones as themselves, the others from U+0100 on.
_PRINTABLE = [*range(0x21, 0x7f), *range(0xa1, 0xad), *range(0xae, 0x100)]
_BYTE_OF = {chr(byte): byte for byte in _PRINTABLE}
_BYTE_OF.update((chr(0x100 + n), byte) for n, byte in enumerate(b for b in range(256) if b not in set(_PRINTABLE)))

# (possessive, `*+`: nothing to go back to, so `re` keeps no stack for each string)
_STRING = r'"([^"\\]*+(?:\\.[^"\\]*+)*+)"'
# one merge, "Ġ t" or ["Ġ", "t"], or the end of the list
_MERGE = re.compile(rf'\[\s*{_STRING}\s*,\s*{_STRING}\s*\]|{_STRING}|(\])')
_WHISPERS_KIND = {'"normalizer"': r'\s*:\s*null', '"pre_tokenizer"': r'\s*:\s*\{\s*"type"\s*:\s*"ByteLevel"',
                  '"model"': r'\s*:\s*\{\s*"type"\s*:\s*"BPE"'}
LEAST_MERGES = 40_000           # Whisper's files have 49,999 or 50,000
MERGES = 50_000                 # about so many steps has a reading of them
BREATHE_EVERY, BREATH_S = 25, 0.0001
BREATHS_S = 0.5                 # what the pauses of one reading may cost in all


class _Breaths:
    """The pauses of a long reading in Python: called with the number of each of its `steps`.

    After each 0.04 ms or so the window may have the lock. Without the pause a thread that wants it waits up
    to 5 ms each time, and one paint of the window wants it many times: it stood still for 60 to 100 ms of a
    reading of 90. With a pause after each 200 steps the first paint of the box with the text still took up to
    43 ms and the window stood still for up to 70 (with 25: 29).

    How long a pause really lasts is the system's: 0.15 ms on Linux, 0.6 on Windows (2,000 of them made a
    reading there 1.3 s long). A pause that lasted long is followed by more steps, so that all of them together
    take BREATHS_S and one more: 900 pauses on Windows."""

    def __init__(self, steps):
        self._steps, self._next = steps, 0

    def __call__(self, n):
        if n < self._next:
            return
        begun = time.perf_counter()
        time.sleep(BREATH_S)
        lasted = time.perf_counter() - begun
        self._next = n + max(BREATHE_EVERY, math.ceil(lasted * self._steps / BREATHS_S))


def _after(text, key, pattern):
    """Where `pattern` ends that stands behind a `key`, or None. (str.find: a regular expression over the whole
    text is one call that nobody can interrupt, 50 ms.)"""
    compiled, at = re.compile(pattern), -1
    while (at := text.find(key, at + 1)) >= 0:
        found = compiled.match(text, at + len(key))
        if found:
            return found.end()
    return None


def read_merges(path):
    """
    The merges of a Whisper `tokenizer.json`, for count_tokens(). Not what a token's number is.

    In Python and piece by piece on purpose (#381): the json module and the `tokenizers` package hold Python's
    lock for the whole file, 30 to 160 ms in which no other thread runs, the window's neither. This takes 0.2 s
    and the pauses, 0.7 s on Windows.

    Raises:
        ValueError: no such file of Whisper's kind.
        OSError: the file cannot be read.
    """
    with open(path, encoding='utf-8') as f:
        text = f.read()
    start = _after(text, '"merges"', r'\s*:\s*\[')      # ("merges" is a word of the vocabulary too)
    if start is None or not all(_after(text, *part) for part in _WHISPERS_KIND.items()):
        raise ValueError('not a Whisper tokenizer.json')
    ranks, breathe = {bytes([byte]): byte for byte in range(256)}, _Breaths(MERGES)
    try:
        for rank, merge in enumerate(_MERGE.finditer(text, start), 256):
            breathe(rank)
            left, right, both, end = merge.groups()
            if end:
                break
            if both is not None:
                left, _, right = both.partition(' ')
            if '\\' in left or '\\' in right:
                left, right = json.loads(f'["{left}", "{right}"]')
            left, right = (bytes([_BYTE_OF[char] for char in part]) for part in (left, right))
            # The files of faster-whisper's own models lack the first merge, ' ' + 't'. So ' t' is never made,
            # nor what is made of it (' t' + 'h'), and the engine cuts ' th' into ' ' and 'th'.
            if left in ranks and right in ranks:
                ranks[left + right] = rank
    except KeyError as error:
        raise ValueError(f'not a byte of the byte level alphabet: {error}') from None
    if len(ranks) < LEAST_MERGES:
        raise ValueError(f'only {len(ranks) - 256} merges')
    return Vocabulary(ranks)


def _class(char):
    """'s', 'l', 'n' or 'o': \\s, \\p{L}, \\p{N} and the rest of the split pattern."""
    if char in _SPACES:
        return 's'
    kind = unicodedata.category(char)[0]        # a byte that is no UTF-8 is a surrogate: 'o'
    return 'l' if kind == 'L' else 'n' if kind == 'N' else 'o'


def _split_words(text):
    r"""
    's|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+
    """
    classes = [_class(char) for char in text]
    words, i, n = [], 0, len(text)
    while i < n:
        end = 0
        if text[i] == "'":
            end = next((i + len(s) for s in _APOSTROPHES if text.startswith(s, i)), 0)
        if not end:
            j = i + 1 if text[i] == ' ' else i
            if j < n and classes[j] != 's':
                end = j + 1
                while end < n and classes[end] == classes[j]:
                    end += 1
        if not end:                             # spaces; the last one stays with the next word
            end = i + 1
            while end < n and classes[end] == 's':
                end += 1
            if end < n and end - i > 1:
                end -= 1
        words.append(text[i:end])
        i = end
    return words


def _cut_word(token_to_id, word):
    """The ids of one word (bytes): from single bytes, merge the neighbours whose joined string
    has the lowest id (the leftmost at a tie) until no pair is in the vocabulary."""
    n = len(word)
    nxt, prv = list(range(1, n + 1)), list(range(-1, n - 1))
    alive = [True] * n
    queue = []

    def push(left):
        right = nxt[left]
        if right < n:
            end = nxt[right]
            rank = token_to_id.get(word[left:end])
            if rank is not None:
                heapq.heappush(queue, (rank, left, end))

    for i in range(n):
        push(i)
    while queue:
        _rank, left, end = heapq.heappop(queue)
        right = nxt[left]
        if not alive[left] or right >= n or nxt[right] != end:     # a piece has changed since
            continue
        alive[right] = False
        nxt[left] = end
        if end < n:
            prv[end] = left
        push(left)
        if prv[left] >= 0:
            push(prv[left])
    ids, i = [], 0
    while i < n:
        token = token_to_id.get(word[i:nxt[i]])
        if token is not None:
            ids.append(token)
        i = nxt[i]
    return ids


def tokenize(vocabulary, text):
    """
    The ids the fork's whisper.cpp makes of `text` (str, or bytes as sent).

    Returns:
        list[int]: empty for an empty text.
    """
    if isinstance(text, bytes):
        text = text.decode('utf-8', 'surrogateescape')
    return [token for word in _split_words(text)
            for token in _cut_word(vocabulary.token_to_id, word.encode('utf-8', 'surrogateescape'))]


def count_tokens(vocabulary, text, bpe=True):
    """
    How many tokens a whisper.cpp server makes of `text` (str, or bytes as sent).

    Args:
        bpe (bool): the server has patch 0016 (the shipped ones do); False for one without.

    Returns:
        int: 0 for an empty text.
    """
    return len(tokenize(vocabulary, text)) if bpe else count_stock(vocabulary, text)


def count_stock(vocabulary, text):
    """
    How many tokens an unpatched whisper.cpp's tokenize() makes of `text` (str, or bytes).

    Returns:
        int: 0 for an empty text.
    """
    data = text if isinstance(text, bytes) else text.encode('utf-8')
    token_to_id, longest = vocabulary.token_to_id, vocabulary.longest
    count = 0
    for word in _SPLIT_STOCK.findall(data):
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


def vocabulary_for(model_path, gently=False):
    """
    The vocabulary of `model_path`, read once per (path, size, mtime). `gently`: see read_vocabulary, for a
    caller that nobody waits for.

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
        vocabulary = read_vocabulary(model_path, gently)
    except (OSError, ValueError, struct.error):
        return None
    with _cache_lock:
        _cache.clear()          # one model at a time is enough
        _cache[key] = vocabulary
    return vocabulary
