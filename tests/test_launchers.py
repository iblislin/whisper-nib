# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#44 / #43: the Python commands in bin/ name no one's home directory. Each is a launcher and a
Python program in one file: `#!/bin/sh`, then a line that execs the venv's Python on the file
itself, which Python reads as a string that does nothing. The interpreter is $WHISPERWRITER_PYTHON,
else the python of the venv $WHISPERNIB_VENV names, else of $HOME/venv/whisper-nib-314 (the venv
of bin/whispernib).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_launchers

The commands are run with a throwaway HOME and a fake "python" that only prints what it was
given: nothing of the real home, the real service or the real recordings is touched.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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
EXEC_LINE = ('"exec" "${WHISPERWRITER_PYTHON:-${WHISPERNIB_VENV:-$HOME/venv/whisper-nib-314}/bin/python}" '
             '"$0" "$@"')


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
        # Files only: a git-ignored bin/__pycache__ (left by importing a launcher) is no launcher.
        names = sorted(name for name in os.listdir(os.path.join(REPO, 'bin'))
                       if os.path.isfile(path_of(name)))
        self.assertGreaterEqual(len(names), len(LAUNCHERS) + 2, 'control: the whole of bin/ is seen')
        for name in names:
            with open(path_of(name), encoding='utf-8') as f:
                first = f.readline().rstrip('\n')
            self.assertFalse(first.startswith('#!/home/'), f'{name}: {first}')


TOOL_LAUNCHERS = ('build_r4_user_set.py', 'dictation_stats.py', 'export_ios_settings.py',
                  'refresh_drafts.py')


class ToolScripts(unittest.TestCase):
    """#43: the executable developer tools (two are started by systemd units) use the same header,
    so no file in tools/ names anyone's home directory either."""

    def tool(self, name):
        return os.path.join(REPO, 'tools', name)

    def test_the_executable_tools_use_the_launcher_header(self):
        for name in TOOL_LAUNCHERS:
            with self.subTest(name):
                with open(self.tool(name), encoding='utf-8') as f:
                    text = f.read()
                lines = text.splitlines()
                self.assertEqual(lines[0], '#!/bin/sh')
                self.assertIn(EXEC_LINE, lines)
                self.assertTrue(os.access(self.tool(name), os.X_OK))
                tree = ast.parse(text)
                assigned = [n for n in tree.body if isinstance(n, ast.Assign)
                            and [t.id for t in n.targets if isinstance(t, ast.Name)] == ['__doc__']]
                self.assertEqual(len(assigned), 1)
                self.assertTrue(len(assigned[0].value.value) > 80)

    def test_no_file_under_tools_has_a_home_shebang(self):
        seen = 0
        for root, _dirs, files in os.walk(os.path.join(REPO, 'tools')):
            for name in files:
                path = os.path.join(root, name)
                with open(path, 'rb') as f:
                    first = f.readline().rstrip(b'\n')
                seen += 1
                self.assertFalse(first.startswith(b'#!/home/'), f'{path}: {first!r}')
        self.assertGreater(seen, 20, 'control: tools/ was walked')

    def test_a_tool_runs_through_the_python_of_the_override_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            python = fake_python(os.path.join(tmp, 'py'))
            done = subprocess.run([self.tool('dictation_stats.py'), '--x'],
                                  env={'PATH': '/usr/bin:/bin', 'HOME': tmp, 'WHISPERWRITER_PYTHON': python},
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), f'{python}|{self.tool("dictation_stats.py")}|--x')


class Interpreter(unittest.TestCase):
    """Which python each command picks: WHISPERWRITER_PYTHON, then WHISPERNIB_VENV, then the
    default venv under HOME. All three stubs exist in every case, so the order is what decides."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        self.default = fake_python(os.path.join(self.home, 'venv', 'whisper-nib-314', 'bin'))
        self.venv = os.path.join(self.tmp.name, 'named venv')
        self.named = fake_python(os.path.join(self.venv, 'bin'))
        self.override = fake_python(os.path.join(self.tmp.name, 'elsewhere'))

    def commands(self):
        return ([path_of(n) for n in LAUNCHERS]
                + [os.path.join(REPO, 'tools', n) for n in TOOL_LAUNCHERS])

    def check(self, env, python):
        for path in self.commands():
            with self.subTest(os.path.basename(path)):
                done = subprocess.run([path, '--x'], capture_output=True, text=True, timeout=30,
                                      env={'PATH': '/usr/bin:/bin', 'HOME': self.home, **env})
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(done.stdout.strip(), f'{python}|{path}|--x')

    def test_the_python_variable_wins_over_the_venv_variable_and_the_default(self):
        self.check({'WHISPERWRITER_PYTHON': self.override, 'WHISPERNIB_VENV': self.venv},
                   self.override)

    def test_the_venv_variable_wins_over_the_default(self):
        self.check({'WHISPERNIB_VENV': self.venv}, self.named)

    def test_with_neither_variable_it_is_the_default_venv_under_home(self):
        self.check({}, self.default)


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
        python = fake_python(os.path.join(self.home, 'venv', 'whisper-nib-314', 'bin'))
        done = self.run_launcher('whisper-correct', 'toggle')
        self.assertEqual(done.stdout.strip(), f'{python}|{path_of("whisper-correct")}|toggle')

    def test_a_symlink_into_a_bin_directory_hands_python_the_symlink_path(self):
        python = fake_python(os.path.join(self.home, 'venv', 'whisper-nib-314', 'bin'))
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
