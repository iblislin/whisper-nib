# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#274: tools/pack_model.py, which makes the packed copies of the models: it finds the tensors of ggml
and GGUF files, puts the chunks at their borders, and never leaves a file that it did not check.

Run:  python -m unittest tests.test_pack_model -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import struct
import tempfile
import unittest
from unittest import mock

try:
    from tests.test_packed_model import f16, q8_0
except ImportError:
    from test_packed_model import f16, q8_0

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('pack_model', os.path.join(REPO, 'tools', 'pack_model.py'))
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
packed_model = tool.packed_model

F32, F16, Q8_0 = 0, 1, 8
# (name, type, dimensions as ggml orders them, data)
TENSORS = [
    ('conv.weight', F16, (3, 40, 50), f16(6000, 1)),
    ('conv.bias', F32, (1, 50), f16(100, 2)),
    ('small', F16, (10,), f16(10, 3)),
    ('attn.weight', Q8_0, (64, 2501), q8_0(5002, 4)),
    ('empty', F16, (0, 5), b''),
    ('mlp.weight', F16, (50, 101), f16(5050, 5)),
]


def ggml_file(tensors, vocabulary=(b'a', b'', b'\xe4\xb8\xad')):
    out = struct.pack('<I11i', 0x67676d6c, *range(11)) + struct.pack('<ii', 2, 3) + bytes(24)
    out += struct.pack('<i', len(vocabulary)) + b''.join(struct.pack('<I', len(w)) + w for w in vocabulary)
    for name, kind, dims, data in tensors:
        out += struct.pack(f'<iii{len(dims)}i', len(dims), len(name), kind, *dims) + name.encode() + data
    return out


def gguf_file(tensors, alignment=64):
    def text(value):
        return struct.pack('<Q', len(value)) + value
    values = [
        text(b'general.architecture') + struct.pack('<I', 8) + text(b'whisper'),
        text(b'general.alignment') + struct.pack('<II', 4, alignment),
        text(b'a.float') + struct.pack('<If', 6, 1.5),
        text(b'some.words') + struct.pack('<IIQ', 9, 8, 2) + text(b'one') + text(b''),
        text(b'some.numbers') + struct.pack('<IIQ3H', 9, 2, 3, 1, 2, 3)]
    out = b'GGUF' + struct.pack('<IQQ', 3, len(tensors), len(values)) + b''.join(values)
    data = b''
    for name, kind, dims, content in tensors:
        out += text(name.encode()) + struct.pack(f'<I{len(dims)}QIQ', len(dims), *dims, kind, len(data))
        data += content + bytes(-len(content) % alignment)
    return out + bytes(-len(out) % alignment) + data


class ToolTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def path(self, name):
        return os.path.join(self.folder, name)

    def write(self, content, name='model.bin'):
        with open(self.path(name), 'wb') as f:
            f.write(content)
        return self.path(name)

    def read(self, name):
        with open(self.path(name), 'rb') as f:
            return f.read()

    def run_tool(self, *args):
        """(exit status, stdout, stderr)"""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = tool.main(list(args))
            except SystemExit as e:
                status = e.code
        return status, out.getvalue(), err.getvalue()


class Layouts(ToolTest):
    def test_the_tensors_are_found_where_their_data_is(self):
        for build, layout in ((ggml_file, 'ggml'), (gguf_file, 'GGUF')):
            content = build(TENSORS)
            with self.subTest(layout), open(self.write(content), 'rb') as f:
                name, tensors = tool.tensors_of(f)
                self.assertEqual(name, layout)
                self.assertEqual([(t.type, content[t.start:t.start + t.size]) for t in tensors],
                                 [(tool.GGML_TYPES[kind][0], data) for _n, kind, _d, data in TENSORS])

    def test_a_file_cut_short_or_with_impossible_numbers_is_refused(self):
        bad = [('unknown tensor type', ggml_file([('x', 99, (4,), b'')])),
               ('dimensions', ggml_file([('x', Q8_0, (33,), b'')])),
               ('GGUF version', b'GGUF' + struct.pack('<IQQ', 9, 0, 0)),
               ('overlap', gguf_file([('x', F16, (400,), f16(4))]))]
        for build in (ggml_file, gguf_file):
            whole = build(TENSORS[:2])
            bad += [('', whole[:n]) for n in range(4, len(whole) - 64, 97)]
        for message, content in bad:
            with self.subTest(message, size=len(content)):
                status, _out, err = self.run_tool('pack', self.write(content))
                self.assertEqual(status, 1)
                self.assertIn(message, err)
                self.assertEqual(os.listdir(self.folder), ['model.bin'])


class Plan(unittest.TestCase):
    def test_chunks_begin_and_end_at_the_tensors_and_cover_the_file(self):
        tensors = [tool.Tensor('f16', 100, 10000), tool.Tensor('f32', 10100, 9000),
                   tool.Tensor('f16', 19100, 4094), tool.Tensor('q8_0', 23200, 340 * 34),
                   tool.Tensor('f16', 23200 + 340 * 34, 5000)]
        size = 23200 + 340 * 34 + 5000 + 7
        spans = tool.plan(tensors, size, limit=4097)
        at = 0
        for span in spans:
            self.assertEqual(span.start, at)
            self.assertTrue(0 < span.size <= 4097)
            self.assertEqual(span.size % span.unit, 0)
            at += span.size
        self.assertEqual(at, size)
        self.assertEqual([(s.kind, s.start, s.size) for s in spans], [
            ('plain', 0, 100), ('f16', 100, 4096), ('f16', 4196, 4096), ('f16', 8292, 1808),
            # the f32 tensor, the small f16 one and the headers between them share chunks
            ('plain', 10100, 4097), ('plain', 14197, 4097), ('plain', 18294, 4097), ('plain', 22391, 809),
            ('q8_0', 23200, 4080), ('q8_0', 27280, 4080), ('q8_0', 31360, 3400),
            ('f16', 34760, 4096), ('f16', 38856, 904), ('plain', 39760, 7)])


class PackAndUnpack(ToolTest):
    def test_the_same_file_comes_back(self):
        files = {'ggml': ggml_file(TENSORS), 'GGUF': gguf_file(TENSORS), 'one byte': b'x', 'empty': b'',
                 'odd': os.urandom(12345), 'only f16': ggml_file(TENSORS[:1])}
        for name, content in files.items():
            with self.subTest(name):
                source = self.write(content)
                status, out, err = self.run_tool('pack', source, '--force')
                self.assertEqual((status, err), (0, ''))
                self.assertIn('compared: ok', out)
                first = self.read('model.bin.packed')
                self.assertEqual(self.run_tool('pack', source, self.path('again'))[0], 0)
                self.assertEqual(self.read('again'), first)             # the same bytes every time
                status, out, err = self.run_tool('unpack', source + '.packed', self.path('back'), '--force')
                self.assertEqual((status, err), (0, ''))
                self.assertEqual(self.read('back'), content)
                os.unlink(self.path('again'))
                self.assertEqual(sorted(os.listdir(self.folder)), ['back', 'model.bin', 'model.bin.packed'])

    def test_the_best_level_is_the_one_with_the_smaller_file(self):
        source = self.write(ggml_file(TENSORS))
        real = tool.pack
        for smaller in tool.BEST_LEVELS:
            with self.subTest(smaller):
                def pack(source, target, level):    # the other level's file is made longer
                    result = real(source, target, level)
                    if level != smaller:
                        with open(target, 'ab') as f:
                            f.write(bytes(100_000))
                    return result
                with mock.patch.object(tool, 'pack', pack):
                    status, out, err = self.run_tool('pack', source, '--level', 'best', '--force')
                self.assertEqual((status, err), (0, ''))
                self.assertIn(f'level {smaller}\n', out)
                best = self.read('model.bin.packed')
                self.run_tool('pack', source, self.path('one'), '--level', str(smaller), '--force')
                self.assertEqual(self.read('one'), best)
                os.unlink(self.path('one'))
                self.assertEqual(sorted(os.listdir(self.folder)), ['model.bin', 'model.bin.packed'])
        for wrong in ('0', '23', 'worst'):
            self.assertEqual(self.run_tool('pack', source, '--level', wrong)[0], 2)

    def test_what_it_prints(self):
        source = self.write(ggml_file(TENSORS))
        _status, out, _err = self.run_tool('pack', source)
        for kind, size in (('f16', 2 * 6000 + 2 * 5050), ('q8_0', 34 * 5002)):
            line = next(li for li in out.splitlines() if li.split()[0] == kind)
            self.assertEqual(line.split()[1], f'{size:,}')
            self.assertLess(float(line.split()[3].rstrip('%')), 97)
        status, out, _err = self.run_tool('info', source + '.packed')
        self.assertEqual(status, 0)
        self.assertIn('name:    model.bin\n', out)
        self.assertIn('2 chunks', next(li for li in out.splitlines() if li.split()[0] == 'f16'))
        self.assertIn(f"{os.path.getsize(source + '.packed'):,}", out.splitlines()[-1])

    def test_an_existing_file_is_kept(self):
        source = self.write(b'model')
        self.write(b'mine', 'model.bin.packed')
        status, _out, _err = self.run_tool('pack', source)
        self.assertIn('exists already', str(status))
        self.assertEqual(self.read('model.bin.packed'), b'mine')
        self.assertEqual(self.run_tool('pack', source, '--force')[0], 0)
        status, _out, _err = self.run_tool('unpack', source + '.packed', source)
        self.assertIn('exists already', str(status))

    def test_a_result_that_does_not_unpack_to_the_same_is_not_kept(self):
        source = self.write(ggml_file(TENSORS))
        encode = packed_model.encode_chunk

        def wrong(plain, *args):                    # a good chunk, of other data
            return encode(bytes([plain[0] ^ 1]) + plain[1:], *args)
        with mock.patch.object(packed_model, 'encode_chunk', wrong):
            status, _out, err = self.run_tool('pack', source)
        self.assertEqual(status, 1)
        self.assertIn('another SHA-256', err)
        self.assertEqual(os.listdir(self.folder), ['model.bin'])

    def test_a_damaged_packed_file_leaves_nothing(self):
        source = self.write(ggml_file(TENSORS))
        self.run_tool('pack', source)
        data = self.read('model.bin.packed')
        for damaged in (data[:-1], data[:10], b'', data[:-1] + bytes([data[-1] ^ 1]), data + b'x'):
            self.write(damaged, 'model.bin.packed')
            status, _out, err = self.run_tool('unpack', source + '.packed', self.path('back'))
            self.assertEqual(status, 1)
            self.assertTrue(err.startswith('pack_model.py: '))
            self.assertEqual(sorted(os.listdir(self.folder)), ['model.bin', 'model.bin.packed'])


if __name__ == '__main__':
    unittest.main()
