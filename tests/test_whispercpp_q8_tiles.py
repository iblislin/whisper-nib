# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The q8_0 tiles of our whisper.cpp are only for processors whose usual way gives the same bits (#366).

Whether the bits ARE the same is computed by tools/whispercpp_q8_tiles.py on a build with every processor variant; that
needs whisper.cpp and a compiler, so it is not run here. Here: the guard is in the patch, and the tool reads machine code
as it should.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import importlib.util
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATCHES = os.path.join(ROOT, 'packaging', 'whisper.cpp', 'patches')

LISTING = '''
0000000000001000 <ggml_compute_forward_mul_mat>:
    1000:\tpush   %rbp
    1001:\tcall   2000 <llamafile_sgemm>
    1006:\tret

0000000000001100 <ggml_compute_forward_mul_mat_id>:
    1100:\tcall   2000 <llamafile_sgemm@plt>
    1105:\tcall   3000 <ggml_barrier>

0000000000001200 <other>:
    1200:\tjmp    2000 <llamafile_sgemm>
'''


def tool():
    spec = importlib.util.spec_from_file_location('whispercpp_q8_tiles', os.path.join(ROOT, 'tools', 'whispercpp_q8_tiles.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TheGuard(unittest.TestCase):
    def test_the_tiles_need_avx2(self):
        found = [path for path in glob.glob(os.path.join(PATCHES, '*.patch'))
                 if 'multiply-q8_0-weights-in-tiles' in os.path.basename(path)]
        self.assertEqual(len(found), 1, found)
        with open(found[0], encoding='utf-8') as f:
            conditions = [line for line in f if line.startswith('+#if') and 'GGML_USE_LLAMAFILE' in line]
        # with AVX alone the sums round in another way (Sandy Bridge, Ivy Bridge, Piledriver)
        self.assertEqual(conditions, ['+#if GGML_USE_LLAMAFILE && defined(__AVX2__)\n'])


class TheToolReadsTheLibrary(unittest.TestCase):
    def test_it_counts_the_calls_of_one_function_only(self):
        calls_of = tool().calls_of
        self.assertEqual(calls_of(LISTING, 'ggml_compute_forward_mul_mat', 'llamafile_sgemm'), 1)
        self.assertEqual(calls_of(LISTING, 'ggml_compute_forward_mul_mat_id', 'llamafile_sgemm'), 1)
        self.assertEqual(calls_of(LISTING, 'other', 'llamafile_sgemm'), 1)
        self.assertEqual(calls_of(LISTING, 'ggml_compute_forward_mul_mat', 'ggml_barrier'), 0)

    def test_a_library_without_the_function_is_not_a_library_without_tiles(self):
        self.assertIsNone(tool().calls_of(LISTING, 'not_there', 'llamafile_sgemm'))


class TheVerdict(unittest.TestCase):
    def test_the_same_bits_with_tiles_pass(self):
        self.assertIsNone(tool().verdict([('same', False), ('same', True), ('not-here', True)]))

    def test_other_bits_fail(self):
        self.assertIn('other bits', tool().verdict([('same', True), ('different', False)]))

    def test_the_same_bits_without_any_tiles_say_nothing(self):
        # a build without -DGGML_LLAMAFILE=ON, or a processor that runs only the variants without tiles
        self.assertIn('nothing was compared', tool().verdict([('same', False), ('not-here', True)]))


if __name__ == '__main__':
    unittest.main()
