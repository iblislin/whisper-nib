# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/run_tests_parallel.py (issue #66): discovery, balancing, the summary, and one small
end-to-end run over a synthetic tests tree.

Run: ~/venv/whisper-writer/bin/python -m unittest tests.test_run_tests_parallel
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import run_tests_parallel as rtp  # noqa: E402


def write(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text))


class DiscoverTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        ok = 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n'
        write(os.path.join(self.root, 'test_one.py'), ok)
        write(os.path.join(self.root, 'test_two.py'), ok)
        write(os.path.join(self.root, 'helper.py'), ok)                # not test*.py
        write(os.path.join(self.root, 'test-bad-name.py'), ok)         # not a module name
        write(os.path.join(self.root, 'pkg', '__init__.py'))
        write(os.path.join(self.root, 'pkg', 'test_inner.py'), ok)
        write(os.path.join(self.root, 'plain', 'test_hidden.py'), ok)  # not a package
        write(os.path.join(self.root, 'fixtures', 'test_data.txt'), 'x')

    def tearDown(self):
        self.dir.cleanup()

    def test_finds_what_unittest_discover_finds(self):
        suite = unittest.TestLoader().discover(self.root, top_level_dir=self.root)

        def ids(s):
            for t in s:
                yield from ids(t) if isinstance(t, unittest.TestSuite) else [t.id()]
        from_unittest = sorted({i.rsplit('.', 2)[0] for i in ids(suite)})
        for name in ('test_one', 'test_two', 'pkg.test_inner'):
            sys.modules.pop(name, None)
        self.assertEqual(rtp.discover_modules(self.root), from_unittest)
        self.assertEqual(from_unittest, ['pkg.test_inner', 'test_one', 'test_two'])


class BalanceTest(unittest.TestCase):
    def test_recorded_duration_wins_and_size_is_scaled(self):
        w = rtp.weights(['a', 'b', 'c'], {'a': 10.0, 'b': 30.0},
                        {'a': 1000, 'b': 3000, 'c': 2000})
        self.assertEqual(w['a'], 10.0)
        self.assertEqual(w['b'], 30.0)
        self.assertAlmostEqual(w['c'], 20.0)    # 40 s / 4000 bytes, times 2000 bytes

    def test_without_any_durations_size_orders_the_modules(self):
        w = rtp.weights(['a', 'b'], {}, {'a': 2048, 'b': 1024})
        self.assertGreater(w['a'], w['b'])

    def test_longest_first_onto_the_least_loaded_shard(self):
        weight = {'a': 8, 'b': 7, 'c': 6, 'd': 5, 'e': 4}
        shards = rtp.shard(list(weight), weight, 2)
        self.assertEqual(shards, [['a', 'd', 'e'], ['b', 'c']])
        self.assertEqual(sorted(sum(shards, [])), sorted(weight))

    def test_never_more_shards_than_modules_and_none_empty(self):
        shards = rtp.shard(['a', 'b'], {'a': 1, 'b': 1}, 12)
        self.assertEqual(len(shards), 2)
        self.assertTrue(all(shards))

    def test_durations_file_merges_and_survives_garbage(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'durations.json')
            self.assertEqual(rtp.load_durations(path), {})
            write(path, 'not json')
            self.assertEqual(rtp.load_durations(path), {})
            rtp.save_durations({'a': 1.5, 'b': 2.0}, path)
            rtp.save_durations({'b': 3.0}, path)
            self.assertEqual(rtp.load_durations(path), {'a': 1.5, 'b': 3.0})


def entry(run, failures=(), errors=(), skipped=0):
    return {'seconds': 1.0, 'run': run, 'skipped': skipped, 'expected_failures': 0,
            'unexpected_successes': [],
            'failures': [{'id': i, 'traceback': 'tb ' + i} for i in failures],
            'errors': [{'id': i, 'traceback': 'tb ' + i} for i in errors]}


class SummaryTest(unittest.TestCase):
    def test_totals_and_failing_ids_with_their_module(self):
        results = [
            {'index': 1, 'modules': ['m1', 'm2'], 'seconds': 5.0, 'returncode': 0, 'log': 'l1',
             'report': {'modules': {'m1': entry(3, skipped=1), 'm2': entry(2)}}},
            {'index': 2, 'modules': ['m3'], 'seconds': 4.0, 'returncode': 1, 'log': 'l2',
             'report': {'modules': {'m3': entry(4, failures=['m3.T.test_x'],
                                                errors=['m3.T.test_y'])}}},
        ]
        s = rtp.summarize(results)
        self.assertEqual(s['totals']['run'], 9)
        self.assertEqual(s['totals']['failures'], 1)
        self.assertEqual(s['totals']['errors'], 1)
        self.assertEqual(s['totals']['skipped'], 1)
        self.assertEqual([(p['kind'], p['module'], p['id']) for p in s['problems']],
                         [('failure', 'm3', 'm3.T.test_x'), ('error', 'm3', 'm3.T.test_y')])
        self.assertFalse(s['ok'])
        text = rtp.format_summary(s, 9.0)
        self.assertIn('FAILURE: m3.T.test_x  (module m3, shard 2)', text)
        self.assertIn('Ran 9 tests', text)
        self.assertTrue(text.endswith('FAILED'))

    def test_all_green_is_ok(self):
        s = rtp.summarize([{'index': 1, 'modules': ['m1'], 'seconds': 1.0, 'returncode': 0,
                            'log': 'l', 'report': {'modules': {'m1': entry(2)}}}])
        self.assertTrue(s['ok'])
        self.assertTrue(rtp.format_summary(s, 1.0).endswith('OK'))

    def test_a_crashed_shard_reports_its_unfinished_modules(self):
        s = rtp.summarize([{'index': 3, 'modules': ['m1', 'm2'], 'seconds': 1.0,
                            'returncode': -11, 'log': 'shard-03.log',
                            'report': {'modules': {'m1': entry(2)}}}])
        self.assertFalse(s['ok'])
        self.assertEqual(s['missing'], [{'module': 'm2', 'shard': 3, 'log': 'shard-03.log'}])
        self.assertIn('NO RESULT: module m2', rtp.format_summary(s, 1.0))

    def test_a_nonzero_exit_with_every_test_green_still_fails(self):
        s = rtp.summarize([{'index': 1, 'modules': ['m1'], 'seconds': 1.0, 'returncode': 2,
                            'log': 'l', 'report': {'modules': {'m1': entry(1)}}}])
        self.assertFalse(s['ok'])


class EndToEndTest(unittest.TestCase):
    """Two shards over a synthetic tree: isolation, the exit status, the durations file."""

    def test_run(self):
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            probe = '''
                import os, tempfile, unittest
                class T(unittest.TestCase):
                    def test_env(self):
                        print('ENV', os.environ['HOME'], os.environ['XDG_CONFIG_HOME'],
                              os.environ['XDG_DATA_HOME'], os.environ['XDG_CACHE_HOME'],
                              tempfile.gettempdir(), os.environ['QT_QPA_PLATFORM'])
            '''
            write(os.path.join(tests, 'test_a.py'), probe)
            write(os.path.join(tests, 'test_b.py'), probe)
            write(os.path.join(tests, 'test_c.py'), '''
                import unittest
                class T(unittest.TestCase):
                    def test_bad(self):
                        self.fail('boom')
            ''')
            logs = os.path.join(d, 'logs')
            durations = os.path.join(d, 'durations.json')
            env = {k: v for k, v in os.environ.items()}
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--jobs', '2', '--tests-dir', tests, '--log-dir', logs,
                 '--durations-file', durations],
                capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn('FAILURE: test_c.T.test_bad  (module test_c', proc.stdout)
            self.assertIn('Ran 3 tests', proc.stdout)
            # The shard holding the failure exits 1 itself; the other one exits 0.
            self.assertEqual(sorted(re.findall(r'finished exit=(\d+)', proc.stdout)),
                             ['0', '1'])
            self.assertEqual(sorted(rtp.load_durations(durations)),
                             ['test_a', 'test_b', 'test_c'])
            seen = []
            for name in os.listdir(logs):
                if name.endswith('.log'):
                    with open(os.path.join(logs, name), encoding='utf-8') as handle:
                        seen += [line.split()[1:] for line in handle if line.startswith('ENV')]
            self.assertEqual(len(seen), 2)
            real_home = os.path.expanduser('~')
            for home, config, data, cache, tmp, qpa in seen:
                self.assertEqual(qpa, 'offscreen')
                root = os.path.dirname(home)
                self.assertNotEqual(home, real_home)
                self.assertEqual([config, data, cache, tmp],
                                 [os.path.join(root, s) for s in ('config', 'data', 'cache',
                                                                  'tmp')])
                self.assertFalse(os.path.exists(root), 'the shard sandbox is removed')
            # test_a and test_b ran in different shards (two shards, the failing one alone or
            # with one of them): at least two distinct sandboxes.
            self.assertEqual(len({os.path.dirname(s[0]) for s in seen}), 2)
            with open(os.path.join(logs, 'shard-01.json'), encoding='utf-8') as handle:
                self.assertTrue(json.load(handle)['complete'])


if __name__ == '__main__':
    unittest.main()
