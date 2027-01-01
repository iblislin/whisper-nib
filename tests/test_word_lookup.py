# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#568: the words of the person's own list, looked up by their sound (whispernib.word_lookup), with the
dictionary that comes with the program.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_word_lookup
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib.own_terms import fit_of  # noqa: E402
from whispernib.postprocess import content_steps  # noqa: E402
from whispernib.word_lookup import LIMIT, Exchange, Lookup, carry, char_map, put_back  # noqa: E402


def setUpModule():
    global LEXICON
    LEXICON = hc.open_lexicon(hc.shipped_lexicon_path())
    unittest.addModuleCleanup(LEXICON.close)


def unsure(text, p=0.1):
    return [(0, len(text), p)]


def by_character(text, stretches):
    """One probability for each character from (start, end, p) of tokens: the lowest that touches it."""
    out = [None] * len(text)
    for start, end, p in stretches:
        for at in range(start, min(end, len(text))):
            if p is not None and (out[at] is None or p < out[at]):
                out[at] = p
    return out


def look(text, words, stretches=None, **more):
    probabilities = by_character(text, unsure(text) if stretches is None else stretches)
    return Lookup(words, LEXICON).apply(text, probabilities, **more)


def new_text(text, words, stretches=None, **more):
    return look(text, words, stretches, **more)[0]


class Sound(unittest.TestCase):
    def test_a_place_with_the_same_sound_and_tone_is_exchanged(self):
        self.assertEqual(look('大家都很公式', ['攻勢']),
                         ('大家都很攻勢', [Exchange(4, '公式', '攻勢', 0.1, (4, 5))]))

    def test_the_accent_mergers_count(self):
        self.assertEqual(new_text('我需要支援', ['資源']), '我需要資源')

    def test_another_tone_does_not(self):
        """The reason the module has its own rule: fit_of finds this pair, the measured rule does not."""
        self.assertIsNotNone(fit_of(LEXICON, '支援', '資願'))
        self.assertEqual(look('我需要支援', ['資願']), ('我需要支援', []))
        self.assertEqual(new_text('我需要資願', ['資源']), '我需要資願')

    def test_a_character_is_read_from_the_words_around_it(self):
        self.assertEqual(new_text('他很行', ['很型']), '他很型')
        self.assertEqual(new_text('他們在銀行', ['銀型']), '他們在銀行')    # there 行 is hang, not xing

    def test_a_listed_word_of_one_character_takes_no_part(self):
        self.assertEqual(new_text('他很行', ['型']), '他很行')
        self.assertEqual(new_text('他很行', ['型。']), '他很行')      # one character, whatever stands beside it
        self.assertEqual(new_text('他很行', ['型', '很型']), '他很型')

    def test_another_number_of_syllables_is_no_place(self):
        self.assertEqual(new_text('支', ['資源']), '支')


class Probability(unittest.TestCase):
    TEXT = '我需要支援。'

    def run_with(self, stretches, **more):
        return new_text(self.TEXT, ['資源'], stretches, **more) != self.TEXT

    def test_at_most_the_limit(self):
        self.assertEqual(LIMIT, 0.5)
        self.assertTrue(self.run_with([(3, 5, 0.5)]))
        self.assertFalse(self.run_with([(3, 5, 0.51)]))
        self.assertTrue(self.run_with([(3, 5, 0.51)], limit=0.7))

    def test_none_is_known_is_no_exchange(self):
        self.assertFalse(self.run_with([]))
        self.assertFalse(self.run_with([(0, 6, None)]))

    def test_the_lowest_of_those_that_touch_the_place(self):
        found = look(self.TEXT, ['資源'], [(0, 4, 0.9), (4, 5, 0.2), (3, 4, None)])[1]
        self.assertEqual([e.probability for e in found], [0.2])

    def test_every_character_of_the_place_has_one(self):
        self.assertFalse(self.run_with([(3, 4, 0.1)]))
        self.assertFalse(self.run_with([(2, 4, 0.1)]))
        self.assertTrue(self.run_with([(2, 4, 0.1), (4, 5, 0.9)]))

    def test_one_that_does_not_touch_it_says_nothing(self):
        self.assertFalse(self.run_with([(0, 3, 0.01), (3, 5, 0.9), (5, 6, 0.01)]))

    def test_the_punctuation_inside_needs_none_and_says_nothing(self):
        self.assertEqual(new_text('支，援', ['資源'], [(1, 2, 0.01)]), '支，援')
        self.assertEqual(new_text('支，援', ['資源'], [(0, 1, 0.1), (2, 3, 0.9)]), '資，源')

    def test_one_for_each_character(self):
        with self.assertRaises(ValueError):
            Lookup(['資源'], LEXICON).apply('支援', [0.1])


class Carried(unittest.TestCase):
    """The probabilities of the recogniser's text carried to the text after the content steps."""

    def test_the_map_of_characters(self):
        self.assertEqual(char_map('ab', 'ab'), [(0, 1), (1, 2)])
        self.assertEqual(char_map('axc', 'ayc'), [(0, 1), (1, 2), (2, 3)])          # one for one
        self.assertEqual(char_map('a十三b', 'a13b'), [(0, 1), (1, 2), (2, 3), (3, 4)])
        self.assertEqual(char_map('a二十五b', 'a25b')[1:3], [(1, 4), (1, 4)])        # another length
        self.assertEqual(char_map('ab', 'a b'), [(0, 1), (1, 1), (1, 2)])           # put in
        self.assertEqual(char_map('abc', 'ac'), [(0, 1), (2, 3)])                   # taken out
        self.assertEqual(char_map('', 'a'), [(0, 0)])
        self.assertEqual(char_map('a', ''), [])

    def test_the_same_text(self):
        self.assertEqual(carry('支援', [0.1, None], '支援'), [0.1, None])

    def test_simplified_characters_and_marks_of_full_width(self):
        self.assertEqual(carry('支援,台湾', [0.5, 0.4, 0.3, 0.2, 0.1], '支援，臺灣'),
                         [0.5, 0.4, 0.3, 0.2, 0.1])

    def test_what_was_put_in_has_none_and_the_rest_keeps_theirs(self):
        self.assertEqual(carry('用api', [0.8, 0.7, 0.6, 0.5], '用 api'), [0.8, None, 0.7, 0.6, 0.5])
        self.assertEqual(carry(' 用', [0.9, 0.8], '用'), [0.8])

    def test_a_stretch_of_another_length_has_the_lowest_of_it(self):
        self.assertEqual(carry('共二十五個', [0.9, 0.8, 0.2, 0.7, 0.6], '共25個'), [0.9, 0.2, 0.2, 0.6])

    def test_what_a_rule_wrote_has_none(self):
        raw, known = '請支持我', [0.4, 0.3, 0.2, 0.1]
        self.assertEqual(carry(raw, known, '請支援我'), known[:4])        # as a conversion would be
        self.assertEqual(carry(raw, known, '請支援我', before_rules=raw), [0.4, 0.3, None, 0.1])
        self.assertEqual(new_text('請支援我', ['資源']), '請資源我')
        self.assertEqual(Lookup(['資源'], LEXICON).apply(
            '請支援我', carry(raw, known, '請支援我', before_rules=raw))[0], '請支援我')

    def test_an_exchange_from_the_raw_text_to_the_final_one(self):
        raw = '我需要支援,谢谢'
        final = '我需要支援，謝謝'
        new, found = Lookup(['資源'], LEXICON).apply(final, carry(raw, [0.2] * len(raw), final))
        self.assertEqual((new, [e.probability for e in found]), ('我需要資源，謝謝', [0.2]))

    def steps(self, raw, **options):
        """(the text after the content steps, the one just before the rules)."""
        rules = options.pop('replacements', [])
        options = dict({'opencc_config': 's2tw', 'numerals_to_digits': True, 'fullwidth_comma': True}, **options)
        return content_steps(raw, dict(options, replacements=rules)), content_steps(raw, options)

    def test_the_content_steps_opencc_one_for_one(self):
        raw = '台湾支援'
        final, _ = self.steps(raw)
        self.assertEqual(final, '臺灣支援')
        self.assertEqual(carry(raw, [0.9, 0.8, 0.2, 0.3], final), [0.9, 0.8, 0.2, 0.3])
        self.assertEqual(Lookup(['資源'], LEXICON).apply(final, carry(raw, [0.2] * 4, final))[0], '臺灣資源')

    def test_the_content_steps_numbers(self):
        raw = '二十五个支援'
        final, _ = self.steps(raw)
        self.assertEqual(final, '25個支援')
        known = carry(raw, [0.9, 0.8, 0.7, 0.6, 0.2, 0.3], final)
        self.assertEqual(known[2:], [0.6, 0.2, 0.3])        # behind the number, which is shorter
        self.assertEqual(Lookup(['資源'], LEXICON).apply(final, known)[0], '25個資源')

    def test_the_content_steps_a_rule(self):
        raw = '請支持我'
        final, before = self.steps(raw, replacements=['支持=>支援'])
        self.assertEqual((before, final), ('請支持我', '請支援我'))
        known = carry(raw, [0.2] * 4, final, before_rules=before)
        self.assertEqual(known, [0.2, 0.2, None, 0.2])
        self.assertEqual(Lookup(['資源'], LEXICON).apply(final, known), (final, []))

    def test_a_conversion_of_another_length(self):
        self.assertEqual(carry('甲乙丙', [0.9, 0.2, 0.8], '甲丁戊丙'), [0.9, 0.2, 0.2, 0.8])

    def test_one_for_each_character_of_the_raw_text(self):
        with self.assertRaises(ValueError):
            carry('支援', [0.1], '支援')


class Guard(unittest.TestCase):
    def test_a_word_with_a_very_common_twin_takes_no_part(self):
        self.assertEqual(new_text('他是有人', ['友人']), '他是有人')
        self.assertEqual(new_text('我需要支援', ['資原']), '我需要支援')    # its twin is 資源

    def test_and_does_not_stand_against_another_word(self):
        self.assertEqual(new_text('我需要支援', ['資源', '資原']), '我需要資源')

    def test_and_blocks_nothing_where_it_stands(self):
        self.assertEqual(new_text('有人支援', ['友人', '資源']), '有人資源')


class Places(unittest.TestCase):
    def test_two_listed_words_for_one_place(self):
        self.assertEqual(new_text('這是異智', ['意志', '抑制']), '這是異智')
        self.assertEqual(new_text('這是異智', ['意志']), '這是意志')

    def test_a_listed_word_that_stands_there_is_left_alone(self):
        self.assertEqual(look('攻勢很好', ['攻勢']), ('攻勢很好', []))
        self.assertEqual(look('攻勢很好', ['攻勢', '公事']), ('攻勢很好', []))

    def test_nothing_that_overlaps_it_is_exchanged(self):
        self.assertEqual(new_text('公式介紹', ['世界']), '公世界紹')
        self.assertEqual(new_text('公式介紹', ['公式', '世界']), '公式介紹')

    def test_of_two_that_overlap_the_less_sure_one(self):
        words = ['攻勢', '世界']          # 公式 and 式介 share 式
        self.assertEqual(new_text('公式介紹', words, [(0, 4, 0.9), (0, 1, 0.4), (2, 3, 0.2)]), '公世界紹')
        self.assertEqual(new_text('公式介紹', words, [(0, 4, 0.9), (0, 1, 0.2), (2, 3, 0.4)]), '攻勢介紹')
        self.assertEqual(new_text('公式介紹', words, unsure('公式介紹')), '攻勢介紹')   # a tie: the earlier one

    def test_one_that_is_too_sure_does_not_take_the_room(self):
        self.assertEqual(new_text('公式介紹', ['攻勢', '世界'], [(0, 4, 0.9), (2, 3, 0.2)]), '公世界紹')

    def test_the_same_word_twice(self):
        self.assertEqual([e.start for e in look('支援支援', ['資源'])[1]], [0, 2])


class Text(unittest.TestCase):
    def test_punctuation_is_looked_over_and_kept(self):
        self.assertEqual(look('我需要支，援。', ['資源']),
                         ('我需要資，源。', [Exchange(3, '支援', '資源', 0.1, (3, 5))]))

    def test_a_latin_word_or_a_number_ends_a_row(self):
        self.assertEqual(new_text('支a援', ['資源']), '支a援')
        self.assertEqual(new_text('支3援', ['資源']), '支3援')
        self.assertEqual(new_text('用 API 支援 v2', ['資源']), '用 API 資源 v2')

    def test_latin_and_mixed_listed_words_take_no_part(self):
        self.assertEqual(look('我需要支援', ['API', 'T恤', '3D', '']), ('我需要支援', []))

    def test_an_empty_list(self):
        self.assertEqual(look('我需要支援', []), ('我需要支援', []))

    def test_an_empty_text_and_a_word_longer_than_the_text(self):
        self.assertEqual(look('', ['資源']), ('', []))
        self.assertEqual(look('支援', ['資源回收再利用']), ('支援', []))

    def test_characters_outside_the_bmp(self):
        self.assertEqual(look('\U00020000支援\U0001F600支援', ['資源']),
                         ('\U00020000資源\U0001F600資源',
                          [Exchange(1, '支援', '資源', 0.1, (1, 2)), Exchange(4, '支援', '資源', 0.1, (4, 5))]))

    def test_the_own_spelling_is_written(self):
        self.assertEqual(new_text('這是苔灣', ['台灣']), '這是台灣')
        self.assertEqual(look('臺灣很好', ['台灣']), ('臺灣很好', []))      # it stands there already


class PutBack(unittest.TestCase):
    TEXT = '支援，公式，支援。'

    def test_in_any_order(self):
        new, found = look(self.TEXT, ['資源', '攻勢'])
        self.assertEqual(new, '資源，攻勢，資源。')
        for order in itertools.permutations(found):
            text, left = new, found
            for done, exchange in enumerate(order, 1):
                text, left = put_back(text, left, exchange)
                self.assertEqual(len(left), len(found) - done)
                for one in left:
                    self.assertEqual(''.join(text[at] for at in one.positions), one.new)
            self.assertEqual(text, self.TEXT)

    def test_one_alone(self):
        new, found = look(self.TEXT, ['資源', '攻勢'])
        self.assertEqual(put_back(new, found, found[1]), ('資源，公式，資源。', [found[0], found[2]]))

    def test_a_text_that_has_not_the_new_word_any_more(self):
        new, found = look(self.TEXT, ['資源'])
        back, _left = put_back(new, found, found[0])
        with self.assertRaises(ValueError):
            put_back(back, found, found[0])
        with self.assertRaises(ValueError):
            put_back('', found, found[0])


if __name__ == '__main__':
    unittest.main()
