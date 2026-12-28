# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A test applies the application theme only through `tests/theme_support.py`.

`theme.apply_theme` configures fomantic-qt, which refuses a `configure()` once any of its widgets
exists. Since #198/#203/#204/#205 many application widgets are fomantic-qt widgets, so a test
that called `apply_theme` itself failed whenever an earlier test of the same process had built
one with the default configuration (2026-12-20: `test_rec_indicator.NoWindowBackground` after
`test_evalset_ui`, in one shard). `apply_theme_fresh` deletes what earlier tests left to
`deleteLater()` and resets the configuration first.

The scan parses every test module and fails for a call (not a mention in a string) of
`apply_theme`, `configure_fomantic` or `fomantic_qt.configure`, bare or as an attribute. A child
process probe passes its code as a string and is not a call here; `tests/fixtures/` holds scripts
that only ever run as a child process, so a fresh process is what they have. ALLOWED names the
files that must make the raw call, each with its reason.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_theme_apply_scan
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
NAMES = frozenset({'apply_theme', 'configure_fomantic'})
FOMANTIC_NAMES = frozenset({'fomantic_qt'})      # `<name>.configure(...)`
SKIPPED_DIRS = frozenset({'fixtures', '__pycache__'})
ALLOWED = {
    'theme_support.py': 'the helper itself: it resets the configuration, then applies the theme',
}


def raw_calls(source):
    """(line, name) of every call of `apply_theme` / `configure_fomantic` (bare or as an
    attribute of anything) and of `fomantic_qt.configure` (also through `import fomantic_qt as x`)
    in Python source."""
    tree = ast.parse(source)
    fomantic = set(FOMANTIC_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            fomantic.update(a.asname for a in node.names
                            if a.name == 'fomantic_qt' and a.asname)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in NAMES:
            found.append((node.lineno, func.id))
        elif isinstance(func, ast.Attribute):
            if func.attr in NAMES:
                found.append((node.lineno, func.attr))
            elif (func.attr == 'configure' and isinstance(func.value, ast.Name)
                  and func.value.id in fomantic):
                found.append((node.lineno, 'fomantic_qt.configure'))
    return found


def without_the_way_back(source):
    """The lines that call `apply_theme_fresh` with the application alone."""
    return [node.lineno for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call)
            and getattr(node.func, 'id', getattr(node.func, 'attr', '')) == 'apply_theme_fresh'
            and len(node.args) + len(node.keywords) < 2]


def replaced_clean_ups(source):
    """The lines that put something else in the place of a test's `addCleanup`: an assignment, or a method."""
    tree = ast.parse(source)
    found = [target.lineno for node in ast.walk(tree) if isinstance(node, ast.Assign)
             for target in node.targets if getattr(target, 'attr', getattr(target, 'id', '')) == 'addCleanup']
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any('TestCase' in ast.unparse(base) for base in node.bases):
            found += [item.lineno for item in node.body if getattr(item, 'name', '') == 'addCleanup']
    return sorted(set(found))


def test_modules():
    """Relative path of every .py file under tests/, fixtures left out."""
    found = []
    for root, dirs, files in os.walk(TESTS):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS)
        for name in sorted(files):
            if name.endswith('.py'):
                found.append(os.path.relpath(os.path.join(root, name), TESTS))
    return found


def read(relative):
    with open(os.path.join(TESTS, relative), encoding='utf-8') as handle:
        return handle.read()


class TheScanFindsWhatItShould(unittest.TestCase):
    """The instrument, before the corpus: every shape of raw call is found, and nothing else."""

    def test_each_shape_of_raw_call_is_found(self):
        source = '\n'.join([
            'theme.apply_theme(app)',                               # 1
            'from whispernib.ui.theme import apply_theme',
            'apply_theme(app)',                                     # 3
            'self.theme.configure_fomantic(app, font)',             # 4
            'import fomantic_qt',
            'fomantic_qt.configure(em_px=17.0)',                    # 6
            'import fomantic_qt as fq',
            'fq.configure(em_px=17.0)',                             # 8
        ])
        self.assertEqual(raw_calls(source), [
            (1, 'apply_theme'), (3, 'apply_theme'), (4, 'configure_fomantic'),
            (6, 'fomantic_qt.configure'), (8, 'fomantic_qt.configure')])

    def test_the_helper_a_mention_in_a_string_and_a_mock_are_not_calls(self):
        source = '\n'.join([
            'apply_theme_fresh(app, self.addCleanup)',
            'run_probe("theme.apply_theme(app)")',
            "mock.patch.object(theme, 'apply_theme')",
            "mock.patch.object(theme, 'configure_fomantic', side_effect=f)",
            'apply_theme.assert_called_once_with(app)',
            'other.configure(1)',
        ])
        self.assertEqual(raw_calls(source), [])

    def test_a_call_without_the_way_back_is_found(self):
        source = '\n'.join([
            'apply_theme_fresh(app)',                               # 1
            'theme_support.apply_theme_fresh(cls.app)',             # 2
            'apply_theme_fresh(app, self.addCleanup)',
            'apply_theme_fresh(app, add_cleanup=undo.append)',
            'run_probe("apply_theme_fresh(app)")',
        ])
        self.assertEqual(without_the_way_back(source), [1, 2])

    def test_a_replaced_clean_up_is_found(self):
        source = '\n'.join([
            'cls.addCleanup = cls.addClassCleanup',                 # 1
            'class A(unittest.TestCase):',
            '    addCleanup = None',                                # 3
            'class B(unittest.TestCase):',
            '    def addCleanup(cls, function): pass',              # 5
            'class StandIn:',
            '    def addCleanup(self, function): pass',
            'self.addCleanup(cls.addClassCleanup)',
        ])
        self.assertEqual(replaced_clean_ups(source), [1, 3, 5])

    def test_the_corpus_is_read_and_holds_a_known_call(self):
        modules = test_modules()
        self.assertGreater(len(modules), 100, 'control: the test modules were found')
        self.assertIn('theme_support.py', modules)
        self.assertNotIn(os.path.join('fixtures', 'vtab_rest_probe.py'), modules)
        # control: the helper is where the two real calls live, so the scan sees real code
        self.assertEqual([name for _, name in raw_calls(read('theme_support.py'))],
                         ['configure_fomantic', 'apply_theme'])


class EveryTestAppliesTheThemeThroughTheHelper(unittest.TestCase):
    def test_no_test_module_calls_apply_theme_or_configure_directly(self):
        offenders = []
        for relative in test_modules():
            if relative in ALLOWED:
                continue
            for line, name in raw_calls(read(relative)):
                offenders.append(f'tests/{relative}:{line} calls {name}')
        self.assertEqual(offenders, [], 'use apply_theme_fresh from tests/theme_support.py '
                                        '(it resets fomantic-qt\'s configuration first)')

    def test_every_call_says_where_the_way_back_goes(self):
        # Python says so too, but only when the line runs
        found = [f'tests/{relative}:{line}' for relative in test_modules()
                 for line in without_the_way_back(read(relative))]
        self.assertEqual(found, [], 'apply_theme_fresh(app, self.addCleanup): it undoes the theme by itself')

    def test_no_class_puts_the_clean_ups_of_its_tests_off(self):
        # `cls.addCleanup = cls.addClassCleanup`, meant for themed(cls), also caught every `self.addCleanup`:
        # 674 clean-ups of 199 tests ran only when the class ended (2026-12-28)
        found = [f'tests/{relative}:{line}' for relative in test_modules()
                 for line in replaced_clean_ups(read(relative))]
        self.assertEqual(found, [], 'themed(cls) and patched_config(cls) take the class as it is '
                                    '(theme_support.clean_up_of)')

    def test_an_allowed_file_exists_and_still_needs_its_exemption(self):
        for relative in ALLOWED:
            self.assertTrue(raw_calls(read(relative)), f'{relative} no longer calls: drop it')


if __name__ == '__main__':
    unittest.main()
