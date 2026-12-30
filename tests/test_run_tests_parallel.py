# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/run_tests_parallel.py (issue #66): discovery, balancing, the summary, and one small
end-to-end run over a synthetic tests tree.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_tests_parallel
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import run_tests_parallel as rtp  # noqa: E402


def write(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text))


# What a shard sets for glibc's heap (#268); a test of it starts from an environment without them.
HEAP_VARIABLES = ('MALLOC_PERTURB_', 'GLIBC_TUNABLES')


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


class TimingMarkerTest(unittest.TestCase):
    def test_only_a_module_level_false_marks_a_module(self):
        with tempfile.TemporaryDirectory() as d:
            cases = {
                'test_marked': 'import os\nPARALLEL_SAFE = False\n',
                'test_marked_comment': 'PARALLEL_SAFE=False  # timing\n',
                'test_true': 'PARALLEL_SAFE = True\n',
                'test_indented': 'class T:\n    PARALLEL_SAFE = False\n',
                'test_commented_out': '# PARALLEL_SAFE = False\n',
                'test_other_name': 'PARALLEL_SAFE_X = False\nNOT_PARALLEL_SAFE = False\n',
                'test_plain': 'import unittest\n',
            }
            for name, text in cases.items():
                write(os.path.join(d, name + '.py'), text)
            write(os.path.join(d, 'pkg', '__init__.py'))
            write(os.path.join(d, 'pkg', 'test_inner.py'), 'PARALLEL_SAFE = False\n')
            self.assertEqual(rtp.timing_modules(sorted(cases) + ['pkg.test_inner'], d),
                             ['test_marked', 'test_marked_comment', 'pkg.test_inner'])

    def test_marked_modules_leave_the_shards_and_run_one_each(self):
        weight = {'a': 5, 'b': 4, 'c': 3, 't1': 9, 't2': 1}
        shards, serial = rtp.plan_runs(sorted(weight), weight, 2, ['t2', 't1'])
        self.assertEqual(sorted(sum(shards, [])), ['a', 'b', 'c'])
        self.assertEqual(serial, [['t1'], ['t2']])

    def test_a_marker_outside_the_selection_is_ignored(self):
        shards, serial = rtp.plan_runs(['a'], {'a': 1}, 4, ['t1'])
        self.assertEqual((shards, serial), ([['a']], []))

    def test_only_marked_modules_means_no_parallel_phase(self):
        self.assertEqual(rtp.plan_runs(['t1'], {'t1': 1}, 4, ['t1']), ([], [['t1']]))

    def test_the_real_timing_modules_are_marked(self):
        modules = rtp.discover_modules()
        self.assertEqual(rtp.timing_modules(modules),
                         ['test_label_saving', 'test_numerals', 'test_opencc_cache', 'test_semantic_states',
                          'test_server_bench', 'test_stall_probe'])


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

    def test_a_module_level_skip_is_counted_and_reported_with_its_reason(self):
        skipped = dict(entry(0, skipped=1), skip_reason='needs numpy')
        s = rtp.summarize([{'index': 2, 'modules': ['m1', 'm2'], 'seconds': 1.0,
                            'returncode': 0, 'log': 'l',
                            'report': {'modules': {'m1': entry(2), 'm2': skipped}}}])
        self.assertTrue(s['ok'])
        self.assertEqual(s['totals']['skipped'], 1)
        self.assertEqual(s['module_skips'],
                         [{'module': 'm2', 'shard': 2, 'reason': 'needs numpy'}])
        self.assertIn('SKIPPED MODULE: m2  (shard 2): needs numpy',
                      rtp.format_summary(s, 1.0))

    def test_each_skipped_test_is_named_with_its_reason_in_an_order_that_two_runs_share(self):
        skips = [{'id': 'm1.T.test_b', 'reason': 'needs a phone'}, {'id': 'm2.T.test_a', 'reason': 'needs a model'}]
        results = [{'index': i, 'modules': [skip['id'][:2]], 'seconds': 1.0, 'returncode': 0, 'log': 'l',
                    'report': {'modules': {skip['id'][:2]: dict(entry(1, skipped=1), skip_details=[skip])}}}
                   for i, skip in enumerate(skips, 1)]
        for order in (results, results[::-1]):
            self.assertIn('\nSKIPPED: m2.T.test_a: needs a model\nSKIPPED: m1.T.test_b: needs a phone\n',
                          rtp.format_summary(rtp.summarize(order), 1.0))


class EndToEndTest(unittest.TestCase):
    """Two shards over a synthetic tree: isolation, the exit status, the durations file."""

    def test_a_timing_module_runs_alone_after_the_parallel_shards(self):
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            stamps = os.path.join(d, 'stamps.txt')
            body = '''
                import time, unittest
                {marker}
                class T(unittest.TestCase):
                    def test_x(self):
                        with open({stamps!r}, 'a') as h:
                            h.write('{name} start %f\\n' % time.time())
                        # a parallel module stays until its partner has started: no fixed time is
                        # long enough on a loaded host. Run one after the other, it gives up
                        end = time.time() + 20
                        while {partner!r} not in open({stamps!r}).read() and time.time() < end:
                            time.sleep(0.02)
                        with open({stamps!r}, 'a') as h:
                            h.write('{name} end %f\\n' % time.time())
            '''
            for name, marker, partner in (('test_p1', '', 'test_p2 start'),
                                          ('test_p2', '', 'test_p1 start'),
                                          ('test_t1', 'PARALLEL_SAFE = False', ''),
                                          ('test_t2', 'PARALLEL_SAFE = False', '')):
                write(os.path.join(tests, name + '.py'),
                      textwrap.dedent(body).format(marker=marker, stamps=stamps, name=name,
                                                   partner=partner))
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--jobs', '4', '--tests-dir', tests, '--log-dir', os.path.join(d, 'logs'),
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('2 parallel shards, then 2 timing module(s) alone '
                          '(test_t1 test_t2)', proc.stdout)
            self.assertIn('Ran 4 tests', proc.stdout)
            with open(stamps, encoding='utf-8') as handle:
                t = {(n, k): float(v) for n, k, v in (line.split() for line in handle)}
            self.assertEqual(len(t), 8)
            parallel_end = max(t['test_p1', 'end'], t['test_p2', 'end'])
            # The two parallel modules overlapped (they did run in parallel) ...
            self.assertLess(max(t['test_p1', 'start'], t['test_p2', 'start']),
                            min(t['test_p1', 'end'], t['test_p2', 'end']))
            # ... and each timing module started after both had finished, the second
            # after the first ended.
            self.assertGreater(t['test_t1', 'start'], parallel_end)
            self.assertGreater(t['test_t2', 'start'], t['test_t1', 'end'])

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


class AHungTestTest(unittest.TestCase):
    """#194: a shard held in one test, in a lock or a C++ call that no `assert_within` can reach,
    sat for 35 minutes at 0.3 % CPU with nothing in its log but the name of the test. Now the
    shard dumps every thread's stack and ends when one test passes the per-test limit, and the
    summary names the module that got no result."""

    def test_a_test_that_never_returns_ends_the_shard_with_every_stack(self):
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            write(os.path.join(tests, 'test_blocks.py'), '''
                import threading, unittest
                class T(unittest.TestCase):
                    def test_fine(self):
                        pass

                    def test_waits_for_ever(self):
                        self.worker = threading.Thread(target=self.park_in_a_worker, daemon=True,
                                                       name='parked-worker')
                        self.worker.start()
                        threading.Event().wait()

                    def park_in_a_worker(self):
                        threading.Event().wait()
            ''')
            write(os.path.join(tests, 'test_after.py'), '''
                import unittest
                class T(unittest.TestCase):
                    def test_fine(self):
                        pass
            ''')
            logs = os.path.join(d, 'logs')
            env = dict(os.environ, WW_TEST_LIMIT_S='3')
            started = time.monotonic()
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--jobs', '2', '--tests-dir', tests, '--log-dir', logs,
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, env=env, timeout=60)
            self.assertLess(time.monotonic() - started, 50)
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn('NO RESULT: module test_blocks', proc.stdout)
            with open(os.path.join(logs, 'shard-01.log'), encoding='utf-8') as handle:
                log = handle.read()
            logs_text = log
            if 'test_waits_for_ever' not in log:                 # the blocked module is shard 2
                with open(os.path.join(logs, 'shard-02.log'), encoding='utf-8') as handle:
                    logs_text = handle.read()
            self.assertIn('Timeout (0:00:03)', logs_text)
            self.assertIn('park_in_a_worker', logs_text, 'the stack of the OTHER thread')
            self.assertIn('test_waits_for_ever', logs_text, 'the stack of the test thread')
            # control: the module that was not blocked reported, so the shard that
            # ended was the blocked one only
            self.assertIn('test_after', proc.stdout)
            self.assertNotIn('NO RESULT: module test_after', proc.stdout)

    def test_the_limit_is_for_one_test_not_for_the_time_between_two_modules(self):
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            # the shard runs the bigger file first (plan_runs weighs a module by its size)
            write(os.path.join(tests, 'test_a_first.py'), '''
                import unittest
                # ''' + 'padding ' * 100 + '''
                class T(unittest.TestCase):
                    def test_fine(self):
                        pass
            ''')
            write(os.path.join(tests, 'test_b_slow_import.py'), '''
                import time, unittest
                time.sleep(5)           # longer than the limit, and no test is running
                class T(unittest.TestCase):
                    def test_fine(self):
                        pass
            ''')
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--jobs', '1', '--tests-dir', tests, '--log-dir', os.path.join(d, 'logs'),
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, env=dict(os.environ, WW_TEST_LIMIT_S='3'),
                timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 2 tests', proc.stdout)


class ADeadShardTest(unittest.TestCase):
    """A shard died with exit -11 on 2026-12-23, and all that was left was its number."""

    DIES = '''
        import ctypes, os, signal, sys, unittest
        class T(unittest.TestCase):
            def test_a_fine(self):
                print('A LINE OF OUTPUT', file=sys.stderr)

            def test_b_dies_here(self):
                if sys.platform.startswith('linux'):
                    ctypes.CDLL(None).prctl(4, 0)       # PR_SET_DUMPABLE: on purpose, so no core
                os.kill(os.getpid(), {signal})
    '''

    def run_it(self, signal, **environment):
        env = {k: v for k, v in os.environ.items() if k not in HEAP_VARIABLES}
        env.update(environment)
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            write(os.path.join(tests, 'test_dies.py'), self.DIES.replace('{signal}', signal))
            write(os.path.join(tests, 'test_lives.py'), '''
                import unittest
                class T(unittest.TestCase):
                    def test_fine(self):
                        pass
            ''')
            done = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--jobs', '2', '--tests-dir', tests, '--log-dir', os.path.join(d, 'logs'),
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count(' DIED, '), 1, 'the other shard lives')
        return done.stdout[done.stdout.index(' DIED, '):]

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_the_summary_shows_the_stack(self):
        text = self.run_it('signal.SIGSEGV')
        self.assertTrue(text.startswith(' DIED, probably in test_dies.'), text[:80])
        self.assertIn('Fatal Python error: Segmentation fault', text)
        self.assertIn('in test_b_dies_here', text)
        self.assertLess(text.index('in test_b_dies_here'), text.index('NO RESULT: module test_dies'))
        self.assertTrue(text.rstrip().endswith('FAILED'), 'the verdict stays the last line')

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_without_a_stack_it_shows_the_last_lines(self):
        text = self.run_it('signal.SIGKILL')        # nothing can be written then
        self.assertNotIn('Fatal Python error', text)
        self.assertIn('A LINE OF OUTPUT', text)
        self.assertIn('test_b_dies_here', text)

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_it_names_every_test_that_had_failed(self):
        """Their results die with the shard, and the guilty one may be among them."""
        dies = self.DIES.replace('def test_a_fine(self):', '''def test_a1(self):
                self.fail('plain')

            def test_a2(self):
                print('IT PRINTED', file=sys.stderr)
                raise ValueError

            def test_a3(self):
                """It has a docstring."""
                self.fail('x')

            def test_a4(self):
                with self.subTest(n=4):
                    self.fail('x')

            def test_a5_fine(self):
                for n in range(200):
                    print('line', n, file=sys.stderr)

            def test_a6_fine(self):''')
        for signal in ('signal.SIGSEGV', 'signal.SIGKILL'):
            with self.subTest(signal), mock.patch.object(type(self), 'DIES', dies):
                lines = self.run_it(signal).splitlines()
                begin = lines.index('These tests had failed:') + 1
                self.assertEqual(lines[begin:lines.index('', begin)], [
                    'FAIL: test_a1 (test_dies.T.test_a1)', 'ERROR: test_a2 (test_dies.T.test_a2)',
                    'FAIL: test_a3 (test_dies.T.test_a3)', 'FAIL: test_a4 (test_dies.T.test_a4) (n=4)'])
        self.assertNotIn('These tests had failed:', self.run_it('signal.SIGKILL'),
                         'control: none failed')

    def test_a_failure_just_before_the_end_is_named_too(self):
        """Its verdict is among the last lines, but its name stands above them."""
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, 'log')
            write(log, '\n'.join(['test_x (m.T.test_x) ... it printed', *['more'] * rtp.CRASH_TAIL, 'FAIL']))
            self.assertIn('FAIL: test_x (m.T.test_x)', rtp.crash_text(log).splitlines())

    def test_a_failure_of_a_module_that_was_over_is_named_once(self):
        self.assertEqual(rtp.failed_tests(
            ['test_x (m.T.test_x) ... FAIL', '', '=' * 70, 'FAIL: test_x (m.T.test_x)', '-' * 70,
             'ERROR: something else', 'Ran 1 test']), ['FAIL: test_x (m.T.test_x)'])

    @unittest.skipIf(sys.platform == 'win32', 'no such signals')
    def test_the_summary_says_how_freed_memory_was_filled(self):
        for name, environment, values in (
                ('the default', {}, ('165', 'glibc.malloc.tcache_count=0')),
                ("the caller's", {'MALLOC_PERTURB_': '90', 'GLIBC_TUNABLES': 'glibc.malloc.arena_max=2'},
                 ('90', 'glibc.malloc.arena_max=2'))):
            with self.subTest(name):
                text = self.run_it('signal.SIGKILL', **environment)
                said = [line for line in text.splitlines() if 'to repeat it' in line]
                self.assertEqual(said, ['It ran with MALLOC_PERTURB_={} GLIBC_TUNABLES={} (glibc fills freed '
                                        'memory); set the same to repeat it.'.format(*values)])

    def test_which_part_of_the_log(self):
        report = ['Fatal Python error: Aborted', 'Current thread:', '  File "x.py"']
        lines = [f'line {n}' for n in range(rtp.CRASH_LINES + 100)]
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, 'log')
            for name, content, wanted in (
                    ('a report at the end', lines + report, lines[-rtp.CRASH_BEFORE:] + report),
                    ("a child's report long before", report + lines, lines[-rtp.CRASH_TAIL:]),
                    ('a child\'s and its own', report + lines + report,
                     lines[-rtp.CRASH_BEFORE:] + report),
                    ('a short log', ['one'], ['one'])):
                with self.subTest(name):
                    write(log, '\n'.join(content))
                    self.assertEqual(rtp.crash_text(log).splitlines(), wanted)
            self.assertIn('cannot be read', rtp.crash_text(os.path.join(d, 'gone')))

    def test_one_that_dies_after_its_last_test(self):
        s = rtp.summarize([{'index': 4, 'modules': ['m1'], 'seconds': 1.0, 'returncode': -11,
                            'log': os.devnull, 'report': {'modules': {'m1': entry(1)}}}])
        self.assertIn('SHARD 4 DIED, after its last test.', rtp.format_summary(s, 1.0))


class WhyAModuleWasSlowTest(unittest.TestCase):
    """Each module's line has the time it computed and the time it waited for a CPU (#135)."""

    def test_the_text(self):
        self.assertEqual(rtp.times_text((1.0, 2.0), (3.25, 12.0)), 'cpu 2.2 waited 10.0')
        self.assertEqual(rtp.times_text((1.0, None), (3.0, None)), 'cpu 2.0', 'a system without it')

    def test_what_the_system_says(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'schedstat')
            write(path, '5000000000 2500000000 77\n')
            self.assertEqual(rtp.cpu_times(path)[1], 2.5)
            write(path, '')
            self.assertIsNone(rtp.cpu_times(path)[1])
            self.assertIsNone(rtp.cpu_times(os.path.join(d, 'none'))[1])

    @unittest.skipUnless(os.path.exists('/proc/self/schedstat'), 'Linux')
    def test_a_process_that_shares_its_core_waits(self):
        """The control: two busy processes on one core, each waits about as long as it computes."""
        code = textwrap.dedent(f'''
            import os, sys, time
            sys.path.insert(0, {os.path.join(REPO, 'tools')!r})
            import run_tests_parallel as rtp
            os.sched_setaffinity(0, {{min(os.sched_getaffinity(0))}})
            if os.fork() == 0:
                end = time.monotonic() + 30
                while os.getppid() != 1 and time.monotonic() < end:
                    pass
                os._exit(0)
            before = rtp.cpu_times()
            while rtp.cpu_times()[0] - before[0] < 0.3:
                pass
            print(rtp.cpu_times()[1] - before[1])
            os.kill(0, 9)
            ''')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              start_new_session=True, timeout=60, env=dict(os.environ, PYTHONUNBUFFERED='1'))
        self.assertGreater(float(done.stdout), 0.1, done.stderr)


class FreedMemoryTest(unittest.TestCase):
    """#268: glibc overwrites what a shard frees, so that a use of freed memory crashes near its
    cause instead of rarely."""

    DEFAULTS = ['165', 'glibc.malloc.tcache_count=0']

    def run_a_shard(self, body, **environment):
        """The lines `SEEN <json>` that the one test `body` writes into its shard's log."""
        env = {k: v for k, v in os.environ.items() if k not in HEAP_VARIABLES}
        env.update(environment)
        with tempfile.TemporaryDirectory() as d:
            tests = os.path.join(d, 'tests')
            write(os.path.join(tests, 'test_looks.py'), body)
            logs = os.path.join(d, 'logs')
            done = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--tests-dir', tests, '--log-dir', logs,
                 '--durations-file', os.path.join(d, 'durations.json')],
                capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            with open(os.path.join(logs, 'shard-01.log'), encoding='utf-8') as handle:
                return [json.loads(found) for found in re.findall(r'SEEN (.*)', handle.read())]

    def seen_by_a_shard(self, **environment):
        """The two variables as a test sees them, and as a child process of the test does."""
        return self.run_a_shard('''
            import json, os, subprocess, sys, unittest
            NAMES = ('MALLOC_PERTURB_', 'GLIBC_TUNABLES')
            LOOK = 'import json, os; print(json.dumps([os.environ.get(n) for n in %r]))' % (NAMES,)
            class T(unittest.TestCase):
                def test_look(self):
                    mine = [os.environ.get(n) for n in NAMES]
                    child = subprocess.run([sys.executable, '-c', LOOK],
                                           capture_output=True, text=True).stdout
                    print('SEEN', json.dumps([mine, json.loads(child)]), file=sys.stderr)
        ''', **environment)

    def test_every_shard_and_its_children_get_it(self):
        self.assertEqual(self.seen_by_a_shard(), [[self.DEFAULTS, self.DEFAULTS]])

    def test_the_callers_own_values_win(self):
        for values in (['90', 'glibc.malloc.arena_max=2'],      # other tunables: left alone
                       ['0', '']):                              # both off
            with self.subTest(values):
                seen = self.seen_by_a_shard(MALLOC_PERTURB_=values[0], GLIBC_TUNABLES=values[1])
                self.assertEqual(seen, [[values, values]])

    @unittest.skipUnless(platform.libc_ver()[0] == 'glibc', 'a glibc setting')
    def test_a_small_block_is_overwritten_the_first_time_it_is_freed(self):
        # without the tunable glibc keeps it, as it was, in the thread's cache
        self.assertEqual(self.run_a_shard('''
            import ctypes, json, sys, unittest
            class T(unittest.TestCase):
                def test_free(self):
                    libc = ctypes.CDLL(None)
                    libc.malloc.restype = ctypes.c_void_p
                    libc.free.argtypes = [ctypes.c_void_p]
                    block = libc.malloc(200)
                    ctypes.memset(block, 7, 200)
                    libc.free(block)
                    left = list(ctypes.string_at(block + 40, 4))    # (past the allocator's own links)
                    print('SEEN', json.dumps(left), file=sys.stderr)
        '''), [[165] * 4])


class ModuleImportTest(unittest.TestCase):
    """A module that raises while it is imported (issue #24): SkipTest skips the module and
    the shard keeps running; any other exception is still an error, never a skip."""

    OK_MODULE = '''
        import unittest
        class T(unittest.TestCase):
            def test_x(self):
                pass
    '''

    def run_tree(self, d, **modules):
        tests = os.path.join(d, 'tests')
        for name, text in modules.items():
            write(os.path.join(tests, name + '.py'), text)
        write(os.path.join(tests, 'test_after.py'), self.OK_MODULE)
        return subprocess.run(
            [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
             '--jobs', '1', '--tests-dir', tests, '--log-dir', os.path.join(d, 'logs'),
             '--durations-file', os.path.join(d, 'durations.json')],
            capture_output=True, text=True, timeout=120)

    def test_a_module_level_skiptest_skips_the_module_and_the_shard_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_needs_dep='''
                import unittest
                raise unittest.SkipTest('optional dependency not installed')
            ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 1 tests', proc.stdout)
            self.assertIn('failures=0 errors=0 skipped=1 expected_failures=0', proc.stdout)
            self.assertIn('no_result_modules=0', proc.stdout)
            self.assertIn('SKIPPED MODULE: test_needs_dep', proc.stdout)
            self.assertIn('optional dependency not installed', proc.stdout)
            self.assertNotIn('NO RESULT', proc.stdout)
            self.assertTrue(proc.stdout.rstrip().endswith('OK'), proc.stdout)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                modules = json.load(handle)['modules']
            self.assertEqual(modules['test_needs_dep']['skipped'], 1)
            self.assertEqual(modules['test_after']['run'], 1)

    def test_one_modules_fomantic_configuration_does_not_leak_into_the_next(self):
        # fomantic-qt freezes its root em and font family at the first widget; a later module
        # that applies the theme (configure(em_px=...)) used to fail with "must be called before
        # the first widget" when it ran after one that had built a widget at the defaults.
        try:
            import fomantic_qt  # noqa: F401
        except ImportError:
            self.skipTest('fomantic_qt is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            # the bigger module runs first (longest first), so the freezer comes before the
            # configurer
            proc = self.run_tree(
                d,
                test_a_freezes='''
                    import unittest
                    import fomantic_qt.config as config

                    class T(unittest.TestCase):
                        def test_first_read_freezes(self):
                            config.css_px(14)
                            self.assertTrue(config._frozen)
                ''' + '                    # padding\n' * 400,
                test_b_configures='''
                    import unittest
                    import fomantic_qt

                    class T(unittest.TestCase):
                        def test_configure_is_allowed_again(self):
                            fomantic_qt.configure(em_px=17.0, family='Lato')
            ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('failures=0 errors=0', proc.stdout)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                order = list(json.load(handle)['modules'])
            self.assertLess(order.index('test_a_freezes'), order.index('test_b_configures'))

    def test_what_a_module_scheduled_with_deletelater_is_deleted_before_the_next_module(self):
        # unittest runs no event loop, so `addCleanup(widget.deleteLater)` kept the widget (and
        # its timers) alive into the next module of the shard
        try:
            import PySide6.QtCore  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(
                d,
                test_a_schedules='''
                    import sys
                    import unittest
                    from PySide6.QtCore import QObject
                    from PySide6.QtWidgets import QApplication

                    APP = QApplication.instance() or QApplication(sys.argv)
                    GONE = []
                    KEPT = []       # the wrapper stays alive, as a widget held by a window does

                    class T(unittest.TestCase):
                        def test_schedule_a_deletion(self):
                            leftover = QObject()
                            KEPT.append(leftover)
                            leftover.destroyed.connect(lambda *_: GONE.append(True))
                            self.addCleanup(leftover.deleteLater)
                            sys.modules['scheduled_deletion_probe'] = GONE
                ''',
                test_b_checks='''
                    import sys
                    import unittest

                    class T(unittest.TestCase):
                        def test_it_was_deleted(self):
                            self.assertEqual(sys.modules['scheduled_deletion_probe'], [True])
                ''')
            order = os.path.join(d, 'logs', 'shard-01.json')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(order, encoding='utf-8') as handle:
                names = list(json.load(handle)['modules'])
            self.assertLess(names.index('test_a_schedules'), names.index('test_b_checks'))

    def test_it_is_deleted_before_the_next_test_of_the_module(self):
        # #135: the 45 windows of one module, deleted together, took minutes; one by one they do not
        try:
            import PySide6.QtCore  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_a_schedules='''
                import sys
                import unittest
                from PySide6.QtCore import QObject
                from PySide6.QtWidgets import QApplication

                APP = QApplication.instance() or QApplication(sys.argv)
                GONE = []
                KEPT = []
                SEEN = []

                class T(unittest.TestCase):
                    def run(self, result=None):
                        # as tests/modal_guard.py does: the first cleanup, so the last to run
                        self.addCleanup(lambda: SEEN.append(list(GONE)))
                        return super().run(result)

                    def test_1_schedule_a_deletion(self):
                        for name in ('window', 'its helper'):
                            KEPT.append(QObject())
                            KEPT[-1].destroyed.connect(lambda *_, name=name: GONE.append(name))
                        KEPT[0].destroyed.connect(KEPT[1].deleteLater)
                        self.addCleanup(KEPT[0].deleteLater)
                        self.addCleanup(lambda: self.assertEqual(GONE, []))     # control: not by itself

                    def test_2_it_was_deleted(self):
                        self.assertEqual(GONE, ['window', 'its helper'])
                        self.assertEqual(SEEN, [GONE])
            ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 3 tests', proc.stdout)

    def test_a_module_that_ends_in_a_dictation_does_not_stop_the_transcripts_of_the_next(self):
        """2026-12-29: a test of the program's status left the engine's gate paused, and a transcript in a later
        module of the shard waited for its turn until the shard was ended after 300 s."""
        module = f'''
                import sys
                import unittest
                sys.path.insert(0, {os.path.join(REPO, 'src')!r})
                from whispernib import engine_gate

                class T(unittest.TestCase):
                    def test_gets_its_turn_and_leaves_it_paused(self):
                        self.assertEqual(engine_gate.GATE.state()['paused_reasons'], [])
                        engine_gate.GATE.set_paused('dictation', True)
        '''
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_a=module, test_b=module)       # whichever of them comes second
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('Ran 3 tests', proc.stdout)

    def test_a_timer_that_was_freed_on_another_thread_fails_the_test(self):
        """#513: Qt only says it, and the process dies later in a test without a fault."""
        try:
            import PySide6.QtCore  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_a='''
                import sys
                import threading
                import unittest
                from PySide6.QtCore import QObject, QTimer
                from PySide6.QtWidgets import QApplication

                APP = QApplication.instance() or QApplication(sys.argv)

                class T(unittest.TestCase):
                    def drop(self, on_a_worker):
                        owner = QObject()
                        QTimer(owner).start(3600 * 1000)
                        held = [owner]
                        del owner
                        if on_a_worker:
                            thread = threading.Thread(target=held.clear)
                            thread.start()
                            thread.join()

                    def test_1_here(self):
                        self.drop(False)

                    def test_2_on_a_worker(self):
                        self.drop(True)

                    def test_3_here_again(self):
                        self.drop(False)
            ''')
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                entry = json.load(handle)['modules']['test_a']
        self.assertEqual([e['id'] for e in entry['errors']], ['test_a.T.test_2_on_a_worker'], proc.stdout)
        self.assertIn('another thread', entry['errors'][0]['traceback'])
        self.assertNotEqual(proc.returncode, 0)

    def test_what_a_collected_widget_schedules_is_deleted_before_the_next_module(self):
        # an animation's helper goes with deleteLater() when its widget is destroyed (live_animation)
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(
                d,
                test_a_leaks='''
                    import gc
                    import sys
                    import unittest
                    from PySide6.QtCore import QObject
                    from PySide6.QtWidgets import QApplication, QWidget

                    APP = QApplication.instance() or QApplication(sys.argv)
                    GONE = []

                    class T(unittest.TestCase):
                        def test_leave_a_cycle(self):
                            gc.disable()        # only the runner may collect it
                            widget, helper = QWidget(), QObject(APP)
                            widget.itself = widget
                            helper.destroyed.connect(lambda *_: GONE.append(True))
                            widget.destroyed.connect(helper.deleteLater)
                            sys.modules['helper_probe'] = GONE
                ''',
                test_b_checks='''
                    import sys
                    import unittest

                    class T(unittest.TestCase):
                        def test_it_was_deleted(self):
                            self.assertEqual(sys.modules['helper_probe'], [True])
                ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                names = list(json.load(handle)['modules'])
            self.assertLess(names.index('test_a_leaks'), names.index('test_b_checks'))

    def test_a_widget_left_in_a_cycle_is_destroyed_before_the_next_module(self):
        # #134: otherwise the collector frees it at a moment nobody chose, in a later module
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(
                d,
                test_a_leaks='''
                    import gc
                    import sys
                    import unittest
                    from PySide6.QtWidgets import QApplication, QWidget

                    APP = QApplication.instance() or QApplication(sys.argv)
                    GONE = []

                    class T(unittest.TestCase):
                        def test_leave_a_cycle(self):
                            gc.disable()        # only the runner may collect it
                            widget = QWidget()
                            widget.itself = widget
                            widget.destroyed.connect(lambda *_: GONE.append(True))
                            sys.modules['garbage_widget_probe'] = GONE
                ''',
                test_b_checks='''
                    import sys
                    import unittest

                    class T(unittest.TestCase):
                        def test_it_was_destroyed(self):
                            self.assertEqual(sys.modules['garbage_widget_probe'], [True])
                ''')
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                names = list(json.load(handle)['modules'])
            self.assertLess(names.index('test_a_leaks'), names.index('test_b_checks'))

    def test_a_module_that_leaves_very_many_widgets_is_the_one_that_fails(self):
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        for count, faults in ((rtp.LEFT_WIDGETS_MAX, 0), (rtp.LEFT_WIDGETS_MAX + 1, 1)):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as d:
                proc = self.run_tree(d, test_a_leaves=f'''
                    import sys
                    import unittest
                    from PySide6.QtWidgets import QApplication, QWidget

                    APP = QApplication.instance() or QApplication(sys.argv)

                    class T(unittest.TestCase):
                        def test_leave_them(self):
                            sys.modules['kept_probe'] = [QWidget() for _ in range({count})]
                ''')
                self.assertEqual(proc.returncode, faults, proc.stdout + proc.stderr)
                self.assertIn(f'left {count} widgets', proc.stdout)
                self.assertEqual('close_and_delete()' in proc.stdout, bool(faults))

    def test_a_module_that_leaves_an_application_without_widgets_is_the_one_that_fails(self):
        # test_early_notice did, and the shard aborted in whichever widget module came next
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 is not installed in this interpreter')
        widget = '''
            import sys
            import unittest
            from PySide6.QtWidgets import QApplication, QWidget

            class T(unittest.TestCase):
                def test_make_a_widget(self):
                    sys.modules['widget_probe'] = QApplication.instance() or QApplication(sys.argv)
                    QWidget().deleteLater()
        '''
        for module, kind, faults in (('QtCore', 'QCoreApplication', 1),
                                     ('QtGui', 'QGuiApplication', 1),
                                     ('QtWidgets', 'QApplication', 0)):
            leaves = f'''
                # the longest module, so that the runner starts it first {'.' * 600}
                import sys
                import unittest
                from PySide6.{module} import {kind}

                class T(unittest.TestCase):
                    def test_leave_it(self):
                        sys.modules['application_probe'] = {kind}(sys.argv)
            '''
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as d:
                proc = self.run_tree(d, test_leaves=leaves, test_widget=widget)
                output = proc.stdout + proc.stderr
                self.assertEqual(proc.returncode, faults, output)
                with open(os.path.join(d, 'logs', 'shard-01.json'), encoding='utf-8') as handle:
                    modules = json.load(handle)['modules']
                self.assertEqual(list(modules)[0], 'test_leaves')
                # every module ran to its end, and only the one that left the wrong one is to blame
                self.assertEqual({name: len(entry['errors']) for name, entry in modules.items()},
                                 {'test_leaves': faults, 'test_widget': 0, 'test_after': 0})
                self.assertEqual(f'test_leaves left a {kind} behind' in output, bool(faults))

    def test_a_genuine_import_error_is_still_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            proc = self.run_tree(d, test_broken='import no_such_module_for_issue_24\n')
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn('failures=0 errors=1 skipped=0 expected_failures=0', proc.stdout)
            self.assertIn('no_result_modules=0', proc.stdout)
            self.assertNotIn('SKIPPED MODULE', proc.stdout)
            self.assertIn('no_such_module_for_issue_24', proc.stdout)


class OrderDependenceTest(unittest.TestCase):
    """Real test modules that must give the same result after each other in one shard process
    as each does alone. Each pair is one `--worker` process in the shard's own isolated HOME,
    modules in the order given (the parent's longest-first balancing would otherwise decide)."""

    PAIRS = (
        # Fit built a toaster and left it shown; test_max_duration's first `processEvents`
        # painted it, which froze fomantic-qt's em before the form's theme could configure it
        ('test_error_toast', 'test_max_duration'),
        # test_transcript_job made a QCoreApplication, the process's only application, and
        # test_status_preview's first widget aborted the shard ("Cannot create a QWidget
        # without QApplication", exit -6)
        ('test_transcript_job', 'test_status_preview'),
        # test_appimage leaves the program's theme on the application (#149)
        ('test_appimage', 'test_widgets_buttons'),
        ('test_appimage', 'test_set_style_gc'),
        # the other two modules that used to make a QCoreApplication
        ('test_transcript_queue', 'test_status_preview'),
        ('test_transcript_store', 'test_status_preview'),
        # test_settings_rc4d left settings windows that were only deleteLater()'d; their live
        # timers made test_debug_trace count a second stall for the one block it makes
        ('test_settings_rc4d', 'test_debug_trace'),
        # test_reload_overlay's failed reloads made the host show an ErrorToaster that nobody
        # hid; test_rec_indicator's first QTest.qWait painted it and froze fomantic-qt's em
        ('test_reload_overlay', 'test_rec_indicator'),
    )

    def run_pair(self, first, second):
        with tempfile.TemporaryDirectory() as d:
            env = rtp.isolated_env(os.environ, os.path.join(d, 'shard'))
            result = os.path.join(d, 'result.json')
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--worker', '--result', result, '--', first, second],
                cwd=REPO, env=env, capture_output=True, text=True, timeout=600)
            try:
                with open(result, encoding='utf-8') as handle:
                    report = json.load(handle)
            except (OSError, ValueError):
                report = None
            return proc, report

    def check_pair(self, first, second):
        try:
            import PySide6  # noqa: F401
            import fomantic_qt  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 / fomantic_qt are not installed in this interpreter')
        proc, report = self.run_pair(first, second)
        self.assertIsNotNone(report, f'no result; exit {proc.returncode}\n'
                             + proc.stderr[-3000:])
        # control: both modules really ran, so "no failures" is not an empty read
        self.assertTrue(report.get('complete'), proc.stderr[-3000:])
        self.assertEqual(list(report['modules']), [first, second])
        for name in (first, second):
            entry = report['modules'][name]
            self.assertGreater(entry['run'], 0, name)
            self.assertEqual(
                (entry['failures'], entry['errors']), ([], []),
                f'{name} after {first}: ' + '\n'.join(
                    item['traceback'] for item in entry['failures'] + entry['errors']))
        self.assertEqual(proc.returncode, 0, proc.stderr[-3000:])


def _pair_test(first, second):
    """A test method for one pair; a factory, so each method keeps its own pair."""
    def test(self):
        self.check_pair(first, second)
    return test


# One test per pair, so the runner's per-test limit (WW_TEST_LIMIT_S, #194) applies to each
# pair on its own and not to the whole loop over PAIRS.
for _index, (_first, _second) in enumerate(OrderDependenceTest.PAIRS):
    setattr(OrderDependenceTest, f'test_pair_{_index:02d}_{_first}_then_{_second}',
            _pair_test(_first, _second))


class ShardSplitTest(unittest.TestCase):
    """`--shard i/n` (#239): a deterministic split that covers every module exactly once."""

    MODULES = [f'test_m{i:02d}' for i in range(23)] + ['rewrite_specs.test_big']
    TIMING = ['test_m03', 'test_m17']

    def weight(self):
        return {m: float((7 * i) % 13 + 1) for i, m in enumerate(self.MODULES)}

    def selections(self, count, weight=None):
        weight = weight or self.weight()
        return ([rtp.select_shard(self.MODULES, self.TIMING, weight, i, count)
                 for i in range(1, count + 1)]
                + [rtp.select_shard(self.MODULES, self.TIMING, weight, rtp.TIMING_SHARD, None)])

    def test_every_module_is_in_exactly_one_selection(self):
        for count in (1, 2, 5, 6, 8):
            with self.subTest(count=count):
                flat = sum(self.selections(count), [])
                self.assertEqual(sorted(flat), sorted(self.MODULES))
                self.assertEqual(len(flat), len(set(flat)))

    def test_the_timing_modules_are_in_their_own_selection_only(self):
        *parallel, timing = self.selections(4)
        self.assertEqual(timing, sorted(self.TIMING))
        self.assertFalse(set(self.TIMING) & set(sum(parallel, [])))

    def test_the_split_is_the_same_every_time_whatever_the_input_order(self):
        weight = self.weight()
        first = self.selections(6, weight)
        self.MODULES = list(reversed(self.MODULES))
        self.assertEqual(self.selections(6, weight), first)

    def test_the_load_is_balanced_by_the_recorded_weights(self):
        weight = self.weight()
        loads = [sum(weight[m] for m in sel) for sel in self.selections(4)[:-1]]
        # longest first onto the lightest: the spread is below the heaviest single module
        self.assertLessEqual(max(loads) - min(loads), max(weight.values()))

    def test_more_jobs_than_modules_gives_empty_selections_not_a_shifted_split(self):
        weight = {'a': 3.0, 'b': 2.0}
        got = [rtp.select_shard(['a', 'b'], [], weight, i, 3) for i in (1, 2, 3)]
        self.assertEqual(got, [['a'], ['b'], []])

    def test_a_missing_duration_is_estimated_from_the_file_size(self):
        weight = rtp.weights(['a', 'b'], {'a': 10.0}, {'a': 100, 'b': 300})
        self.assertEqual(rtp.select_shard(['a', 'b'], [], weight, 1, 2), ['b'])

    def test_the_spec_is_parsed_strictly(self):
        self.assertEqual(rtp.parse_shard('3/6'), (3, 6))
        self.assertEqual(rtp.parse_shard('timing'), ('timing', None))
        for bad in ('0/6', '7/6', '3', '3/0', 'a/b', '3/6/9', '', ' 3/6', 'Timing'):
            with self.subTest(spec=bad):
                with self.assertRaises(ValueError):
                    rtp.parse_shard(bad)

    def test_the_committed_durations_name_modules_that_exist(self):
        durations = rtp.load_durations(rtp.SHARD_DURATIONS_FILE)
        self.assertTrue(durations, 'tools/test-durations.json is missing or empty')
        modules = set(rtp.discover_modules())
        # A few modules may be new since the snapshot (they are weighed by file size), but a
        # snapshot that names nothing real splits by file size alone.
        self.assertGreater(len(set(durations) & modules), len(modules) * 0.8)


class ShardEndToEndTest(unittest.TestCase):
    """The split run for real over a synthetic tree, then checked by `--verify`."""

    RUNNER = os.path.join(REPO, 'tools', 'run_tests_parallel.py')

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.tests = os.path.join(self.dir.name, 'tests')
        ok = 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n'
        for name in ('test_a', 'test_b', 'test_c', 'test_d'):
            write(os.path.join(self.tests, name + '.py'), ok)
        write(os.path.join(self.tests, 'test_t.py'), 'PARALLEL_SAFE = False\n' + ok)
        write(os.path.join(self.tests, 'test_s.py'),
              'import unittest\nclass T(unittest.TestCase):\n    @unittest.skip("no tool")\n'
              '    def test_a(self): pass\n')
        self.durations = os.path.join(self.dir.name, 'committed.json')
        with open(self.durations, 'w', encoding='utf-8') as handle:
            json.dump({'test_a': 1.0, 'test_b': 1.0, 'test_c': 1.0, 'test_d': 1.0}, handle)
        self.reports = os.path.join(self.dir.name, 'reports')

    def run_runner(self, *args):
        return subprocess.run([sys.executable, self.RUNNER, '--tests-dir', self.tests, *args],
                              capture_output=True, text=True, timeout=120)

    def run_job(self, spec):
        logs = os.path.join(self.reports, 'logs-' + spec.replace('/', '-of-'))
        proc = self.run_runner('--shard', spec, '--jobs', '2', '--log-dir', logs,
                               '--shard-durations', self.durations)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def verify(self, *extra):
        return self.run_runner('--verify', self.reports, *extra)

    def test_the_jobs_together_run_every_module_once_and_verify_passes(self):
        for spec in ('1/2', '2/2', 'timing'):
            self.run_job(spec)
        proc = self.verify('--expect-artifacts', '3',
                           '--write-durations', os.path.join(self.dir.name, 'new.json'),
                           '--write-skips', os.path.join(self.dir.name, 'skips.json'))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn('module list: 6, run: 6', proc.stdout)
        self.assertRegex(proc.stdout, r'skips by reason:\n\s+1  no tool')
        self.assertTrue(proc.stdout.rstrip().endswith('OK'))
        self.assertEqual(sorted(rtp.load_durations(os.path.join(self.dir.name, 'new.json'))),
                         ['test_a', 'test_b', 'test_c', 'test_d', 'test_s', 'test_t'])
        with open(os.path.join(self.dir.name, 'skips.json'), encoding='utf-8') as handle:
            skips = json.load(handle)
        self.assertEqual([(s['id'], s['reason']) for v in skips.values() for s in v],
                         [('test_s.T.test_a', 'no tool')])

    def test_a_module_that_needs_the_pictures_runs_in_the_timing_job_before_the_timing_modules(self):
        write(os.path.join(self.tests, 'test_p.py'),
              'import unittest\nNEEDS_LFS_PICTURES = True\nclass T(unittest.TestCase):\n'
              '    def test_a(self): pass\n')
        for spec in ('1/2', '2/2'):
            self.assertNotIn('test_p', self.run_job(spec).stdout)
        out = self.run_job('timing').stdout
        self.assertIn('--shard timing: 2 modules', out)
        self.assertIn('1 parallel shards, then 1 timing module(s) alone (test_t)', out)
        proc = self.verify('--expect-artifacts', '3')
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn('module list: 7, run: 7', proc.stdout)

    def test_a_sharded_run_never_writes_the_durations_it_split_by(self):
        before = open(self.durations, encoding='utf-8').read()
        self.run_job('1/2')
        self.assertEqual(open(self.durations, encoding='utf-8').read(), before)

    def test_a_job_that_never_ran_is_named_as_missing(self):
        self.run_job('1/2')
        self.run_job('timing')
        proc = self.verify()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertRegex(proc.stdout, r'NOT RUN BY ANY JOB: test_[a-d]')
        self.assertTrue(proc.stdout.rstrip().endswith('FAILED'))

    def test_the_same_job_twice_is_a_duplicate(self):
        for spec in ('1/2', '2/2', 'timing'):
            self.run_job(spec)
        shutil.copytree(os.path.join(self.reports, 'logs-timing'),
                        os.path.join(self.reports, 'logs-timing-again'))
        proc = self.verify()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn('RUN MORE THAN ONCE: test_t', proc.stdout)

    def test_a_wrong_number_of_jobs_fails(self):
        for spec in ('1/2', '2/2', 'timing'):
            self.run_job(spec)
        proc = self.verify('--expect-artifacts', '4')
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn('EXPECTED 4 JOBS, FOUND 3', proc.stdout)

    def test_a_failing_test_in_a_job_fails_verify_too(self):
        write(os.path.join(self.tests, 'test_b.py'),
              'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.fail("x")\n')
        for spec in ('1/2', '2/2', 'timing'):
            logs = os.path.join(self.reports, 'logs-' + spec.replace('/', '-of-'))
            self.run_runner('--shard', spec, '--jobs', '2', '--log-dir', logs,
                            '--shard-durations', self.durations)
        proc = self.verify()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn('FAILURES: test_b.T.test_a (module test_b)', proc.stdout)

    def attempts(self, first, second):
        """The timing job twice, as after "Re-run failed jobs" (#422); True: its test passes."""
        for spec in ('1/2', '2/2'):
            self.run_job(spec)
            name = os.path.join(self.reports, 'logs-' + spec.replace('/', '-of-'))
            os.rename(name, name + '-attempt-1')
        for number, passes in ((9, first), (10, second)):       # 10 is newer than 9
            write(os.path.join(self.tests, 'test_t.py'),
                  'import unittest\nPARALLEL_SAFE = False\nclass T(unittest.TestCase):\n'
                  f'    def test_a(self): self.assertTrue({passes})\n')
            logs = os.path.join(self.reports, f'logs-timing-attempt-{number}')
            self.run_runner('--shard', 'timing', '--log-dir', logs, '--shard-durations', self.durations)
        return self.verify('--expect-artifacts', '3')

    def test_the_newest_attempt_counts_and_what_was_red_before_is_named(self):
        proc = self.attempts(False, True)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn('module list: 6, run: 6', proc.stdout)
        self.assertIn('RED IN AN EARLIER ATTEMPT: test_t.T.test_a (failures)', proc.stdout)
        self.assertTrue(proc.stdout.rstrip().endswith('OK'))

    def test_a_newest_attempt_that_is_red_fails(self):
        for first in (True, False):
            with self.subTest(first=first):
                proc = self.attempts(first, False)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertIn('FAILURES: test_t.T.test_a', proc.stdout)
                self.assertNotIn('RED IN AN EARLIER ATTEMPT', proc.stdout)
                shutil.rmtree(self.reports)

    def test_an_empty_directory_is_a_failure_not_a_pass(self):
        os.makedirs(self.reports)
        proc = self.verify()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn('NO TEST RAN', proc.stdout)

    def test_an_unfinished_result_file_fails(self):
        self.run_job('1/2')
        path = os.path.join(self.reports, 'logs-1-of-2', 'shard-01.json')
        with open(path, encoding='utf-8') as handle:
            report = json.load(handle)
        del report['complete']
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(report, handle)
        proc = self.verify()
        self.assertIn('INCOMPLETE RESULT: logs-1-of-2', proc.stdout)
        self.assertEqual(proc.returncode, 1)

    def test_shard_and_modules_are_two_ways_to_select_and_are_refused_together(self):
        proc = self.run_runner('--shard', '1/2', '--modules', 'test_a',
                               '--shard-durations', self.durations)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        proc = self.run_runner('--shard', '3/2', '--shard-durations', self.durations)
        self.assertEqual(proc.returncode, 2)
        self.assertIn('i must be from 1 to n', proc.stderr)

    def test_the_union_over_the_real_suite_is_its_module_list(self):
        """No job is run: the selections of the repository's own tests, with the committed
        durations, cover the real module list once (the control is a non-empty list)."""
        modules = rtp.discover_modules()
        self.assertGreater(len(modules), 200)
        timing = rtp.timing_job_modules(modules)
        sizes = {m: os.path.getsize(rtp.module_path(m)) for m in modules}
        weight = rtp.weights(modules, rtp.load_durations(rtp.SHARD_DURATIONS_FILE), sizes)
        for count in (4, 6, 8):
            with self.subTest(count=count):
                flat = [m for i in range(1, count + 1)
                        for m in rtp.select_shard(modules, timing, weight, i, count)]
                flat += rtp.select_shard(modules, timing, weight, rtp.TIMING_SHARD, None)
                self.assertEqual(sorted(flat), modules)


if __name__ == '__main__':
    unittest.main()
