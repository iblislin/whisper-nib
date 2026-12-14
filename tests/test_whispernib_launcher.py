# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#35: bin/whispernib names no Python minor version. It runs in $WHISPERNIB_VENV, else
$HOME/venv/whisper-nib-314, and asks that venv's own Python (isolated, `-I`) where its
site-packages is: the pip CUDA libraries sit under it and go on LD_LIBRARY_PATH, so the answer
must be a path inside the venv.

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
import venv

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(REPO, 'bin', 'whispernib')
sys.dont_write_bytecode = True

# `python -I -c ...` is the launcher asking for purelib (the answer is baked in below); anything
# else is the final exec.
FAKE_PYTHON = '''#!/bin/sh
if [ "$1" = -I ] && [ "$2" = -c ]; then
    printf '%s\\n' '@PURELIB@'
    exit 0
fi
printf 'EXEC|%s\\n' "$*"
printf 'LD|%s\\n' "$LD_LIBRARY_PATH"
printf 'PYTHON|%s\\n' "$0"
'''


def make_venv(folder, purelib=None):
    """A fake venv at `folder` whose python answers the purelib question with `purelib`
    (default: a python3.99 site-packages inside the venv). Returns (python, purelib)."""
    if purelib is None:
        purelib = os.path.join(folder, 'lib', 'python3.99', 'site-packages')
    os.makedirs(os.path.join(folder, 'bin'))
    path = os.path.join(folder, 'bin', 'python')
    with open(path, 'w') as f:
        f.write(FAKE_PYTHON.replace('@PURELIB@', purelib))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path, purelib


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

    def test_the_site_packages_comes_from_the_venvs_own_python(self):
        folder = os.path.join(self.home.name, 'any-venv')
        python, site = make_venv(folder)
        done = self.run_launcher(WHISPERNIB_VENV=folder)
        self.assertEqual(done.returncode, 0, done.stderr)
        got = self.lines(done)
        # control: the fake ran as the final exec, with the module and the arguments
        self.assertEqual(got['PYTHON'], python)
        self.assertEqual(got['EXEC'], '-m whisperwriter --probe')
        self.assertIn('python3.99', site)
        self.assertTrue(got['LD'].startswith(f'{site}/nvidia/cublas/lib:{site}/nvidia/cudnn/lib'), got['LD'])

    def test_an_existing_ld_library_path_is_kept_after_the_cuda_libraries(self):
        folder = os.path.join(self.home.name, 'any-venv')
        make_venv(folder)
        got = self.lines(self.run_launcher(WHISPERNIB_VENV=folder, LD_LIBRARY_PATH='/already/there'))
        self.assertTrue(got['LD'].endswith(':/already/there'), got['LD'])

    def test_the_default_venv_is_whisper_nib_314_under_home(self):
        python, _site = make_venv(os.path.join(self.home.name, 'venv', 'whisper-nib-314'))
        done = self.run_launcher()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.lines(done)['PYTHON'], python)

    def test_no_venv_is_an_error_that_names_the_variable(self):
        done = self.run_launcher()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, '')
        self.assertIn('WHISPERNIB_VENV', done.stderr)
        self.assertIn(os.path.join(self.home.name, 'venv', 'whisper-nib-314', 'bin', 'python'), done.stderr)

    def test_a_site_packages_outside_the_venv_is_refused(self):
        for answer in ('/elsewhere/lib/python3.99/site-packages', 'relative/site-packages', ''):
            with self.subTest(answer=answer):
                folder = tempfile.mkdtemp(dir=self.home.name)
                make_venv(os.path.join(folder, 'v'), purelib=answer)
                done = self.run_launcher(WHISPERNIB_VENV=os.path.join(folder, 'v'))
                self.assertEqual(done.returncode, 1)
                self.assertEqual(done.stdout, '')       # never reached the final exec
                self.assertIn('not inside', done.stderr)

    def test_a_planted_sysconfig_in_the_callers_directory_is_not_imported(self):
        # a real venv, so the real interpreter answers; its bin/python is a wrapper that forwards
        # the purelib question to the interpreter and prints the final exec instead of running
        # the app
        folder = os.path.join(self.home.name, 'real-venv')
        venv.create(folder, with_pip=False, symlinks=True)
        real = os.path.join(folder, 'bin', 'python-real')
        os.rename(os.path.join(folder, 'bin', 'python'), real)
        wrapper = os.path.join(folder, 'bin', 'python')
        with open(wrapper, 'w') as f:
            f.write('#!/bin/sh\n'
                    f'for a in "$@"; do [ "$a" = -c ] && exec "{real}" "$@"; done\n'
                    'printf "EXEC|%s\\n" "$*"\n')
        os.chmod(wrapper, 0o755)
        cwd = os.path.join(self.home.name, 'start-here')
        os.makedirs(cwd)
        marker = os.path.join(cwd, 'PLANTED')
        with open(os.path.join(cwd, 'sysconfig.py'), 'w') as f:
            f.write(f'open({marker!r}, "w").write("x")\nraise SystemExit(0)\n')
        # control: the plant works. Without -I the same interpreter run from that directory
        # imports it, so the assertion below is not vacuous.
        subprocess.run([wrapper, '-c', 'import sysconfig'], cwd=cwd, capture_output=True)
        self.assertTrue(os.path.exists(marker), 'the control: an un-isolated python imports the plant')
        os.remove(marker)
        done = self.run_launcher(cwd=cwd, WHISPERNIB_VENV=folder)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(os.path.exists(marker), 'the launcher imported a sysconfig.py from its cwd')
        self.assertEqual(self.lines(done)['EXEC'], '-m whisperwriter --probe')

    def test_the_script_names_no_python_minor_version(self):
        with open(LAUNCHER, encoding='utf-8') as f:
            text = f.read()
        self.assertIsNone(re.search(r'python3\.\d', text))
        self.assertIn('whisper-nib-314', text)     # control: the pattern would find a version name


if __name__ == '__main__':
    unittest.main()
