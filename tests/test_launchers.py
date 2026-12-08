# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#44 / #43: the Python commands in bin/ name no one's home directory. Each is a launcher and a
Python program in one file: `#!/bin/sh`, then a line that execs the venv's Python on the file
itself ($WHISPERWRITER_PYTHON, else $HOME/venv/whisper-writer/bin/python), which Python reads as
a string that does nothing.

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_launchers

The commands are run with a throwaway HOME and a fake "python" that only prints what it was
given: nothing of the real home, the real service or the real recordings is touched.
"""
import ast
import os
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

LAUNCHERS = ('whisper-correct', 'whisper-evalset', 'whisper-evalset-score', 'whisper-review',
             'whisper-review-web')
EXEC_LINE = '"exec" "${WHISPERWRITER_PYTHON:-$HOME/venv/whisper-writer/bin/python}" "$0" "$@"'


def path_of(name):
    return os.path.join(REPO, 'bin', name)


def fake_python(folder):
    """An executable that prints `<its own path>|<argv...>` and exits 0."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'python')
    with open(path, 'w') as f:
        f.write('#!/bin/sh\nprintf "%s" "$0"; for a in "$@"; do printf "|%s" "$a"; done; echo\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


class Shape(unittest.TestCase):
    def test_every_launcher_is_a_shell_script_that_execs_the_venv_python(self):
        for name in LAUNCHERS:
            with self.subTest(name):
                with open(path_of(name), encoding='utf-8') as f:
                    lines = f.read().splitlines()
                self.assertEqual(lines[0], '#!/bin/sh')
                self.assertIn(EXEC_LINE, lines)
                self.assertTrue(os.access(path_of(name), os.X_OK))
                self.assertNotIn('/home/', '\n'.join(lines[:12]), 'no one\'s home directory in the header')

    def test_the_file_is_still_a_python_program_with_its_docstring_as___doc__(self):
        for name in LAUNCHERS:
            with self.subTest(name):
                with open(path_of(name), encoding='utf-8') as f:
                    tree = ast.parse(f.read())
                assigned = [n for n in tree.body if isinstance(n, ast.Assign)
                            and [t.id for t in n.targets if isinstance(t, ast.Name)] == ['__doc__']]
                self.assertEqual(len(assigned), 1)
                self.assertTrue(len(assigned[0].value.value) > 80, 'a real description, not a stub')

    def test_no_python_file_of_bin_still_has_a_home_shebang(self):
        names = sorted(os.listdir(os.path.join(REPO, 'bin')))
        self.assertGreaterEqual(len(names), len(LAUNCHERS) + 2, 'control: the whole of bin/ is seen')
        for name in names:
            with open(path_of(name), encoding='utf-8') as f:
                first = f.readline().rstrip('\n')
            self.assertFalse(first.startswith('#!/home/'), f'{name}: {first}')


class Running(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(self.home)

    def run_launcher(self, name, *args, env=None, via=None):
        full = {'PATH': '/usr/bin:/bin', 'HOME': self.home}
        full.update(env or {})
        return subprocess.run([via or path_of(name), *args], env=full, capture_output=True, text=True, timeout=30)

    def test_the_python_of_the_override_variable_runs_the_file_with_its_arguments(self):
        python = fake_python(os.path.join(self.tmp.name, 'elsewhere'))
        for name in LAUNCHERS:
            with self.subTest(name):
                done = self.run_launcher(name, 'open', 'two words', env={'WHISPERWRITER_PYTHON': python})
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.strip(), f'{python}|{path_of(name)}|open|two words')

    def test_without_the_variable_it_is_the_venv_under_home(self):
        python = fake_python(os.path.join(self.home, 'venv', 'whisper-writer', 'bin'))
        done = self.run_launcher('whisper-correct', 'toggle')
        self.assertEqual(done.stdout.strip(), f'{python}|{path_of("whisper-correct")}|toggle')

    def test_a_symlink_into_a_bin_directory_hands_python_the_symlink_path(self):
        python = fake_python(os.path.join(self.home, 'venv', 'whisper-writer', 'bin'))
        link = os.path.join(self.home, 'bin', 'whisper-correct')
        os.makedirs(os.path.dirname(link))
        os.symlink(path_of('whisper-correct'), link)
        done = self.run_launcher('whisper-correct', via=link)
        self.assertEqual(done.stdout.strip(), f'{python}|{link}', 'the file looks for src/ by realpath(__file__)')

    def test_with_no_venv_and_no_variable_it_fails_loudly_instead_of_running_something_else(self):
        done = self.run_launcher('whisper-correct')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('python', done.stderr)


if __name__ == '__main__':
    unittest.main()
