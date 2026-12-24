# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: the measurement of the list of candidates on public recordings (tools/candidate_measure.py).

The dictionary is a handful of lines written for these tests; every sentence is synthetic.

Run: python -m unittest tests.test_candidate_measure
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
import candidate_measure as cm  # noqa: E402

CEDICT = """\
問題 问题 [wen4 ti2] /question/
文體 文体 [wen2 ti3] /literary style/
問 问 [wen4] /to ask/
提 提 [ti2] /to lift/
題 题 [ti2] /topic/
這樣 这样 [zhe4 yang4] /like this/
醬 酱 [jiang4] /thick paste/
星 星 [xing1] /star/
心 心 [xin1] /heart/
我 我 [wo3] /I/
有 有 [you3] /to have/
天 天 [tian1] /sky/
"""


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT.splitlines()))


def engine_of(suggest=None):
    lex = lexicon()
    engine = hc.CandidateEngine(lambda: lex, hc.PriorRanker)
    engine.ready()
    if suggest:
        engine.suggest = suggest
    return engine


def row(read, written, **more):
    line = {'id': 'x', 'read': read, 'written': written, 'group': 'g', 'part': 'dev', 'cond': 'quiet'}
    return next(cm.rows_of('s', [line | more], convert=str))


def suggestion(start, end, text, rank=1):
    return hc.Suggestion(start, end, text, rank, 'homophone', 'same', 0.0, False)


class TheRuns(unittest.TestCase):
    def runs(self, read, written):
        return [(r['kind'], r['start'], r['end'], r['right'])
                for r in cm.runs_of(read, written)]

    def test_a_replaced_word_is_one_case(self):
        self.assertEqual(self.runs('我有問題。', '我有文體'), [('case', 2, 4, '問題')])

    def test_marks_spaces_and_forms_of_a_character_are_no_error(self):
        self.assertEqual(self.runs('我，在台 灣', '我在臺灣。'), [])

    def test_lengths_one_apart_are_a_case(self):
        self.assertEqual(self.runs('我這樣有', '我醬有'), [('case', 1, 2, '這樣')])

    def test_what_no_list_can_be_asked_about_is_counted_apart(self):
        self.assertEqual(self.runs('我有問題', '我問題'), [('left out', 1, 1, '有')])
        self.assertEqual(self.runs('我問題', '我有問題'), [('added', 1, 2, '')])
        self.assertEqual(self.runs('我有 git', '我有題'), [('latin or number', 2, 3, 'git')])
        self.assertEqual(self.runs('天天天天天', '心心心心心')[0][0], 'longer')

    def test_a_mark_inside_the_wrong_text_is_no_case(self):
        self.assertEqual(self.runs('我問題有', '我文，體有')[0][0], 'longer')

    def test_correcting_every_run_gives_what_was_read(self):
        read, written = '我有問題天天', '有文體天心天'
        self.assertEqual(cm.corrected(written, cm.runs_of(read, written)), read)


class TheConversion(unittest.TestCase):
    def test_only_what_the_recogniser_wrote_and_as_the_program_does_it(self):
        lines = [{'id': str(i), 'read': read, 'written': written, 'group': 'g', 'part': 'dev', 'cond': 'q'}
                 for i, (read, written) in enumerate((
                     ('台灣支持這個項目', '台湾支持这个项目'), ('只有一件', '只有\n一件')))]
        asked = []

        def convert(text):
            asked.append(text)
            return cm.as_the_program_writes(text)
        one, two = cm.rows_of('s', lines, convert=convert)
        self.assertEqual(one['written'], '臺灣支持這個項目', 'characters, never words')
        self.assertEqual(one['runs'], [], 'two forms of one character are no error')
        self.assertEqual((two['written'], two['runs']), ('只有 一件', []))
        self.assertEqual(len(asked), 1, 'all texts in one call')


class TheParts(unittest.TestCase):
    def test_a_speaker_in_both_parts_is_refused(self):
        rows = [row('我', '我'), row('我', '我', part='test')]
        with self.assertRaises(ValueError):
            cm.check_parts(rows)
        cm.check_parts([rows[0], row('我', '我', part='test', group='h')])

    def test_a_clip_without_a_part_is_refused(self):
        with self.assertRaises(ValueError):
            row('我', '我', part='both')


class TheSound(unittest.TestCase):
    def test_each_relation(self):
        lex = lexicon()
        for wrong, right, sound in (('提', '題', 'same tone'), ('文體', '問題', 'other tone'),
                                    ('星', '心', 'accent'), ('醬', '這樣', 'fused'),
                                    ('我', '心', 'other'), ('我有', '心', 'other')):
            self.assertEqual(cm.sound_of(lex, wrong, right), sound, (wrong, right))


class AHit(unittest.TestCase):
    def hit(self, read, written, *suggested, which=0):
        runs = cm.runs_of(read, written)
        return cm.is_hit(written, runs, runs[which], suggestion(*suggested))

    def test_the_run_must_become_right(self):
        self.assertTrue(self.hit('我有問題', '我有文體', 2, 4, '問題'))
        self.assertFalse(self.hit('我有問題', '我有文體', 2, 4, '問體'))

    def test_a_right_character_must_stay(self):
        self.assertTrue(self.hit('我有問題', '我有文體', 1, 4, '有問題'))
        self.assertFalse(self.hit('我有問題', '我有文體', 1, 4, '我問題'))

    def test_another_error_in_the_span_may_stay_or_go_but_not_change(self):
        read, written = '問有題', '文有提'
        self.assertTrue(self.hit(read, written, 0, 3, '問有提'))
        self.assertTrue(self.hit(read, written, 0, 3, '問有題'))
        self.assertFalse(self.hit(read, written, 0, 3, '問有體'))

    def test_another_form_of_the_character_is_a_hit(self):
        self.assertTrue(self.hit('我台', '我心', 1, 2, '臺'))


class TheMeasurement(unittest.TestCase):
    def test_a_case_counts_the_mean_of_its_clicks(self):
        def suggest(text, start, end, limit=9, now=None, earlier=''):
            return [suggestion(2, 4, '問題')] if start == 2 else [suggestion(3, 4, '題')]
        case, = cm.measure_rows(engine_of(suggest), [row('我有問題', '我有文體')])
        self.assertEqual(case['click']['top1'], 0.5)
        self.assertEqual(case['select']['top1'], 1)
        self.assertEqual(len(case['click']['ms']), 2)

    def test_the_text_before_the_clip_reaches_the_engine(self):
        seen = []

        def suggest(text, start, end, limit=9, now=None, earlier=''):
            seen.append(earlier)
            return []
        cm.measure_rows(engine_of(suggest), [row('我有問題', '我有文體', earlier='天有題')])
        self.assertEqual(seen, ['天有題'] * 3)       # two clicks and the selection

    def test_the_real_engine_finds_a_homophone(self):
        case, = cm.measure_rows(engine_of(), [row('我有問題', '我有文體')])
        self.assertEqual((case['sound'], case['click']['top1']), ('other tone', 1))

    def test_an_empty_list_is_a_miss(self):
        case, = cm.measure_rows(engine_of(lambda *a, **k: []), [row('我有問題', '我有文體')])
        self.assertEqual((case['click']['top9'], case['click']['anywhere']), (0, 0))
        self.assertAlmostEqual(case['click']['saved'], -cm.DECIDE_S)

    def test_time_is_saved_by_a_hit_that_is_read_and_lost_by_a_miss(self):
        self.assertAlmostEqual(cm.seconds_saved(1, 2), 6 * cm.KEY_S)
        self.assertAlmostEqual(cm.seconds_saved(cm.READ_ROWS + 1, 2), -cm.DECIDE_S)

    def test_a_click_on_a_right_character_that_takes_more_is_counted(self):
        rows = [row('我有問題', '我有問題')]
        engine = engine_of()
        self.assertEqual(cm.too_wide(engine, rows), (4, 0))
        engine.word_at = lambda text, at, now=None, earlier='': (0, 4)
        self.assertEqual(cm.too_wide(engine, rows), (4, 4))

    def test_a_wide_selection_that_holds_an_error_is_no_harm(self):
        engine = engine_of()
        engine.word_at = lambda text, at, now=None, earlier='': (0, 4)
        self.assertEqual(cm.too_wide(engine, [row('我有問題', '我有文體')]), (0, 0))


class TheFigures(unittest.TestCase):
    def test_the_interval_draws_groups_and_not_cases(self):
        one = cm.interval([1] * 50 + [0] * 50, ['a'] * 50 + ['b'] * 50)
        self.assertEqual(one, [0.5, 0.0, 1.0])
        many = cm.interval([1] * 50 + [0] * 50, list(range(100)))
        self.assertGreater(many[1], 0.35)

    def test_the_program_from_texts_to_the_verdict(self):
        with tempfile.TemporaryDirectory() as folder:
            def at(name, text):
                with open(os.path.join(folder, name), 'w', encoding='utf-8') as f:
                    f.write(text)
                return os.path.join(folder, name)
            lines = [{'id': str(i), 'read': '我有問題', 'written': '我有文體', 'group': str(i),
                      'part': part, 'cond': 'quiet'} for i, part in enumerate(('dev', 'test'))]
            rows = [next(cm.rows_of('s', [line], convert=str)) for line in lines]
            cases = at('cases.jsonl', ''.join(json.dumps(r) + '\n' for r in rows))
            out, printed = os.path.join(folder, 'out.json'), io.StringIO()
            with redirect_stdout(printed):
                cm.main(['measure', cases, '--part', 'test', '--cedict', at('d.txt', CEDICT),
                         '--json', out])
            with open(out, encoding='utf-8') as f:
                result = json.load(f)
        self.assertEqual(result['click']['all cases']['cases'], 1)      # the dev clip is not asked
        self.assertEqual(result['click']['homophones']['top1'], [1.0, 1.0, 1.0])
        self.assertTrue(result['good_enough']['2 useful'])
        self.assertNotIn('問', printed.getvalue())


if __name__ == '__main__':
    unittest.main()
