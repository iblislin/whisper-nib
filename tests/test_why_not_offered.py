# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#543: tools/why_not_offered.py says why the candidate list does not offer a word, and how often it offers one for each
pair of sounds.

The dictionary is a handful of lines written for these tests, and every sentence is invented.

Run: python -m unittest tests.test_why_not_offered
"""
import contextlib
import io
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whispernib import close_sounds as cs  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib.lexicon import pack  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402
import why_not_offered as why  # noqa: E402

CEDICT = """\
卡 卡 [ka3] /card/
住 住 [zhu4] /to live/
出 出 [chu1] /to go out/
初 初 [chu1] /beginning/
除 除 [chu2] /to remove/
書 书 [shu1] /book/
鼠 鼠 [shu3] /mouse/
男 男 [nan2] /male/
藍 蓝 [lan2] /blue/
南 南 [nan2] /south/
球 球 [qiu2] /ball/
門 门 [men2] /door/
卡住 卡住 [ka3 zhu4] /to jam/
卡書 卡书 [ka3 shu1] /made up/
卡除 卡除 [ka3 chu2] /made up/
男球 男球 [nan2 qiu2] /made up/
南書 南书 [nan2 shu1] /made up/
"""


class Likes(hc.Ranker):
    name = 'likes'

    def __init__(self, **words):
        self.words = words

    def score(self, texts):
        return [sum(n for w, n in self.words.items() if w in t) for t in texts]


def engine(words='', likes=None, **more):
    """With the dictionary in the program's own compact form."""
    data = pack(hc.Lexicon(hc.parse_cedict((CEDICT + words).splitlines())), {'name': 'test'})
    return hc.CandidateEngine(lambda: hc.CompactLexicon(data), lambda: Likes(**(likes or {})), **more)


def many(syllables, characters):
    return ''.join(f'卡{c} 卡{c} [ka3 {syllables}] /made up/\n' for c in characters)


class EachReason(unittest.TestCase):
    def kinds(self, *words, **more):
        found = why.reasons(engine(**more), *words)
        return [r.kind for r in found], ' / '.join(r.text for r in found)

    def test_offered_and_where(self):
        self.assertEqual(self.kinds('卡出', '卡書', '門卡出了', likes={'卡書': 9.0}),
                         (['offered'], 'row 0, on each page (close, +6.3 nats)'))
        kinds, text = self.kinds('出', '初')
        self.assertEqual(kinds, ['offered'])
        self.assertIn('page 1, key 1', text)

    def test_the_place_of_a_row(self):
        self.assertEqual([why.place(n) for n in (0, 9, 10, 27)],
                         ['row 0, on each page', 'row 9: page 1, key 9', 'row 10: page 2, key 1', 'row 27: page 3, key 9'])

    def test_it_is_no_word_of_the_list(self):
        kinds, text = self.kinds('卡出', '卡鼠')
        self.assertEqual(kinds, ['not a word'])
        self.assertIn('卡鼠', text)
        self.assertIn('CC-CEDICT', text)
        self.assertNotIn('custom', text, 'a new installation has no other source')

    def test_the_sources_of_the_person_are_named_when_they_are_asked(self):
        class Own(TermSource):
            def terms(self):
                return (Term('卡卡', 1.0, (), 'user'),)
        self.assertIn('CC-CEDICT), custom dictionary', self.kinds('卡出', '卡鼠', own=Own())[1])

    def test_the_sounds_are_not_exchanged(self):
        kinds, text = self.kinds('藍球', '男球')
        self.assertEqual(kinds, ['sounds'])
        self.assertIn('syllable 1, initial: ㄌ is written, ㄋ was meant', text)

    def test_two_parts_differ(self):
        kinds, text = self.kinds('藍出', '南書')
        self.assertEqual(kinds, ['sounds'])
        self.assertIn('differ in 2 parts', text)
        self.assertIn('syllable 2, initial: ㄔㄘ is written, ㄕㄙ was meant', text)

    def test_only_when_the_selected_text_is_no_word(self):
        kinds, text = self.kinds('卡除', '卡住')
        self.assertEqual(kinds, ['only for no word'])
        self.assertIn('ㄔㄘ is written, ㄓㄗ was meant', text)
        self.assertEqual(self.kinds('卡出', '卡住')[0], ['offered'], 'control: the same sounds, no word')

    def test_another_length(self):
        self.assertEqual(self.kinds('卡出', '卡住門')[0], ['not a word', 'sounds'])
        self.assertEqual(self.kinds('球', '卡住')[0], ['sounds'])

    def test_a_character_without_a_sound(self):
        self.assertEqual(self.kinds('卡龘', '卡住')[0], ['no sound'])

    def test_a_selection_that_is_too_long(self):
        self.assertIn('length', self.kinds('卡出卡出門', '卡住卡住門')[0])

    def test_an_excluded_word(self):
        class Never(TermSource):
            def terms(self):
                return ()

            def blocked(self):
                return frozenset({'卡書'})
        self.assertEqual(self.kinds('卡出', '卡書', own=Never())[0], ['blocked'])

    def test_several_at_once(self):
        self.assertEqual(self.kinds('藍球', '南門')[0], ['not a word', 'sounds'])

    def test_what_it_does_not_know_is_said(self):
        with mock.patch.object(why, 'ask', return_value=None):
            self.assertEqual(self.kinds('卡出', '卡書')[0], ['unknown'])

    def test_a_question_that_cannot_be_asked(self):
        for words in (('卡出', '卡書', '門卡住了'), ('卡出', '卡書', '卡出又卡出'), ('卡出', '卡出')):
            with self.assertRaises(ValueError):
                why.reasons(engine(), *words)


class HiddenByALimit(unittest.TestCase):
    """The value that the tool names is asked of the engine: with one less the word is not there."""
    SAME = '甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥天地玄黃宇宙洪荒'     # 30 words that sound like 卡出

    def one(self, limit, needs, right, **more):
        made = engine(**more)
        found = why.reasons(made, '卡出', right)
        self.assertEqual([r.kind for r in found], ['limit'], found)
        self.assertIn(f'hidden by {limit} = {getattr(hc, limit)}: it needs {needs} ', found[0].text)
        for value, there in ((needs - 1, False), (needs, True)):
            self.assertEqual(why.ask(made, '卡出', 0, 2, right, {limit: value}) is not None, there, value)

    def test_the_last_row(self):
        words = many('chu1', self.SAME)
        likes = {f'卡{c}': 99.0 - n for n, c in enumerate(self.SAME)}
        self.one('MOST_ROWS', 30, '卡荒', words=words, likes=likes, always={}, narrow={})

    def test_the_last_rows_of_an_exchanged_sound(self):
        words = CEDICT_WORD + many('shu1', '甲乙丙丁戊')
        self.one('LAST_ROWS', 5, '卡丁', words=words, likes=dict(卡書=9.0, 卡甲=8.0, 卡乙=7.0, 卡丙=6.0, 卡丁=5.0))

    def test_the_number_that_the_model_sees(self):
        with mock.patch.object(hc, 'MAX_CANDIDATES', 3):
            words = many('chu1', '甲乙丙')
            # 卡除 has another tone, so it comes behind the four with the same one (卡初 too); the model likes it best
            self.one('MAX_CANDIDATES', 5, '卡除', words=words, likes={'卡除': 50.0}, always={}, narrow={})

    def test_two_limits_together(self):
        # equally common words come to the model by their code point, and 甲 is the last of these
        words = CEDICT_WORD + many('shu1', '甲乙丙丁戊')
        likes = dict(卡書=9.0, 卡丁=8.0, 卡乙=7.0, 卡丙=6.0, 卡甲=5.0)
        with mock.patch.object(hc, 'MAX_CLOSE', 1):
            found = why.reasons(engine(words=words, likes=likes), '卡出', '卡甲')
        self.assertEqual([r.kind for r in found], ['limit'] * 2)
        self.assertIn('MAX_CLOSE = 1', found[0].text)
        self.assertIn('LAST_ROWS = 3: it needs 5 when the other limits are lifted', found[1].text)

    def test_the_limits_are_as_before_afterwards(self):
        before = [getattr(hc, name) for name in why.LIMITS]
        self.test_the_last_rows_of_an_exchanged_sound()
        self.assertEqual([getattr(hc, name) for name in why.LIMITS], before)


CEDICT_WORD = '卡出 卡出 [ka3 chu1] /made up/\n'


class Sweep(unittest.TestCase):
    def test_every_pair_that_the_engine_knows_is_in_the_table(self):
        self.assertLessEqual(set(cs.ALWAYS) | set(cs.NARROW), set(why.exchanges()))
        new = 'initial', 'h', 'r'
        self.assertNotIn(new, why.exchanges(), 'control')
        with mock.patch.dict(cs.ALWAYS, {new: -2.0}):
            table = why.sweep(engine(), most=3)
            self.assertIn(new, table)
            line = next(x for x in why.lines(table) if x.startswith('ㄏ > ㄖ'))
            self.assertRegex(line, r'always +not counted')
            self.assertEqual(list(table)[-1], new, 'what was not counted is last')

    def test_what_was_counted_and_not_found_says_0(self):
        line = next(x for x in why.lines(why.sweep(engine(), most=1)) if x.startswith('ㄈ > ㄏ'))
        self.assertIn('0 and 0 (0.0)', line)

    def test_each_pair_was_counted_both_ways(self):
        self.assertEqual({(p, b, a) for p, a, b in why.COUNTED}, set(why.COUNTED))

    def test_the_order_is_that_of_the_real_errors(self):
        pairs = [frozenset(e[1:]) for e in sorted(why.exchanges(), key=why.order)]
        self.assertEqual(pairs[0::2], pairs[1::2], 'both ways of a pair stand together')
        self.assertEqual(pairs[0], {'an', 'en'})
        self.assertLess(pairs.index({'s', 'c'}), pairs.index({'b', 'p'}))

    def test_the_cases_are_what_they_say(self):
        made = engine()
        made.ready()
        material = why.Material(made.lexicon, 1)
        self.assertEqual(set(material.cases(('initial', 's', 'c'), False, 9)), {('卡出', '卡書'), ('南出', '南書')})
        self.assertEqual(material.cases(('initial', 's', 'c'), True, 9), [('卡除', '卡書')])
        self.assertEqual(len(material.cases(('initial', 's', 'c'), False, 1)), 1)
        for wrong, right in material.cases(why.CONTROL, False, 9):
            self.assertNotEqual(wrong, right)

    def test_a_character_with_a_second_sound_is_not_used(self):
        """It would sound like the right one, and the pair would look as if it were exchanged."""
        for more, written in (('', '卡出'), ('出 出 [shu1] /made up/\n初 初 [shu1] /made up/\n', '卡除')):
            made = engine(more, always={}, narrow={})
            made.ready()
            cases = why.Material(made.lexicon, 1).cases(('initial', 's', 'c'), written == '卡除', 9)
            self.assertIn((written, '卡書'), cases)
            self.assertNotIn('卡出' if more else '', [wrong for wrong, _ in cases])

    def test_the_same_seed_gives_the_same_cases(self):
        made = engine()
        made.ready()
        drawn = [why.Material(made.lexicon, seed).drawn for seed in (1, 1, 2, 3, 4)]
        self.assertEqual(drawn[0], drawn[1])
        self.assertTrue(any(x != drawn[0] for x in drawn[2:]))

    def test_a_share_counts_what_is_offered(self):
        table = why.sweep(engine(likes={'卡書': 9.0, '南書': 9.0}), most=9)
        self.assertEqual(table['initial', 's', 'c'], (why.Share(2, 2, 2), why.Share(1, 1, 1)))
        self.assertEqual(table['initial', 'n', 'l'][0].offered, 0)
        self.assertFalse(why.is_void(table))

    def run_main(self, made):
        out = io.StringIO()
        with mock.patch.object(why, 'new_installation', return_value=made), contextlib.redirect_stdout(out):
            return why.main(['--sweep', '--cases', '5']), out.getvalue()

    def test_a_control_that_fails_makes_the_run_void(self):
        self.assertEqual(self.run_main(engine())[0], 0, 'control of the control')
        broken = engine()
        with mock.patch.object(broken, 'suggest', return_value=[]):
            code, out = self.run_main(broken)
        self.assertEqual(code, 2)
        self.assertIn('VOID', out.splitlines()[-1])

    def test_a_control_without_cases_is_void_too(self):
        none = why.Share(0, 0, 0)
        self.assertTrue(why.is_void({why.CONTROL: (none, none)}))


MODEL = next((p for p in (os.environ.get(hc.LM_ENV), hc.model_path()) if p and os.path.exists(p)), None)


@unittest.skipUnless(MODEL, 'the language model of the program is not in this checkout '
                            '(tools/fetch_candidate_model.py, or WHISPERNIB_CANDIDATE_LM)')
class WithTheRealModel(unittest.TestCase):
    """The dictionary and the trigram of the program. A pair that is lost turns this red."""

    def test_the_pairs_that_the_program_exchanges_are_offered(self):
        table = why.sweep(why.new_installation(MODEL), most=30, which=[*cs.ALWAYS, *cs.NARROW, ('initial', 'n', 'l')])
        self.assertFalse(why.is_void(table), 'the control: the same sound')
        self.assertEqual(table.pop(('initial', 'n', 'l'))[0].offered, 0, 'control: a pair that is not exchanged')
        for e, (no_word, word) in table.items():
            self.assertGreaterEqual(no_word.cases, 20, e)
            self.assertGreaterEqual(no_word.offered / no_word.cases, 0.6, e)
            if e in cs.ALWAYS:
                self.assertGreaterEqual(word.offered / word.cases, 0.5, e)

    def test_the_words_of_the_issues(self):
        """#543, #553: no source had 實作 and 贅字 until #556."""
        for heard, meant, text in (('持作', '實作', '我們先討論持作的細節'), ('罪字', '贅字', '這篇稿子的罪字太多了')):
            found = why.reasons(why.new_installation(MODEL), heard, meant, text)
            self.assertEqual([r.kind for r in found], ['offered'], found)
            self.assertIn('page 1', found[0].text)
            with mock.patch.object(why.word_sources, 'with_sources', None):
                without = why.reasons(why.new_installation(MODEL), heard, meant, text)
            self.assertEqual(without[0].kind, 'not a word', 'control: the dictionary alone')


class NothingOfThePerson(unittest.TestCase):
    def test_the_default_asks_for_no_file_of_theirs(self):
        from whispernib import app_paths
        refuse = mock.Mock(side_effect=AssertionError('a file of the person'))
        with mock.patch.object(app_paths, 'user_data_dir', refuse), mock.patch.object(app_paths, 'recordings_dir', refuse), \
                mock.patch.object(hc, 'default_engine', refuse), mock.patch.object(hc, 'load_ranker', return_value=Likes()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = why.main(['持作', '實龘', '--model', __file__])
        self.assertEqual(code, 1)
        self.assertIn('「實龘」 is in no source of words: the built-in word list (CC-CEDICT), terms of the National Academy '
                      'for Educational Research, extra words\n', out.getvalue())

    def test_only_the_option_asks_the_installation(self):
        with mock.patch.object(hc, 'default_engine', return_value=engine()) as made, \
                contextlib.redirect_stdout(io.StringIO()):
            why.main(['卡出', '卡書', '--mine'])
        made.assert_called_once_with()

    def test_without_a_model_it_does_not_answer(self):
        with self.assertRaisesRegex(SystemExit, 'fetch_candidate_model'):
            why.new_installation('/nowhere.ngram')


if __name__ == '__main__':
    unittest.main()
