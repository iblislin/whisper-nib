# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#275, condition 1: tools/reading_count.py prints counts and nothing else, and the set that it reads is
closed to every other program of the list (tools/kept_out.py). The set is made with the recorder's own
store. All texts, names and sounds are made up.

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

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import build_char_ngram  # noqa: E402
import kept_out  # noqa: E402
import reading_count as rc  # noqa: E402
from whispernib import lexicon as lx  # noqa: E402
from whispernib.evalset import store  # noqa: E402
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
# read, written: 問提 is one wrong character with its word in the list; 貓 -> 家 is in no list
GOOD, BAD, RIGHT = ('我有問題', '我有問提'), ('我有貓', '我有家'), ('我有家', '我有家')
SOUND = np.zeros(160, np.int16)


class Set(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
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

    def batch(self, pairs, subjects='0-0,1-1,2-999', name='made-up', free=()):
        """(folder, output) of a batch of (read, written) and of free clips, saved by the store."""
        folder = self.path('own-reading-' + name)
        recordings = os.path.join(folder, 'recordings')
        os.makedirs(recordings)
        rows = []
        for line, (read, written) in enumerate(pairs):
            clip = store.save_clip(recordings, kind='read', ref=read, source_wav=None, audio=SOUND,
                                   script_line=line)
            rows.append({'id': clip['id'], 'hyp': 'not this', 'raw': written})
        for i, (ref, written) in enumerate(free):
            sf.write(os.path.join(recordings, f'secret-{i}.wav'), SOUND, 16000)
            clip = store.save_clip(recordings, kind='free', ref=ref, source_wav=f'secret-{i}.wav')
            rows.append({'id': clip['id'], 'raw': written})
        with open(os.path.join(folder, 'subjects.txt'), 'w', encoding='utf-8') as f:
            f.write(subjects + '\n')
        return folder, self.write(self.path(f'run-{name}.jsonl'), rows)

    def run_it(self, folders, output, *more, lists=True, name='r7.1'):
        folders = [folders] if isinstance(folders, str) else folders
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rc.main([*folders, '--output', f'{name}={output}', *more]
                           + (['--dictionary', self.dictionary, '--lm', self.lm] if lists else []))
        return code, out.getvalue(), err.getvalue()

    def result(self, *args, **more):
        code, out, err = self.run_it(*args, **more)
        self.assertIn(code, (0, 3), err)
        return json.loads(out)

    def read(self, *args, **more):
        return self.result(*args, **more)['outputs']['r7.1']['read']


class TheRecorder(Set):
    """What the store says is what counts."""

    def test_an_edited_a_withdrawn_a_said_and_a_free_clip(self):
        folder, run = self.batch([GOOD, GOOD, BAD, RIGHT], free=[GOOD, RIGHT])
        recordings = os.path.join(folder, 'recordings')
        self.assertEqual(self.read(folder, run)['wrong places'], 3, 'control')
        store.update_clip(recordings, 'read-001', '我有問提')           # the last row counts
        self.assertEqual(self.read(folder, run)['wrong places'], 2)
        store.withdraw_clip(recordings, 'read-002')
        got = self.read(folder, run)
        self.assertEqual((got['wrong places'], got['recordings']), (1, 3))
        self.write(os.path.join(folder, 'said.jsonl'),
                   [{'id': 'read-003', 'text': '我有家'}, {'id': 'read-004', 'text': '我有家'}])
        got = self.result(folder, run)
        self.assertEqual(got['references changed to what was said'], 1, 'one of the two is another text')
        self.assertEqual(got['outputs']['r7.1']['read']['wrong places'], 0)
        free = got['outputs']['r7.1']['free speech, not counted in']
        self.assertEqual((free['recordings'], free['wrong places']), (2, 1))

    def test_a_subject_is_a_range_of_lines(self):
        folder, run = self.batch([GOOD, BAD] * 10, subjects='0-9, 10-19')
        self.assertEqual(self.read(folder, run)['subjects'], 2)
        self.assertEqual(self.read(folder, run, '--subjects', '0-3,4-9,10-30')['subjects'], 3)
        for wrong, told in (('0-18', '1 read recordings are in no subject'), ('5-2', 'ranges'),
                            ('0-9,9-19', 'ranges'), ('all', 'ranges')):
            code, _, err = self.run_it(folder, run, '--subjects', wrong)
            self.assertEqual(code, 2)
            self.assertIn(told, err)

    def test_several_batches_with_the_same_ids(self):
        (one, run1), (two, run2) = self.batch([GOOD, RIGHT], name='a'), self.batch([BAD, BAD], name='b')
        got = self.result([one, two], f'{run1},{run2}')['outputs']['r7.1']
        self.assertEqual({k: (v['wrong places'], v['subjects']) for k, v in got.items()},
                         {'read': (3, 4), 'read, batch 1': (1, 2), 'read, batch 2': (2, 2)})


class TheCounts(Set):
    def test_places_characters_and_hits(self):
        got = self.read(*self.batch([GOOD, BAD, RIGHT]))
        self.assertEqual((got['recordings'], got['subjects'], got['characters'], got['wrong places']),
                         (3, 3, 10, 2))
        self.assertEqual(got['per 100 characters'][0], 20.0)
        for order in ('n-gram', 'frequency'):
            self.assertEqual(got[order]['right word in the first five'], 1.0)
            self.assertEqual(got[order]['share'][0], 0.5)

    def test_other_differences_are_counted_apart(self):
        got = self.read(*self.batch([('我有問題', '有問題'), ('我有家', '我有 cat')]))
        self.assertEqual((got['wrong places'], got['other differences']),
                         (0, {'latin or number': 1, 'left out': 1}))
        self.assertIsNone(got['n-gram']['share'], 'no place, no share')

    def test_the_output_gets_the_conversion_of_the_program(self):
        self.assertEqual(self.read(*self.batch([('我有問題', '我有问题')]))['wrong places'], 0)

    def test_the_interval_is_over_subjects(self):
        # subject 0 holds every place with a hit, subject 1 every one without
        folder, run = self.batch([GOOD] * 10 + [BAD] * 10, subjects='0-9,10-19')
        self.assertEqual(self.read(folder, run)['frequency']['share'], [0.5, 0.0, 1.0])
        self.assertEqual(self.read(folder, run, '--subjects', '0-19')['frequency']['share'],
                         [0.5, None, None])

    def test_only_the_rate_without_a_dictionary_and_several_models(self):
        folder, run = self.batch([GOOD, BAD])
        got = self.result(folder, run, '--output', f'r8={run}', lists=False)
        self.assertEqual(list(got['outputs']), ['r7.1', 'r8'])
        self.assertEqual(got['outputs']['r8']['read']['wrong places'], 2)
        self.assertNotIn('frequency', got['outputs']['r7.1']['read'])
        self.assertNotIn('list', got)


class TheVerdict(Set):
    def test_none_below_a_hundred_places_but_the_count(self):
        code, out, _ = self.run_it(*self.batch([GOOD] * 99, free=[GOOD] * 5), '--final')
        self.assertEqual(code, 3, 'the free clips do not make up for it')
        self.assertIn('no verdict: 99 wrong places', json.loads(out)['verdict'])
        self.assertEqual(json.loads(out)['outputs']['r7.1']['read']['wrong places'], 99)

    def test_reached_at_one_half_and_not_below(self):
        self.assertEqual(self.result(*self.batch([GOOD, BAD] * 50, name='a'), '--final')['verdict'],
                         'reached')
        self.assertEqual(self.result(*self.batch([GOOD, BAD] * 50 + [BAD], name='b', free=[GOOD] * 9),
                                     '--final')['verdict'], 'not reached')

    def test_nothing_is_judged_unless_it_is_asked_for(self):
        self.assertIn('decide nothing', self.result(*self.batch([GOOD] * 100))['verdict'])

    def test_only_r71_is_judged_whatever_the_order(self):
        folder, good = self.batch([GOOD] * 100)
        code, _, err = self.run_it(folder, good, '--final', name='r8')
        self.assertEqual(code, 2)
        self.assertIn('named r7.1', err)
        with open(good, encoding='utf-8') as f:
            rows = [json.loads(line) | {'raw': '我有家題'} for line in f]
        bad = self.write(self.path('bad.jsonl'), rows)
        got = self.result(folder, good, '--output', f'r7.1={bad}', '--final', name='r8')
        self.assertEqual(got['verdict'], 'not reached', 'r8 stands first and would reach it')

    def test_it_needs_the_list_that_ships(self):
        code, _, err = self.run_it(*self.batch([GOOD] * 2), '--final', lists=False)
        self.assertEqual(code, 2)
        self.assertIn('--final', err)

    def test_the_list_is_named(self):
        named = self.result(*self.batch([GOOD]))['list']
        self.assertEqual(named['judged order'], 'char-ngram')
        self.assertEqual(named['n-gram sha256'], rc.digest(self.lm))
        self.assertEqual(named['dictionary sha256'], rc.digest(self.dictionary))
        self.assertRegex(named['code sha256'], '^[0-9a-f]{64}$')


class NothingOfTheSet(Set):
    """Neither the output, nor the file, nor an error holds a text, an id or a file name."""

    def nothing_in(self, text):
        self.assertIsNone(re.search('[\u4e00-\u9fff]', text), 'a Han character')
        for word in ('read-0', 'free-0', 'secret', 'own-reading', 'made-up'):
            self.assertNotIn(word, text)

    def test_the_output_and_the_file(self):
        target = self.path('counts.json')
        code, out, err = self.run_it(*self.batch([GOOD, BAD], free=[GOOD]), '--json', target)
        self.assertEqual((code, err), (0, ''))
        self.nothing_in(out)
        with open(target, encoding='utf-8') as f:
            self.assertEqual(f.read(), out)

    def test_errors(self):
        folder, run = self.batch([GOOD, BAD])
        for lines, told in (([{'id': 'read-001', 'raw': '我'}], '1 of 2'),
                            ([{'id': 'read-001', 'raw': '我'}] * 2, 'same one'),
                            ([{'id': 'read-001'}, {'id': 'read-002'}], 'none of')):
            code, out, err = self.run_it(folder, self.write(run, lines))
            self.assertEqual((code, out), (2, ''))
            self.assertIn(told, err)
            self.nothing_in(err)
        said = self.write(os.path.join(folder, 'said.jsonl'), [{'id': 'read-009', 'text': '我'}])
        self.assertIn('1 lines name no recording', self.run_it(folder, run)[2])
        os.remove(said)
        with open(run, 'w', encoding='utf-8') as f:
            f.write('{"id": "read-001", "raw": 我}')
        code, out, err = self.run_it(folder, run)
        self.assertEqual((code, out), (2, ''))
        self.nothing_in(err)
        self.assertIn('no recordings', self.run_it(self.path('nowhere'), run)[2])

    def test_an_unexpected_error_does_not_quote_the_text(self):
        with mock.patch.object(rc, 'count', side_effect=RuntimeError('我有問題 read-001')):
            code, out, err = self.run_it(*self.batch([GOOD]))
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
        'sound_exchanges': ['--dictionary', '{out}', '--model', 'x={in}'],
        'taught_row_measure': ['{in}', '--dictionary', '{out}', '--frequency', '--draw', 'dev'],
    }

    def test_every_program_refuses(self):
        folder, _ = self.batch([GOOD])
        for name, args in self.ARGS.items():
            args = [a.format(folder=os.path.join(folder, 'recordings'), out=self.path('nothing'),
                             **{'in': os.path.join(folder, 'said.jsonl')}) for a in args]
            with self.subTest(name), self.assertRaises(SystemExit) as stop:
                importlib.import_module(name).main(args)
            self.assertIn('refused', str(stop.exception))

    def test_every_program_of_the_list_is_here(self):
        """A new one in tools/ has to refuse too, or to be named here with its reason."""
        without = {'reading_count': 'the one that may read it',
                   'readme_screenshots': 'shows the list for four sentences of its own, reads no recordings',
                   'why_not_offered': 'the words of its command line and of the dictionary, reads no recordings',
                   'same_sound_count': 'words of the dictionary and invented names, reads no recordings',
                   'build_terms': 'makes a word list from two pinned open data files, reads no recordings'}
        for name in sorted(os.listdir(os.path.join(REPO, 'tools'))):
            if name.endswith('.py') and name[:-3] not in without:
                with open(os.path.join(REPO, 'tools', name), encoding='utf-8') as f:
                    text = f.read()
                if re.search('homophone_candidates|char_ngram|word_frequency', text):
                    self.assertIn('kept_out.check(a)', text, name)
                    self.assertIn(name[:-3], self.ARGS)

    def test_by_the_name_by_the_mark_by_a_link_and_from_above(self):
        folder, output = self.batch([GOOD])
        self.assertFalse(kept_out.holds(output), 'control: beside the set')
        self.assertTrue(kept_out.holds(folder))
        self.assertTrue(kept_out.holds(os.path.join(folder, 'deep', 'nothing.wav')))
        self.assertTrue(kept_out.holds(self.tmp.name), 'the folder above it')
        link = self.path('innocent')
        os.symlink(folder, link)
        self.assertTrue(kept_out.holds(os.path.join(link, 'recordings')))
        with tempfile.TemporaryDirectory() as other:
            self.assertFalse(kept_out.holds(other), 'control')
            with open(os.path.join(other, kept_out.MARK), 'w'):
                pass
            self.assertTrue(kept_out.holds(os.path.join(other, 'x.jsonl')))


if __name__ == '__main__':
    unittest.main()
