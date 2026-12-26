# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275 step 3: the Chinese words of a user's texts (whisperwriter.text_words), and what they do to the
personal dictionary.

The dictionary, the frequencies and every sentence are made up.

Run: python -m unittest tests.test_text_words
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
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import lexicon as lx  # noqa: E402
from whisperwriter import personal_dictionary as pd  # noqa: E402
from whisperwriter import text_words as tw  # noqa: E402

DAY = 86400.0
NOW = 1000 * DAY
WORDS = ('我們 問題 演算 演算法 部署 服務 新聞 小明 今天 會議 完成 把 的 王 假 我 們 問 題 部 署 算 法 說 好 了 在 看 '
         '甲 乙 丙 丁').split()
# per million of the counted text
SHARE = {'我們': 900, '今天': 300, '新聞': 200, '的': 37000, '把': 2000, '我': 4000, '好': 900,
         '了': 9000, '在': 11000, '看': 700, '說': 1500, '問題': 25, '會議': 25, '完成': 25, '服務': 25,
         '演算': 2, '演算法': 3, '部署': 8, '小明': 1, '甲': 5, '乙': 5, '丙': 5, '丁': 5}


def lexicon(frequencies=True):
    lines = [f'{w} {w} [{" ".join(["a1"] * len(w))}] /x/' for w in WORDS]
    counts = {**SHARE, '有': 1_000_000 - sum(SHARE.values())} if frequencies else None
    return lx.CompactLexicon(lx.pack(lx.Lexicon(lx.parse_cedict(lines)), {'name': 'made up'}, counts))


def said(text, days_ago=0.0):
    return pd.Text(NOW - days_ago * DAY, None, text)


def fixed(draft, text, days_ago=0.0):
    return pd.Text(NOW - days_ago * DAY, draft, text)


def build(texts, words=None, **more):
    return {e.text: e for e in pd.build(texts, now=NOW, cutter=tw.WordCutter(words or lexicon()), **more)}


class WholeWords(unittest.TestCase):
    def whole(self, text, changed, words=None):
        start = text.index(changed)
        return tw.WordCutter(words or lexicon()).whole_words(text, start, start + len(changed))

    def test_one_changed_character_becomes_its_word(self):
        self.assertEqual(self.whole('把部署好', '署'), (('部署',), None))

    def test_a_word_that_everybody_uses_is_nothing_to_remember(self):
        self.assertEqual(self.whole('我們說', '們'), ((), None))
        self.assertEqual(self.whole('今天我們說', '天我'), (('天我',), None), 'as without a cutter')

    def test_two_words_are_two_words(self):
        self.assertEqual(self.whole('把服務部署好', '服務部署'), (('服務', '部署'), None))

    def test_a_changed_word_stays_that_word_and_names_the_longer_one(self):
        self.assertEqual(self.whole('把部署好', '部署'), (('部署',), None))
        self.assertEqual(self.whole('把演算法說', '演算'), (('演算',), '演算法'))

    def test_a_character_of_no_word_beside_the_word_is_kept_in_mind(self):
        self.assertEqual(self.whole('把王小明說', '王小明'), (('小明',), '王小明'))
        self.assertEqual(self.whole('假新聞說', '假新聞'), (('假新聞',), None), '新聞 is everybody\'s')

    def test_characters_of_no_word_stay_as_they_are(self):
        self.assertEqual(self.whole('把甲乙說', '甲乙'), (('甲乙',), None))
        self.assertEqual(self.whole('把甲說', '甲'), ((), None))
        self.assertEqual(self.whole('甲乙丙丁甲', '甲乙丙丁甲'), ((), None), 'too long')


class Unusual(unittest.TestCase):
    def test_the_lower_end_of_a_count(self):
        for count, exact in ((3, 0.818), (5, 1.970), (10, 5.425), (100, 84.14)):    # from the chi-squared
            self.assertAlmostEqual(tw.fewest(count), exact, delta=0.02)
        self.assertEqual(tw.fewest(0), 0.0)

    def test_the_words_and_the_rows_of_a_text(self):
        cut = tw.WordCutter(lexicon()).cut('把部署說，王甲乙 Qt 我們')
        self.assertEqual(set(cut.words), {'部署', '我們'})
        self.assertEqual(set(cut.rows), {'王甲', '甲乙', '王甲乙'})
        self.assertEqual(cut.pieces, 7)

    def often(self, text, times=12):
        """`text` in so many texts, beside one long text about something else."""
        return [said('會議' * 5000, 40), *(said(f'{text}，{i}', 30 - i) for i in range(times))]

    def test_a_word_enters_when_it_is_far_more_frequent_than_in_the_language(self):
        texts = self.often('把部署好了') + self.often('我們今天')
        self.assertEqual(build(texts), {}, 'switched off: no number was found (UNUSUAL)')
        entries = build(texts, factor=10)
        self.assertIn('部署', entries)
        self.assertNotIn('我們', entries)
        self.assertEqual((entries['部署'].origins, entries['部署'].uses), (('text',), 12))
        self.assertNotIn('部署', build(texts, factor=100_000))
        self.assertEqual(build(texts, lexicon(False), factor=10), {}, 'unknown frequencies')

    def test_a_name_is_found_as_a_row_without_its_pieces(self):
        self.assertEqual(set(build(self.often('把，甲乙丙'), factor=10)), {'甲乙丙'})

    def test_three_texts_over_a_day_as_for_a_latin_word(self):
        self.assertNotIn('部署', build(self.often('把部署', 2), factor=1))
        self.assertIn('部署', build(self.often('把部署', 3), factor=1))
        same_day = [said(f'把部署，{i}', 0.05 * i) for i in range(9)]
        self.assertNotIn('部署', build(same_day, factor=1))


class InTheDictionary(unittest.TestCase):
    def test_a_piece_of_a_word_no_longer_enters_the_word_does(self):
        texts = [fixed('演蒜法好', '演算法好', 5), said('看演算法', 1)]
        self.assertEqual(pd.build(texts, now=NOW), (), 'today: one character is nothing')
        entry = build(texts)['演算法']
        self.assertEqual((entry.origins, entry.uses, entry.corrections), (('correction',), 2, 1))
        self.assertEqual(set(build([fixed('眼蒜法好', '演算法好', 5), said('看演算法')])), {'演算法'})

    def test_the_shorter_word_stays_when_it_also_stands_alone(self):
        texts = [fixed('眼蒜法好', '演算法好', 5), said('看演算法', 4), said('演算好了', 3)]
        self.assertEqual(set(build(texts)), {'演算'})

    def test_a_name_is_not_cut_and_a_particle_does_not_stick(self):
        name = [fixed('把忘曉名說', '把王小明說', 5), said('王小明在', 1)]
        self.assertEqual(set(build(name)), {'王小明'})
        particle = [fixed('得不屬好', '的部署好', 5), said('把部署說', 1), said('的部署', 1)]
        self.assertEqual(set(build(particle)), {'部署'})

    def test_it_must_still_be_seen_again(self):
        self.assertEqual(build([fixed('把不屬好', '把部署好')]), {})

    def test_what_the_user_decided_is_never_touched(self):
        hands = [pd.Hand('們說', 'added', ('x',), NOW), pd.Hand('部署', 'blocked', (), NOW)]
        texts = [fixed('把不屬好', '把部署好', 5), said('把部署說', 1), said('我們說')]
        for entries in (build(texts, vocabulary=['甲乙'], hands=hands),
                        build(texts, vocabulary=['甲乙'], hands=hands, factor=1)):
            self.assertTrue(entries['部署'].blocked)
            self.assertEqual((entries['們說'].origins, entries['們說'].readings), (('user',), ('x',)))
            self.assertEqual(entries['甲乙'].origins, ('settings',))

    def test_latin_words_are_as_before(self):
        texts = [fixed('用cloud寫', '用Claude寫', 3), *(said('我用Redis寫', 9 - i) for i in range(3))]
        self.assertEqual(tuple(build(texts).values()), pd.build(texts, now=NOW))


class OnlyNewTextsAreCut(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.words = lexicon()
        self.dictionary = pd.PersonalDictionary(
            os.path.join(self.root, 'hands.json'), lambda: self.root, lexicon=lambda: self.words)

    def rows(self, *texts):
        with open(os.path.join(self.root, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            for i, (draft, text) in enumerate(texts):
                f.write(json.dumps({'wav': f'{i}.wav', 'action': 'edit', 'draft': draft, 'corrected': text,
                                    'ts': '2026-12-01T00:00:00+00:00'}) + '\n')

    def entries(self):
        """(the words of the dictionary, the rows of characters that were cut for it)"""
        with mock.patch.object(tw, 'segment', side_effect=tw.segment) as segment:
            words = {e.text for e in self.dictionary.entries()}
        return words, [call.args[1] for call in segment.call_args_list]

    def test_a_text_is_cut_once(self):
        first, second = ('把不屬好', '把部署好'), ('說不屬好', '說部署好')
        self.rows(first, second)
        self.assertEqual(self.entries(), ({'部署'}, ['把部署好', '說部署好']))
        self.assertEqual(self.entries()[1], [], 'nothing changed')
        self.rows(first, second, ('看不屬', '看部署'))
        self.assertEqual(self.entries()[1], ['看部署'])
        self.rows(first)
        self.assertEqual(self.entries()[1], [])
        self.assertEqual(list(self.dictionary._cutter._known), ['把部署好'], 'a deleted text is forgotten')

    def test_the_dictionary_can_come_later_and_go_again(self):
        words, self.words = self.words, None
        self.rows(('把部數好', '把部署好'), ('說部數好', '說部署好'))
        self.assertEqual(self.entries(), (set(), []))
        self.words = words
        self.assertEqual(self.entries()[0], {'部署'})
        self.words = None
        self.assertEqual(self.entries()[0], set())

    def test_a_dictionary_without_frequencies_is_not_used(self):
        # on the public replay 我們 and 這個 came in with it, and the page suggested twice as many words
        self.rows(('把部數好', '把部署好'), ('說部數好', '說部署好'))
        self.words = lexicon(False)
        self.assertEqual(self.entries(), (set(), []))


class TheInstalledFile(unittest.TestCase):
    def test_it_is_used_when_it_is_there_and_never_made(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'lexicon.bin')
            installed = hc.InstalledLexicon(lambda: path)
            with mock.patch.object(hc, 'build', side_effect=AssertionError('made')), \
                    mock.patch.object(hc, 'ensure_cedict', side_effect=AssertionError('downloaded')):
                self.assertIsNone(installed.get())
                lx.write_lexicon(lx.pack(lx.Lexicon(lx.parse_cedict(['甲 甲 [a1] /x/'])), {}), path)
                words = installed.get()
                self.assertIn('甲', words)
                self.assertIs(installed.get(), words)
                words.close()
                with open(path, 'wb') as f:
                    f.write(b'cut off')
                with redirect_stdout(io.StringIO()) as printed:
                    self.assertIsNone(installed.get())
                    self.assertIsNone(installed.get())
                self.assertEqual(printed.getvalue().count('\n'), 1, 'said once')


if __name__ == '__main__':
    unittest.main()
