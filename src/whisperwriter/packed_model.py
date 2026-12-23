# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The packed form of a model file (`<file>.packed`, #274): both ends of the format that
docs/packed-models.md describes byte by byte.

- `Reader` takes the packed bytes as they come from a connection, in blocks of any size, and gives
  the plain bytes in order. It believes nothing the file says: the name and the size of the plain
  file come from the caller (the release), every other number has a limit here, and whatever is wrong
  with the file is a `PackedError`. No chunk is given out before its CRC-32 fits. The SHA-256 of the
  whole plain file is the caller's to check: a reader that goes on from a chunk's border never saw
  the first part.
- `encode_head()` / `encode_chunk()` write the format. They know nothing about models: which bytes
  belong into one chunk, and how they are arranged, is decided by tools/pack_model.py.

Importing this module needs the standard library only, as models.py does. numpy and
`compression.zstd` are imported where they are used; `available()` says whether they are there.
"""
import collections
import json
import re
import struct
import zlib

SUFFIX = '.packed'
MAGIC = b'WNPACKED'
VERSION = 1
PREFIX = struct.Struct('<8sII')         # magic, version, length of the head
HEAD_LIMIT = 4096                       # bytes of the JSON head
CHUNK = struct.Struct('<IIIHBB')        # packed size, plain size, CRC-32 (plain), unit, lead, method
CHUNK_LIMIT = 4 * 1024 * 1024           # plain bytes of one chunk
STORED, ZSTD = 0, 1
WINDOW_LOG = 22                         # 4 MiB: a frame never needs more than its chunk
SIZE_LIMIT = 1 << 63

Head = collections.namedtuple('Head', 'name size sha256')      # of the plain file


class PackedError(Exception):
    """The packed file is at fault: damaged, cut off, made on purpose, or of an unknown version."""


def available():
    """Whether this Python can read a packed file."""
    try:
        import compression.zstd  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


# --- the head -------------------------------------------------------------------------------------

def _head_json(head):
    return json.dumps(head._asdict(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _valid_head(head):
    return (isinstance(head.name, str) and head.name != ''
            and type(head.size) is int and 0 <= head.size < SIZE_LIMIT
            and isinstance(head.sha256, str) and re.fullmatch('[0-9a-f]{64}', head.sha256) is not None)


def encode_head(head):
    """The first bytes of a packed file."""
    data = _head_json(head)
    if not _valid_head(head) or len(data) > HEAD_LIMIT:
        raise ValueError(f'not a head: {head!r}')
    return PREFIX.pack(MAGIC, VERSION, len(data)) + data


def head_length(prefix):
    """The length of the JSON head, from the first PREFIX.size bytes of the file."""
    magic, version, length = PREFIX.unpack(prefix)
    if magic != MAGIC:
        raise PackedError('not a packed model file')
    if version != VERSION:
        raise PackedError(f'unknown version {version} of the packed format')
    if not 0 < length <= HEAD_LIMIT:
        raise PackedError(f'a head of {length} bytes')
    return length


def decode_head(data):
    """The Head in the JSON bytes `data`. Only the bytes that encode_head() writes are a head: no
    other spelling of the same values, and no other field."""
    try:
        head = Head(**json.loads(data))
        good = _valid_head(head) and _head_json(head) == data
    except (ValueError, TypeError, RecursionError):
        good = False
    if not good:
        raise PackedError('the head cannot be read')
    return head


# --- one chunk ------------------------------------------------------------------------------------

def _arrange(plain, unit, lead):
    """The first `lead` bytes of every `unit` bytes, one plane each, then the rest in order."""
    if unit == 1:
        return plain
    import numpy
    rows = numpy.frombuffer(plain, numpy.uint8).reshape(-1, unit)
    return rows[:, :lead].T.tobytes() + rows[:, lead:].tobytes()


def _restore(arranged, unit, lead):
    """The inverse of _arrange()."""
    if unit == 1:
        return arranged
    import numpy
    data = numpy.frombuffer(arranged, numpy.uint8)
    count = len(data) // unit
    rows = numpy.empty((count, unit), numpy.uint8)
    rows[:, :lead] = data[:count * lead].reshape(lead, count).T
    rows[:, lead:] = data[count * lead:].reshape(count, unit - lead)
    return rows.tobytes()


def _good_arrangement(plain_size, unit, lead):
    if unit == 1:
        return lead == 0
    return 1 <= lead <= unit and plain_size % unit == 0


def _zstd_frame(arranged, plane, lead, level):
    """`arranged` as one zstd frame, in which each of the `lead` planes of `plane` bytes begins a
    block. zstd has one table of symbols for a block (up to 128 KB), so a block across two planes
    loses what the planes are for. For a reader it is a frame like any other."""
    import compression.zstd as zstd
    packer = zstd.ZstdCompressor(level)
    packer.set_pledged_input_size(len(arranged))        # else the frame does not name its size
    parts = [packer.compress(arranged[i * plane:(i + 1) * plane], packer.FLUSH_BLOCK)
             for i in range(lead)]
    return b''.join(parts) + packer.compress(arranged[lead * plane:], packer.FLUSH_FRAME)


def encode_chunk(plain, unit=1, lead=0, level=3):
    """One chunk, with its header. Stored as it is when packing does not make it smaller."""
    if not 0 < len(plain) <= CHUNK_LIMIT or not _good_arrangement(len(plain), unit, lead):
        raise ValueError(f'not a chunk: {len(plain)} bytes, unit {unit}, lead {lead}')
    crc = zlib.crc32(plain)
    packed = _zstd_frame(_arrange(plain, unit, lead), len(plain) // unit, lead, level)
    method = ZSTD
    if len(packed) >= len(plain):
        packed, unit, lead, method = plain, 1, 0, STORED
    return CHUNK.pack(len(packed), len(plain), crc, unit, lead, method) + packed


def _check_chunk_header(header, room):
    """`room`: how many plain bytes may still come."""
    packed_size, plain_size, _crc, unit, lead, method = header
    if not 0 < plain_size <= CHUNK_LIMIT:
        raise PackedError(f'a chunk of {plain_size} bytes')
    if plain_size > room:
        raise PackedError('more data than the plain file has')
    if method == STORED:
        good = packed_size == plain_size and (unit, lead) == (1, 0)
    elif method == ZSTD:
        good = 0 < packed_size < plain_size and _good_arrangement(plain_size, unit, lead)
    else:
        raise PackedError(f'unknown packing method {method}')
    if not good:
        raise PackedError(f'a chunk with impossible numbers: packed {packed_size}, '
                          f'plain {plain_size}, unit {unit}, lead {lead}')


def _unzstd(packed, plain_size):
    """The one zstd frame `packed`, which must give exactly `plain_size` bytes."""
    import compression.zstd as zstd
    unpacker = zstd.ZstdDecompressor(options={zstd.DecompressionParameter.window_log_max: WINDOW_LOG})
    try:
        data = unpacker.decompress(packed, plain_size + 1)      # one more: room to reach the end
    except zstd.ZstdError as e:
        raise PackedError(f'a chunk cannot be unpacked: {e}') from None
    if len(data) != plain_size or not unpacker.eof or unpacker.unused_data:
        raise PackedError('a chunk unpacks to another size than it says')
    return data


def _decode_chunk(header, packed):
    _packed_size, plain_size, crc, unit, lead, method = header
    if method == ZSTD:
        packed = _restore(_unzstd(packed, plain_size), unit, lead)
    if zlib.crc32(packed) != crc:
        raise PackedError('a chunk is damaged (CRC-32)')
    return packed


# --- the file -------------------------------------------------------------------------------------

class Reader:
    """Unpacks one file.

        reader = Reader(name, size)             # of the PLAIN file, from the release
        for block in connection:
            for plain in reader.feed(block):
                out.write(plain)                # then reader.packed_offset / .plain_offset is a
        reader.finish()                         # place to go on from

    Going on: `Reader(name, size, head, packed_offset, plain_offset)` with the `head` and the two
    offsets of the earlier reader, fed with the packed file from `packed_offset` on.

    After a PackedError the reader is of no more use. It holds at most one chunk and the block it
    was given."""

    def __init__(self, name, size, head=None, packed_offset=0, plain_offset=0):
        self.name = name
        self.size = size
        self.head = None
        self.packed_offset = packed_offset      # both: the end of the last chunk given out
        self.plain_offset = plain_offset
        self._buffer = bytearray()
        self._header = None                     # of the chunk whose data is still coming
        if head is None:
            if packed_offset or plain_offset:
                raise ValueError('going on needs the head')
        else:
            self._take_head(Head(*head))
            if not (packed_offset > PREFIX.size and 0 <= plain_offset <= size):
                raise PackedError(f'cannot go on at {packed_offset} / {plain_offset}')

    @property
    def done(self):
        """The whole plain file was given out."""
        return self.head is not None and self.plain_offset == self.size

    def feed(self, block):
        """Take `block`; the iterator returned gives the plain bytes of each chunk that is now
        complete. What is not iterated over stays for the next call."""
        self._buffer += block
        return self._chunks()

    def finish(self):
        """The packed file has ended: a PackedError unless the whole plain file was given out."""
        if not self.done or self._buffer:
            raise PackedError(f'the packed file ends at {self.plain_offset} of {self.size} bytes')

    def _take(self, count):
        """The next `count` bytes, or None while they are not all here."""
        if len(self._buffer) < count:
            return None
        data = bytes(memoryview(self._buffer)[:count])
        del self._buffer[:count]
        return data

    def _take_head(self, head):
        if head.name != self.name or head.size != self.size:
            raise PackedError('the packed file is of another file')
        self.head = head

    def _read_head(self):
        if len(self._buffer) < PREFIX.size:
            return False
        length = head_length(self._buffer[:PREFIX.size])
        if len(self._buffer) < PREFIX.size + length:
            return False
        self._take_head(decode_head(self._take(PREFIX.size + length)[PREFIX.size:]))
        self.packed_offset = PREFIX.size + length
        return True

    def _chunks(self):
        if self.head is None and not self._read_head():
            return
        while not self.done:
            if self._header is None:
                data = self._take(CHUNK.size)
                if data is None:
                    return
                header = CHUNK.unpack(data)
                _check_chunk_header(header, self.size - self.plain_offset)
                self._header = header
            packed = self._take(self._header[0])
            if packed is None:
                return
            plain = _decode_chunk(self._header, packed)
            self._header = None
            self.packed_offset += CHUNK.size + len(packed)
            self.plain_offset += len(plain)
            yield plain
        if self._buffer:
            raise PackedError('data after the end')
