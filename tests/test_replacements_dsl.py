# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the `post_processing.replacements` DSL (spec: docs/replacements-dsl.md).

Run:  QT_QPA_PLATFORM=offscreen \
          ~/venv/whisper-writer/bin/python -m unittest tests.test_replacements_dsl

Every case in tests/replacements_dsl_cases.json is run through apply_replacements. That
file is shared byte-for-byte with the iOS implementations, so it holds synthetic text
only and must stay self-contained. The tests after the shared cases check what the file
cannot express: the log lines and that a bad spec never raises.
"""
import json
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import transcription

CASES_PATH = os.path.join(REPO, 'tests', 'replacements_dsl_cases.json')
with open(CASES_PATH, encoding='utf-8') as f:
    CASES = json.load(f)


def run(text, spec):
    """Apply a spec and return (result, list of console lines)."""
    with mock.patch.object(transcription.ConfigManager, 'console_print') as printed:
        out = transcription.apply_replacements(text, spec)
    return out, [call.args[0] for call in printed.call_args_list]


class SharedCases(unittest.TestCase):
    def test_case_file_is_well_formed(self):
        self.assertGreaterEqual(len(CASES), 30)
        names = [c['name'] for c in CASES]
        self.assertEqual(len(names), len(set(names)), 'case names must be unique')
        for case in CASES:
            self.assertEqual(set(case), {'name', 'spec', 'input', 'expected'}, case['name'])
            for key in ('spec', 'input', 'expected'):
                self.assertIsInstance(case[key], str, f"{case['name']}.{key}")

    def test_shared_cases(self):
        for case in CASES:
            with self.subTest(case['name']):
                out, _ = run(case['input'], case['spec'])
                self.assertEqual(out, case['expected'])

    def test_spec_none_returns_text(self):
        self.assertEqual(run('Darker', None)[0], 'Darker')


class Logging(unittest.TestCase):
    def test_substitution_is_logged_with_count(self):
        _, lines = run('tiki 和 Tiki', '~tiki=>ticket')
        self.assertEqual(lines, ["replaced 'tiki' -> 'ticket' x2"])

    def test_no_match_logs_nothing(self):
        self.assertEqual(run('a darker shade', 'Darker=>Docker')[1], [])

    def test_loose_log_shows_the_rule_without_tilde(self):
        _, lines = run('CLODE', '~clode=>Claude')
        self.assertEqual(lines, ["replaced 'clode' -> 'Claude' x1"])

    def test_malformed_items_are_logged_and_skipped(self):
        out, lines = run('Darker', 'oops, =>x, Darker=>Docker')
        self.assertEqual(out, 'Docker')
        self.assertEqual(lines, ["ignoring malformed replacement 'oops'",
                                 "ignoring malformed replacement '=>x'",
                                 "replaced 'Darker' -> 'Docker' x1"])

    def test_invalid_loose_rule_is_logged_and_skipped(self):
        out, lines = run('收按', '~收按=>提案')
        self.assertEqual(out, '收按')
        self.assertEqual(len(lines), 1)
        self.assertIn('ignoring', lines[0])
        self.assertIn('~收按=>提案', lines[0])

    def test_bad_specs_never_raise(self):
        for spec in ('=>', '~', '~=>', ',', '=>=>', '~~a=>b', '(=>)', '[a=>b', '*=>x', '\\=>x'):
            with self.subTest(spec=spec):
                run('Darker (x) [a *', spec)


if __name__ == '__main__':
    unittest.main()
