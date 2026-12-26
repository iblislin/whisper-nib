# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#378: `run_tests_parallel.py --coverage`, tools/coverage_report.py and the nightly workflow. Needs the package
`coverage` of the test group in the interpreter's own site-packages, where its .pth file is.

Run:  python -m unittest tests.test_coverage_report -v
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
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import coverage_report  # noqa: E402
import run_tests_parallel as rtp  # noqa: E402

RUNNER = os.path.join(REPO, 'tools', 'run_tests_parallel.py')
TOOL = os.path.join(REPO, 'tools', 'coverage_report.py')
SWITCHES = set(rtp.coverage_env('x'))

# A test that notes the environment and the arguments of its shard, and starts three programs: one that ends
# as usual, one with os._exit, one that kills itself.
SHARD = '''
import json, os, subprocess, sys, unittest
class T(unittest.TestCase):
    def test_a(self):
        with open(os.path.join({out!r}, 'seen.json'), 'w') as f:
            json.dump([dict(os.environ), sys.argv, 'coverage' in sys.modules], f)
        for end in ('sys.exit(0)', 'os._exit(0)', 'os.kill(os.getpid(), 9)'):
            subprocess.run([sys.executable, '-c', 'import os, sys; ' + end])
'''


def clean_environment():
    """This process's environment without the switches: the nightly run records this test too."""
    return {k: v for k, v in os.environ.items() if k not in SWITCHES}


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def tool(self, *args):
        return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, timeout=300,
                              env=clean_environment())


class TheRunner(Folder):
    def run_it(self, name, *options):
        """One shard with one test; returns (the finished runner, its environment, its arguments, coverage
        was loaded)."""
        tests, out = self.path(name, 'tests'), self.path(name)
        os.makedirs(tests)
        with open(os.path.join(tests, 'test_a.py'), 'w', encoding='utf-8') as f:
            f.write(textwrap.dedent(SHARD).format(out=out))
        done = subprocess.run([sys.executable, RUNNER, '--tests-dir', tests, '--log-dir', os.path.join(out, 'logs'),
                               '--durations-file', os.path.join(out, 'durations.json'), *options],
                              capture_output=True, text=True, timeout=300, env=clean_environment())
        with open(os.path.join(out, 'seen.json'), encoding='utf-8') as f:
            return done, *json.load(f)

    def test_without_the_option_the_shard_is_as_it_was(self):
        off, off_env, off_argv, off_loaded = self.run_it('off')
        on, on_env, on_argv, on_loaded = self.run_it('on', '--coverage', self.path('cov'))
        self.assertEqual((off.returncode, on.returncode), (0, 0), off.stdout + on.stdout)
        self.assertEqual((off_loaded, on_loaded), (False, True))
        self.assertEqual(set(off_env) & SWITCHES, set())
        self.assertEqual(set(on_env) - set(off_env), SWITCHES)      # control: the option does change it
        self.assertEqual([a.replace(self.path('on'), self.path('off')) for a in on_argv], off_argv)
        self.assertNotIn('coverage', off.stdout.replace(self.root, ''))
        self.assertIn('coverage: 1 shards', on.stdout)
        # recording makes the tests slower: it must not change how the next run is balanced
        self.assertEqual([os.path.exists(self.path(n, 'durations.json')) for n in ('off', 'on')], [True, False])

    def test_the_environment_and_the_command_without_the_option(self):
        """What run_parallel starts is isolated_env's environment, nothing added."""
        os.makedirs(self.path('tests'))
        with open(self.path('tests', 'test_a.py'), 'w', encoding='utf-8') as f:
            f.write('import unittest\n')
        with mock.patch.dict(os.environ, clean_environment(), clear=True), \
                mock.patch.object(rtp.subprocess, 'Popen', side_effect=InterruptedError) as popen, \
                mock.patch.object(rtp.tempfile, 'mkdtemp', return_value=self.path('box')), \
                mock.patch('builtins.print'):
            with self.assertRaises(InterruptedError):
                rtp.run_parallel(['test_a'], 1, sys.executable, self.path('tests'), self.path('logs'), 60,
                                 self.path('durations.json'))
            expected = rtp.isolated_env(os.environ, self.path('box', 's01'))
        self.assertEqual(popen.call_args.kwargs['env'], expected)
        self.assertEqual(popen.call_args.args[0], [
            sys.executable, RUNNER, '--worker', '--result', self.path('logs', 'shard-01.json'),
            '--tests-dir', self.path('tests'), '--', 'test_a'])

    def test_the_programs_that_a_test_starts_and_the_ones_that_are_killed(self):
        done, *_ = self.run_it('on', '--coverage', self.path('cov'))
        self.assertIn('coverage: 1 shards, 4 Python programs, 1 of them ended without writing', done.stdout)
        self.assertEqual(done.stdout.rstrip().splitlines()[-1], 'OK')       # tools/remote_suite.sh reads it
        self.assertEqual(sorted(os.listdir(self.path('cov'))), ['coverage.data', 'failed.json', 'processes.json'])
        from coverage import CoverageData
        data = CoverageData(basename=self.path('cov', 'coverage.data'))
        data.read()
        self.addCleanup(data.close)
        self.assertIn(1, map(bool, map(data.lines, data.measured_files())))
        # a file that nobody imported is there too, so that the report can show it with 0 %
        self.assertEqual(data.lines(os.path.join(REPO, 'src', 'whisperwriter', 'record_delete.py')), [])

    def test_a_folder_that_is_not_empty_is_refused(self):
        os.makedirs(self.path('cov', 'old'))
        done = subprocess.run([sys.executable, RUNNER, '--modules', 'test_numerals', '--coverage', self.path('cov')],
                              capture_output=True, text=True, timeout=60, env=clean_environment())
        self.assertEqual(done.returncode, 2)
        self.assertIn('not empty', done.stderr)

    def test_an_interpreter_without_the_package_is_refused(self):
        python = self.path('python')
        with open(python, 'w', encoding='utf-8') as f:
            f.write('#!/bin/sh\nexit 1\n')
        os.chmod(python, 0o755)
        done = subprocess.run([sys.executable, RUNNER, '--modules', 'test_numerals', '--python', python,
                               '--coverage', self.path('cov')],
                              capture_output=True, text=True, timeout=60, env=clean_environment())
        self.assertEqual(done.returncode, 2)
        self.assertIn('no coverage package', done.stderr)


class Joining(Folder):
    def shard(self, number, record=True):
        folder = self.path('run', f'shard-{number:02d}')
        os.makedirs(folder)
        if record:
            env = clean_environment() | rtp.coverage_env(folder)
            subprocess.run([sys.executable, TOOL, '--help'], check=True, capture_output=True, env=env, timeout=60)

    def test_a_shard_that_recorded_nothing_fails(self):
        self.shard(1)
        self.shard(2, record=False)
        done = self.tool('join', self.path('run'), '--shards', '2')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('COVERAGE: shard-02: no process started', done.stdout)
        self.assertNotIn('shard-01:', done.stdout)

    def test_a_shard_that_is_not_there_fails(self):
        self.shard(1)
        self.assertEqual(self.tool('join', self.path('run'), '--shards', '2').returncode, 1)

    def test_shards_that_recorded_pass(self):
        self.shard(1)
        self.shard(2)
        done = self.tool('join', self.path('run'), '--shards', '2')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('2 shards, 2 Python programs, 0 of them ended without', done.stdout)

    def test_a_shard_whose_own_file_is_missing_fails(self):
        self.shard(1)
        for name in os.listdir(self.path('run', 'shard-01')):
            if '.pid' in name:
                os.remove(self.path('run', 'shard-01', name))
        done = self.tool('join', self.path('run'))
        self.assertEqual(done.returncode, 1)
        self.assertIn('the shard itself recorded no line', done.stdout)

    def test_a_program_that_was_killed_while_it_wrote_counts_as_lost(self):
        self.shard(1)
        folder = self.path('run', 'shard-01')
        whole, = (name for name in os.listdir(folder) if '.pid' in name)
        with open(os.path.join(folder, whole), 'rb') as f:
            half = f.read()[:5000]
        for pid, content in ((8001, half), (8002, b'')):
            with open(os.path.join(folder, f'data.host.pid{pid}.Xabc'), 'wb') as f:
                f.write(content)
            with open(os.path.join(folder, coverage_report.PROCESS_LOG), 'a', encoding='utf-8') as f:
                f.write(f"New process: pid={pid}, executable: 'python'\nNew process: cmd: ['{pid}.py']\n")
        done = self.tool('join', self.path('run'))
        self.assertEqual((done.returncode, done.stderr), (0, ''), done.stdout)
        self.assertIn('3 Python programs, 2 of them ended without writing', done.stdout)

    def test_the_log_of_processes(self):
        log = ("New process: pid=12, executable: 'python'\nNew process: cmd: ['a.py']\nNew process parent pid: 1\n"
               'Coverage._init\nNew process: forked 12 -> 34\natexit: pid: 34\n')
        self.assertEqual(coverage_report.started_processes(log), [(12, "['a.py']"), (34, 'fork of 12')])


class TheReport(Folder):
    PROGRAM = os.path.join(REPO, 'src', 'whisperwriter', 'numerals.py')

    def job(self, name, control=None, program=True, at=REPO, failed=()):
        """A job's data: the control as it must be, without the lines of `control[0]`, with those of `control[1]`."""
        from coverage import CoverageData
        without, with_too = control or ((), ())
        lines = {line for function, line in coverage_report.control_lines().items()
                 if (function != coverage_report.NEVER and function not in without) or function in with_too}
        os.makedirs(self.path('jobs', name))
        data = CoverageData(basename=self.path('jobs', name, coverage_report.DATA))
        ran = {os.path.join(at, os.path.relpath(coverage_report.CONTROL, REPO)): lines}
        if program:
            ran[os.path.join(at, os.path.relpath(self.PROGRAM, REPO))] = set(range(25, 200))
        data.add_arcs({name: {(-1, line) for line in lines} for name, lines in ran.items()})
        data.write()
        data.close()
        with open(self.path('jobs', name, coverage_report.PROCESSES), 'w', encoding='utf-8') as f:
            json.dump({'shards': 1, 'started': 5, 'lost': 2}, f)
        with open(self.path('jobs', name, coverage_report.FAILED), 'w', encoding='utf-8') as f:
            json.dump(list(failed), f)

    def report(self, *options):
        return self.tool('report', self.path('jobs'), '--out', self.path('out'), *options)

    def test_a_right_control_passes_and_each_file_has_its_share(self):
        self.job('one')
        self.job('two', at='/elsewhere/checkout')       # another machine's path is the same file
        done = self.report('--expect-jobs', '2')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('2 jobs, 10 Python programs; 4 ended without', done.stdout)
        with open(self.path('out', 'summary.md'), encoding='utf-8') as f:
            summary = f.read()
        self.assertRegex(summary, r'\| src/whisperwriter/numerals\.py +\| .* [1-9]\d*% \|.*2\d\d-\d+ ')     # with its lines
        self.assertEqual(summary.count('numerals.py'), 1)
        self.assertNotIn('coverage\\_control', summary)
        self.assertTrue(os.path.isfile(self.path('out', 'html', 'index.html')))

    def test_a_red_test_is_named_and_does_not_stop_the_report(self):
        self.job('one', failed=['test_x.T.test_red'])
        self.job('two')
        done = self.report()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(self.path('out', 'summary.md'), encoding='utf-8') as f:
            summary = f.read()
        self.assertIn('- 1 tests failed', summary)
        self.assertIn('- FAILED: test_x.T.test_red\n', summary)
        self.assertIn('src/whisperwriter/numerals.py', summary)
        os.remove(self.path('jobs', 'two', coverage_report.FAILED))
        done = self.report()
        self.assertEqual(done.returncode, 1)
        self.assertIn('two does not say which tests failed', done.stdout)

    def test_of_two_attempts_the_newest_is_joined_and_the_red_test_before_is_named(self):
        self.job('one-attempt-1', failed=['test_x.T.test_red'])
        self.job('one-attempt-2')
        self.job('two-attempt-1')
        done = self.report('--expect-jobs', '2')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('2 jobs, 10 Python programs', done.stdout)
        self.assertIn('no test failed', done.stdout)
        self.assertIn('RED IN AN EARLIER ATTEMPT: test_x.T.test_red', done.stdout)

    def test_a_recorded_file_that_is_not_in_the_checkout_is_named_and_left_out(self):
        self.job('one')
        from coverage import CoverageData
        data = CoverageData(basename=self.path('jobs', 'one', coverage_report.DATA))
        data.read()
        data.add_arcs({os.path.join(REPO, 'src', 'whisperwriter', 'gone.py'): {(-1, 1)}})
        data.write()
        data.close()
        done = self.report()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('1 recorded files are not in this checkout: src/whisperwriter/gone.py', done.stdout)

    def test_a_known_line_that_is_missing_fails(self):
        self.job('one', control=(('in_a_child',), ()))
        done = self.report()
        self.assertEqual(done.returncode, 1)
        self.assertIn('in_a_child (line', done.stdout)
        self.assertIn('is shown as not run', done.stdout)

    def test_the_line_that_nobody_runs_fails_when_it_is_shown_as_run(self):
        self.job('one', control=((), ('never',)))
        done = self.report()
        self.assertEqual(done.returncode, 1)
        self.assertIn('is shown as run, and nothing calls it', done.stdout)

    def test_a_job_without_a_line_of_the_program_fails(self):
        self.job('one')
        self.job('two', program=False)
        done = self.report()
        self.assertEqual(done.returncode, 1)
        self.assertIn('two recorded no line of src/', done.stdout)

    def test_a_job_without_data_and_a_job_that_is_not_there_fail(self):
        self.job('one')
        os.makedirs(self.path('jobs', 'two'))
        self.assertIn('two has no data', self.report().stdout)
        shutil.rmtree(self.path('jobs', 'two'))
        done = self.report('--expect-jobs', '2')
        self.assertEqual(done.returncode, 1)
        self.assertIn('1 jobs, expected 2', done.stdout)


class TheWorkflow(unittest.TestCase):
    @staticmethod
    def read(name):
        with open(os.path.join(REPO, '.github', 'workflows', name), encoding='utf-8') as f:
            return f.read()

    def setUp(self):
        self.text = self.read('coverage.yml')
        self.workflow = yaml.safe_load(self.text)
        self.jobs = self.workflow['jobs']

    def test_nightly_and_by_hand_only(self):
        self.assertEqual(set(self.workflow[True]), {'schedule', 'workflow_dispatch'})       # (yaml reads `on` as True)
        self.assertEqual(self.workflow['permissions'], {'contents': 'read'})

    def test_the_split_is_the_one_of_the_tests(self):
        tests = yaml.safe_load(self.read('tests.yml'))
        self.assertEqual(self.workflow['env']['SHARDS'], tests['env']['SHARDS'])
        shards = self.jobs['shard']['strategy']['matrix']['shard']
        self.assertEqual(shards, tests['jobs']['shard']['strategy']['matrix']['shard'])
        self.assertEqual(shards, list(range(1, int(self.workflow['env']['SHARDS']) + 1)))

    def test_what_the_last_job_joins_has_the_attempt_in_its_name(self):
        """#422: else a re-run of the failed jobs stays red, with the first attempt's results."""
        for name, prefixes in (('tests.yml', ('test-logs-',)), ('coverage.yml', ('test-logs-', 'recorded-'))):
            names = [step['with']['name'] for job in yaml.safe_load(self.read(name))['jobs'].values()
                     for step in job['steps'] if 'upload-artifact' in step.get('uses', '')]
            joined = [n for n in names if n.startswith(prefixes)]
            self.assertGreaterEqual(len(joined), 2)
            for artifact in joined:
                self.assertTrue(artifact.endswith('-attempt-${{ github.run_attempt }}'), f'{name}: {artifact}')

    def test_every_test_job_records_and_the_report_waits_for_it(self):
        recording = {name for name, job in self.jobs.items()
                     if any('--coverage recorded' in step.get('run', '') for step in job['steps'])}
        self.assertEqual(recording, {'shard', 'timing', 'server'})
        self.assertEqual(set(self.jobs['report']['needs']), recording)

    def test_the_servers_modules_are_the_ones_that_need_its_packages(self):
        listed = re.search(r'--modules ((?:test_\w+ ?)+)', self.text)[1].split()
        needing = []
        for name in rtp.discover_modules():
            with open(rtp.module_path(name), encoding='utf-8') as f:
                if 'REQUIRE_GATEWAY_DEPS' in f.read() and name != 'test_coverage_report':
                    needing.append(name)
        self.assertGreater(len(needing), 5)
        self.assertEqual(sorted(listed), needing)

    def test_only_the_actions_of_the_other_workflows(self):
        """Nothing uploads the report to a service outside."""
        used = set(re.findall(r'uses: (\S+)', self.text))
        self.assertTrue(used)
        self.assertEqual(used - set(re.findall(r'uses: (\S+)', self.read('tests.yml') + self.read('server.yml'))), set())


if __name__ == '__main__':
    unittest.main()
