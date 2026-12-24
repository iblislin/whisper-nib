# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275, condition 1: tools/reading_count.py prints counts and nothing else, and the set that it reads is
closed to every other program of the list (tools/kept_out.py). All texts, names and sounds are made up.

Run: python -m unittest tests.test_reading_count
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib
import io
import json
import re
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import build_char_ngram  # noqa: E402
import kept_out  # noqa: E402
import reading_count as rc  # noqa: E402
from whisperwriter import lexicon as lx  # noqa: E402
from test_char_ngram import ARPA, DUMP  # noqa: E402

WORDS = """\
問題 问题 [wen4 ti2] /question/
問 问 [wen4] /to ask/
題 题 [ti2] /topic/
提 提 [ti2] /to lift/
我 我 [wo3] /I/
有 有 [you3] /to have/
家 家 [jia1] /home/
加 加 [jia1] /to add/
""".splitlines()
# read, written, places: 問提 is one wrong character with its word in the list; 貓 -> 家 is in no list
GOOD, BAD, RIGHT = ('我有問題', '我有問提'), ('我有貓', '我有家'), ('我有家', '我有家')
CLOSED = ('candidate_measure', 'candidate_hit_rate', 'build_lexicon', 'build_candidate_lm',
          'build_char_ngram', 'try_candidates')


class Set(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = os.path.join(self.tmp.name, 'own-reading-made-up')
        os.mkdir(self.folder)
        self.dictionary = self.path('lexicon.bin')
        with open(self.dictionary, 'wb') as f:
            f.write(lx.pack(lx.Lexicon(lx.parse_cedict(WORDS)), {'name': 'made up'},
                            counts={'問題': 90, '家': 50, '問': 10, '提': 5, '我': 70, '有': 60}))
        arpa, self.lm = self.path('model.arpa'), self.path('model.ngram')
        with open(arpa, 'w', encoding='utf-8') as f:
            f.write(ARPA)
        build_char_ngram.build(arpa, self.lm, DUMP, say=lambda *a: None)

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def write(self, name, rows):
        with open(name, 'w', encoding='utf-8') as f:
            f.writelines(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)
        return name

    def make(self, pairs, **more):
        """A set of (read, written); more: {field: one value per line}."""
        manifest = [{'id': f'line-{i}', 'audio': f'secret-{i}.wav', 'text': read, 'batch': '1',
                     'subject': f'subject {i % 3}'} | {k: v[i] for k, v in more.items()}
                    for i, (read, _) in enumerate(pairs)]
        self.write(os.path.join(self.folder, 'manifest.jsonl'), manifest)
        return self.write(self.path('run.jsonl'),
                          [{'id': f'line-{i}', 'raw': written} for i, (_, written) in enumerate(pairs)])

    def run_it(self, output, *more, lists=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rc.main([self.folder, '--output', f'r8={output}', *more]
                           + (['--dictionary', self.dictionary, '--lm', self.lm] if lists else []))
        return code, out.getvalue(), err.getvalue()

    def result(self, *args, **more):
        code, out, err = self.run_it(*args, **more)
        self.assertIn(code, (0, 3), err)
        return json.loads(out)


class TheCounts(Set):
    def test_places_characters_and_hits(self):
        got = self.result(self.make([GOOD, BAD, RIGHT]))
        all_of_it = got['outputs']['r8']['all']
        self.assertEqual((all_of_it['recordings'], all_of_it['subjects'], all_of_it['characters'],
                          all_of_it['wrong places']), (3, 3, 10, 2))
        self.assertEqual(all_of_it['per 100 characters'][0], 20.0)
        for order in ('n-gram', 'frequency'):
            self.assertEqual(all_of_it[order]['right word in the first five'], 1.0)
            self.assertEqual(all_of_it[order]['share'][0], 0.5)

    def test_what_was_said_wins(self):
        got = self.result(self.make([GOOD, BAD], said=['', '我有家']))
        self.assertEqual(got['outputs']['r8']['all']['wrong places'], 1)

    def test_other_differences_are_counted_apart(self):
        got = self.result(self.make([('我有問題', '有問題'), ('我有家', '我有 cat')]))['outputs']['r8']['all']
        self.assertEqual((got['wrong places'], got['other differences']),
                         (0, {'latin or number': 1, 'left out': 1}))
        self.assertIsNone(got['n-gram']['share'], 'no place, no share')

    def test_the_output_gets_the_conversion_of_the_program(self):
        got = self.result(self.make([('我有問題', '我有问题')]))
        self.assertEqual(got['outputs']['r8']['all']['wrong places'], 0)

    def test_batches_and_free_speech_apart(self):
        got = self.result(self.make([GOOD, BAD, RIGHT], batch=['1', '2', '2'],
                                    free=[False, True, False]))['outputs']['r8']
        self.assertEqual({k: v['wrong places'] for k, v in got.items()},
                         {'all': 2, 'read': 1, 'free speech': 1, 'batch 1': 1, 'batch 2': 1})

    def test_the_interval_is_over_subjects(self):
        pairs = [GOOD, BAD] * 10
        two = self.result(self.make(pairs, subject=[str(i % 2) for i in range(20)]))
        self.assertEqual(two['outputs']['r8']['all']['frequency']['share'], [0.5, 0.0, 1.0])
        one = self.result(self.make(pairs, subject=['0'] * 20))
        self.assertEqual(one['outputs']['r8']['all']['frequency']['share'], [0.5, None, None])

    def test_only_the_rate_without_a_dictionary_and_several_models(self):
        run = self.make([GOOD, BAD])
        got = self.result(run, '--output', f'r7.1={run}', lists=False)
        self.assertEqual(list(got['outputs']), ['r8', 'r7.1'])
        self.assertEqual(got['outputs']['r7.1']['all']['wrong places'], 2)
        self.assertNotIn('frequency', got['outputs']['r8']['all'])
        self.assertNotIn('list', got)


class TheVerdict(Set):
    def test_none_below_a_hundred_places_but_the_count(self):
        run = self.make([GOOD] * 99)
        code, out, _ = self.run_it(run, '--final')
        self.assertEqual(code, 3)
        self.assertIn('no verdict: 99 wrong places', json.loads(out)['verdict'])
        self.assertEqual(json.loads(out)['outputs']['r8']['all']['wrong places'], 99)

    def test_reached_at_one_half_and_not_below(self):
        self.assertEqual(self.result(self.make([GOOD, BAD] * 50), '--final')['verdict'], 'reached')
        self.assertEqual(self.result(self.make([GOOD, BAD] * 50 + [BAD]), '--final')['verdict'],
                         'not reached')

    def test_nothing_is_judged_unless_it_is_asked_for(self):
        self.assertIn('decide nothing', self.result(self.make([GOOD] * 100))['verdict'])

    def test_it_needs_the_list_that_ships(self):
        code, _, err = self.run_it(self.make([GOOD] * 100), '--final', lists=False)
        self.assertEqual(code, 2)
        self.assertIn('--final', err)

    def test_the_list_is_named(self):
        named = self.result(self.make([GOOD]))['list']
        self.assertEqual(named['judged order'], 'char-ngram')
        self.assertEqual(named['n-gram sha256'], rc.digest(self.lm))
        self.assertEqual(named['dictionary sha256'], rc.digest(self.dictionary))
        self.assertRegex(named['code sha256'], '^[0-9a-f]{64}$')


class NothingOfTheSet(Set):
    """Neither the output, nor the file, nor an error holds a text, an id, a subject or a file name."""

    def nothing_in(self, text):
        self.assertIsNone(re.search('[\u4e00-\u9fff]', text), 'a Han character')
        for word in ('line-', 'secret', 'subject ', 'own-reading', 'a sentence'):
            self.assertNotIn(word, text)

    def test_the_output_and_the_file(self):
        target = self.path('counts.json')
        code, out, err = self.run_it(self.make([GOOD, BAD], batch=['1', 'a sentence about 家']),
                                     '--json', target)
        self.assertEqual((code, err), (0, ''))
        self.assertIn('batch number 2', out)
        self.nothing_in(out)
        with open(target, encoding='utf-8') as f:
            self.assertEqual(f.read(), out)

    def test_errors(self):
        run = self.make([GOOD, BAD])
        for lines, told in (([{'id': 'line-0', 'raw': '我'}], '1 of 2'),
                            ([{'id': 'line-0', 'raw': '我'}] * 2, 'same one'),
                            ([{'id': 'line-0'}, {'id': 'line-1'}], 'none of')):
            code, out, err = self.run_it(self.write(run, lines))
            self.assertEqual((code, out), (2, ''))
            self.assertIn(told, err)
            self.nothing_in(err)
        with open(run, 'w', encoding='utf-8') as f:
            f.write('{"id": "line-0", "raw": 我}')
        code, out, err = self.run_it(run)
        self.assertEqual((code, out), (2, ''))
        self.nothing_in(err)

    def test_an_unexpected_error_does_not_quote_the_text(self):
        with mock.patch.object(rc, 'count', side_effect=RuntimeError('我有問題 line-0')):
            code, out, err = self.run_it(self.make([GOOD]))
        self.assertEqual((code, out), (2, ''))
        self.assertIn('RuntimeError', err)
        self.nothing_in(err)


class TheSetIsClosed(Set):
    """No program that builds, tunes or compares the list reads it."""

    ARGS = {
        'candidate_measure': ['cases', '{out}', '{in}'],
        'candidate_hit_rate': ['{folder}', '--cedict', '{out}'],
        'build_lexicon': ['count', '{in}', '{out}', '--cedict', '{out}', '--name', 'x'],
        'build_candidate_lm': ['{folder}', '{out}'],
        'build_char_ngram': ['check', '{out}', '{out}', '--text', '{in}'],
        'try_candidates': ['--recordings', '{folder}'],
    }

    def test_every_program_refuses(self):
        self.make([GOOD])
        self.assertEqual(set(self.ARGS), set(CLOSED))
        for name, args in self.ARGS.items():
            args = [a.format(folder=self.folder, out=self.path('nothing'),
                             **{'in': os.path.join(self.folder, 'manifest.jsonl')}) for a in args]
            with self.subTest(name), self.assertRaises(SystemExit) as stop:
                importlib.import_module(name).main(args)
            self.assertIn('refused', str(stop.exception))

    def test_every_program_of_the_list_is_here(self):
        """A new one in tools/ has to refuse too, or to be named here with its reason."""
        without = {'reading_count': 'the one that may read it'}
        for name in sorted(os.listdir(os.path.join(REPO, 'tools'))):
            if name.endswith('.py'):
                with open(os.path.join(REPO, 'tools', name), encoding='utf-8') as f:
                    text = f.read()
                if re.search('homophone_candidates|char_ngram|word_frequency', text) \
                        and name[:-3] not in without:
                    self.assertIn('kept_out.check(a)', text, name)

    def test_by_the_name_by_the_mark_by_a_link_and_from_above(self):
        file = self.make([GOOD])
        self.assertFalse(kept_out.holds(file), 'control: beside the set')
        self.assertTrue(kept_out.holds(self.folder))
        self.assertTrue(kept_out.holds(os.path.join(self.folder, 'deep', 'nothing.wav')))
        self.assertTrue(kept_out.holds(self.tmp.name), 'the folder above it')
        link = self.path('innocent')
        os.symlink(self.folder, link)
        self.assertTrue(kept_out.holds(os.path.join(link, 'manifest.jsonl')))
        with tempfile.TemporaryDirectory() as other:
            self.assertFalse(kept_out.holds(other), 'control')
            with open(os.path.join(other, kept_out.MARK), 'w'):
                pass
            self.assertTrue(kept_out.holds(os.path.join(other, 'x.jsonl')))


if __name__ == '__main__':
    unittest.main()
