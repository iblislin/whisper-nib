# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#553, #556: the words that the list of candidates has beside its dictionary (whispernib.word_sources), the tool that makes
the file of the terms (tools/build_terms.py), and how such words come into the list (lexicon.JoinedWords, CandidateEngine).

The rows and sentences of these tests are invented. The two data sets are not in the repository: `build_terms.py build`
makes the same bytes from them, and whoever changes the file runs it.

Run: python -m unittest tests.test_word_sources
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import shutil
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import lexicon as lx  # noqa: E402
from whispernib import word_sources as ws  # noqa: E402
import build_terms as bt  # noqa: E402
import notices  # noqa: E402

TERMS = os.path.join(ws.HERE, ws.TERMS_FILE)


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


def sound(syllable):
    """A numbered syllable without its spelling: zhuei4 and zhui4 are one."""
    text, tone = lx.split_tone(syllable)
    return lx.accent_key(text, merge=False), tone


class TheDictionary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lexicon = hc.open_lexicon(hc.shipped_lexicon_path())
        cls.terms = lx.CompactLexicon(TERMS)
        cls.addClassCleanup(cls.lexicon.close)
        cls.addClassCleanup(cls.terms.close)


class TheListByHand(TheDictionary):
    def test_each_line_is_a_word_with_a_sound_and_a_reason(self):
        rows = ws.extra_words()
        self.assertGreaterEqual(len(rows), 30)
        self.assertLessEqual(len(rows), 40, 'a short list; a longer one needs a source')
        self.assertEqual(len({word for word, *_ in rows}), len(rows))
        for word, syllables, why in rows:
            self.assertTrue(2 <= len(word) <= 4 and all(map(hc.is_han, word)), word)
            self.assertEqual(len(syllables), len(word), word)
            self.assertTrue(why.strip(), word)

    def test_the_zhuyin_is_a_sound_that_the_dictionary_gives_each_character(self):
        for word, syllables, _ in ws.extra_words():
            for char, syllable in zip(word, syllables):
                known = {sound(f'{r.syllables[0]}{r.tones[0]}') for r in self.lexicon.readings_of(char)}
                self.assertIn(sound(syllable), known, (word, char, syllable))

    def test_no_word_is_in_another_source_already(self):
        for word, *_ in ws.extra_words():
            self.assertNotIn(word, self.lexicon)
            self.assertNotIn(word, self.terms)

    def test_a_reading_in_zhuyin(self):
        self.assertEqual([sound(s) for s in ws.zhuyin_reading('ㄓㄨㄟˋ ㄗˋ ㄧㄣ ˙ㄉㄜ ㄩˋ')],
                         [sound(s) for s in ('zhui4', 'zi4', 'yin1', 'de5', 'yu4')])
        self.assertEqual(ws.zhuyin_reading('ㄅㄅ'), [None])
        self.assertEqual(ws.zhuyin_reading('ㄐㄚ'), [None])


class TheTerms(TheDictionary):
    def test_the_file_is_the_one_that_the_program_names(self):
        with open(TERMS, 'rb') as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), ws.TERMS_SHA256)
        self.terms.verify()
        self.assertEqual(self.terms.head['notice'], ws.NOTICE, 'a changed notice needs a new file')
        self.assertEqual(self.terms.head['source']['sha256'], [sha for *_, sha in ws.DATA_SETS])
        self.assertEqual(self.terms.head['source']['dictionary'], lx.SHIPPED['sha256'],
                         'a new dictionary needs a new file of terms: tools/build_terms.py')

    def test_only_new_words_of_two_to_four_characters(self):
        words = list(self.terms.words())
        self.assertGreater(len(words), 50_000)
        self.assertEqual({len(w) for w in words}, {2, 3, 4})
        self.assertEqual([w for w in words if w in self.lexicon or bt.JOINING.search(w)], [])
        for word in ('實作', '除錯', '函式', '串接', '排程', '設定檔'):
            self.assertIn(word, words)


ROWS = ['記憶體；主記憶體', '匯流排（電腦）', '（資訊）埠', '指示(識別碼)標', 'A/B 開關', '分頁／分段', '寫入的', '程式', '埠', '重做',
        '&#30913;帶']
CEDICT = """\
程 程 [cheng2] /a/
式 式 [shi4] /a/
程式 程式 [cheng2 shi4] /a/
分 分 [fen1] /a/
分 分 [fen4] /a/
頁 页 [ye4] /a/
段 段 [duan4] /a/
分段 分段 [fen1 duan4] /a/
重 重 [zhong4] /a/
重 重 [chong2] /a/
做 做 [zuo4] /a/
磁 磁 [ci2] /a/
帶 带 [dai4] /a/
記 记 [ji4] /a/
憶 忆 [yi4] /a/
體 体 [ti3] /a/
主 主 [zhu3] /a/
流 流 [liu2] /a/
排 排 [pai2] /a/
重要 重要 [zhong4 yao4] /a/
重重 重重 [chong2 chong2] /a/
"""


class TheTool(unittest.TestCase):
    def setUp(self):
        self.small = lx.CompactLexicon(lx.pack(hc.Lexicon(hc.parse_cedict(CEDICT.splitlines())), {'name': 'test'}))

    def test_what_becomes_a_word(self):
        found, left = bt.terms_of(ROWS, self.small)
        self.assertEqual(found, {'記憶體', '主記憶體', '匯流排', '分頁', '重做', '磁帶'})
        self.assertEqual(left, {'another length, or a sign in it': 5, 'in the dictionary': 2, 'a phrase': 1})

    def test_the_sounds(self):
        sounds = bt.Sounds(self.small)
        self.assertEqual(sounds.of('記憶體'), [['ji4', 'yi4', 'ti3']])
        self.assertEqual(sounds.of('分段體'), [['fen1', 'duan4', 'ti3']], 'from the word inside')
        self.assertEqual(sounds.of('分頁'), [['fen1', 'ye4'], ['fen4', 'ye4']], 'the usual one first')
        self.assertEqual(sounds.of('匯流排'), [], 'a character without a sound')

    def test_a_reading_that_is_rare_in_words_is_left_out(self):
        lines = CEDICT + ''.join(f'重{c} 重{c} [zhong4 zuo4] /a/\n' for c in '甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥天地')
        sounds = bt.Sounds(lx.CompactLexicon(lx.pack(hc.Lexicon(hc.parse_cedict(lines.splitlines())), {'name': 'test'})))
        self.assertEqual(sounds.of('重做'), [['zhong4', 'zuo4']])
        self.assertEqual(len(bt.Sounds(self.small).of('重做')), 2, 'control')

    def test_the_same_rows_give_the_same_file(self):
        one, two = (bt.build(rows, self.small) for rows in (ROWS, ROWS[::-1]))
        self.assertEqual(one, two)
        made = lx.CompactLexicon(one)
        made.verify()
        self.assertEqual(sorted(made.words()), sorted(['記憶體', '主記憶體', '分頁', '重做', '磁帶']))
        self.assertEqual(made.head['notice'], ws.NOTICE)

    def test_another_file_than_the_pinned_one_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for number, *_ in ws.DATA_SETS:
                with open(bt.path_of(folder, number), 'w', encoding='utf-8') as f:
                    f.write('序號,英文名稱,中文名稱,來源網站\n1,memory,記憶體,x\n')
            with self.assertRaisesRegex(SystemExit, 'another file'):
                bt.read(folder)
            self.assertEqual(bt.read(folder, check=False), ['記憶體'] * 2, 'control')


class Likes(hc.Ranker):
    name = 'likes'

    def __init__(self, **words):
        self.words = words

    def score(self, texts):
        return [sum(n for w, n in self.words.items() if w in t) for t in texts]


BASE = """\
卡 卡 [ka3] /a/
咖 咖 [ka1] /a/
出 出 [chu1] /a/
初 初 [chu1] /a/
處 处 [chu4] /a/
書 书 [shu1] /a/
門 门 [men2] /a/
了 了 [le5] /a/
哭 哭 [ku1] /a/
庫 库 [ku4] /a/
褲 裤 [ku4] /a/
苦 苦 [ku3] /a/
卡書 卡书 [ka3 shu1] /a/
"""
SAME = '甲乙丙丁戊己庚辛壬癸'


class InTheList(unittest.TestCase):
    """Words of another source in the engine. 卡出 is selected; 咖處 is the new word, which the model does not like."""
    LIKES = dict(卡初=60.0, 卡處=55.0, 咖出=50.0, 哭=40.0, 庫=39.0, 褲=38.0, 苦=37.0, 卡書=30.0, 咖處=-50.0)

    def ask(self, new=(('咖處', 'ka1 chu4'),), same='', text='門卡出了', at=(1, 3), limit=27, likes=None, join=True):
        lines = BASE + ''.join(f'卡{c} 卡{c} [ka3 chu1] /a/\n' for c in same)
        source = hc.Lexicon((word, sounds.split()) for word, sounds in new)
        made = hc.CandidateEngine(
            lambda: hc.Lexicon(hc.parse_cedict(lines.splitlines())), lambda: Likes(**(self.LIKES | (likes or {}))), narrow={},
            join=(lambda lexicon: lx.JoinedWords(lexicon, {'more': source})) if join else None)
        self.engine = made
        return made.suggest(text, *at, limit=limit)

    def texts(self, *args, **more):
        return [s.text for s in self.ask(*args, **more) if s.rank]

    def test_a_new_word_is_ordered_like_the_others(self):
        found = self.ask(likes={'咖處': 99.0})
        self.assertEqual((found[0].text, found[0].sound, found[0].rank), ('咖處', 'homophone', 1))
        self.assertNotIn('咖處', self.texts(join=False), 'control')

    def test_one_that_does_not_reach_page_1_takes_the_place_of_a_fused_row(self):
        likes = {f'卡{c}': -10.0 for c in SAME}
        before = self.texts(same=SAME, likes=likes, new=())
        now = self.texts(same=SAME, likes=likes)
        self.assertGreater(len(before), 12, 'control: more than a page')
        self.assertEqual(now[:9], [t for t in before[:9] if t != '苦'] + ['咖處'], 'the last fused one gave way')
        self.assertIn('苦', now[9:])
        self.assertEqual(now.count('咖處'), 1)

    def test_it_goes_before_a_close_word(self):
        likes = {f'卡{c}': -10.0 for c in SAME} | {'卡書': 1.0}     # below the limit of row 0
        now = self.texts(same=SAME, likes=likes)
        self.assertLess(now.index('咖處'), now.index('卡書'))
        self.assertLess(now.index('卡書'), 9, 'control: it is on page 1 too')

    def test_with_a_word_selected_it_is_among_the_last_rows_and_page_1_stays(self):
        likes = {f'卡{c}': -10.0 for c in SAME}      # so there are fused rows on page 1
        word = '卡出 卡出 [ka3 chu1] /a/\n'
        with mock.patch.dict(globals(), {'BASE': BASE + word}):
            before, now = (self.texts(same=SAME, likes=likes, new=new, limit=12) for new in ((), (('咖處', 'ka1 chu4'),)))
        self.assertIn('哭', before[:9], 'control')
        self.assertEqual(now[:9], before[:9])
        self.assertIn('咖處', now[9:])

    def test_only_with_the_sound_of_the_whole_selection(self):
        # 出門 is new, and 卡出 changed in a part would be no word of the source
        self.assertNotIn('出門', self.texts(new=(('出門', 'chu1 men2'),)))

    def test_what_a_click_selects_does_not_change(self):
        for position in range(4):
            spans = set()
            for new in ((), (('卡出', 'ka3 chu1'), ('門卡出了', 'men2 ka3 chu1 le5'))):
                self.ask(new=new, likes=dict.fromkeys(self.LIKES, 0.0))
                spans.add(self.engine.word_at('門卡出了', position))
            self.assertEqual(len(spans), 1, position)

    def test_a_selected_new_word_is_a_word(self):
        """So a close word is not on page 1: 卡書 for 卡出."""
        found = self.ask(new=(('卡出', 'ka3 chu1'),))
        self.assertNotIn(hc.CLOSE_RANK, [s.rank for s in found])
        self.assertIn(hc.CLOSE_RANK, [s.rank for s in self.ask()], 'control')

    def test_it_does_not_run_together(self):
        """Only the dictionary's words do: 卡出 for 哭."""
        with mock.patch.dict(globals(), {'BASE': BASE + '卡出 卡出 [ka3 chu1] /a/\n'}):
            found = self.texts(new=(('科書', 'ke1 shu1'),), at=(2, 3), text='門了哭')
        self.assertIn('卡出', found, 'control')
        self.assertNotIn('科書', found)


class Joined(unittest.TestCase):
    def setUp(self):
        self.base = hc.Lexicon(hc.parse_cedict(BASE.splitlines()))
        self.more = hc.Lexicon([('卡處', ['ka3', 'chu4']), ('卡書', ['ka3', 'shu2'])])
        self.both = lx.JoinedWords(self.base, {'more': self.more})

    def test_the_dictionary_answers_first(self):
        self.assertTrue(self.both.is_new('卡處'))
        for word in ('卡書', '沒有'):
            self.assertFalse(self.both.is_new(word))
        self.assertEqual(self.both.readings_of('卡書'), self.base.readings_of('卡書'))
        self.assertEqual((self.both.lines('卡處'), self.both.lines('沒有')), (1, 0))
        self.assertEqual(self.both.words_of(hc.word_key(('ka', 'chu'))), ['卡處'])
        self.assertEqual(self.both.words_of(hc.word_key(('ka', 'shu'))), ['卡書'], 'once')
        self.assertIs(self.both.base, self.base)
        self.assertIs(self.base.base, self.base)
        self.assertFalse(self.base.is_new('卡處'))

    def test_closing_lets_go_of_every_file(self):
        """Windows replaces no file that is mapped."""
        files = [lx.CompactLexicon(lx.pack(words, {'name': 'test'})) for words in (self.base, self.more)]
        with mock.patch.object(lx.CompactLexicon, 'close', autospec=True) as closed:
            lx.JoinedWords(files[0], {'more': files[1], 'by hand': self.more}).close()
        self.assertEqual([call.args[0] for call in closed.call_args_list], files)


class Loading(unittest.TestCase):
    def join(self, folder):
        base = hc.Lexicon(hc.parse_cedict(BASE.splitlines()))
        with mock.patch.object(ws, 'HERE', folder), contextlib.redirect_stdout(io.StringIO()) as said:
            joined = ws.with_sources(base)
        for source in joined.sources.values():
            if isinstance(source, lx.CompactLexicon):
                self.addCleanup(source.close)
        return joined, said.getvalue()

    def test_a_source_that_cannot_be_read_is_left_out(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in (ws.TERMS_FILE, ws.EXTRA_FILE):
                shutil.copy(os.path.join(ws.HERE, name), folder)
            joined, said = self.join(folder)
            self.assertEqual((list(joined.sources), said), ([ws.TERMS, ws.EXTRA], ''))
            self.assertTrue(joined.is_new('實作') and joined.is_new('贅字'))
            for source in joined.sources.values():
                if isinstance(source, lx.CompactLexicon):
                    source.close()                  # Windows writes no file that is mapped
            with open(os.path.join(folder, ws.TERMS_FILE), 'r+b') as f:
                f.seek(-9, os.SEEK_END)
                f.write(b'damaged')
            joined, said = self.join(folder)
            self.assertEqual(list(joined.sources), [ws.EXTRA])
            self.assertIn('left out', said)
            os.remove(os.path.join(folder, ws.EXTRA_FILE))
            joined, _ = self.join(folder)
            self.assertEqual(list(joined.sources), [])
            self.assertIn('卡書', joined, 'the dictionary is there')

    def test_the_app_has_them(self):
        with mock.patch('whispernib.personal_dictionary.default_dictionary'):
            self.assertIs(hc.default_engine()._join, ws.with_sources)

    def test_without_a_model_the_order_asks_the_dictionary_alone(self):
        lexicon = hc.open_lexicon(hc.shipped_lexicon_path())
        self.addCleanup(lexicon.close)
        engine = hc.CandidateEngine(lambda: lexicon, mock.Mock(side_effect=OSError('none')), join=ws.with_sources)
        with contextlib.redirect_stdout(io.StringIO()):
            engine.ready()
        self.assertEqual(engine.ranker.name, 'frequency')
        self.assertIs(engine.ranker.lexicon, lexicon)


class EveryPackageHasThem(unittest.TestCase):
    def test_the_lists_of_files(self):
        spec, bundle = read('packaging', 'windows', 'whisperwriter.spec'), read('packaging', 'linux', 'check_bundle.py')
        for name in (ws.TERMS_FILE, ws.EXTRA_FILE):
            self.assertIn(f"(os.path.join(SRC, 'whispernib', '{name}'), 'whispernib'),", spec)
            self.assertIn(f"'_internal/whispernib/{name}'", bundle)
        self.assertIn('src/whispernib/terms-1.bin binary', read('.gitattributes'))

    def test_the_source_is_named_as_its_licence_asks(self):
        (entry,) = [e for e in notices.hand_entries(None, '', None, REPO) if ws.TERMS_FILE in e.name]
        texts = dict(entry.texts)
        self.assertIn(ws.ATTRIBUTION, texts['changes'])
        self.assertIn('Attribution-ShareAlike 4.0 International', texts['LICENSE.txt'])
        self.assertIn(ws.ATTRIBUTION, ws.NOTICE)
        notice = read('NOTICE').replace('\n', '')
        self.assertIn(ws.ATTRIBUTION.replace(' ', ''), notice.replace(' ', ''))
        rows = [line for line in read('LICENSING.md').split('\n') if ws.TERMS_FILE in line]
        self.assertEqual(len(rows), 2, 'both languages')
        for row in rows:
            self.assertIn('https://data.gov.tw/license', row)
        guide = read('docs', 'guide-correction.md')
        self.assertIn('國家教育研究院', guide)
        self.assertIn('https://data.gov.tw/license', guide)


if __name__ == '__main__':
    unittest.main()
