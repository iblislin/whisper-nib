# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#176: mixed error rate, per-script breakdown, term-level metrics and the paired bootstrap of
src/whisperwriter/evalset/mixed_errors.py. Made-up sentences only.

Every guard below names the mutation that breaks it (``MUTATION:``), and
tests/test_mixed_errors.py::MutationsAreCaught re-applies each one to the module source and
requires a failure, so a guard cannot quietly become an assertion that cannot fail.

Run:  $PY -m unittest tests.test_mixed_errors -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.evalset import metrics, mixed_errors as me  # noqa: E402

HAVE_OPENCC = importlib.util.find_spec('opencc') is not None
MODULE = os.path.join(REPO, 'src', 'whisperwriter', 'evalset', 'mixed_errors.py')


def lev(a, b):
    """Independent reference implementation of the edit distance."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


class Tokenise(unittest.TestCase):
    def test_han_one_unit_each_and_latin_run_one_word(self):
        self.assertEqual(me.mer_tokens('我用glab開MR'), ['我', '用', 'glab', '開', 'mr'])

    def test_spacing_between_scripts_is_ignored(self):
        # MUTATION: treat a space as part of a word (word.append(' ')) -> the spaced form differs
        self.assertEqual(me.mer_tokens('用GitHub來開'), me.mer_tokens('用 GitHub 來 開'))

    def test_spacing_inside_english_matters(self):
        self.assertEqual(me.mer_tokens('git hub'), ['git', 'hub'])
        self.assertEqual(me.mer_tokens('github'), ['github'])

    def test_case_is_folded(self):
        # MUTATION: drop .lower() in mer_tokens
        self.assertEqual(me.mer_tokens('GitHub'), me.mer_tokens('github'))

    def test_punctuation_is_removed(self):
        self.assertEqual(me.mer_tokens('你好，world!「測試」…'), ['你', '好', 'world', '測', '試'])

    def test_fullwidth_latin_and_digits_are_folded(self):
        self.assertEqual(me.mer_tokens('\uff27\uff30\uff35\uff14'), ['gpu4'])

    def test_digits_and_letters_stay_in_one_word(self):
        self.assertEqual(me.mer_tokens('gpt4 v2'), ['gpt4', 'v2'])

    def test_apostrophe_joins_letters(self):
        # MUTATION: remove the apostrophe branch of the joiner test -> 'don', 't'
        self.assertEqual(me.mer_tokens("don't stop"), ['dont', 'stop'])

    def test_decimal_point_and_thousands_comma_stay_in_the_number(self):
        # MUTATION: remove the _DIGIT_JOINERS branch -> '3', '5'
        self.assertEqual(me.mer_tokens('版本 3.5 共 1,000 個'), ['版', '本', '3.5', '共', '1,000', '個'])

    def test_a_sentence_final_period_after_a_number_is_not_a_joiner(self):
        self.assertEqual(me.mer_tokens('共 10.'), ['共', '10'])

    def test_a_stray_combining_mark_is_not_a_unit(self):
        # MUTATION: let a combining mark start a word (drop the in_word condition)
        # a degenerate hypothesis of overlines (seen in a real long-input run) must not read as English
        self.assertEqual(me.mer_tokens('\u0305 \u0305\u0305 你'), ['你'])
        self.assertEqual(me.mer_tokens('\u4f60\u0305'), ['你'])
        # a mark after a letter stays in the word (a decomposed accent is composed by NFKC anyway)
        self.assertEqual(me.mer_tokens('cafe\u0301 au'), ['caf\u00e9', 'au'])

    def test_symbols_are_dropped(self):
        self.assertEqual(me.mer_tokens('C++ $5 100%'), ['c', '5', '100'])

    def test_empty_and_punctuation_only(self):
        self.assertEqual(me.mer_tokens(''), [])
        self.assertEqual(me.mer_tokens('。，！ '), [])
        self.assertEqual(me.mer_tokens(None), [])

    def test_extension_and_compatibility_han_count_as_chinese(self):
        self.assertEqual(me.script_of('\u4e2d'), me.ZH)
        self.assertEqual(me.script_of('\U00020000'), me.ZH)
        self.assertEqual(me.script_of('\uf900'), me.ZH)
        self.assertEqual(me.script_of('abc'), me.EN)
        self.assertEqual(me.script_of('7'), me.EN)

    def test_kana_is_not_han(self):
        self.assertEqual(me.script_of('\u3042'), me.EN)

    @unittest.skipUnless(HAVE_OPENCC, 'opencc is not installed')
    def test_optional_s2twp_makes_simplified_match_traditional(self):
        self.assertEqual(me.mer_tokens('软件', convert=me.to_traditional),
                         me.mer_tokens('軟體'))
        self.assertNotEqual(me.mer_tokens('软件'), me.mer_tokens('軟體'))


class SpacesBeforeTheConversion(unittest.TestCase):
    """A reference written with a space between the characters (NTUML2021) must be converted as the
    unspaced output is: OpenCC finds no word in spaced characters."""

    def test_only_space_between_two_han_characters_goes(self):
        # MUTATION: join any two characters -> 'git hub' and '用 GPU' lose their spaces
        for text, joined in (('這 個 參 數', '這個參數'), ('參  數', '參數'),
                             ('參\u3000數', '參數'), ('參\t數', '參數'), ('參\r\n數', '參數'),
                             ('參\u00a0數', '參數'), ('\U00020000 數', '\U00020000數'),
                             ('用 GPU 跑', '用 GPU 跑'), ('git hub', 'git hub'), ('第 3 輪', '第 3 輪'),
                             ('好 ， 對', '好 ， 對'), (' 參 數 ', ' 參數 '), ('', ''), (None, '')):
            with self.subTest(text=text):
                self.assertEqual(me.join_han(text), joined)

    def test_the_conversion_gets_the_joined_text(self):
        # MUTATION: convert(text) without join_han in mer_tokens
        seen = []
        me.mer_tokens('這 個 model 的 參 數', lambda t: seen.append(t) or t)
        self.assertEqual(seen, ['這個 model 的參數'])

    def test_without_a_conversion_the_units_do_not_change(self):
        for text in ('這 個 model 的 參 數 3.5 倍', '用 git hub', '好 ， 對'):
            self.assertEqual(me.mer_tokens(text), me.mer_tokens(text, lambda t: t))

    @unittest.skipUnless(HAVE_OPENCC, 'opencc is not installed')
    def test_a_spaced_reference_and_the_same_words_unspaced_give_no_error(self):
        for ref, hyp in (('這 個 model 的 參 數', '這個model的參數'), ('發 布 的 類 型', '發布的類型')):
            self.assertEqual(me.score_pair(ref, hyp, convert=me.to_traditional)['mer']['errors'], 0, ref)
            self.assertEqual(me.to_traditional(ref).replace(' ', ''), me.to_traditional(hyp).replace(' ', ''))
        # the control: the instrument still sees a wrong word
        self.assertEqual(me.score_pair('參 數', '參考', convert=me.to_traditional)['mer']['errors'], 2)

    @unittest.skipUnless(HAVE_OPENCC, 'opencc is not installed')
    def test_a_term_is_found_in_a_spaced_reference(self):
        patterns = me.term_patterns(['參數'], me.to_traditional)
        terms = me.score_pair('調 參 數', '調參數', patterns, me.to_traditional)['terms']['terms']
        self.assertEqual([(t['ref'], t['hit']) for t in terms.values()], [(1, 1)])


class Alignment(unittest.TestCase):
    def test_total_errors_are_the_edit_distance(self):
        # MUTATION: count a substitution twice in breakdown() ('sub' += 2)
        cases = [('我用glab開了MR', '我用git lab開了'), ('今天天氣很好', '今天天器好'),
                 ('a b c d', 'a x c'), ('', 'ab cd'), ('只有中文', ''), ('same text', 'same text')]
        for ref, hyp in cases:
            r, h = me.mer_tokens(ref), me.mer_tokens(hyp)
            self.assertEqual(me.breakdown(r, h)['errors'], lev(r, h), (ref, hyp))

    def test_the_scripts_add_up_to_the_total(self):
        r, h = me.mer_tokens('我用glab開了MR今天'), me.mer_tokens('我用git lab開MR了了')
        b = me.breakdown(r, h)
        self.assertEqual(sum(me.script_errors(b, s) for s in me.SCRIPTS), b['errors'])
        self.assertEqual(b['zh']['ref'] + b['en']['ref'], b['ref'])

    def test_substitution_deletion_insertion_land_on_the_right_script(self):
        # ref 我 用 glab 開 ; hyp 我 用 git lab 開 : glab -> git (en sub) + lab (en insertion)
        b = me.breakdown(me.mer_tokens('我用glab開'), me.mer_tokens('我用git lab開'))
        self.assertEqual((b['en']['sub'], b['en']['ins'], b['en']['del']), (1, 1, 0))
        self.assertEqual(me.script_errors(b, me.ZH), 0)
        # a dropped Chinese character is a Chinese deletion, an inserted English word an English insertion
        b = me.breakdown(me.mer_tokens('我用開'), me.mer_tokens('我開'))
        self.assertEqual((b['zh']['del'], b['en']['del']), (1, 0))
        b = me.breakdown(me.mer_tokens('你好'), me.mer_tokens('你好 ok'))
        self.assertEqual((b['en']['ins'], b['zh']['ins']), (1, 0))

    def test_insertion_belongs_to_the_inserted_unit_not_the_neighbour(self):
        # MUTATION: attribute every insertion to the Chinese script
        b = me.breakdown(me.mer_tokens('你好'), me.mer_tokens('你 hello 好'))
        self.assertEqual(b['en']['ins'], 1)
        self.assertEqual(b['zh']['ins'], 0)

    def test_cross_script_substitution_is_counted_and_charged_to_the_reference(self):
        b = me.breakdown(['我', 'glab'], ['我', '是'])
        self.assertEqual(b['en']['sub'], 1)
        self.assertEqual(b['en']['cross'], 1)
        self.assertEqual(b['zh']['sub'], 0)

    def test_a_mer_error_costs_a_word_but_a_cer_error_costs_each_letter(self):
        # the reason for the metric: a misheard ten-letter term
        ref, hyp = '我用 kubernetes', '我用 kubernates'
        self.assertEqual(me.breakdown(me.mer_tokens(ref), me.mer_tokens(hyp))['errors'], 1)
        self.assertEqual(me.char_breakdown(metrics.normalise(ref), metrics.normalise(hyp))['errors'], 1)
        ref, hyp = '我用 kubernetes', '我用 coop'
        self.assertEqual(me.breakdown(me.mer_tokens(ref), me.mer_tokens(hyp))['errors'], 1)
        self.assertEqual(me.char_breakdown(metrics.normalise(ref), metrics.normalise(hyp))['errors'],
                         metrics.cer(ref, hyp)[0])
        self.assertGreater(metrics.cer(ref, hyp)[0], 5)

    def test_char_breakdown_equals_the_scorers_cer_numerator(self):
        # MUTATION: char_breakdown aligns list(hyp_key)[::-1]
        for ref, hyp in [('我用 glab 開了 MR。', '我用git lab開MR'), ('今天天氣很好', '今天天器好吧')]:
            r, h = metrics.normalise(ref), metrics.normalise(hyp)
            self.assertEqual(me.char_breakdown(r, h)['errors'], metrics.cer(ref, hyp)[0])
            self.assertEqual(me.char_breakdown(r, h)['ref'], metrics.cer(ref, hyp)[1])

    def test_char_breakdown_per_script_splits_han_from_letters(self):
        b = me.char_breakdown('我用glab', '我開glxb')
        self.assertEqual(b['zh']['sub'], 1)
        self.assertEqual(b['en']['sub'], 1)

    def test_merge_adds_every_field(self):
        a = me.breakdown(['a'], ['b'])
        total = me.merge(me.merge(None, a), a)
        self.assertEqual(total['errors'], 2)
        self.assertEqual(total['en']['sub'], 2)
        self.assertEqual(total['ref'], 2)

    def test_rate_without_reference_is_none(self):
        self.assertIsNone(me.rate(3, 0))
        self.assertEqual(me.rate(1, 4), 0.25)


class Terms(unittest.TestCase):
    PATTERNS = me.term_patterns(['glab', 'merge request', '切片'])

    def counts(self, ref, hyp, patterns=None):
        r, h = me.mer_tokens(ref), me.mer_tokens(hyp)
        return me.term_counts(r, h, patterns or self.PATTERNS)

    def test_exact_match_at_the_aligned_place_is_a_hit(self):
        c = self.counts('我用 glab 開 merge request', '我用 glab 開 merge request')
        self.assertEqual(c['terms']['glab'], {'ref': 1, 'hyp': 1, 'hit': 1})
        self.assertEqual(c['terms']['merge request'], {'ref': 1, 'hyp': 1, 'hit': 1})
        self.assertEqual(c['term_errors'], 0)

    def test_the_term_in_the_wrong_place_is_not_a_hit(self):
        # glab is in the hypothesis, but aligned to a different reference word: no hit, and it is
        # a hypothesis occurrence that no reference occurrence explains (a precision loss)
        c = self.counts('glab 好', '好 glab')
        t = c['terms']['glab']
        self.assertEqual((t['ref'], t['hyp']), (1, 1))
        self.assertEqual(t['hit'], 0)

    def test_misspelt_term_is_a_miss_and_its_units_are_term_errors(self):
        # MUTATION: count term_errors over matched instead of wrong units
        c = self.counts('我用 glab 開', '我用 git 開')
        self.assertEqual(c['terms']['glab']['hit'], 0)
        self.assertEqual(c['term_errors'], 1)
        self.assertEqual(c['errors'], 1)

    def test_a_word_inserted_inside_a_term_breaks_it(self):
        # MUTATION: drop the consecutive-hypothesis-units check in term_counts
        c = self.counts('開 merge request', '開 merge big request')
        self.assertEqual(c['terms']['merge request']['hit'], 0)
        self.assertEqual(c['terms']['merge request']['hyp'], 0)

    def test_a_chinese_term_is_matched_unit_by_unit(self):
        self.assertEqual(self.counts('把切片留下', '把切片留下')['terms']['切片']['hit'], 1)
        self.assertEqual(self.counts('把切片留下', '把切偏留下')['terms']['切片']['hit'], 0)

    def test_occurrences_do_not_overlap_and_are_all_counted(self):
        c = self.counts('glab glab 好', 'glab 好')
        self.assertEqual(c['terms']['glab'], {'ref': 2, 'hyp': 1, 'hit': 1})

    def test_unit_covered_by_two_terms_is_counted_once_for_the_share(self):
        pats = me.term_patterns(['merge request', 'request'])
        c = self.counts('merge request', 'merge', pats)
        self.assertEqual(c['term_units'], 2)
        self.assertEqual(c['term_errors'], 1)

    def test_insertions_are_nobodys_term_error(self):
        c = self.counts('好 glab', '好 glab 嗎')
        self.assertEqual(c['errors'], 1)
        self.assertEqual(c['term_errors'], 0)

    def test_summary_recall_precision_and_shares(self):
        pairs = [('我用 glab 開', '我用 glab 開'), ('我用 glab 開', '我用 git 開'),
                 ('今天 glab 天氣', '今天 glab 天器 glab')]
        res = me.score_many(pairs, terms=['glab'])
        t = res['terms']
        g = t['terms']['glab']
        self.assertEqual((g['ref'], g['hyp'], g['hit']), (3, 3, 2))
        self.assertAlmostEqual(g['recall'], 2 / 3)
        self.assertAlmostEqual(g['precision'], 2 / 3)
        # errors: 1 (git) + 1 (天器) + 1 (inserted glab) = 3; on term units: only git
        self.assertEqual(res['mer']['errors'], 3)
        self.assertAlmostEqual(t['error_share'], 1 / 3)
        self.assertAlmostEqual(t['unit_share'], 3 / res['mer']['ref'])

    def test_precision_and_recall_are_none_without_denominator(self):
        res = me.score_many([('你好', '你好')], terms=['glab'])
        self.assertEqual(res['terms']['terms'], {})
        res = me.score_many([('glab', '')], terms=['glab'])
        self.assertIsNone(res['terms']['terms']['glab']['precision'])
        self.assertEqual(res['terms']['terms']['glab']['recall'], 0.0)

    def test_error_share_is_none_without_errors(self):
        res = me.score_many([('我用 glab', '我用 glab')], terms=['glab'])
        self.assertIsNone(res['terms']['error_share'])

    def test_term_with_no_units_is_dropped(self):
        self.assertEqual(me.term_patterns(['。。', '', 'glab']), {'glab': ('glab',)})

    def test_term_spelt_twice_keeps_one_pattern(self):
        self.assertEqual(list(me.term_patterns(['GitLab', 'gitlab'])), ['GitLab'])

    def test_terms_from_references_takes_latin_words_only(self):
        self.assertEqual(me.terms_from_references(['我用 Git 和 a 開 MR', '再 git 一次 2024']),
                         ['2024', 'git', 'mr'])

    def test_load_terms_reads_hotwords_and_extra_files_without_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, 'c.yaml')
            with open(cfg, 'w', encoding='utf-8') as f:
                f.write('model_options:\n  common:\n    hotwords: [glab, Kafka]\n')
            cfg2 = os.path.join(d, 'c2.yaml')
            with open(cfg2, 'w', encoding='utf-8') as f:
                f.write('model_options:\n  common:\n    hotwords: "tmux，kafka"\n')
            extra = os.path.join(d, 't.txt')
            with open(extra, 'w', encoding='utf-8') as f:
                f.write('# comment\nGLAB\n\nmerge request\n')
            got = me.load_terms([cfg, cfg2, os.path.join(d, 'missing.yaml')],
                                [extra, os.path.join(d, 'missing.txt')])
        self.assertEqual(got, ['glab', 'Kafka', 'tmux', 'merge request'])

    def test_shipped_templates_load(self):
        # the templates ship an empty hotwords list (the vocabulary is each user's own), so the
        # loader returns nothing for them and the packaged key-term list supplies the terms
        cfgs = [os.path.join(REPO, 'config.zh-TW.yaml'), os.path.join(REPO, 'config.zh-TW.windows.yaml')]
        self.assertTrue(all(os.path.isfile(c) for c in cfgs))
        terms = os.path.join(REPO, 'src', 'whisperwriter', 'evalset', 'terms.txt')
        got = me.load_terms(cfgs, [terms])
        self.assertIn('merge request', got)
        self.assertGreater(len(got), 10)


class Bootstrap(unittest.TestCase):
    RUN = [(1, 10), (0, 10), (2, 10), (1, 10), (0, 10)]
    BASE = [(2, 10), (1, 10), (2, 10), (3, 10), (1, 10)]

    def test_difference_and_counts(self):
        r = me.paired_bootstrap(self.RUN, self.BASE, boot=2000)
        self.assertAlmostEqual(r['rate'], 8.0)
        self.assertAlmostEqual(r['base_rate'], 18.0)
        self.assertAlmostEqual(r['diff'], -10.0)
        self.assertEqual(r['differing'], 4)
        self.assertLess(r['lo'], r['diff'])
        self.assertGreater(r['hi'], r['diff'])

    def test_interval_excludes_zero_for_a_clear_gain_and_includes_it_for_noise(self):
        clear = me.paired_bootstrap([(0, 10)] * 40, [(3, 10)] * 40, boot=1000)
        self.assertLess(clear['hi'], 0)
        noise = me.paired_bootstrap([(1, 10), (2, 10)] * 20, [(2, 10), (1, 10)] * 20, boot=1000)
        self.assertLess(noise['lo'], 0)
        self.assertGreater(noise['hi'], 0)

    def test_pairing_is_by_clip_not_by_pool(self):
        # MUTATION: draw a separate index matrix for the base run
        # identical per-clip counts but shifted by one clip each: the PAIRED difference of
        # clip c against clip c is a constant -1, so the interval is a point
        run = [(i % 3, 10) for i in range(30)]
        base = [(i % 3 + 1, 10) for i in range(30)]
        r = me.paired_bootstrap(run, base, boot=500)
        self.assertAlmostEqual(r['lo'], -10.0)
        self.assertAlmostEqual(r['hi'], -10.0)

    def test_same_seed_same_interval(self):
        a = me.paired_bootstrap(self.RUN, self.BASE, boot=500, seed=3)
        b = me.paired_bootstrap(self.RUN, self.BASE, boot=500, seed=3)
        self.assertEqual(a, b)

    def test_mismatched_inputs_are_refused(self):
        with self.assertRaises(ValueError):
            me.paired_bootstrap([(1, 10)], [(1, 10), (2, 10)])
        with self.assertRaises(ValueError):
            me.paired_bootstrap([(1, 10)], [(1, 9)])
        with self.assertRaises(ValueError):
            me.paired_bootstrap([(0, 0)], [(0, 0)])

    def test_rate_interval_brackets_the_rate(self):
        lo, hi = me.rate_interval([(1, 10), (3, 10), (2, 10), (0, 10)] * 10, boot=1000)
        self.assertLess(lo, 15.0)
        self.assertGreater(hi, 15.0)


class ExistingCerIsUntouched(unittest.TestCase):
    """The numbers of metrics.cer, which every model card quotes, do not move."""

    def test_cer_values(self):
        self.assertEqual(metrics.cer('我用 glab 開了 MR。', '我用glab開了MR'), (0, 10))
        self.assertEqual(metrics.cer('開snippet', '開snipe'), (2, 8))
        self.assertEqual(metrics.cer('。 ', 'ab c'), (3, 0))


class Report(unittest.TestCase):
    PAIRS = [('我用 glab 開了 merge request。', '我用 git lab 開了 merge request'),
             ('今天天氣很好', '今天天器很好'), ('把切片留下', '把切片留下')]

    def test_cer_side_is_the_scorers_numerator_and_denominator(self):
        rep = me.report(self.PAIRS, metrics.normalise)
        self.assertEqual(rep['cer']['errors'], sum(metrics.cer(r, h)[0] for r, h in self.PAIRS))
        self.assertEqual(rep['cer']['ref'], sum(metrics.cer(r, h)[1] for r, h in self.PAIRS))

    def test_scripts_add_up_on_both_sides(self):
        rep = me.report(self.PAIRS, metrics.normalise)
        for side in ('mer', 'cer'):
            self.assertEqual(rep[side]['zh']['errors'] + rep[side]['en']['errors'], rep[side]['errors'])
            self.assertAlmostEqual(rep[side]['zh']['share'] + rep[side]['en']['share'], 1.0)

    def test_involved_counts_a_chinese_unit_replaced_by_an_english_word(self):
        # ref 我 好 / hyp ok 好: the Chinese 我 became an English word. By reference script it is
        # a Chinese error; it still touches English, so 'involved' counts it
        rep = me.report([('我好', 'ok 好')], metrics.normalise)
        self.assertEqual(rep['mer']['zh']['errors'], 1)
        self.assertEqual(rep['mer']['en']['errors'], 0)
        self.assertEqual(rep['mer']['involved_en']['errors'], 1)

    def test_describe_prints_numbers_only(self):
        rep = me.report(self.PAIRS, metrics.normalise, ['glab', '切片'])
        text = '\n'.join(me.describe(rep, rep, boot=200))
        self.assertIn('MER ', text)
        self.assertIn('MER minus base +0.00', text)
        self.assertIn('terms: 2 present', text)
        self.assertNotIn('glab', text)
        self.assertNotIn('我', text)

    def test_empty_run_has_no_rates(self):
        rep = me.report([], metrics.normalise)
        self.assertIsNone(rep['mer']['rate'])
        self.assertEqual(rep['mer']['errors'], 0)

    def test_pct(self):
        self.assertEqual(me.pct(0.0525), '5.25%')
        self.assertEqual(me.pct(None), 'n/a')


class MerReportTool(unittest.TestCase):
    """tools/mer_report.py: subsets and filler handling are the eval-set scorer's."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('mer_report', os.path.join(REPO, 'tools', 'mer_report.py'))
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)

    RECORDS = [{'id': 'a', 'kind': 'free', 'ref': '嗯我用glab'}, {'id': 'b', 'kind': 'read', 'ref': '好'},
               {'id': 'c', 'kind': 'free', 'ref': '壞', 'draft': 'x'}]

    def test_subsets(self):
        t = self.tool
        self.assertEqual(t.subset_ids(self.RECORDS, 'all'), ['a', 'b', 'c'])
        self.assertEqual(t.subset_ids(self.RECORDS, 'read'), ['b'])
        self.assertEqual(t.subset_ids(self.RECORDS, 'free'), ['a', 'c'])
        blind, assisted = t.subset_ids(self.RECORDS, 'blind'), t.subset_ids(self.RECORDS, 'assisted')
        self.assertEqual(sorted(blind + assisted), ['a', 'b', 'c'])
        self.assertEqual(set(blind) & set(assisted), set())

    def _run_main(self, *extra):
        """Run the tool on a synthetic eval set; returns its stdout."""
        import contextlib
        import io
        import json
        from whisperwriter.evalset import store
        with tempfile.TemporaryDirectory() as root:
            d = store.ensure_dir(root)
            recs = [dict(id='free-001', kind='free', wav='free-001.wav', source_wav='a.wav', duration=3.0,
                         ref='ZQXJmarker 我用 frobnicate 開', script_line=None, created='t'),
                    dict(id='free-002', kind='free', wav='free-002.wav', source_wav='b.wav', duration=3.0,
                         ref='今天 frobnicate', script_line=None, created='t')]
            with open(os.path.join(d, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
                for r in recs:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
            run = os.path.join(root, 'run.jsonl')
            with open(run, 'w', encoding='utf-8') as f:
                for cid, hyp in (('free-001', 'ZQXJmarker 我用 frob 開'), ('free-002', '今天 frobnicate')):
                    f.write(json.dumps({'id': cid, 'hyp': hyp}, ensure_ascii=False) + '\n')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.tool.main(['--recordings-dir', root, '--base', run, run, *extra])
        return out.getvalue()

    def test_terms_from_references_give_term_numbers_and_print_no_word(self):
        out = self._run_main('--terms-from-refs')
        self.assertIn('terms: 2 present', out)
        self.assertIn('aligned recall 66.67% (2/3)', out)
        self.assertNotIn('ZQXJmarker', out)
        self.assertNotIn('frobnicate', out)

    def test_terms_from_references_cannot_print_per_term(self):
        # MUTATION: drop the ap.error guard in tools/mer_report.py
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self._run_main('--terms-from-refs', '--per-term')

    def test_fillers_are_removed_from_both_sides_and_missing_hypotheses_skipped(self):
        pairs = self.tool.pairs_of(self.RECORDS, {'a': '呃我用glab', 'b': '好'}, ['a', 'b', 'c'])
        self.assertEqual(pairs, [('我用glab', '我用glab'), ('好', '好')])


TOOLS = os.path.join(REPO, 'tools')
HAVE_ORT = importlib.util.find_spec('onnxruntime') is not None


def run_tool(script, *args):
    proc = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, *script)] + list(args),
                          capture_output=True, text=True, cwd=tempfile.gettempdir())
    assert proc.returncode == 0, proc.stderr[-600:]
    return proc.stdout


class ScorerOptions(unittest.TestCase):
    """--mer adds lines and never changes the CER the scorers print."""

    def setUp(self):
        import json
        self.json = json
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = self.dir.name
        self.clips = os.path.join(d, 'clips.jsonl')
        with open(self.clips, 'w', encoding='utf-8') as f:
            for name, text in (('wav/a.wav', '我用 glab 開了'), ('wav/b.wav', '今天天氣很好')):
                f.write(json.dumps({'audio': name, 'text': text}, ensure_ascii=False) + '\n')
        self.base = os.path.join(d, 'base.jsonl')
        self.run = os.path.join(d, 'run.jsonl')
        for path, hyps in ((self.base, ('我用 glab 開了', '今天天氣很好')), (self.run, ('我用 git lab 開了', '今天天器很好'))):
            with open(path, 'w', encoding='utf-8') as f:
                for name, hyp in zip(('wav/a.wav', 'wav/b.wav'), hyps):
                    f.write(json.dumps({'clip': name, 'text': hyp}, ensure_ascii=False) + '\n')

    @unittest.skipUnless(HAVE_ORT, 'tools/streaming-c imports onnxruntime')
    def test_streaming_c_score_keeps_its_cer_line(self):
        plain = run_tool(('streaming-c', 'onnx', 'score.py'), '--clips', self.clips, '--base', self.base, self.run)
        mer = run_tool(('streaming-c', 'onnx', 'score.py'), '--clips', self.clips, '--base', self.base, self.run, '--mer')
        self.assertTrue(mer.startswith(plain.splitlines()[0]))
        self.assertEqual([l for l in mer.splitlines() if not l.startswith('  ')], plain.splitlines())
        self.assertIn('  MER ', mer)
        self.assertIn('MER minus base', mer)

    @unittest.skipUnless(HAVE_ORT, 'tools/streaming-c imports onnxruntime')
    def test_r6_engines_cer_keeps_its_line(self):
        plain = run_tool(('streaming-c', 'onnx', 'r6_engines.py'), 'cer', '--clips', self.clips, self.run)
        mer = run_tool(('streaming-c', 'onnx', 'r6_engines.py'), 'cer', '--clips', self.clips, '--mer', self.run)
        self.assertEqual([l for l in mer.splitlines() if not l.startswith('  ')], plain.splitlines())
        self.assertIn('CER by script', mer)

    def test_streaming_d_score_keeps_its_fields(self):
        rows = []
        for clip, ref, final in (('a', '我用 glab 開了', '我用 git lab 開了'), ('b', '今天天氣很好', '今天天氣很好')):
            rows.append({'clip': clip, 'k': 0, 'last': True, 'final': final, 'prov': '', 'ref': ref,
                         'spans': [[0.0, 1.0, ref]], 't_audio': 1.0, 'sec': 0.1, 'parts': {}})
        path = os.path.join(self.dir.name, 'ctc.jsonl')
        with open(path, 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(self.json.dumps(r, ensure_ascii=False) + '\n')
        plain = self.json.loads(run_tool(('streaming-d', 'score_ctc.py'), path))
        mer = self.json.loads(run_tool(('streaming-d', 'score_ctc.py'), path, '--mer'))
        self.assertEqual({k: v for k, v in mer.items() if k not in ('mer', 'cer_by_script', 'terms')}, plain)
        self.assertEqual(mer['mer']['units'], 11)
        self.assertGreater(mer['mer']['en']['errors'], 0)


class MutationsAreCaught(unittest.TestCase):
    """Re-apply each mutation named above to a copy of the module and run its guard test."""

    MUTATIONS = [
        ('Tokenise.test_case_is_folded', "unicodedata.normalize('NFKC', text or '').lower()",
         "unicodedata.normalize('NFKC', text or '')"),
        ('Tokenise.test_apostrophe_joins_letters',
         "(ch in _APOSTROPHES and text[i + 1].isalpha() and word[-1].isalpha())",
         "(False)"),
        ('Tokenise.test_decimal_point_and_thousands_comma_stay_in_the_number',
         "or (ch in _DIGIT_JOINERS and text[i + 1].isdigit() and word[-1].isdigit())",
         "or False"),
        ('Tokenise.test_a_stray_combining_mark_is_not_a_unit',
         "(cat[0] == 'M' and in_word)", "(cat[0] == 'M')"),
        ('SpacesBeforeTheConversion.test_only_space_between_two_han_characters_goes',
         "rf'(?<={_HAN})\\s+(?={_HAN})'", "r'(?<=\\S)\\s+(?=\\S)'"),
        ('SpacesBeforeTheConversion.test_the_conversion_gets_the_joined_text',
         "text = convert(join_han(text))", "text = convert(text or '')"),
        ('Alignment.test_total_errors_are_the_edit_distance',
         "s['sub'] += 1\n", "s['sub'] += 2\n"),
        ('Alignment.test_insertion_belongs_to_the_inserted_unit_not_the_neighbour',
         "by[script_of(hyp[j])]['ins'] += 1", "by[ZH]['ins'] += 1"),
        ('Alignment.test_char_breakdown_equals_the_scorers_cer_numerator',
         "return breakdown(list(ref_key), list(hyp_key))",
         "return breakdown(list(ref_key), list(hyp_key)[::-1])"),
        ('Terms.test_a_word_inserted_inside_a_term_breaks_it',
         "matched_to[a] + 1 == matched_to[b] for a, b in zip(idx, idx[1:])",
         "True for a, b in zip(idx, idx[1:])"),
        ('Terms.test_misspelt_term_is_a_miss_and_its_units_are_term_errors',
         "'term_errors': len(covered & wrong)", "'term_errors': len(covered - wrong)"),
        ('Bootstrap.test_pairing_is_by_clip_not_by_pool',
         "diff = (e[idx].sum(1) - eb[idx].sum(1))",
         "diff = (e[idx].sum(1) - eb[np.random.default_rng(99).integers(0, len(e), (boot, len(e)))].sum(1))"),
    ]

    def test_every_mutation_fails_its_guard(self):
        with open(MODULE, encoding='utf-8') as f:
            source = f.read()
        for guard, old, new in self.MUTATIONS:
            self.assertEqual(source.count(old), 1, f'{guard}: mutation target not found exactly once')
        for guard, old, new in self.MUTATIONS:
            with tempfile.TemporaryDirectory() as d:
                mutated = os.path.join(d, 'mixed_errors.py')
                with open(mutated, 'w', encoding='utf-8') as out:
                    out.write(source.replace(old, new))
                # the mutated file is registered under the module's real name BEFORE the test module
                # imports it, so the guard runs against the mutation and not the installed copy
                runner = (
                    'import importlib.util, sys, unittest\n'
                    f'sys.path.insert(0, {os.path.join(REPO, "src")!r})\n'
                    f'sys.path.insert(0, {os.path.join(REPO, "tests")!r})\n'
                    'name = "whisperwriter.evalset.mixed_errors"\n'
                    f'spec = importlib.util.spec_from_file_location(name, {mutated!r})\n'
                    'mod = importlib.util.module_from_spec(spec)\n'
                    'sys.modules[name] = mod\n'
                    'spec.loader.exec_module(mod)\n'
                    'import test_mixed_errors as t\n'
                    f'assert t.me.__file__ == {mutated!r}, t.me.__file__\n'
                    f'suite = unittest.defaultTestLoader.loadTestsFromName({guard!r}, t)\n'
                    'res = unittest.TextTestRunner(verbosity=0, stream=open("/dev/null", "w")).run(suite)\n'
                    'sys.exit(0 if res.wasSuccessful() else 1)\n')
                proc = subprocess.run([sys.executable, '-c', runner], capture_output=True, text=True,
                                      env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
                self.assertEqual(proc.returncode, 1, f'{guard} still passes with the mutation:\n{old}\n'
                                 f'{proc.stderr[-400:]}')


if __name__ == '__main__':
    unittest.main()
