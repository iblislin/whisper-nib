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

from whisperwriter import transcription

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


class MatchEqualToTheReplacement(unittest.TestCase):
    """rc.6 item 15: a match whose text already equals the replacement is not a substitution --
    nothing is replaced, nothing is counted, no line is logged. That is what lets one loose rule
    (~glab=>glab) fix every other casing without logging glab -> glab on each correct use."""

    def test_a_loose_rule_leaves_the_correct_form_alone_and_logs_nothing(self):
        out, lines = run('用 glab 開 MR', '~glab=>glab')
        self.assertEqual(out, '用 glab 開 MR')
        self.assertEqual(lines, [])

    def test_a_loose_rule_still_fixes_the_other_casings_and_counts_only_those(self):
        out, lines = run('GLAB glab Glab gLab GLab', '~glab=>glab')
        self.assertEqual(out, 'glab glab glab glab glab')
        self.assertEqual(lines, ["replaced 'glab' -> 'glab' x4"])      # the lowercase one is not counted

    def test_the_replacement_is_judged_per_match_not_per_rule(self):
        out, lines = run('glab 和 GLAB', '~glab=>glab')
        self.assertEqual(out, 'glab 和 glab')
        self.assertEqual(lines, ["replaced 'glab' -> 'glab' x1"])

    def test_a_plain_rule_with_the_same_text_on_both_sides_does_nothing(self):
        for spec, text in (('glab=>glab', 'glab glab'), ('提案=>提案', '提案')):
            with self.subTest(spec=spec):
                self.assertEqual(run(text, spec), (text, []))

    def test_a_loose_match_with_different_spacing_is_a_substitution(self):
        out, lines = run('cloud code, cloudcode, Claude Code', '~cloud code=>Claude Code')
        self.assertEqual(out, 'Claude Code, Claude Code, Claude Code')
        self.assertEqual(lines, ["replaced 'cloud code' -> 'Claude Code' x2"])
        out, lines = run('Claude Code', '~claude code=>Claude Code')       # already right: untouched
        self.assertEqual((out, lines), ('Claude Code', []))

    def test_a_different_replacement_is_logged_as_before(self):
        self.assertEqual(run('tiki', '~tiki=>ticket'), ('ticket', ["replaced 'tiki' -> 'ticket' x1"]))
        self.assertEqual(run('收按', '收按=>提案'), ('提案', ["replaced '收按' -> '提案' x1"]))


class GlabRules(unittest.TestCase):
    """rc.6 item 15: the templates carry ONE loose rule for glab and one for glap (both twins)."""

    TEMPLATES = ('config.zh-TW.yaml', 'config.zh-TW.windows.yaml')
    # the spec of both templates before rc.6, glab part only (git a86adb1)
    OLD_GLAB = 'GLAB=>glab, Glab=>glab, GLab=>glab, gLab=>glab, GLAP=>glab'
    NEW_GLAB = '~glab=>glab, ~glap=>glab'

    def spec_of(self, name):
        import yaml
        with open(os.path.join(REPO, name), encoding='utf-8') as f:
            return yaml.safe_load(f)['post_processing']['replacements']

    def test_both_templates_use_the_loose_rules_and_no_longer_the_casing_list(self):
        for name in self.TEMPLATES:
            with self.subTest(template=name):
                items = [i.strip() for i in self.spec_of(name)]      # rc.8: a list, one rule per item
                self.assertIn('~glab=>glab', items)
                self.assertIn('~glap=>glab', items)
                for old in ('GLAB=>glab', 'Glab=>glab', 'GLab=>glab', 'gLab=>glab', 'GLAP=>glab'):
                    self.assertNotIn(old, items)

    def test_the_twins_hold_the_same_glab_rules_in_the_same_place(self):
        a, b = (self.spec_of(n) for n in self.TEMPLATES)
        pick = lambda spec: [i.strip() for i in spec if 'glab' in i.lower() or 'glap' in i.lower()]
        self.assertEqual(pick(a), pick(b))

    def test_the_template_comment_no_longer_claims_a_loose_glab_would_log_a_no_op(self):
        for name in self.TEMPLATES:
            with open(os.path.join(REPO, name), encoding='utf-8') as f:
                text = f.read()
            with self.subTest(template=name):
                self.assertNotIn('GLAB/Glab/GLab/gLab (loose', text)
                self.assertIn('skips a match that already equals', text)

    def test_old_and_new_differ_only_in_other_casings_of_glab_and_glap(self):
        # the way the 2026-12-02 DSL v2 change was checked: the same synthetic inputs through the
        # old and the new rule list; every difference must be a glab/glap casing the old list
        # did not spell out (no "glaB", "GLAp"), never anything else
        import itertools
        words = ['glab', 'GLAB', 'Glab', 'GLab', 'gLab', 'glaB', 'GlAb', 'glap', 'GLAP', 'Glap', 'GLAp',
                 'glabsnippet', 'glabs', 'xglab', 'glab_x', 'GitLab', 'gitlab', 'blag']
        around = ['{}', '用 {} 開', '{}。', '({})', 'a {} b', '{}snippet', '中{}文']
        old = self.OLD_GLAB
        new = self.NEW_GLAB
        differing = set()
        for word, frame in itertools.product(words, around):
            text = frame.format(word)
            before, _ = run(text, old)
            after, lines = run(text, new)
            for line in lines:       # never a no-op line
                self.assertNotIn("'glab' -> 'glab' x0", line)
            if before != after:
                differing.add(word)
                self.assertEqual(after, frame.format('glab'), text)      # the new list's answer is right
        self.assertEqual(differing, {'glaB', 'GlAb', 'glap', 'Glap', 'GLAp'},
                         'only the casings the old list did not spell out may differ')

    def test_the_old_rules_are_a_subset_of_what_the_new_ones_do(self):
        for word in ('GLAB', 'Glab', 'GLab', 'gLab', 'GLAP'):
            self.assertEqual(run(word, self.OLD_GLAB)[0], 'glab')
            self.assertEqual(run(word, self.NEW_GLAB)[0], 'glab')
        for word in ('glab', 'glabsnippet'):         # the correct forms are untouched by both
            self.assertEqual(run(word, self.NEW_GLAB)[0], word)


if __name__ == '__main__':
    unittest.main()
