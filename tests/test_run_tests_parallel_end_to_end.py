# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/run_tests_parallel.py (issue #66): runs of the runner over a synthetic tests tree, end
to end: two shards (isolation, exit status, durations file), a shard held in one test (#194),
and the split run for real, checked by `--verify`. Split from test_run_tests_parallel.py on
2026-12-30 for its time.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_tests_parallel_end_to_end
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import run_tests_parallel as rtp  # noqa: E402
from run_tests_parallel_support import (  # noqa: E402
    write,
)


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
