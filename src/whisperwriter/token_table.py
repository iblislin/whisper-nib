# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Whisper's multilingual vocabulary as a table that is searched and never read into a dictionary (#381).

To count tokens the program needs the number of each token. It used to read them after the first dictation,
once from assets/whisper-tokenizer.json and once from the model file: 50,000 steps in Python each, beside a
window that wants the same lock (the window stood still for up to 0.2 s). The table is one file,
assets/whisper-tokens.bin: one read of the disk, one digest, both without the lock, and nothing else.

It stands for two things, and knows both by their digests:
- the assets/whisper-tokenizer.json that it was made of;
- the vocabulary block of a ggml model file. Every multilingual Whisper model has the same one, ours too.
Anything else (an English-only model, a tokenizer of another kind) is read as before
(whispercpp_tokens.read_merges, read_vocabulary).

tools/make_token_table.py makes the file; tests/test_token_table.py fails when it does not fit the tokenizer.

The file, little endian: MAGIC, the _HEAD, then `starts`, `ends`, `ids` (4 bytes each) and the tokens' bytes.
A token lies in the bucket crc32(token) % BUCKETS; `starts` has the first token of each bucket and one more.
"""
import hashlib
import os
import struct
import sys
import threading
import zlib

FILE = 'whisper-tokens.bin'
MAGIC = b'WNTOKEN1'
BUCKETS = 1 << 16
# tokens, bytes of the longest, size and digest of the tokenizer.json, those of the ggml block, digest of the rest
_HEAD = struct.Struct('<IIQ32sQ32s32s')


class TokenTable:
    """token bytes -> number, as a dict that cannot be changed."""

    def __init__(self, data):
        """`data`: the file's bytes. ValueError when it is no table or a damaged one."""
        body = len(MAGIC) + _HEAD.size
        if len(data) < body or data[:len(MAGIC)] != MAGIC or sys.byteorder != 'little':
            raise ValueError('not a table of tokens')
        (count, self.longest, self.tokenizer_size, self.tokenizer_digest, self.block_size, self.block_digest,
         digest) = _HEAD.unpack_from(data, len(MAGIC))
        view = memoryview(data)[body:]
        if hashlib.sha256(view).digest() != digest:
            raise ValueError('a damaged table of tokens')
        words = 4 * (BUCKETS + 1 + 2 * count)
        numbers = view[:words].cast('I')
        self._starts = numbers[:BUCKETS + 1]
        self._ends = numbers[BUCKETS + 1:BUCKETS + 1 + count]
        self._ids = numbers[BUCKETS + 1 + count:]
        self._tokens = data[body + words:]
        self._count = count

    def __len__(self):
        return self._count

    def get(self, token, default=None):
        bucket, size = zlib.crc32(token) & (BUCKETS - 1), len(token)
        for n in range(self._starts[bucket], self._starts[bucket + 1]):
            end = self._ends[n]
            if self._tokens.startswith(token, end - size) and end - size == (self._ends[n - 1] if n else 0):
                return self._ids[n]
        return default

    def __contains__(self, token):
        return self.get(token) is not None

    def is_of_tokenizer(self, path):
        """Whether the tokenizer.json at `path` is the one the table was made of. OSError when it cannot be
        read."""
        if os.path.getsize(path) != self.tokenizer_size:
            return False
        with open(path, 'rb') as f:
            return hashlib.file_digest(f, 'sha256').digest() == self.tokenizer_digest

    def is_of_block(self, f):
        """Whether the vocabulary of a ggml file that is open at its vocabulary (at the number of tokens) is
        this one. The position in the file is as before."""
        begin = f.tell()
        block = f.read(self.block_size)
        f.seek(begin)
        return hashlib.sha256(block).digest() == self.block_digest


def ggml_block(tokens):
    """The vocabulary block of a ggml file: `tokens` (bytes) in the order of their numbers."""
    return struct.pack('<i', len(tokens)) + b''.join(struct.pack('<I', len(token)) + token for token in tokens)


def build(tokens, tokenizer):
    """The table's file. `tokens`: the tokens' bytes in the order of their numbers; `tokenizer`: the bytes of
    the tokenizer.json they come from."""
    if len(set(tokens)) != len(tokens):
        raise ValueError('a token with two numbers')
    order = sorted(range(len(tokens)), key=lambda n: (zlib.crc32(tokens[n]) & (BUCKETS - 1), n))
    starts, ends, end = [0] * (BUCKETS + 1), [], 0
    for number in order:
        starts[(zlib.crc32(tokens[number]) & (BUCKETS - 1)) + 1] += 1
        end += len(tokens[number])
        ends.append(end)
    for bucket in range(BUCKETS):
        starts[bucket + 1] += starts[bucket]
    body = (struct.pack(f'<{BUCKETS + 1 + 2 * len(tokens)}I', *starts, *ends, *order)
            + b''.join(tokens[number] for number in order))
    block = ggml_block(tokens)
    return MAGIC + _HEAD.pack(len(tokens), max(map(len, tokens)), len(tokenizer), hashlib.sha256(tokenizer).digest(),
                              len(block), hashlib.sha256(block).digest(), hashlib.sha256(body).digest()) + body


_lock = threading.Lock()
_shipped = []           # [the table, or None when there is none that can be used], once it was looked for


def shipped():
    """The program's own table, read once; None when the file is missing or damaged (then everything is read as
    before)."""
    with _lock:
        if not _shipped:
            from whisperwriter import app_paths
            try:
                with open(os.path.join(app_paths.bundle_dir(), 'assets', FILE), 'rb') as f:
                    _shipped.append(TokenTable(f.read()))
            except (OSError, ValueError) as error:
                print(f'the table of tokens cannot be used: {type(error).__name__}')
                _shipped.append(None)
        return _shipped[0]


def forget():
    """(tests)"""
    with _lock:
        _shipped.clear()
