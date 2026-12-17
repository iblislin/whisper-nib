# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every way of starting a test module runs it inside the user-dirs sandbox (2026-12-14: direct runs
-- `cd tests && python -m unittest test_a test_b` -- bypassed tools/run_tests_parallel.py and
tests/__init__.py, and wrote 48 fake errors into the real recent-errors.json).

Two checks:

- a static scan: every test*.py under tests/ imports `sandboxed` (tests/sandboxed.py) before it
  imports anything that is not the standard library, so a new module cannot skip it;
- a subprocess run of tests/sandbox_canary.py in each invocation style, with HOME pointed at a
  fresh "real home": the canary writes a user file through app_paths, the file lands in the
  sandbox and the "real home" stays empty. A canary with its bootstrap cut out is the control:
  it DOES write the "real home", so an empty one means something.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_user_dirs_bootstrap
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

import ast  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(REPO, 'tests')
BOOTSTRAP = 'sandboxed'


def test_module_paths(tests_dir=TESTS):
    """Every test*.py under tests_dir, the files `unittest discover` loads (and the ones in
    directories that are not packages, which it would not, so a new one cannot hide there)."""
    found = []
    for folder, dirs, files in os.walk(tests_dir):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        found += [os.path.join(folder, f) for f in sorted(files)
                  if f.startswith('test') and f.endswith('.py')]
    return found


def bootstrap_problem(source):
    """Why `source` does not start in the sandbox, or None when it does: `import sandboxed`
    must come before any import of something that is not the standard library (the only
    statements allowed ahead of it are the docstring, standard-library imports, assignments
    and the sys.path.insert that makes `sandboxed` importable)."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Import) and any(a.name == BOOTSTRAP for a in node.names):
            return None
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = ['.' * node.level + (node.module or '')]
        elif isinstance(node, (ast.Assign, ast.Expr)):
            continue          # the docstring, REPO = ..., sys.path.insert(...)
        else:
            return f'line {node.lineno}: a {type(node).__name__} comes before `import {BOOTSTRAP}`'
        for name in names:
            if name.split('.')[0] not in sys.stdlib_module_names:
                return f'line {node.lineno}: `{name}` is imported before `import {BOOTSTRAP}`'
    return f'no `import {BOOTSTRAP}`'


class EveryTestModuleBootstraps(unittest.TestCase):
    def test_the_scan_finds_the_test_modules(self):
        # the control: a scan that found nothing would pass the test below
        paths = test_module_paths()
        self.assertGreater(len(paths), 200)
        names = {os.path.relpath(p, TESTS) for p in paths}
        self.assertIn('test_user_dirs_guard.py', names)
        self.assertIn(os.path.join('rewrite_specs', 'test_main_spec.py'), names)
        self.assertIn(os.path.join('contract', 'test_client_contract.py'), names)

    def test_every_test_module_imports_the_sandbox_first(self):
        bad = {}
        for path in test_module_paths():
            with open(path, encoding='utf-8') as handle:
                problem = bootstrap_problem(handle.read())
            if problem:
                bad[os.path.relpath(path, REPO)] = problem
        self.assertEqual(bad, {}, 'start the module with the three lines in tests/sandboxed.py')

    def test_the_checker_tells_good_from_bad(self):
        good = ('"""doc"""\nimport os\nimport sys\nsys.path.insert(0, os.getcwd())\n'
                'import sandboxed\nfrom whisperwriter import app_paths\n')
        self.assertIsNone(bootstrap_problem(good))
        self.assertIsNone(bootstrap_problem('from __future__ import annotations\n' + good))
        self.assertIn('no `import sandboxed`', bootstrap_problem('import os\n'))
        self.assertIn('whisperwriter', bootstrap_problem(
            'import os\nfrom whisperwriter import app_paths\nimport sandboxed\n'))
        self.assertIn('PySide6', bootstrap_problem(
            'import PySide6.QtCore\nimport sandboxed\n'))
        self.assertIn('FunctionDef', bootstrap_problem(
            'def f():\n    pass\nimport sandboxed\n'))


def scrubbed_env(base, real_home):
    """The environment of a developer's shell with HOME at `real_home` (a throwaway directory
    standing in for the real one) and no trace of a sandbox or of this test run's own."""
    env = {k: v for k, v in os.environ.items()
           if k not in ('WW_TEST_SANDBOX', 'PYTHON_KEYRING_BACKEND', 'WW_CANARY_REPORT',
                        'WHISPER_RECORDINGS_DIR', 'WHISPERWRITER_PROFILES_DIR',
                        'http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY',
                        'no_proxy', 'NO_PROXY')
           and not k.startswith('XDG_')}
    tmp = os.path.join(base, 'tmp')
    os.makedirs(tmp)
    env.update(HOME=real_home, TMPDIR=tmp, TEMP=tmp, TMP=tmp, QT_QPA_PLATFORM='offscreen',
               PYTHONDONTWRITEBYTECODE='1')
    if os.name == 'nt':
        env.update(USERPROFILE=real_home, APPDATA=os.path.join(real_home, 'AppData', 'Roaming'),
                   LOCALAPPDATA=os.path.join(real_home, 'AppData', 'Local'))
    return env


def tree(folder):
    return sorted(os.path.relpath(os.path.join(d, n), folder)
                  for d, dirs, files in os.walk(folder) for n in dirs + files)


class DirectRunsUseTheSandbox(unittest.TestCase):
    def run_canary(self, argv, cwd=REPO, canary=None):
        """Run `python <argv>` in `cwd` as a developer would. Returns (report or None, the real
        home's files, the process)."""
        base = tempfile.mkdtemp(prefix='wwt-bootstrap-')
        self.addCleanup(__import__('shutil').rmtree, base, True)
        real_home = os.path.join(base, 'real-home')
        os.makedirs(real_home)
        env = scrubbed_env(base, real_home)
        env['WW_CANARY_REPORT'] = os.path.join(base, 'report.json')
        proc = subprocess.run([sys.executable] + argv, cwd=cwd, env=env, text=True,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        report = None
        if os.path.isfile(env['WW_CANARY_REPORT']):
            with open(env['WW_CANARY_REPORT'], encoding='utf-8') as handle:
                report = json.load(handle)
        return report, tree(real_home), proc, os.path.join(base, 'tmp')

    def assert_sandboxed(self, argv, cwd):
        report, left_in_real_home, proc, tmp = self.run_canary(argv, cwd)
        out = f'{argv} in {cwd}:\n{proc.stdout}\n{proc.stderr}'
        self.assertEqual(proc.returncode, 0, out)
        self.assertIsNotNone(report, 'the canary reported nothing\n' + out)
        # positive control: the file was written, through the app's own path, in the sandbox
        self.assertTrue(report['written'], out)
        self.assertTrue(report['sandbox'], out)
        self.assertEqual(os.path.commonpath([report['path'], report['sandbox']]),
                         report['sandbox'], out)
        self.assertTrue(report['sandbox'].startswith(tmp), out)
        # ... and nothing reached the real home
        self.assertEqual(left_in_real_home, [], out)

    def test_unittest_a_module_from_tests(self):
        self.assert_sandboxed(['-m', 'unittest', 'sandbox_canary'], TESTS)

    def test_unittest_a_module_of_the_package_from_the_root(self):
        self.assert_sandboxed(['-m', 'unittest', 'tests.sandbox_canary'], REPO)

    def test_discover_without_the_top_level_option(self):
        self.assert_sandboxed(['-m', 'unittest', 'discover', '-s', 'tests', '-p',
                               'sandbox_canary.py'], REPO)

    def test_the_file_by_path_from_the_root(self):
        self.assert_sandboxed([os.path.join('tests', 'sandbox_canary.py')], REPO)

    def test_the_file_from_tests(self):
        self.assert_sandboxed(['sandbox_canary.py'], TESTS)

    def test_a_real_module_run_directly_passes_its_own_sandbox_guard(self):
        # test_user_dirs_guard fails when it runs with no sandbox
        report, left, proc, _ = self.run_canary(['-m', 'unittest', 'test_user_dirs_guard'], TESTS)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(left, [], proc.stderr)

    def test_without_the_bootstrap_the_canary_does_write_the_real_home(self):
        # the control for the tests above: the instrument sees a leak when there is one
        with open(os.path.join(TESTS, 'sandbox_canary.py'), encoding='utf-8') as handle:
            lines = handle.read().splitlines(keepends=True)
        cut = ('sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))',
               'import sandboxed  # noqa: E402,F401')
        kept = [ln for ln in lines if ln.strip() not in cut]
        self.assertEqual(len(lines) - len(kept), 2, 'the canary lost its bootstrap lines')
        source = ''.join(kept).replace(
            'REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))',
            f'REPO = {REPO!r}')
        self.assertNotIn('sandboxed', source)
        self.assertIn(repr(REPO), source)
        with tempfile.TemporaryDirectory(prefix='wwt-nobootstrap-') as folder:
            with open(os.path.join(folder, 'canary_without.py'), 'w', encoding='utf-8') as out:
                out.write(source)
            report, left, proc, _ = self.run_canary(['canary_without.py'], folder)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIsNotNone(report, proc.stderr)
        self.assertFalse(report['sandbox'])
        self.assertTrue(left, 'the real home stayed empty: the check cannot see a leak')
        self.assertTrue(any(p.endswith('recent-errors.json') for p in left), left)


if __name__ == '__main__':
    unittest.main()
