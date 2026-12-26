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

from whisperwriter import numerals  # noqa: E402
from whisperwriter import postprocess  # noqa: E402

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
            self.assertIn('src/whisperwriter/numerals.py', f.read())
        with open(os.path.join(gateway, 'Dockerfile.dockerignore'), encoding='utf-8') as f:
            self.assertIn('!src/whisperwriter/numerals.py', f.read().splitlines())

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
