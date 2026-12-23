# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The two small calculations of the server spike's GPU arm (#41), tools/server-spike/gpu/: the paired
comparison of two bench reports and the search for recognised text in a log. The runs themselves need
a GPU host.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_spike_gpu -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      'tools', 'server-spike', 'gpu')


def load(name):
    spec = importlib.util.spec_from_file_location('spike_' + name, os.path.join(FOLDER, name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare, log_check = load('compare'), load('log_check')


class Paired(unittest.TestCase):
    def test_the_difference_is_over_characters_and_only_common_clips(self):
        base = {'a': (1, 10), 'b': (0, 30), 'only-here': (9, 9)}
        cand = {'a': (1, 10), 'b': (2, 30), 'only-there': (9, 9)}
        n, before, after, diff, low, high = compare.paired(base, cand, resamples=2000)
        self.assertEqual((n, before, after, diff), (2, 2.5, 7.5, 5.0))
        self.assertAlmostEqual(low, 0.0)                  # clip a drawn twice
        self.assertAlmostEqual(high, 100 * 2 / 30)        # clip b drawn twice

    def test_equal_reports_have_no_width(self):
        same = {str(i): (i % 3, 10) for i in range(20)}
        self.assertEqual(compare.paired(same, same, resamples=200)[3:], (0.0, 0.0, 0.0))

    def test_no_common_clip_is_an_error(self):
        with self.assertRaises(SystemExit):
            compare.paired({'a': (0, 1)}, {'b': (0, 1)})

    def test_reads_the_first_level_of_a_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'r.json')
            clip = {'edits': [2, 5], 'ref_chars': 7}
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'levels': [{'per_clip': {'a.wav': clip, 'failed.wav': {'ok': 0}}},
                                      {'per_clip': {}}]}, f)
            self.assertEqual(compare.counts(path), {'a.wav': (2, 7)})


class LogCheck(unittest.TestCase):
    def run_on(self, log):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (('log', log), ('refs.tsv', 'a\t現在手邊\n')):
                with open(os.path.join(tmp, name), 'w', encoding='utf-8') as f:
                    f.write(text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                log_check.main([os.path.join(tmp, 'log'), os.path.join(tmp, '*.tsv')])
        return out.getvalue().strip()

    def test_a_clean_log(self):
        self.assertEqual(self.run_on('POST /v1 200\nready\n'),
                         'lines=2 sentences_checked=1 sentences_found=0 chinese_characters=0')

    def test_a_sentence_and_a_misheard_sentence_are_both_found(self):
        self.assertEqual(self.run_on('x 現在手邊\n'),
                         'lines=1 sentences_checked=1 sentences_found=1 chinese_characters=4')
        out = self.run_on('x 現在手編\n')
        self.assertIn('sentences_found=0 chinese_characters=4', out)
        self.assertNotIn('現', out)


if __name__ == '__main__':
    unittest.main()
