# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for postprocess.numerals_to_digits, the post-processing step that writes Chinese
numerals as Arabic digits where the maintainer's rules say so (#5 layer 3, the rules of
2026-12-18).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_numerals

tests/numerals_cases.json holds the cases as {name, input, expected}; every sentence in it is
made up. A name starts with the rule it pins (rule1 ... rule9, `version_`), `fixed_` for a word
that must never change, or `guard_` for a context that keeps a numeral that would otherwise
convert.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)

from whispernib import numerals  # noqa: E402
from whispernib import postprocess  # noqa: E402

# LinearTime measures wall-clock time against a bound: run alone, not beside other shards.
PARALLEL_SAFE = False

with open(os.path.join(REPO, 'tests', 'numerals_cases.json'), encoding='utf-8') as f:
    CASES = json.load(f)


class Cases(unittest.TestCase):
    def test_the_case_file_is_well_formed(self):
        names = [c['name'] for c in CASES]
        self.assertEqual(len(names), len(set(names)))
        for case in CASES:
            self.assertEqual(set(case), {'name', 'input', 'expected'}, case['name'])

    def test_each_case_gives_the_expected_text(self):
        for case in CASES:
            with self.subTest(case['name']):
                self.assertEqual(postprocess.numerals_to_digits(case['input']), case['expected'])


# Words that must never change (#5 rule 1): the rule's own examples, and the commonest set words
# with a numeral in the maintainer's dictation (counted privately; the words are common Chinese).
# Each stands in made-up sentences, also next to something a rule converts.
FIXED_WORDS = ('一個', '一次', '一份', '一下', '一些', '這一段', '一樣', '兩邊', '這一', '那一',
               '一點', '一起', '一直', '一致', '一定', '一開始')
FIXED_SENTENCES = ('我先{w}看看', '{w}就好', '請看{w}，然後說', '下午三點{w}再說',
                   '第六頁{w}', '十九床{w}', '等五分鐘{w}', '{w}二〇二六年')


class FixedWords(unittest.TestCase):
    def test_a_fixed_word_never_changes(self):
        for word in FIXED_WORDS:
            for sentence in FIXED_SENTENCES:
                text = sentence.format(w=word)
                with self.subTest(text):
                    out = postprocess.numerals_to_digits(text)
                    self.assertIn(word, out)

    def test_control_the_neighbours_do_change(self):
        # without this the test above would also pass if the step did nothing at all
        self.assertEqual(postprocess.numerals_to_digits('下午三點一起再說'), '下午3點一起再說')
        self.assertEqual(postprocess.numerals_to_digits('十九床一下'), '19床一下')


class StandingWords(unittest.TestCase):
    """Rule 9's list (#319): each word says where it comes from, and keeps its numeral."""

    def test_each_word_stays_and_the_list_says_where_it_comes_from(self):
        self.assertGreater(len(numerals.STANDING_WORDS), 10)
        for word, source in numerals.STANDING_WORDS.items():
            with self.subTest(word):
                self.assertTrue(source)
                text = f'{word}很有名'            # at the start of a clause, where a number would change
                self.assertEqual(postprocess.numerals_to_digits(text), text)

    def test_control_the_same_sentence_with_a_number_changes(self):
        self.assertEqual(postprocess.numerals_to_digits('二十九很有名'), '29很有名')


# What a number can stand behind, and whether a digit there is expected at all
PLACES = ('', '附件', '附件是', '房間', '分機', '版本', '第', 'ticket ', 'PR', '井字號', '編號', '超過',
          '共有', '下午三點', '百分之', '我看，', '他說')
SPOKEN = {'十': 10, '十二': 12, '二十': 20, '二十四': 24, '三十': 30, '三十五': 35, '九十八': 98, '兩百': 200, '三百': 300,
          '三百零五': 305, '四百二': 420, '六百五十': 650, '一千': 1000, '兩千五百': 2500, '八千': 8000,
          '三萬': 30000, '十五萬': 150000, '三百萬': 3000000, '六千萬': 60000000}
# Common words that begin with a numeral. Not 一個 and the like: 二十一個 IS twenty-one.
NUMERAL_FIRST = (
    '一定要去', '一起去', '一直等', '一般般', '一樣好', '一些人', '一下子', '一會兒', '一旦壞了', '一再發生', '一律不行',
    '一切正常', '一邊看', '一向很好', '一開始就錯', '一方面', '一心想走', '一口氣', '一半', '一致同意', '一了百了',
    '兩邊都要', '兩側', '兩岸', '兩人', '兩面', '二手的', '二話不說',
    '三明治', '三角形', '三不五時', '四處找', '四周', '四季如春', '五金行', '五官', '六神無主', '七夕', '八卦', '九宮格',
    '十分重要', '十分的好', '十足', '十字路口', '十有八九', '百貨公司', '百分之五', '百分百', '百科', '百姓', '百合',
    '百看不厭', '千萬不要', '千萬別走', '千萬要記得', '千萬記得', '千萬可別', '千里馬', '千方百計', '萬一壞了', '萬能的',
    '萬分感謝', '萬事如意', '萬聖節', '萬有引力', '萬用', '萬華', '億萬富翁')
# 百分之二十 + 一是太貴 cannot be told from 百分之二十一 + 是太貴; rule 9 leaves both
ONE_AND_A_VERB = ('一是太貴', '一有空就來', '一要快', '一來太遠', '一看就懂')
OTHER_WORDS = ('要看', '的話', '打不開', '也可以', '很好', '有人在', '就好', '沒有人', '左右', '以上', '分', '號', '頁', '')


class TheValueNeverChanges(unittest.TestCase):
    """Whatever the step does, the number stays the one that was said, and the words behind it stay
    whole. In doubt it changes nothing."""

    def result(self, place, number, word):
        """(the text, whether the number in it is still the one that was said)."""
        said = place + number + word
        out = postprocess.numerals_to_digits(said)
        place = postprocess.numerals_to_digits(place) if place.endswith('點') else place
        value = SPOKEN[number]
        allowed = {said, place + number + word}
        for digits in [str(value)] + [f'{value // 10000}萬'] * (value % 10000 == 0):
            allowed.add(place + digits + word)
            if place == '井字號':
                allowed.add('#' + digits + word)
            if place == '百分之':
                allowed.add(digits + '%' + word)
        return out, out in allowed

    def wrong(self, words, places=PLACES):
        """The sentences whose number changed its value, 'said -> written'."""
        return [f'{place}{number}{word} -> {out}' for place in places for number in SPOKEN for word in words
                for out, right in [self.result(place, number, word)] if not right]

    def test_a_number_before_a_word_that_begins_with_a_numeral(self):
        self.assertEqual(self.wrong(NUMERAL_FIRST)[:20], [])
        others = [p for p in PLACES if p not in ('下午三點', '百分之')]
        self.assertEqual(self.wrong(ONE_AND_A_VERB, others)[:20], [])

    def test_a_number_before_another_word(self):
        self.assertEqual(self.wrong(OTHER_WORDS)[:20], [])

    def test_control_many_of_them_do_change(self):
        # without this the two tests above would also pass if the step did nothing
        changed = sum(self.result(place, number, word)[0] != place + number + word
                      for place in PLACES for number in SPOKEN for word in OTHER_WORDS)
        self.assertGreater(changed, 1000)

    def test_a_single_digit_behind_a_name_and_a_word_that_begins_with_a_numeral(self):
        # 附件三 + 千萬不要, 第一 + 百貨公司: the digit belongs to the name, the rest to the word
        words = [w for w in NUMERAL_FIRST if w[0] in '十百千萬億']      # 三四處 is no number at all
        wrong = []
        for place in ('第', '附件', '版本', '房間', '方案', '步驟', '選項', '編號', 'ticket ', 'PR ', '正式版', '井字號'):
            for value, digit in enumerate('一二三四五六七八九', 1):
                for word in words:
                    said = place + digit + word
                    if postprocess.numerals_to_digits(said) not in (said, f'#{value}{word}'):
                        wrong.append(said)
        self.assertEqual(wrong[:20], [])


class CountingTool(unittest.TestCase):
    """tools/count_numerals.py runs on texts that nobody else may read: numbers only."""

    def test_it_prints_numbers_and_no_text(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'transcript.json'), 'w', encoding='utf-8') as f:
                json.dump({'cues': [{'text': '二十九你可以測', 'edited': None},
                                    {'text': '秘密', 'edited': '萬一有三十天和十四個人'}]}, f)
            with open(os.path.join(folder, '秘密.jsonl'), 'w', encoding='utf-8') as f:
                f.write('not json\n')
            done = subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'count_numerals.py'), folder],
                                  capture_output=True, encoding='utf-8')
        self.assertEqual(done.returncode, 1, done.stderr)       # one file is not readable
        self.assertIn('files read 1, not readable 1, texts 2,', done.stdout)
        self.assertRegex(done.stdout, r'1 +changed: rule9')
        self.assertRegex(done.stdout, r'2 +changed: rule3')
        for private in ('秘密', '可以測', '二十九', '三十', '十四', 'transcript'):
            self.assertNotIn(private, done.stdout + done.stderr)


class Parser(unittest.TestCase):
    def test_well_formed_numbers(self):
        for text, value in (('十', 10), ('十九', 19), ('二十', 20), ('一十', 10), ('九十九', 99),
                            ('一百零五', 105), ('一百二十', 120), ('一百二', 120), ('兩千', 2000),
                            ('兩千五', 2500), ('一千零一', 1001), ('一千兩百', 1200),
                            ('三萬五千', 35000), ('一萬二', 12000), ('一萬零五百', 10500),
                            ('十五萬', 150000), ('兩億', 200000000), ('五', 5), ('兩', 2)):
            with self.subTest(text):
                self.assertEqual(numerals.parse_chinese_numeral(text), value)

    def test_ranges_approximations_and_odd_forms_are_no_number(self):
        for text in ('兩三', '一兩', '三四十', '二十一二', '十兩', '零五', '百', '萬一', '千萬',
                     '一零', '五零零', ''):
            with self.subTest(text):
                self.assertIsNone(numerals.parse_chinese_numeral(text))


class LinearTime(unittest.TestCase):
    """The gateway runs the step on a stranger's text: 400k characters must take a linear pass
    (well under a second here), never a quadratic one (minutes).

    The bound only has to separate those two. The quadratic forms it guards against took 14 s and
    17 s on an idle machine; a stall can only make the linear pass longer (tests-waiting rule 4),
    and 3 s was exceeded twice (3.01 s, 3.02 s) by the linear pass on a machine at load ~35. So the
    bound sits halfway between."""
    BOUND_S = 8.0

    def assert_fast(self, text, keep=None):
        started = time.monotonic()
        out = postprocess.numerals_to_digits(text, keep)
        self.assertLess(time.monotonic() - started, self.BOUND_S)
        return out

    def test_long_texts(self):
        self.assertEqual(self.assert_fast('等五分鐘，' * 80000), '等5分鐘，' * 80000)   # control
        for text in ('一' * 400000, '四點到' * 130000, '這一' * 200000, '十' * 400000,
                     '百分之' * 130000):
            with self.subTest(text[:4]):
                self.assert_fast(text)

    def test_many_hours(self):
        # 800k characters: about 1.6 s linear here; the quadratic look-behind for a part of the
        # day that this replaced took 2.8 s at half this length, so about 11 s here
        self.assert_fast('三點' * 400000)

    def test_many_numerals_after_one_time(self):
        # the look-back for a range of times must not reach back to the last time from each
        # numeral after it: about 1.5 s here; the copying version took 3.3 s at half this length,
        # so about 13 s here
        self.assert_fast('下午三點' + '一，' * 400000)

    def test_many_versions(self):
        # a version looks ahead over its dots: bounded, or each numeral would read the whole chain
        self.assertEqual(self.assert_fast('版本三點二，' * 60000), '版本3.2，' * 60000)    # control
        self.assert_fast('一點' * 400000)
        self.assert_fast('版' + '一點' * 400000)

    def test_a_long_keep_list(self):
        keep = [f'{n}號三天' for n in range(500)]
        self.assert_fast('等三天' * 130000, keep)


class Packaging(unittest.TestCase):
    def test_the_gateway_image_ships_the_module(self):
        # postprocess.py imports numerals.py, so a gateway image without it cannot start
        gateway = os.path.join(REPO, 'deploy', 'images', 'gateway')
        with open(os.path.join(gateway, 'Dockerfile'), encoding='utf-8') as f:
            self.assertIn('src/whispernib/numerals.py', f.read())
        with open(os.path.join(gateway, 'Dockerfile.dockerignore'), encoding='utf-8') as f:
            self.assertIn('!src/whispernib/numerals.py', f.read().splitlines())

    def test_the_module_imports_nothing_but_the_standard_library(self):
        imported = {name for name, value in vars(numerals).items()
                    if type(value) is type(os)}
        self.assertEqual(imported, {'bisect', 're'})


def _have_opencc():
    try:
        import opencc  # noqa: F401
    except ImportError:
        return False
    return True


class InThePipeline(unittest.TestCase):
    def test_off_unless_asked_for(self):
        self.assertEqual(postprocess.content_steps('等五分鐘', {}), '等五分鐘')
        self.assertEqual(postprocess.content_steps('等五分鐘', {'numerals_to_digits': False}),
                         '等五分鐘')
        self.assertEqual(postprocess.content_steps('等五分鐘', {'numerals_to_digits': True}),
                         '等5分鐘')

    def test_it_runs_after_opencc(self):
        # the rules are written in Traditional characters (鐘, 兩, 萬, 號): Simplified output is
        # converted first
        if not _have_opencc():
            self.skipTest('the opencc package is not installed')
        options = {'opencc_config': 's2tw', 'numerals_to_digits': True}
        self.assertEqual(postprocess.content_steps('等五分钟', options), '等5分鐘')

    def test_it_runs_before_the_replacements_and_never_touches_their_output(self):
        options = {'numerals_to_digits': True, 'replacements': ['5分鐘=>五分鐘', '章三=>第三章']}
        self.assertEqual(postprocess.content_steps('等五分鐘', options), '等五分鐘')
        self.assertEqual(postprocess.content_steps('看章三', options), '看第三章')

    def test_the_users_keep_words_are_not_touched(self):
        options = {'numerals_to_digits': True, 'opencc_keep': ['三天']}
        self.assertEqual(postprocess.content_steps('等三天和五分鐘', options), '等三天和5分鐘')

    def test_spacing_comes_after_it(self):
        options = {'numerals_to_digits': True, 'cjk_latin_spacing': True}
        self.assertEqual(postprocess.content_steps('等五分鐘', options), '等 5 分鐘')
        self.assertEqual(postprocess.content_steps('一億兩千萬人', options), '1 億 2000 萬人')     # #472


class Logging(unittest.TestCase):
    def setUp(self):
        self.said = []
        postprocess.set_logger(self.said.append)
        self.addCleanup(postprocess.set_logger, None)

    def test_each_change_is_logged_in_one_line(self):
        postprocess.numerals_to_digits('等五分鐘，第六頁')
        self.assertEqual(self.said, ["numerals to digits: '五' -> '5' (rule 2), "
                                     "'六' -> '6' (rule 4)"])

    def test_nothing_is_logged_without_a_change(self):
        postprocess.numerals_to_digits('一個問題')
        self.assertEqual(self.said, [])


if __name__ == '__main__':
    unittest.main()
