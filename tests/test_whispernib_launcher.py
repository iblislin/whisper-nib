# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#35: bin/whispernib names no Python minor version. It runs in $WHISPERNIB_VENV, else
$HOME/venv/whisper-nib-314. Until #272 it put that venv's CUDA libraries on LD_LIBRARY_PATH; now it
leaves the variable alone.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispernib_launcher

The launcher is run with a throwaway HOME and a fake venv whose "python" only prints what it
was given: the real home, the real venv and the real service are not touched.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(REPO, 'bin', 'whispernib')
sys.dont_write_bytecode = True

FAKE_PYTHON = '''#!/bin/sh
printf 'EXEC|%s\\n' "$*"
printf 'LD|%s\\n' "${LD_LIBRARY_PATH-unset}"
printf 'PYTHON|%s\\n' "$0"
'''


def make_venv(folder):
    """A fake venv at `folder`; returns its python, which prints what it was given."""
    os.makedirs(os.path.join(folder, 'bin'))
    path = os.path.join(folder, 'bin', 'python')
    with open(path, 'w') as f:
        f.write(FAKE_PYTHON)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


class Launcher(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)

    def run_launcher(self, cwd=None, **extra):
        env = {'HOME': self.home.name, 'PATH': os.environ['PATH']}
        env.update(extra)
        return subprocess.run(['sh', LAUNCHER, '--probe'], env=env, cwd=cwd,
                              capture_output=True, text=True)

    @staticmethod
    def lines(done):
        return dict(line.split('|', 1) for line in done.stdout.splitlines() if '|' in line)

    def test_the_venv_named_runs_the_program_and_the_library_path_is_the_callers(self):
        folder = os.path.join(self.home.name, 'any-venv')
        python = make_venv(folder)
        for given, seen in (({}, 'unset'), ({'LD_LIBRARY_PATH': '/already/there'}, '/already/there')):
            done = self.run_launcher(WHISPERNIB_VENV=folder, **given)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(self.lines(done), {'PYTHON': python, 'LD': seen,
                                                'EXEC': '-m whisperwriter --probe'})

    def test_a_relative_venv_is_refused(self):      # the launcher changes the directory before the start
        make_venv(os.path.join(self.home.name, 'v'))
        done = self.run_launcher(cwd=self.home.name, WHISPERNIB_VENV='v')
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertIn('absolute path', done.stderr)

    def test_the_default_venv_is_whisper_nib_314_under_home(self):
        python = make_venv(os.path.join(self.home.name, 'venv', 'whisper-nib-314'))
        done = self.run_launcher()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.lines(done)['PYTHON'], python)

    def test_no_venv_is_an_error_that_names_the_variable(self):
        done = self.run_launcher()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, '')
        self.assertIn('WHISPERNIB_VENV', done.stderr)
        self.assertIn(os.path.join(self.home.name, 'venv', 'whisper-nib-314', 'bin', 'python'), done.stderr)

    def test_the_script_names_no_python_minor_version(self):
        with open(LAUNCHER, encoding='utf-8') as f:
            text = f.read()
        self.assertIsNone(re.search(r'python3\.\d', text))
        self.assertIn('whisper-nib-314', text)     # control: the pattern would find a version name


if __name__ == '__main__':
    unittest.main()
