# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275: the order of the list of candidates by how common the words are (whisperwriter.word_frequency), for
a user without a language model.

The dictionary, the counts and the sentences are made up.

Run: python -m unittest tests.test_word_frequency
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import math
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import lexicon as lx  # noqa: E402
from whisperwriter.word_frequency import FrequencyRanker  # noqa: E402

LINES = """\
是 是 [shi4] /to be/
事 事 [shi4] /matter/
逝 逝 [shi4] /to pass/
故 故 [gu4] /reason/
故事 故事 [gu4 shi5] /story/
問題 问题 [wen4 ti2] /question/
文體 文体 [wen2 ti3] /style/
問 问 [wen4] /to ask/
聞 闻 [wen2] /to hear/
提 提 [ti2] /to lift/
我 我 [wo3] /I/
""".splitlines()
COUNTS = {'是': 8000, '我': 4000, '事': 1000, '故事': 500, '問題': 900, '文體': 3, '問': 700,
          '故': 200, '提': 300}


def lexicon(counts=COUNTS):
    return lx.CompactLexicon(lx.pack(lx.Lexicon(lx.parse_cedict(LINES)), {'name': 'made up'},
                                     counts=counts))


def suggest(text, start, end, ranker=FrequencyRanker):
    words = lexicon()
    return hc.CandidateEngine(lambda: words, lambda: ranker(words)).suggest(text, start, end)


class Order(unittest.TestCase):
    def test_the_common_word_is_first(self):
        self.assertEqual([s.text for s in suggest('我逝', 1, 2)], ['是', '事'])
        # a rare word (3 times) is still likelier than two characters that make none
        self.assertEqual([s.text for s in suggest('問提', 0, 2)][:2], ['問題', '文體'])
        self.assertEqual(suggest('聞提', 0, 2)[0].text, '問題')

    def test_a_word_made_with_the_neighbour_is_likelier_than_a_common_character(self):
        self.assertEqual(suggest('我故逝', 2, 3)[0].text, '事')
        # control: without the neighbour the common character wins
        self.assertEqual(suggest('我故逝', 2, 3, lambda words: FrequencyRanker(words, 0))[0].text, '是')

    def test_the_worth_is_the_share_of_the_counted_text(self):
        total = sum(COUNTS.values())
        for weight in (1.0, 0.5):
            one, two = FrequencyRanker(lexicon(), weight=weight).rank('', '', ['問題', '文體'])
            self.assertAlmostEqual(one, weight * math.log(900 / total), delta=1 / 16)
            self.assertAlmostEqual(two, weight * math.log(3 / total), delta=1 / 16)

    def test_every_score_is_finite(self):
        texts = ['', 'Qt 6', '龘', '問，題', '問Qt題', '\U00020000']
        scores = FrequencyRanker(lexicon()).rank('Qt', '龘龘', texts)
        self.assertEqual(len(scores), len(texts))
        self.assertTrue(all(map(math.isfinite, scores)))


class AClick(unittest.TestCase):
    def test_it_never_replaces_more_than_the_word(self):
        class Wide(FrequencyRanker):
            widens = True
        self.assertEqual({(s.start, s.end) for s in suggest('我問提', 1, 1)}, {(1, 2)})
        self.assertEqual({(s.start, s.end) for s in suggest('我問提', 1, 1, Wide)}, {(1, 3)}, 'control')


class WhoOrdersTheList(unittest.TestCase):
    """The app's engine without a language model."""

    def ranker(self, words, environ):
        with mock.patch.object(hc, 'load_lexicon', lambda: words), \
                mock.patch.dict(os.environ, environ), redirect_stdout(io.StringIO()):
            return hc.default_engine().ready()[1].name

    def test_the_frequencies_when_the_dictionary_has_them(self):
        self.assertEqual(self.ranker(lexicon(), {hc.LM_ENV: ''}), 'frequency')

    def test_the_sound_when_it_has_none(self):
        self.assertEqual(self.ranker(lexicon(None), {hc.LM_ENV: ''}), 'prior')
        self.assertEqual(self.ranker(lx.Lexicon(lx.parse_cedict(LINES)), {hc.LM_ENV: ''}), 'prior')
        with self.assertRaises(ValueError):
            FrequencyRanker(lexicon(None))

    def test_the_frequencies_when_the_model_cannot_be_read(self):
        with mock.patch.object(hc, 'KenLMRanker', side_effect=OSError('cut off')) as asked:
            self.assertEqual(self.ranker(lexicon(), {hc.LM_ENV: __file__}), 'frequency')
        asked.assert_called_once()


if __name__ == '__main__':
    unittest.main()
