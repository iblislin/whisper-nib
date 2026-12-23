# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#274: the reader of packed model files (src/whisperwriter/packed_model.py, docs/packed-models.md).
What it gives out is right or it says that the file is at fault; never another error, more than the
plain size, a hang, or memory without a limit, whatever the bytes are.

Run:  python -m unittest tests.test_packed_model -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import random
import subprocess
import threading
import tracemalloc
import unittest
import zlib
from compression import zstd
from unittest import mock

import numpy

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import packed_model  # noqa: E402
from whisperwriter.packed_model import CHUNK, CHUNK_LIMIT, PREFIX, Head, PackedError, Reader  # noqa: E402

NAME = 'ggml-test.bin'
MIB = 1024 * 1024
PLANES, STORED, ZSTD = (2, 2), packed_model.STORED, packed_model.ZSTD


def f16(count, seed=1):
    return numpy.random.default_rng(seed).normal(0, 0.05, count).astype('<f2').tobytes()


def q8_0(blocks, seed=1):
    """`blocks` blocks of 34 bytes: a scale of two bytes and 32 values."""
    rng = numpy.random.default_rng(seed)
    rows = numpy.empty((blocks, 34), numpy.uint8)
    rows[:, :2] = numpy.frombuffer(f16(blocks, seed), numpy.uint8).reshape(-1, 2)
    rows[:, 2:] = rng.normal(0, 40, (blocks, 32)).clip(-127, 127).astype(numpy.int8).view(numpy.uint8)
    return rows.tobytes()


def packed_file(chunks, name=NAME, size=None):
    """A packed file of (plain, unit, lead) chunks, and its plain file."""
    plain = b''.join(c[0] for c in chunks)
    head = Head(name, len(plain) if size is None else size, hashlib.sha256(plain).hexdigest())
    return packed_model.encode_head(head) + b''.join(packed_model.encode_chunk(*c) for c in chunks), plain


def with_chunk(size, body, *numbers):
    """A packed file for a plain file of `size` bytes with one chunk made by hand:
    numbers = packed size, plain size, CRC-32, unit, lead, method."""
    return packed_model.encode_head(Head(NAME, size, '0' * 64)) + CHUNK.pack(*numbers) + body


def small_file():
    """Five chunks: the three with repeated data are packed, the other two stored."""
    return packed_file([(b'header' * 9, 1, 0), (f16(20) * 15, 2, 2), (random.Random(1).randbytes(40), 1, 0),
                        (q8_0(4) * 5, 34, 2), (b'x', 1, 0)])


def read(data, size, block=65536, name=NAME):
    """What the reader gives for the packed bytes `data`; asserts the limit on the way."""
    reader, out = Reader(name, size), bytearray()
    for at in range(0, len(data), block):
        for plain in reader.feed(data[at:at + block]):
            out += plain
            if len(out) > size:
                raise AssertionError(f'{len(out)} bytes given out, the plain file has {size}')
    reader.finish()
    return bytes(out)


def within(seconds, work):
    """Run `work` on a thread; a TimeoutError when it does not end, else its result or its error."""
    box = {}

    def run():
        try:
            box['result'] = work()
        except BaseException as e:
            box['error'] = e
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError(f'not done after {seconds} s')
    if 'error' in box:
        raise box['error']
    return box['result']


class RoundTrip(unittest.TestCase):
    def test_every_kind_of_data_in_blocks_of_every_size(self):
        files = {'f16': [(f16(5000), 2, 2)], 'q8_0': [(q8_0(9000), 34, 34)],'one byte': [(b'\0', 1, 0)],
                 'empty': [], 'no arrangement': [(b'abc' * 1000, 1, 0)], 'whole unit': [(f16(999), 2, 1)],
                 'mixed': [(b'head', 1, 0), (f16(77), 2, 2), (os.urandom(999), 1, 0), (q8_0(50), 34, 2)]}
        for name, chunks in files.items():
            data, plain = packed_file(chunks)
            for block in (1, 7, 65536):
                with self.subTest(name, block=block):
                    self.assertEqual(read(data, len(plain), block), plain)

    def test_the_layout_is_the_documented_one(self):
        # written with nothing of the module: docs/packed-models.md, byte by byte
        plain = bytes([1, 2, 3, 4, 5, 6] * 100)             # unit 3, lead 2
        planes = bytes([1, 4] * 100 + [2, 5] * 100 + [3, 6] * 100)
        frame = zstd.compress(planes)
        head = ('{"name":"%s","size":600,"sha256":"%s"}' % (NAME, hashlib.sha256(plain).hexdigest())).encode()
        data = b'WNPACKED' + (1).to_bytes(4, 'little') + len(head).to_bytes(4, 'little') + head
        for number, size in ((len(frame), 4), (600, 4), (zlib.crc32(plain), 4), (3, 2), (2, 1), (1, 1)):
            data += number.to_bytes(size, 'little')
        self.assertEqual(read(data + frame, 600), plain)
        written = packed_file([(plain, 3, 2)])[0]       # its frame may differ, the rest may not
        self.assertEqual(written[:len(data) - CHUNK.size], data[:-CHUNK.size])
        self.assertEqual(written[len(data) - CHUNK.size + 4:len(data)], data[4 - CHUNK.size:])
        self.assertEqual(zstd.decompress(written[len(data):]), planes)
        self.assertEqual(int.from_bytes(written[len(data) - CHUNK.size:][:4], 'little'),
                         len(written) - len(data))

    def test_planes_make_it_smaller_and_what_does_not_shrink_is_stored(self):
        # the first is smaller than one block of zstd (128 KB): it needs a block for each plane
        for plain, unit, lead in ((f16(50000), 2, 2), (q8_0(30000), 34, 2), (q8_0(30000), 34, 34)):
            arranged = packed_model.encode_chunk(plain, unit, lead)
            self.assertLess(len(arranged), len(packed_model.encode_chunk(plain)))
            self.assertLess(len(arranged), len(plain))
        noise = os.urandom(2000)
        self.assertEqual(packed_model.encode_chunk(noise, 2, 2),
                         CHUNK.pack(2000, 2000, zlib.crc32(noise), 1, 0, STORED) + noise)

    def test_the_largest_chunk(self):
        plain = f16(CHUNK_LIMIT // 2)
        data, _plain = packed_file([(plain, 2, 2)])
        self.assertEqual(read(data, len(plain)), plain)
        with self.assertRaises(ValueError):
            packed_model.encode_chunk(plain + b'xx', 2, 2)

    def test_the_writer_refuses_what_the_reader_would(self):
        for args in ((b'',), (b'abc', 2, 2), (b'abcd', 2, 3), (b'abcd', 2, 0), (b'abcd', 0, 0), (b'ab', 1, 1)):
            with self.subTest(args), self.assertRaises(ValueError):
                packed_model.encode_chunk(*args)
        for head in (Head('', 1, '0' * 64), Head('a', -1, '0' * 64), Head('a', 1, 'A' * 64),
                     Head('a' * 5000, 1, '0' * 64)):
            with self.assertRaises(ValueError):
                packed_model.encode_head(head)


class GoingOn(unittest.TestCase):
    def test_at_every_border(self):
        data, plain = small_file()
        first, borders, out = Reader(NAME, len(plain)), [], b''
        for part in first.feed(data):
            out += part
            borders.append((first.packed_offset, first.plain_offset))
            self.assertEqual(first.plain_offset, len(out))      # the border is known with the chunk
        self.assertEqual(len(borders), 5)
        self.assertEqual(borders[-1], (len(data), len(plain)))
        self.assertTrue(first.done)
        start = PREFIX.size + PREFIX.unpack(data[:PREFIX.size])[2]
        for packed_offset, plain_offset in [(start, 0)] + borders:
            with self.subTest(packed_offset):
                again = Reader(NAME, len(plain), tuple(first.head), packed_offset, plain_offset)
                rest = b''.join(p for at in range(packed_offset, len(data), 7)
                                for p in again.feed(data[at:at + 7]))
                again.finish()
                self.assertEqual(plain[:plain_offset] + rest, plain)
                self.assertEqual(again.packed_offset, len(data))

    def test_a_reader_that_was_not_iterated_loses_nothing(self):
        data, plain = small_file()
        reader = Reader(NAME, len(plain))
        out = next(reader.feed(data[:-5]))
        self.assertFalse(reader.done)
        self.assertEqual(out + b''.join(reader.feed(data[-5:])), plain)
        reader.finish()

    def test_a_state_that_cannot_be(self):
        data, plain = small_file()
        head = Head(NAME, len(plain), hashlib.sha256(plain).hexdigest())
        Reader(NAME, len(plain), head, 200, 5)                                  # control
        for state in ((0, 5), (200, -1), (200, len(plain) + 1)):
            with self.subTest(state), self.assertRaises(PackedError):
                Reader(NAME, len(plain), head, *state)
        with self.assertRaises(PackedError):
            Reader(NAME, len(plain) + 1, head, 200, 5)
        with self.assertRaises(ValueError):                                     # the caller's fault
            Reader(NAME, len(plain), None, 200, 5)


class DamagedFiles(unittest.TestCase):
    def right_or_refused(self, data, plain):
        try:
            result = read(data, len(plain))
        except PackedError:
            return False
        self.assertEqual(result, plain)
        return True

    def test_every_byte_changed(self):
        data, plain = small_file()
        zstd_magic = (0xFD2FB528).to_bytes(4, 'little')
        self.assertTrue(self.right_or_refused(data, plain))         # control
        head_end = PREFIX.size + PREFIX.unpack(data[:PREFIX.size])[2]

        def run():
            passed = []
            for at in range(len(data)):
                for change in (0x01, 0x20, 0x80, 0xff):
                    damaged = bytearray(data)
                    damaged[at] ^= change
                    if self.right_or_refused(bytes(damaged), plain):
                        passed.append(at)
            return passed
        # What passes gave the right bytes (right_or_refused). The digest in the head can change unseen:
        # the caller compares it with the release's. Everything else of the format itself is refused;
        # inside a zstd frame some bits mean nothing (RFC 8878, 3.1.1.1.1.3), or two spellings mean the
        # same. Which ones those are depends on the version of zstd that packed the file.
        digest = range(head_end - 66, head_end - 2)
        passed = {at for at in within(120, run) if at not in digest}
        frames = [at for at in range(len(data)) if data[at:at + 4] == zstd_magic]
        self.assertEqual(len(frames), 3)
        ours = {*range(head_end), *(at - back for at in frames for back in range(1, CHUNK.size + 1))}
        self.assertEqual(passed & ours, set())
        self.assertLess(len(passed), len(data) / 20)

    def test_cut_at_every_length_and_too_long(self):
        data, plain = small_file()

        def run():
            return [n for n in range(len(data)) if self.right_or_refused(data[:n], plain)]
        self.assertEqual(within(120, run), [])
        for tail in (b'\0', data):
            with self.assertRaisesRegex(PackedError, 'after the end'):
                read(data + tail, len(plain))

    def test_data_after_the_end_in_a_later_block(self):
        data, plain = small_file()
        reader = Reader(NAME, len(plain))
        self.assertEqual(b''.join(reader.feed(data)), plain)
        with self.assertRaisesRegex(PackedError, 'after the end'):
            list(reader.feed(b'\0'))

    def test_noise(self):
        rng = random.Random(274)
        data, plain = small_file()
        head_end = PREFIX.size + PREFIX.unpack(data[:PREFIX.size])[2]

        def run():
            for _ in range(2000):
                noise = rng.randbytes(rng.randrange(200))
                for start in (0, PREFIX.size, head_end):
                    with self.assertRaises(PackedError):
                        read(data[:start] + noise, len(plain))
        within(120, run)


class HostileFiles(unittest.TestCase):
    def refused(self, data, size, message):
        with self.assertRaisesRegex(PackedError, message):
            within(60, lambda: read(data, size))

    def test_a_zstd_bomb_stays_within_its_chunk(self):
        frame = zstd.compress(bytes(256 * MIB))
        self.assertLess(len(frame), 100_000)
        data = with_chunk(300 * MIB, frame, len(frame), CHUNK_LIMIT, 0, 1, 0, ZSTD)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.refused(data, 300 * MIB, 'another size')
        self.assertLess(tracemalloc.get_traced_memory()[1], 24 * MIB)

    def test_a_frame_with_a_huge_window(self):
        plain = b'some text ' * 1000
        for log, good in ((20, True), (27, False)):
            packer = zstd.ZstdCompressor(options={zstd.CompressionParameter.window_log: log})
            frame = packer.compress(plain) + packer.flush()         # no size in it: the window stays
            data = with_chunk(len(plain), frame, len(frame), len(plain), zlib.crc32(plain), 1, 0, ZSTD)
            if good:
                self.assertEqual(read(data, len(plain)), plain)     # control
            else:
                self.refused(data, len(plain), 'cannot be unpacked')

    def test_a_frame_that_needs_a_dictionary(self):
        words = random.Random(1).randbytes(1000)
        frame = zstd.compress(words, zstd_dict=zstd.ZstdDict(words, is_raw=True))
        self.assertLess(len(frame), 100)                            # control: it does use it
        self.refused(with_chunk(1000, frame, len(frame), 1000, zlib.crc32(words), 1, 0, ZSTD), 1000,
                     'cannot be unpacked|another size')

    def test_more_than_one_frame_in_a_chunk(self):
        one = zstd.compress(b'a' * 1000)
        skippable = (0x184D2A50).to_bytes(4, 'little') + (4).to_bytes(4, 'little') + b'abcd'
        for frames, size in ((one + one, 1000), (one + one, 2000), (one + b'\0', 1000),
                             (one + skippable, 1000), (skippable + one, 1000)):
            with self.subTest(frames[:4], size=size):
                self.refused(with_chunk(size, frames, len(frames), size, zlib.crc32(b'a' * size), 1, 0,
                                        ZSTD), size, 'another size|cannot be unpacked')

    def test_chunk_sizes(self):
        body = b'a' * 64
        big = 0xffffffff
        for numbers, message in (
                ((big, big, 0, 1, 0, STORED), 'a chunk of 4294967295'),
                ((64, big, 0, 1, 0, ZSTD), 'a chunk of 4294967295'),
                ((64, CHUNK_LIMIT + 1, 0, 1, 0, ZSTD), 'a chunk of'),
                ((0, 0, 0, 1, 0, STORED), 'a chunk of 0'),
                ((big, 128, 0, 1, 0, ZSTD), 'impossible'),          # would wait for 4 GB
                ((128, 128, 0, 1, 0, ZSTD), 'impossible'),
                ((0, 128, 0, 1, 0, ZSTD), 'impossible'),
                ((64, 128, 0, 1, 0, STORED), 'impossible'),
                ((64, 64, 0, 2, 2, STORED), 'impossible')):
            with self.subTest(numbers):
                self.refused(with_chunk(10 * CHUNK_LIMIT, body, *numbers), 10 * CHUNK_LIMIT, message)

    def test_arrangements(self):
        plain = b'ab' * 60
        for unit, lead in ((0, 0), (0, 1), (2, 3), (2, 0), (1, 1), (7, 2), (65535, 255)):
            frame = zstd.compress(plain)
            data = with_chunk(120, frame, len(frame), 120, zlib.crc32(plain), unit, lead, ZSTD)
            with self.subTest(unit=unit, lead=lead):
                self.refused(data, 120, 'impossible')

    def test_an_unknown_method(self):
        self.refused(with_chunk(100, b'a' * 50, 50, 100, 0, 1, 0, 2), 100, 'unknown packing method 2')

    def test_a_sum_above_the_plain_size(self):
        chunk = packed_model.encode_chunk(b'a' * 600)
        data = packed_model.encode_head(Head(NAME, 1000, '0' * 64)) + chunk + chunk
        reader, out = Reader(NAME, 1000), []
        with self.assertRaisesRegex(PackedError, 'more data than the plain file'):
            for plain in reader.feed(data):
                out.append(plain)
        self.assertEqual(out, [b'a' * 600])

    def test_heads(self):
        def file(head, version=1, length=None, magic=b'WNPACKED'):
            return PREFIX.pack(magic, version, len(head) if length is None else length) + head
        good = '{"name":"%s","size":0,"sha256":"%s"}' % (NAME, '0' * 64)
        self.assertEqual(read(file(good.encode()), 0), b'')                     # control
        self.refused(file(good.encode(), length=0xffffffff), 0, 'a head of 4294967295')
        self.refused(file(good.encode(), length=0), 0, 'a head of 0')
        self.refused(file(b'[' * 4097), 0, 'a head of 4097')
        self.refused(file(good.encode(), version=2), 0, 'unknown version 2')
        self.refused(file(good.encode(), magic=b'GGUFGGUF'), 0, 'not a packed')
        for bad in ('[' * 4096, '[]', 'null', '1' * 4096, '{}', '\ud800', good + ' ',
                    good.replace('"size":0', '"size":-1'), good.replace('"size":0', '"size":0.0'),
                    good.replace('"size":0', '"size":false'), good.replace('"size":0', '"size":NaN'),
                    good.replace('"size":0', '"size":9223372036854775808'),
                    good.replace('"size":0', '"size":0,"size":0'), good[:-1] + ',"more":1}',
                    good.replace(NAME, r'\ud800'), good.replace(f'"{NAME}"', '[]'),
                    good.replace('0' * 64, '0' * 63), good.replace('0' * 64, 'A' * 64)):
            with self.subTest(bad[:60]):
                self.refused(file(bad.encode('utf-8', 'surrogatepass')), 0, 'cannot be read')
        with mock.patch.object(packed_model.json, 'loads', side_effect=RecursionError):    # a small stack
            self.refused(file(good.encode()), 0, 'cannot be read')

    def test_a_file_that_is_not_the_one_the_release_names(self):
        data, plain = small_file()
        for name, size in (('other.bin', len(plain)), (NAME, len(plain) - 1), (NAME, len(plain) + 1)):
            with self.subTest(name, size=size), self.assertRaisesRegex(PackedError, 'another file'):
                read(data, size, name=name)


class TheModule(unittest.TestCase):
    def test_it_says_whether_it_can_work(self):
        self.assertTrue(packed_model.available())
        for name in ('compression.zstd', 'numpy'):
            with self.subTest(name), mock.patch.dict(sys.modules, {name: None}):
                self.assertFalse(packed_model.available())

    def test_the_import_needs_the_standard_library_only(self):
        code = ('import sys; sys.path.insert(0, sys.argv[1]); import whisperwriter.packed_model\n'
                'print([m for m in ("numpy", "_zstd", "PySide6", "yaml") if m in sys.modules])')
        out = subprocess.run([sys.executable, '-c', code, os.path.join(REPO, 'src')],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), '[]', out.stderr)


if __name__ == '__main__':
    unittest.main()
