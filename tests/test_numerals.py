# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for postprocess.numerals_to_digits, the post-processing step that writes Chinese
numerals as Arabic digits where the maintainer's rules say so (#5 layer 3, the rules of
2026-12-18).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_numerals

tests/numerals_cases.json holds the cases as {name, input, expected}; every sentence in it is
made up. A name starts with the rule it pins (rule1 ... rule8), `fixed_` for a word that must
never change, or `guard_` for a context that keeps a numeral that would otherwise convert.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)

from whisperwriter import postprocess  # noqa: E402

with open(os.path.join(REPO, 'tests', 'numerals_cases.json'), encoding='utf-8') as f:
    CASES = json.load(f)


class Cases(unittest.TestCase):
    def test_the_case_file_is_well_formed(self):
        names = [c['name'] for c in CASES]
        self.assertEqual(len(names), len(set(names)))
        for case in CASES:
            self.assertEqual(set(case), {'name', 'input', 'expected'}, case['name'])

    def test_each_case_gives_the_expected_text(self):
        for case in CASES:
            with self.subTest(case['name']):
                self.assertEqual(postprocess.numerals_to_digits(case['input']), case['expected'])


if __name__ == '__main__':
    unittest.main()
