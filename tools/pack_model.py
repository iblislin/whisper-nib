#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Make, unpack and describe the packed copy of a model file (#274, docs/packed-models.md).

    ~/venv/whisper-nib-314/bin/python tools/pack_model.py pack MODEL [MODEL.packed] [--level N|best]
    ~/venv/whisper-nib-314/bin/python tools/pack_model.py unpack MODEL.packed MODEL
    ~/venv/whisper-nib-314/bin/python tools/pack_model.py info MODEL.packed

The format itself is src/whisperwriter/packed_model.py. This tool alone knows what is IN a model
file: it finds the tensors of a whisper.cpp model (the older ggml `.bin`) or of a GGUF file, and
decides where a chunk begins and how its bytes are arranged (`plan`):

- a tensor of f16 or q8_0 has chunks of its own, which begin and end at the tensor;
- everything else is plain: headers, vocabulary, padding, tensors of another type, and tensors
  smaller than SMALL. Neighbours of that kind share a chunk, up to the size limit;
- a file that is neither format is plain from end to end. One that begins like a model and cannot
  be read to its end is an error, because the packed copy would silently be larger than it should.

`pack` unpacks its result with the program's own reader and compares the SHA-256 before the file gets
its name. The same input gives the same bytes, with the same version of zstd.
"""
import argparse
import collections
import hashlib
import math
import os
import struct
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import packed_model  # noqa: E402

LEVEL = 3
BEST = 'best'                   # --level best: each of these, and the smallest file is kept
BEST_LEVELS = (3, 19)
SMALL = 4096                    # bytes: a smaller tensor joins its plain neighbours
BLOCK = 1024 * 1024
PLAIN = 'plain'

# ggml's type number: name, values in a block, bytes of a block (ggml.c, type_traits)
GGML_TYPES = {
    0: ('f32', 1, 4), 1: ('f16', 1, 2), 2: ('q4_0', 32, 18), 3: ('q4_1', 32, 20),
    6: ('q5_0', 32, 22), 7: ('q5_1', 32, 24), 8: ('q8_0', 32, 34),
    10: ('q2_K', 256, 84), 11: ('q3_K', 256, 110), 12: ('q4_K', 256, 144), 13: ('q5_K', 256, 176),
    14: ('q6_K', 256, 210), 15: ('q8_K', 256, 292),
    24: ('i8', 1, 1), 25: ('i16', 1, 2), 26: ('i32', 1, 4), 27: ('i64', 1, 8), 28: ('f64', 1, 8),
    30: ('bf16', 1, 2),
}
# type: (unit, lead); every other type is plain. For q8_0 the 32 values of a block get a plane each as
# well: 92.1 % of the size, against 92.8 % with planes for the two bytes of the scale only (r7.1).
ARRANGED = {'f16': (2, 2), 'q8_0': (34, 34)}

GGML_MAGIC = struct.pack('<I', 0x67676d6c)
GGUF_MAGIC = b'GGUF'
GGUF_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}  # value type: bytes
GGUF_STRING, GGUF_ARRAY = 8, 9
ALIGNMENT_KEY = b'general.alignment'

Tensor = collections.namedtuple('Tensor', 'type start size')
Span = collections.namedtuple('Span', 'kind start size unit lead')


class ModelError(Exception):
    """The file begins like a model but cannot be read as one."""


class _File:
    """Little-endian numbers from a file; reading past the end is a ModelError."""

    def __init__(self, f):
        self.f = f
        self.size = os.fstat(f.fileno()).st_size

    def tell(self):
        return self.f.tell()

    def skip(self, count):
        if count < 0 or self.tell() + count > self.size:
            raise ModelError(f'the model file ends early (at byte {self.tell()})')
        self.f.seek(count, os.SEEK_CUR)

    def read(self, count):
        self.skip(count)
        self.f.seek(-count, os.SEEK_CUR)
        return self.f.read(count)

    def numbers(self, layout):
        layout = struct.Struct('<' + layout)
        return layout.unpack(self.read(layout.size))


def _tensor(kind, dims, start):
    if kind not in GGML_TYPES:
        raise ModelError(f'unknown tensor type {kind}')
    name, values, size = GGML_TYPES[kind]
    if any(d < 0 for d in dims) or (dims and dims[0] % values):
        raise ModelError(f'a {name} tensor with the dimensions {dims}')
    return Tensor(name, start, math.prod(dims) // values * size)


def ggml_tensors(f):
    """The tensors of a whisper.cpp model (whisper_model_load in whisper.cpp)."""
    f.skip(4)
    f.skip(11 * 4)                                      # the hyperparameters
    n_mel, n_fft = f.numbers('ii')
    if n_mel < 0 or n_fft < 0:
        raise ModelError('impossible mel filters')
    f.skip(n_mel * n_fft * 4)
    for _ in range(f.numbers('i')[0]):                  # the vocabulary
        f.skip(f.numbers('I')[0])
    tensors = []
    while f.tell() < f.size:
        n_dims, name_size, kind = f.numbers('iii')
        if not 0 <= n_dims <= 4:
            raise ModelError(f'a tensor with {n_dims} dimensions')
        dims = f.numbers(f'{n_dims}i')
        f.skip(name_size)
        tensors.append(_tensor(kind, dims, f.tell()))
        f.skip(tensors[-1].size)
    return tensors


def _gguf_value(f, kind):
    """Skip one metadata value; a u32 is returned."""
    if kind == GGUF_STRING:
        f.skip(f.numbers('Q')[0])
    elif kind == GGUF_ARRAY:
        inner, count = f.numbers('IQ')
        if inner in GGUF_FIXED:
            f.skip(GGUF_FIXED[inner] * count)
        elif inner == GGUF_STRING:
            for _ in range(count):
                _gguf_value(f, inner)
        else:
            raise ModelError(f'an array of the metadata type {inner}')
    elif kind == 4:
        return f.numbers('I')[0]
    elif kind in GGUF_FIXED:
        f.skip(GGUF_FIXED[kind])
    else:
        raise ModelError(f'unknown metadata type {kind}')
    return None


def gguf_tensors(f):
    """The tensors of a GGUF file, versions 2 and 3 (ggml's docs/gguf.md)."""
    f.skip(4)
    version, n_tensors, n_values = f.numbers('IQQ')
    if version not in (2, 3):
        raise ModelError(f'GGUF version {version}')
    alignment = 32
    for _ in range(n_values):
        key = f.read(f.numbers('Q')[0])
        value = _gguf_value(f, f.numbers('I')[0])
        if key == ALIGNMENT_KEY:
            alignment = value
    if not alignment:
        raise ModelError('impossible alignment')
    found = []
    for _ in range(n_tensors):
        f.skip(f.numbers('Q')[0])
        n_dims, = f.numbers('I')
        if n_dims > 4:
            raise ModelError(f'a tensor with {n_dims} dimensions')
        dims = f.numbers(f'{n_dims}Q')
        found.append((*f.numbers('IQ'), dims))
    base = (f.tell() + alignment - 1) // alignment * alignment
    tensors = sorted((_tensor(kind, dims, base + offset) for kind, offset, dims in found),
                     key=lambda t: (t.start, t.size))
    end = 0
    for tensor in tensors:
        if tensor.start < end or tensor.start + tensor.size > f.size:
            raise ModelError('tensors that overlap or pass the end of the file')
        end = tensor.start + tensor.size
    return tensors


def tensors_of(f):
    """(format name, tensors) of an open file."""
    f.seek(0)
    magic = f.read(4)
    f.seek(0)
    if magic == GGML_MAGIC:
        return 'ggml', ggml_tensors(_File(f))
    if magic == GGUF_MAGIC:
        return 'GGUF', gguf_tensors(_File(f))
    return 'neither ggml nor GGUF', []


def plan(tensors, size, limit=packed_model.CHUNK_LIMIT):
    """The chunks of a file of `size` bytes, as Spans that cover it without a gap."""
    spans = []

    def cut(kind, start, end, unit, lead):
        step = limit // unit * unit
        for at in range(start, end, step):
            spans.append(Span(kind, at, min(step, end - at), unit, lead))

    done = 0                                    # everything before it has its span
    for tensor in tensors:
        if tensor.type in ARRANGED and tensor.size >= SMALL:
            cut(PLAIN, done, tensor.start, 1, 0)
            done = tensor.start + tensor.size
            cut(tensor.type, tensor.start, done, *ARRANGED[tensor.type])
    cut(PLAIN, done, size, 1, 0)
    return spans


def _sha256(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _refuse_existing(path, force):
    if os.path.exists(path) and not force:
        raise SystemExit(f'{path} exists already (--force replaces it)')


def _unpack_to(source, out):
    """Unpack the file at `source`, writing to `out`; the head. The limits come from its own head: the
    person at the keyboard has chosen the file. The program never does this."""
    digest = hashlib.sha256()
    with open(source, 'rb') as f:
        head = read_head(f)
        f.seek(0)
        reader = packed_model.Reader(head.name, head.size)
        while block := f.read(BLOCK):
            for plain in reader.feed(block):
                digest.update(plain)
                if out is not None:
                    out.write(plain)
        reader.finish()
    if digest.hexdigest() != head.sha256:
        raise packed_model.PackedError('the unpacked file has another SHA-256 than the head says')
    return head


def read_head(f):
    prefix = f.read(packed_model.PREFIX.size)
    if len(prefix) < packed_model.PREFIX.size:
        raise packed_model.PackedError('not a packed model file')
    return packed_model.decode_head(f.read(packed_model.head_length(prefix)))


def pack(source, target, level=LEVEL):
    """Write `target`; ({kind: [plain bytes, packed bytes]}, format name)."""
    temporary = target + '.tmp'
    totals = {}
    try:
        with open(source, 'rb') as f, open(temporary, 'wb') as out:
            size = os.fstat(f.fileno()).st_size
            layout, tensors = tensors_of(f)
            head = packed_model.Head(os.path.basename(source), size, _sha256(source))
            out.write(packed_model.encode_head(head))
            for span in plan(tensors, size):
                f.seek(span.start)
                chunk = packed_model.encode_chunk(f.read(span.size), span.unit, span.lead, level)
                out.write(chunk)
                total = totals.setdefault(span.kind, [0, 0])
                total[0] += span.size
                total[1] += len(chunk)
        if _unpack_to(temporary, None) != head:
            raise packed_model.PackedError('the packed file has another head')
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return totals, layout


def pack_best(source, target):
    """`pack` with each of BEST_LEVELS; the smallest gets the name `target`. (totals, layout, level)"""
    tried = {level: f'{target}.{level}' for level in BEST_LEVELS}
    try:
        results = {level: pack(source, path, level) for level, path in tried.items()}
        best = min(tried, key=lambda level: (os.path.getsize(tried[level]), level))
        os.replace(tried[best], target)
    finally:
        for path in tried.values():
            if os.path.exists(path):
                os.unlink(path)
    return *results[best], best


def _level(text):
    if text == BEST:
        return text
    level = int(text)
    if not 1 <= level <= 22:
        raise ValueError(text)
    return level


def unpack(source, target):
    temporary = target + '.tmp'
    try:
        with open(temporary, 'wb') as out:
            head = _unpack_to(source, out)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return head


def info(source):
    """(head, {arrangement: [chunks, plain bytes, packed bytes]}) from the chunk headers alone."""
    kinds = {arrangement: kind for kind, arrangement in ARRANGED.items()} | {(1, 0): PLAIN}
    totals = {}
    with open(source, 'rb') as f:
        head = read_head(f)
        while data := f.read(packed_model.CHUNK.size):
            if len(data) < packed_model.CHUNK.size:
                raise packed_model.PackedError('the packed file ends in a chunk header')
            packed_size, plain_size, _crc, unit, lead, method = packed_model.CHUNK.unpack(data)
            kind = 'stored' if method == packed_model.STORED else kinds.get((unit, lead), f'{unit}/{lead}')
            total = totals.setdefault(kind, [0, 0, 0])
            total[0] += 1
            total[1] += plain_size
            total[2] += packed_size + len(data)
            f.seek(packed_size, os.SEEK_CUR)
    return head, totals


def _line(name, plain, packed):
    share = f'{packed / plain:7.2%}' if plain else '      -'
    return f'{name:>8} {plain:>14,} {packed:>14,} {share}'


def main(argv=None):
    ap = argparse.ArgumentParser(prog='pack_model.py',
                                 description='Packed copies of model files (docs/packed-models.md).')
    commands = ap.add_subparsers(dest='command', required=True)
    p = commands.add_parser('pack', help='make MODEL.packed and check it')
    p.add_argument('source')
    p.add_argument('target', nargs='?', help='default: the source name with .packed')
    p.add_argument('--level', type=_level, default=LEVEL,
                   help=f'of zstd, 1 to 22 (default {LEVEL}), or "{BEST}": '
                        f'{" and ".join(map(str, BEST_LEVELS))}, and the smaller file is kept')
    p.add_argument('--force', action='store_true', help='replace an existing file')
    p = commands.add_parser('unpack', help='make the plain file again and check its SHA-256')
    p.add_argument('source')
    p.add_argument('target')
    p.add_argument('--force', action='store_true', help='replace an existing file')
    p = commands.add_parser('info', help='what a packed file holds (does not unpack it)')
    p.add_argument('source')
    args = ap.parse_args(argv)
    try:
        if args.command == 'pack':
            target = args.target or args.source + packed_model.SUFFIX
            _refuse_existing(target, args.force)
            if args.level == BEST:
                totals, layout, level = pack_best(args.source, target)
            else:
                (totals, layout), level = pack(args.source, target, args.level), args.level
            print(f'format: {layout}, level {level}')
            for kind in sorted(totals):
                print(_line(kind, *totals[kind]))
            print(_line('all', os.path.getsize(args.source), os.path.getsize(target)))
            print(f'unpacked again and compared: ok\n{target}')
        elif args.command == 'unpack':
            _refuse_existing(args.target, args.force)
            head = unpack(args.source, args.target)
            print(f'{args.target}: {head.size:,} bytes, SHA-256 {head.sha256} ok')
        else:
            head, totals = info(args.source)
            print(f'name:    {head.name}\nsize:    {head.size:,}\nSHA-256: {head.sha256}')
            for kind in sorted(totals):
                chunks, plain, packed = totals[kind]
                print(f'{_line(kind, plain, packed)}  {chunks} chunks')
            print(_line('all', head.size, os.path.getsize(args.source)))
    except (packed_model.PackedError, ModelError, OSError) as e:
        print(f'pack_model.py: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
