# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#35: bin/whispernib names no Python minor version. It runs in $WHISPERNIB_VENV, else
$HOME/venv/whisper-nib-314, and asks that venv's own Python where its site-packages is (the
pip CUDA libraries sit under it and go on LD_LIBRARY_PATH).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispernib_launcher

The launcher is run with a throwaway HOME and a fake venv whose "python" only prints what it
was given: the real home, the real venv and the real service are not touched.
"""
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

# `python -c ...` is the launcher asking for purelib; anything else is the final exec.
FAKE_PYTHON = '''#!/bin/sh
if [ "$1" = -c ]; then
    printf '%s\\n' "$FAKE_PURELIB"
    exit 0
fi
printf 'EXEC|%s\\n' "$*"
printf 'LD|%s\\n' "$LD_LIBRARY_PATH"
printf 'PYTHON|%s\\n' "$0"
'''


def make_venv(folder):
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

    def run_launcher(self, **extra):
        env = {'HOME': self.home.name, 'PATH': os.environ['PATH'],
               'FAKE_PURELIB': '/fake/lib/python3.99/site-packages'}
        env.update(extra)
        return subprocess.run(['sh', LAUNCHER, '--probe'], env=env, capture_output=True, text=True)

    @staticmethod
    def lines(done):
        return dict(line.split('|', 1) for line in done.stdout.splitlines() if '|' in line)

    def test_the_site_packages_comes_from_the_venvs_own_python(self):
        venv = os.path.join(self.home.name, 'any-venv')
        python = make_venv(venv)
        done = self.run_launcher(WHISPERNIB_VENV=venv)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = self.lines(done)
        # control: the fake ran as the final exec, with the module and the arguments
        self.assertEqual(got['PYTHON'], python)
        self.assertEqual(got['EXEC'], '-m whisperwriter --probe')
        site = '/fake/lib/python3.99/site-packages'
        self.assertTrue(got['LD'].startswith(f'{site}/nvidia/cublas/lib:{site}/nvidia/cudnn/lib'), got['LD'])

    def test_an_existing_ld_library_path_is_kept_after_the_cuda_libraries(self):
        venv = os.path.join(self.home.name, 'any-venv')
        make_venv(venv)
        got = self.lines(self.run_launcher(WHISPERNIB_VENV=venv, LD_LIBRARY_PATH='/already/there'))
        self.assertTrue(got['LD'].endswith(':/already/there'), got['LD'])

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
