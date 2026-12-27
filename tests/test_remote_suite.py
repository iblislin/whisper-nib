# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/remote_suite.sh (#194): the script runs end to end against stand-ins for ssh, rsync and docker,
on its success path AND its failure path (the first real use died on the failure path, and the
demos had never reached it), and its refusals.

The stand-ins: `ssh` runs the remote command with bash on this machine, `rsync` is the real one with
the `host:` prefix taken off the destination, and `docker` answers the few questions the script asks
and, for `docker run`, prints what the runner would and exits like it. So the whole of remote_suite.sh
-- the generated run.sh, the slot lock, the disk report, the clean-up -- executes for real.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_remote_suite
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, 'tools', 'remote_suite.sh')
ENTRY = os.path.join(REPO, 'tools', 'remote-suite', 'entry.sh')
sys.path.insert(0, os.path.dirname(ENTRY))
import as_github  # noqa: E402

# What the script needs in a checkout (remote_suite.sh: CTX_FILES and the two tools).
CHECKOUT_FILES = ('poetry.lock', 'pyproject.toml', 'tools/remote-suite/Dockerfile',
                  'server/requirements.txt', 'server/requirements-dev.txt',
                  'server/requirements-accounts.txt', 'tools/run_tests_parallel.py',
                  'tools/remote-suite/entry.sh')

SSH = r'''#!/bin/bash
# stand-in: drop the options and the host, run the command here
while [[ "$1" == -* ]]; do [[ "$1" == -o ]] && shift; shift; done
shift
exec bash -c "$1"
'''

RSYNC = r'''#!/usr/bin/env python3
import os, re, sys
args, out, i = sys.argv[1:], [], 0
while i < len(args):
    if args[i] == '-e':
        i += 2
        continue
    a = args[i]
    out.append(re.sub(r'^[A-Za-z][A-Za-z0-9_.-]*:(/)', r'\1', a))
    i += 1
os.execv(os.environ['REAL_RSYNC'], [os.environ['REAL_RSYNC']] + out)
'''

DOCKER = r'''#!/bin/bash
case "$1" in
  image) exit 0 ;;                       # `image inspect`: the image exists
  images) [[ -z "$STUB_TAGS" ]] || printf '%s\n' $STUB_TAGS; exit 0 ;;     # newest first
  rmi) echo "$*" >> "$STUB_LOG"; exit 0 ;;
  rm) exit 0 ;;
  run)
    echo "stand-in docker run: $*" >> "$STUB_LOG"
    sleep "${STUB_SLEEP:-0}"
    echo "362 modules: 4 parallel shards"
    if [[ "$STUB_RESULT" == OK ]]; then
      echo "Ran 3 tests in 1.0s over 1 shards: failures=0 errors=0"
      echo OK
      exit 0
    fi
    echo "FAILURE: test_x.T.test_bad  (module test_x, shard 1)"
    echo "Ran 3 tests in 1.0s over 1 shards: failures=1 errors=0"
    echo FAILED
    exit 1 ;;
esac
exit 0
'''


def write_exec(path, text):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text)
    os.chmod(path, 0o755)


def have(tool):
    return shutil.which(tool) is not None


@unittest.skipUnless(have('bash') and have('rsync') and have('flock') and have('git'),
                     'needs bash, rsync, flock and git')
class RemoteSuiteScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        self.base = os.path.join(root, 'remote-base')          # the "host's" base directory
        self.stubs = os.path.join(root, 'stubs')
        os.makedirs(self.stubs)
        write_exec(os.path.join(self.stubs, 'ssh'), SSH)
        write_exec(os.path.join(self.stubs, 'rsync'), RSYNC)
        write_exec(os.path.join(self.stubs, 'docker'), DOCKER)
        self.log = os.path.join(root, 'docker.log')
        self.checkout = os.path.join(root, 'checkout')
        for name in CHECKOUT_FILES:
            target = os.path.join(self.checkout, name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy(os.path.join(REPO, name), target)
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@localhost', 'commit', '-q', '-m', 'x')
        self.tmpdir = os.path.join(root, 'tmp')                # where the script's private dir goes
        os.makedirs(self.tmpdir)

    def git(self, *args):
        subprocess.run(['git', '-C', self.checkout] + list(args), check=True, capture_output=True)

    def run_script(self, *args, result='OK', host='stub-host', env_extra=None):
        env = dict(os.environ, PATH=self.stubs + os.pathsep + os.environ['PATH'],
                   REAL_RSYNC=shutil.which('rsync'), STUB_LOG=self.log, STUB_RESULT=result,
                   WN_SUITE_REMOTE_BASE=self.base, TMPDIR=self.tmpdir, WN_SUITE_SLOT_WAIT='5',
                   WN_SUITE_CPUS='1', FOMANTIC_QT_DIR=os.path.join(self.tmp.name, 'none'))
        for name in ('WN_SUITE_HOST', 'MALLOC_PERTURB_', 'GLIBC_TUNABLES'):    # (the runner sets two)
            env.pop(name, None)
        env.update(env_extra or {})
        cmd = ['bash', SCRIPT, '--worktree', self.checkout]
        if host:
            cmd += ['--host', host]
        return subprocess.run(cmd + list(args), capture_output=True, text=True, env=env,
                              timeout=120)

    def leftovers(self):
        if not os.path.isdir(self.base):
            return []
        return [n for n in os.listdir(self.base) if n.startswith('run-')]

    # -- the file itself -----------------------------------------------------------------------

    def test_the_script_parses(self):
        for path in (SCRIPT, ENTRY):
            done = subprocess.run(['bash', '-n', path], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr), (0, ''), path)

    @unittest.skipUnless(have('shellcheck'), 'shellcheck is not installed')
    def test_shellcheck_has_no_warning(self):
        # warnings and errors only: the info-level notes differ between shellcheck versions
        done = subprocess.run(['shellcheck', '-s', 'bash', '-S', 'warning', SCRIPT, ENTRY], capture_output=True,
                              text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ''))

    def test_the_body_is_one_function_read_before_anything_runs(self):
        # a script file replaced during a run (a merge in the worktree) must not break it
        with open(SCRIPT, encoding='utf-8') as handle:
            lines = handle.read().splitlines()
        self.assertIn('main() {', lines)
        self.assertEqual(lines[-2:], ['main "$@"', 'exit $?'])

    # -- a run ----------------------------------------------------------------------------------

    def test_a_script_file_replaced_during_the_run_does_not_break_it(self):
        # the first real use: the worktree was merged while the run was going, bash read the
        # replaced file at its old offsets and died with "syntax error near unexpected token"
        copy = os.path.join(self.tmp.name, 'remote_suite_copy.sh')
        shutil.copy(SCRIPT, copy)
        env = dict(os.environ, PATH=self.stubs + os.pathsep + os.environ['PATH'],
                   REAL_RSYNC=shutil.which('rsync'), STUB_LOG=self.log, STUB_RESULT='FAILED',
                   STUB_SLEEP='4', WN_SUITE_REMOTE_BASE=self.base, TMPDIR=self.tmpdir,
                   WN_SUITE_CPUS='1', FOMANTIC_QT_DIR=os.path.join(self.tmp.name, 'none'))
        proc = subprocess.Popen(['bash', copy, '--worktree', self.checkout, '--host', 'stub-host'],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        deadline = __import__('time').time() + 30
        while not os.path.exists(self.log) and __import__('time').time() < deadline:
            __import__('time').sleep(0.1)
        with open(copy, 'r+', encoding='utf-8') as handle:      # a different file of another length
            text = handle.read()
            handle.seek(0)
            handle.write('# a line added by a merge\n' * 40 + text.replace('=', ' = ', 30))
        out = proc.communicate(timeout=60)[0]
        self.assertNotIn('syntax error', out)
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn('== last line of the runner: FAILED', out)

    def test_a_passing_run_exits_0_and_cleans_up(self):
        done = self.run_script()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('== last line of the runner: OK', done.stdout)
        self.assertIn('disk: run directory after the run:', done.stdout)
        self.assertEqual(self.leftovers(), [])

    def test_a_failing_run_exits_1_reports_and_cleans_up(self):
        # the path the first real use died on: the runner's last line is FAILED
        done = self.run_script(result='FAILED')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertNotIn('syntax error', done.stdout + done.stderr)
        self.assertIn('FAILURE: test_x.T.test_bad', done.stdout)
        self.assertIn('== last line of the runner: FAILED', done.stdout)
        self.assertIn('disk: run directory after the run:', done.stdout)
        self.assertEqual(self.leftovers(), [])

    def test_the_directories_are_private(self):
        self.run_script()
        modes = {name: stat.S_IMODE(os.stat(os.path.join(self.base, name)).st_mode)
                 for name in os.listdir(self.base)}
        self.assertEqual(stat.S_IMODE(os.stat(self.base).st_mode), 0o700)
        self.assertTrue(modes)
        for name, mode in modes.items():
            self.assertEqual(mode & 0o077, 0, name)

    def test_the_container_is_removed_when_it_ends_and_has_no_volume(self):
        self.run_script()
        with open(self.log, encoding='utf-8') as handle:
            line = handle.read()
        self.assertIn(' --rm ', line)
        # every -v is a bind of a file or directory under the run directory
        words = line.split()
        for index, word in enumerate(words):
            if word == '-v':
                self.assertIn('/run-', words[index + 1])
        self.assertIn('--tmpfs', line)

    def test_a_run_waits_for_a_slot_and_gives_up_with_a_message(self):
        # the only slot is held by someone else: no run starts, nothing is left behind
        import fcntl
        os.makedirs(self.base, mode=0o700, exist_ok=True)
        with open(os.path.join(self.base, 'slot-0.lock'), 'w', encoding='utf-8') as holder:
            fcntl.flock(holder, fcntl.LOCK_EX)
            done = self.run_script('--slots', '1', '--slot-wait', '0')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('run slots of this host are busy', done.stdout)
        self.assertIn('no free run slot', done.stdout + done.stderr)
        self.assertFalse(os.path.exists(self.log))        # docker run was never reached
        self.assertEqual(self.leftovers(), [])

    def test_a_free_slot_is_used_and_names_its_cores(self):
        done = self.run_script('--slots', '2')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('== running: slot 0, cores ', done.stdout)

    def test_a_build_keeps_the_newest_images_for_the_runs_that_wait(self):
        # 2026-12-23: a build removed the image with which a run of another branch waited for a slot
        write_exec(os.path.join(self.stubs, 'df'),
                   '#!/bin/bash\necho Filesystem\necho "x 1 1 104857600 1% /"\n')    # 100 GB free
        tags = ['whisper-nib-suite:other%d' % n for n in range(1, 8)]
        done = self.run_script('--rebuild', env_extra={'STUB_TAGS': ' '.join(tags)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(self.log, encoding='utf-8') as handle:
            removed = [line.split()[1:] for line in handle if line.startswith('rmi ')]
        self.assertEqual(removed, [tags[4:]])       # four others stay beside the one just built

    # -- refusals ---------------------------------------------------------------------------------

    def test_no_host_is_refused(self):
        done = self.run_script(host=None)
        self.assertEqual(done.returncode, 2)
        self.assertIn('no host', done.stderr)

    def test_a_dirty_worktree_is_refused_unless_allowed(self):
        with open(os.path.join(self.checkout, 'pyproject.toml'), 'a', encoding='utf-8') as handle:
            handle.write('\n# changed\n')
        done = self.run_script()
        self.assertEqual(done.returncode, 2)
        self.assertIn('uncommitted changes', done.stderr)
        self.assertEqual(self.run_script('--allow-dirty').returncode, 0)

    def test_the_callers_heap_variables_reach_the_container(self):
        # #268: the runner in the container keeps them; unset ones stay unset, so it sets its own
        for values in ({}, {'MALLOC_PERTURB_': '0', 'GLIBC_TUNABLES': 'glibc.malloc.arena_max=2'}):
            with self.subTest(values):
                open(self.log, 'w').close()
                self.assertEqual(self.run_script(env_extra=values).returncode, 0)
                with open(self.log, encoding='utf-8') as handle:
                    run = [line for line in handle if line.startswith('stand-in docker run:')]
                self.assertEqual(len(run), 1)
                self.assertEqual(re.findall(r'-e (MALLOC_PERTURB_|GLIBC_TUNABLES)=(\S*)', run[0]),
                                 list(values.items()))

    def test_untracked_files_need_include_and_secrets_never_go(self):
        for name in ('new_test.py', '.env', 'src/config.yaml'):
            path = os.path.join(self.checkout, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write('x\n')
        done = self.run_script('--allow-dirty')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('NOT shipped', done.stdout)
        self.assertIn('new_test.py', done.stdout)
        refused = self.run_script('--allow-dirty', '--include', '.env')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('never shipped', refused.stderr)

    def test_a_pip_index_with_credentials_is_refused(self):
        done = self.run_script('--pip-index', 'https://user:secret@example.invalid/simple/')
        self.assertEqual(done.returncode, 2)
        self.assertIn('without credentials', done.stderr)
        self.assertNotIn('secret', done.stdout)

    def test_too_little_free_disk_is_refused(self):
        done = self.run_script('--min-free', '99999999')
        self.assertEqual(done.returncode, 2)
        self.assertIn('GB free', done.stderr)
        self.assertEqual(self.leftovers(), [])


    # -- as GitHub ----------------------------------------------------------------------------------

    def test_as_github_has_an_image_of_its_own_and_the_default_stays(self):
        runs = {}
        for way in ((), ('--as-github', '--', '4', 'timing')):
            open(self.log, 'w').close()
            done = self.run_script('--jobs', '7', *way)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            with open(self.log, encoding='utf-8') as handle:
                runs[bool(way)], = (line for line in handle if line.startswith('stand-in docker run:'))
        self.assertRegex(runs[False], r' whisper-nib-suite:\w+ sh \S+/entry\.sh \S+ 10 --jobs 7 --log-dir \S+$')
        self.assertNotIn('GITHUB', runs[False])
        self.assertRegex(runs[True], r' -e CI=true -e GITHUB_ACTIONS=true .* whisper-nib-suite-github:\w+ sh '
                                     r'\S+/entry\.sh \S+ 10 --as-github --log-dir \S+ 4 timing$')


class AsGitHub(unittest.TestCase):
    """tools/remote-suite/as_github.py: what the workflow runs, read from the workflow."""

    def setUp(self):
        with open(as_github.WORKFLOW, encoding='utf-8') as handle:
            self.workflow = handle.read()

    def test_the_numbers_come_from_the_workflow(self):
        shards, processes, xvfb = as_github.settings(self.workflow)
        matrix = re.search(r'^ +shard: \[([\d, ]+)\]', self.workflow, re.MULTILINE).group(1)
        self.assertEqual([int(n) for n in matrix.split(',')], list(range(1, shards + 1)))
        self.assertIn('-noreset', xvfb)
        line = as_github.command('3', shards, processes, xvfb, 'logs')
        self.assertEqual(line[line.index('--shard'):], ['--shard', f'3/{shards}', '--jobs', str(processes),
                                                       '--log-dir', os.path.join('logs', 'test-logs-3')])
        line = as_github.command('timing', shards, processes, xvfb, 'logs')
        self.assertEqual(line[line.index('--shard'):][:3], ['--shard', 'timing', '--log-dir'])

    def test_a_workflow_that_says_it_in_another_way_is_an_error(self):
        for gone in ('SHARDS: ', '--jobs 4', 'XVFB_ARGS: '):
            with self.subTest(gone):
                self.assertIn(gone, self.workflow)
                with self.assertRaisesRegex(ValueError, 'not found in the workflow'):
                    as_github.settings(self.workflow.replace(gone, 'x'))

    def test_each_job_has_as_many_processors_as_processes(self):
        self.assertEqual(as_github.lanes(list(range(10)), 4), [[0, 1, 2, 3], [4, 5, 6, 7]])
        self.assertEqual(as_github.lanes([8, 9], 4), [[8, 9]])

    def test_one_red_job_makes_the_run_red(self):
        with tempfile.TemporaryDirectory() as stubs:
            write_exec(os.path.join(stubs, 'taskset'), '#!/bin/bash\nshift 2\nexec "$@"\n')
            write_exec(os.path.join(stubs, 'xvfb-run'), '#!/bin/bash\necho "ran $*"\n[[ "$*" != *"--shard 2/"* ]]\n')
            env = dict(os.environ, PATH=stubs + os.pathsep + os.environ['PATH'])
            for jobs, red, last in ((['1', 'timing'], 'none', 'OK'), (['1', '2'], '2', 'FAILED')):
                with self.subTest(jobs):
                    done = subprocess.run([sys.executable, as_github.__file__, '--log-dir', stubs, *jobs], env=env,
                                          capture_output=True, text=True, timeout=60)
                    self.assertEqual(done.stdout.splitlines()[-2:], [f'jobs that failed: {red}', last], done.stderr)
                    self.assertEqual(done.returncode, int(last != 'OK'))
                    self.assertEqual(done.stdout.count('] ran '), 2)

    def test_the_image_has_the_fonts_that_the_action_installs(self):
        # the versions in the Dockerfile are those of ubuntu-24.04: another runner image needs others
        self.assertEqual(set(re.findall(r'runs-on: (\S+)', self.workflow)), {'ubuntu-24.04'})
        with open(os.path.join(REPO, '.github', 'actions', 'test-env', 'action.yml'), encoding='utf-8') as handle:
            action = handle.read()
        with open(os.path.join(REPO, 'tools', 'remote-suite', 'Dockerfile'), encoding='utf-8') as handle:
            image = handle.read()
        alias, = re.findall(r'<alias>.*</alias>', action)
        self.assertIn(alias, image)
        fonts = set(re.findall(r'\bfonts-[a-z-]+', action))
        self.assertEqual(fonts, {'fonts-noto-core', 'fonts-noto-cjk'}, 'the Dockerfile has to get the same')
        for font in fonts:
            self.assertIn(font, image)


class TheXServerDoesNotStartOver(unittest.TestCase):
    """An Xvfb without -noreset starts over when its last client leaves and cuts one that connects at
    that moment: a test module then failed to import pynput, now and then."""

    def test_every_suite_runs_under_an_x_server_with_noreset(self):
        workflow = os.path.join(REPO, '.github', 'workflows', 'tests.yml')
        for path, wanted in ((ENTRY, "xvfb-run -a -s '-screen 0 1280x1024x24 -noreset'"),
                             (workflow, 'xvfb-run -a -s "$XVFB_ARGS"')):
            with open(path, encoding='utf-8') as handle:
                text = handle.read()
            with self.subTest(os.path.basename(path)):
                self.assertGreater(text.count('xvfb-run -a'), 0)
                self.assertEqual(text.count('xvfb-run -a'), text.count(wanted))
        self.assertRegex(text, r"XVFB_ARGS: '[^']*-noreset'")


if __name__ == '__main__':
    unittest.main()
