# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#242 prototype: the replacement candidates for a span (whisperwriter.homophone_candidates) and
the hit-rate measurement over the labels (tools/candidate_hit_rate.py).

The dictionary here is a handful of lines in CC-CEDICT's format written for these tests, and every
sentence is synthetic.

Run: python -m unittest tests.test_homophone_candidates
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gzip
import json
import pathlib
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
import candidate_hit_rate as chr_tool  # noqa: E402

CEDICT_LINES = """\
# a test dictionary in CC-CEDICT's line format
問題 问题 [wen4 ti2] /question/
文體 文体 [wen2 ti3] /literary style/
問 问 [wen4] /to ask/
提 提 [ti2] /to lift/
題 题 [ti2] /topic/
這樣 这样 [zhe4 yang4] /like this/
醬 酱 [jiang4] /thick paste/
將 将 [jiang1] /will/
夅 夅 [jiang4] /old variant of 降/
時間 时间 [shi2 jian1] /time/
四 四 [si4] /four/
是 是 [shi4] /to be/
事 事 [shi4] /matter/
星 星 [xing1] /star/
心 心 [xin1] /heart/
我 我 [wo3] /I/
覺 觉 [jue2] /to feel/
得 得 [de5] /structural particle/
不 不 [bu4] /not/
好 好 [hao3] /good/
""".splitlines()


def lexicon():
    return hc.Lexicon(hc.parse_cedict(CEDICT_LINES))


class FakeRanker(hc.Ranker):
    """Prefers texts that contain any of `liked` (three nats per word: more than the prior)."""
    name = 'fake'

    def __init__(self, liked=()):
        self.liked = liked
        self.seen = []

    def score(self, texts):
        self.seen.append(list(texts))
        return [3.0 * sum(w in t for w in self.liked) for t in texts]


class Readings(unittest.TestCase):
    def test_the_taiwan_accent_mergers_share_a_key(self):
        self.assertEqual(hc.accent_key('shi'), hc.accent_key('si'))
        self.assertEqual(hc.accent_key('xing'), hc.accent_key('xin'))
        self.assertEqual(hc.accent_key('zheng'), hc.accent_key('zen'))
        self.assertNotEqual(hc.accent_key('shi', merge=False), hc.accent_key('si', merge=False))
        self.assertNotEqual(hc.accent_key('shi'), hc.accent_key('xi'))

    def test_a_syllable_is_split_with_its_final_in_full(self):
        self.assertEqual(hc.split_syllable('yang4'), ('', 'iang'))
        self.assertEqual(hc.split_syllable('wo'), ('', 'uo'))
        self.assertEqual(hc.split_syllable('wu'), ('', 'u'))
        self.assertEqual(hc.split_syllable('yu'), ('', 'v'))
        self.assertEqual(hc.split_syllable('ju'), ('j', 'v'))
        self.assertEqual(hc.split_syllable('lu:'), ('l', 'v'))
        self.assertEqual(hc.split_syllable('gui'), ('g', 'uei'))
        self.assertEqual(hc.split_syllable('liu'), ('l', 'iou'))
        self.assertEqual(hc.split_syllable('zhang'), ('zh', 'ang'))

    def test_two_syllables_run_together_keep_the_first_initial_and_the_second_final(self):
        self.assertEqual(hc.fuse('zhe', 'yang'), hc.accent_key('jiang'))
        self.assertEqual(hc.fuse('zhi', 'dao'), hc.accent_key('zao'))
        self.assertTrue(hc.fusable('zhe', 'yang'))
        self.assertFalse(hc.fusable('wen', 'ti'), 'no initial to keep')


class Dictionary(unittest.TestCase):
    def test_lines_that_do_not_fit_are_skipped(self):
        entries = list(hc.parse_cedict([
            '# comment', 'not a line', 'ABC ABC [A B C] /letters/',
            '一二三四五 一二三四五 [yi1 er4 san1 si4 wu3] /too long/',
            '兒 儿 [r5 er2] /reading count differs/', '好 好 [hao3] /good/']))
        self.assertEqual(entries, [('好', ['hao3'], True)])

    def test_an_obsolete_form_gives_its_reading_but_is_never_offered(self):
        lx = lexicon()
        self.assertIn('夅', lx.readings)
        self.assertNotIn('夅', lx.offered)
        self.assertFalse(any('夅' in words for words in lx.index.values()))

    def test_a_span_not_in_the_dictionary_reads_as_its_characters(self):
        readings = lexicon().span_readings('問提')
        self.assertEqual([r.syllables for r in readings], [('wen', 'ti')])
        self.assertEqual(lexicon().span_readings('問X'), [])


class Spans(unittest.TestCase):
    def test_a_selection_is_trimmed_to_its_han_characters(self):
        self.assertEqual(hc.snap_span('a 問提 b', 0, 6), (2, 4))
        self.assertIsNone(hc.snap_span('hello', 0, 5))
        self.assertIsNone(hc.snap_span('問題問題問', 0, 5), 'longer than any word')
        self.assertIsNone(hc.snap_span('問a題', 0, 3), 'not one Han run')
        self.assertEqual(hc.snap_span('問提', 2, 0), (0, 2), 'a selection made backwards')

    def test_a_click_takes_the_character_after_the_caret_else_the_one_before(self):
        self.assertEqual(hc.snap_span('問提', 0, 0), (0, 1))
        self.assertEqual(hc.snap_span('問提', 2, 2), (1, 2))
        self.assertIsNone(hc.snap_span('ab', 1, 1))

    def test_a_click_also_looks_at_the_two_character_windows(self):
        self.assertEqual(hc.click_spans('我問提', 1, 2), [(1, 2), (0, 2), (1, 3)])
        self.assertEqual(hc.click_spans('我問提', 0, 1), [(0, 1), (0, 2)])


class Candidates(unittest.TestCase):
    def test_same_sound_words_of_the_same_length(self):
        found = {c.text: c for c in hc.span_candidates(lexicon(), '問提', 0, 2)}
        self.assertEqual(found['問題'].sound, 'homophone')
        self.assertEqual(found['問題'].kind, 'same')
        self.assertIn('文體', found)
        self.assertNotIn('問提', found, 'never the span itself')

    def test_a_near_sound_is_told_from_the_same_sound(self):
        found = {c.text: c.sound for c in hc.span_candidates(lexicon(), '四', 0, 1)}
        self.assertEqual(found, {'是': 'tw-near', '事': 'tw-near'})
        found = {c.text: c.sound for c in hc.span_candidates(lexicon(), '星', 0, 1)}
        self.assertEqual(found, {'心': 'tw-near'})

    def test_one_character_may_become_two_run_together(self):
        found = {c.text: c for c in hc.span_candidates(lexicon(), '醬', 0, 1)}
        self.assertEqual((found['這樣'].sound, found['這樣'].kind), ('fused', 'split'))
        self.assertEqual(found['將'].kind, 'same')

    def test_two_characters_may_become_one(self):
        found = {c.text: c for c in hc.span_candidates(lexicon(), '這樣', 0, 2)}
        self.assertEqual((found['醬'].sound, found['醬'].kind), ('fused', 'merge'))
        self.assertNotIn('夅', found)


class Engine(unittest.TestCase):
    def engine(self, ranker):
        return hc.CandidateEngine(lexicon, lambda: ranker)

    def test_the_ranker_orders_the_candidates_in_the_sentence(self):
        ranker = FakeRanker(liked=('文體',))
        out = self.engine(ranker).suggest('我覺得問提不好。下一句', 3, 5)
        self.assertEqual(out[0].text, '文體')
        self.assertEqual([s.rank for s in out], list(range(1, len(out) + 1)))
        self.assertTrue(all(t.startswith('我覺得') and t.endswith('不好')
                            for t in ranker.seen[0]), 'scored in its sentence, not past its end')
        out = self.engine(FakeRanker(liked=('問題',))).suggest('我覺得問提不好', 3, 5)
        self.assertEqual((out[0].start, out[0].end, out[0].text), (3, 5, '問題'))

    def test_the_prior_prefers_the_same_length_and_the_same_sound(self):
        out = self.engine(hc.PriorRanker()).suggest('醬', 0, 1)
        self.assertEqual([s.text for s in out], ['將', '這樣'])

    def test_a_click_offers_words_of_the_window_around_it(self):
        out = self.engine(FakeRanker(liked=('問題',))).suggest('我問提', 2, 2)
        self.assertEqual((out[0].start, out[0].end, out[0].text), (1, 3, '問題'))

    def test_a_click_never_merges_two_characters_into_one(self):
        ranker = FakeRanker(liked=('醬',))
        clicked = self.engine(ranker).suggest('這樣', 0, 0)
        self.assertNotIn('醬', [s.text for s in clicked])
        selected = self.engine(ranker).suggest('這樣', 0, 2)
        self.assertEqual(selected[0].text, '醬', 'control: a selection of the two does')

    def test_at_most_the_limit(self):
        out = self.engine(hc.PriorRanker()).suggest('問提', 0, 2, limit=1)
        self.assertEqual(len(out), 1)

    def test_nothing_to_look_up_is_no_candidates(self):
        self.assertEqual(self.engine(hc.PriorRanker()).suggest('hello', 0, 5), [])

    def test_a_ranker_that_cannot_load_falls_back_to_the_sound(self):
        def broken():
            raise OSError('no model')
        engine = hc.CandidateEngine(lexicon, broken)
        self.assertTrue(engine.suggest('問提', 0, 2))
        self.assertEqual(engine.source, 'cedict+prior')

    def test_the_lexicon_is_loaded_once(self):
        calls = []

        def load():
            calls.append(1)
            return lexicon()
        engine = hc.CandidateEngine(load)
        engine.suggest('問提', 0, 2)
        engine.suggest('問提', 0, 2)
        self.assertEqual(len(calls), 1)

    def test_ngram_tokens_are_62s_units(self):
        self.assertEqual(hc.ngram_tokens('我用 Qt 6，好。'), ['我', '用', 'qt', '<num>', ',', '好'])


class Download(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def source(self, lines, name='src.txt.gz', truncate=False):
        path = os.path.join(self.tmp, name)
        with gzip.open(path, 'wt', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        if truncate:
            data = pathlib.Path(path).read_bytes()
            pathlib.Path(path).write_bytes(data[:len(data) // 2])
        return pathlib.Path(path).as_uri()

    def test_the_dictionary_is_fetched_once_into_the_folder(self):
        target = os.path.join(self.tmp, 'dictionaries')
        path = hc.ensure_cedict(target, self.source(CEDICT_LINES))
        self.assertEqual(path, os.path.join(target, hc.CEDICT_FILE))
        self.assertIn('問題', hc.load_cedict(path).readings)
        self.assertEqual(hc.ensure_cedict(target, 'file:///nowhere/at/all.gz'), path)

    def test_a_truncated_download_leaves_no_dictionary(self):
        target = os.path.join(self.tmp, 'dictionaries')
        with self.assertRaises((OSError, EOFError)):
            hc.ensure_cedict(target, self.source(CEDICT_LINES * 200, truncate=True))
        self.assertFalse(os.path.exists(os.path.join(target, hc.CEDICT_FILE)))

    def test_a_file_with_no_entries_is_refused(self):
        target = os.path.join(self.tmp, 'dictionaries')
        with self.assertRaises(OSError):
            hc.ensure_cedict(target, self.source(['<html>not a dictionary</html>']))
        self.assertFalse(os.path.exists(os.path.join(target, hc.CEDICT_FILE)))


class HitRate(unittest.TestCase):
    def test_substitutions_are_han_spans_within_one_of_each_other(self):
        draft, corrected = '我覺得問提不好 abc', '我覺得問題不好 abd'
        self.assertEqual(list(chr_tool.substitutions(draft, corrected)), [(4, 5, '題')])

    def test_the_sound_relation(self):
        lx = lexicon()
        self.assertEqual(chr_tool.sound_relation(lx, '問提', '問題'), 'same')
        self.assertEqual(chr_tool.sound_relation(lx, '醬', '這樣'), 'fused')
        self.assertEqual(chr_tool.sound_relation(lx, '這樣', '醬'), 'fused')
        self.assertIsNone(chr_tool.sound_relation(lx, '我', '好'))

    def test_measure_counts_hits_by_rank(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        rows = [
            {'wav': 'a.wav', 'draft': '我覺得問提不好', 'corrected': '我覺得問題不好', 'action': 'edit'},
            {'wav': 'b.wav', 'draft': '醬不好', 'corrected': '這樣不好', 'action': 'edit'},
            {'wav': 'c.wav', 'draft': '我不好', 'corrected': '好不好', 'action': 'edit'},
            {'wav': 'd.wav', 'draft': '問提', 'corrected': '問提', 'action': 'accept'},
        ]
        with open(os.path.join(tmp.name, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            f.write(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
        with open(os.path.join(tmp.name, 'decode.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': 'a.wav', 'model': '/m/model-r6'}) + '\n')
            f.write(json.dumps({'wav': 'b.wav', 'model': '/m/model-r5'}) + '\n')
        engine = hc.CandidateEngine(lexicon, lambda: FakeRanker(liked=('問題', '這樣')))
        result = chr_tool.measure(engine, list(chr_tool.labelled_pairs(tmp.name)))
        self.assertEqual(result['counts']['clips'], 3)
        self.assertEqual(result['counts']['homophone_substitutions'], 2)
        self.assertEqual(result['counts']['fused'], 1)
        self.assertEqual(result['select']['top1'], 1.0)
        self.assertEqual(result['select']['reachable'], 1.0)
        self.assertGreater(result['select']['ms_median'], 0)
        only_r6 = list(chr_tool.labelled_pairs(tmp.name, 'model-r6'))
        self.assertEqual([wav for wav, _d, _c in only_r6], ['a.wav'])

    def test_rank_of_compares_the_whole_text(self):
        s = hc.Suggestion(1, 3, '問題', 2, 'homophone', 'same', 0.0)
        self.assertEqual(chr_tool.rank_of([s], '我問提', '我問題'), 2)
        self.assertIsNone(chr_tool.rank_of([s], '我問提', '我文體'))


if __name__ == '__main__':
    unittest.main()
