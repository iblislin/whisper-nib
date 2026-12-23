# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#116: `QApplication.allWidgets()` and `topLevelWidgets()` are called only through the GC-safe
helpers in `src/whisperwriter/ui/widgets/widget_lists.py` (`all_widgets`, `top_level_widgets`).
A bare call can read a widget the cycle collector freed half-way through the list (#115:
SIGSEGV in QObject::property under PySide::getWrapperForQObject).

The scan reads every `.py` file under src/, tests/ and tools/ as Python tokens, so comments and
strings (docstrings that explain the bug) do not count, and flags any `.allWidgets` or
`.topLevelWidgets` attribute, called or not (a bound method kept and called later is the same
bare call). ALLOWED names the files that must make the raw call, each with its reason.

#119 adds the application's `setStyle` and `setStyleSheet`: Qt walks its own copy of the widget
list inside them and calls Python code on the way (SIGSEGV in QCoreApplication::notifyInternal2
under QApplication::setStyle), so they go through `set_style` / `set_style_sheet`. A widget's
own `setStyleSheet` is not that call, so these two names count only on an application receiver
(`app`, `APP`, `QApplication`, `qApp`, `QApplication.instance()`).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widget_lists_scan
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import os
import tempfile
import tokenize
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOTS = ('src', 'tests', 'tools')
NAMES = frozenset({'allWidgets', 'topLevelWidgets'})
APP_NAMES = frozenset({'setStyle', 'setStyleSheet'})      # only on an application receiver
APP_RECEIVERS = frozenset({'app', 'APP', 'QApplication', 'qApp'})
HELPER = 'src/whisperwriter/ui/widgets/widget_lists.py'
ALLOWED = {
    HELPER: 'the helpers themselves',
    'tests/test_all_widgets_gc.py': "the oracle: the helpers' result equals Qt's own call",
    'tests/fixtures/all_widgets_gc_probe.py': 'the unprotected arm that shows the crash, run by hand',
    'tests/fixtures/set_style_gc_probe.py': 'the unprotected arms that show #119, run by hand',
    'tools/run_tests_parallel.py': 'living_widgets(): it holds the collector off itself, and a shard can '
                                   'run without the program on its path',
}


def _application_receiver(before):
    """Whether the tokens before `.` end in an application: `app`, `cls.app`,
    `QApplication.instance()` ..."""
    if before and before[-1].type == tokenize.NAME:
        return before[-1].string in APP_RECEIVERS
    return [t.string for t in before[-3:]] == ['instance', '(', ')']


def bare_calls(source):
    """(line, name) of every `.allWidgets` / `.topLevelWidgets` attribute in Python source, and
    of every `.setStyle` / `.setStyleSheet` attribute on an application."""
    found = []
    seen = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                        tokenize.DEDENT):
            continue
        dotted = bool(seen) and seen[-1].type == tokenize.OP and seen[-1].string == '.'
        if tok.type == tokenize.NAME and dotted and (
                tok.string in NAMES
                or (tok.string in APP_NAMES and _application_receiver(seen[:-1]))):
            found.append((tok.start[0], tok.string))
        seen.append(tok)
    return found


def python_files(repo, roots=ROOTS):
    for root in roots:
        for folder, dirs, files in os.walk(os.path.join(repo, root)):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            for name in files:
                if name.endswith('.py'):
                    yield os.path.join(folder, name)


def scan(repo, roots=ROOTS):
    """{repo-relative path: [(line, name), ...]} for every file with a bare call."""
    hits = {}
    for path in python_files(repo, roots):
        with open(path, encoding='utf-8') as f:
            found = bare_calls(f.read())
        if found:
            hits[os.path.relpath(path, repo).replace(os.sep, '/')] = found
    return hits


class BareWidgetListCalls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hits = scan(REPO)

    def test_no_bare_call_outside_the_allow_list(self):
        outside = {path: found for path, found in self.hits.items() if path not in ALLOWED}
        self.assertEqual(outside, {}, 'use all_widgets() / top_level_widgets() / set_style() / '
                         'set_style_sheet() from whisperwriter.ui.widgets.widget_lists '
                         '(#115, #116, #119)')

    def test_control_the_helper_itself_is_found(self):
        # the scan really reads the helper module and really recognises the four calls in it
        self.assertEqual(sorted(name for _, name in self.hits.get(HELPER, [])),
                         ['allWidgets', 'setStyle', 'setStyleSheet', 'topLevelWidgets'])

    def test_control_the_scan_reads_every_root(self):
        for root in ROOTS:
            with self.subTest(root=root):
                self.assertGreater(len(list(python_files(REPO, (root,)))), 5)

    def test_every_allowed_file_still_needs_its_place(self):
        # an allow-list entry whose file no longer makes the call is stale: remove it
        for path in ALLOWED:
            with self.subTest(path=path):
                self.assertIn(path, self.hits)


class TheScanCatches(unittest.TestCase):
    """Mutation proofs: a planted file in a scratch tree, scanned the same way."""

    def planted(self, text):
        with tempfile.TemporaryDirectory() as tree:
            os.makedirs(os.path.join(tree, 'tests'))
            with open(os.path.join(tree, 'tests', 'test_planted.py'), 'w', encoding='utf-8') as f:
                f.write(text)
            return scan(tree, ('tests',)).get('tests/test_planted.py', [])

    def test_a_bare_all_widgets_call(self):
        self.assertEqual(self.planted('found = QApplication.allWidgets()\n'), [(1, 'allWidgets')])

    def test_a_bare_top_level_call_on_an_instance(self):
        self.assertEqual(self.planted('x = 1\nfor w in APP.topLevelWidgets():\n    pass\n'),
                         [(2, 'topLevelWidgets')])

    def test_a_bound_method_kept_for_later(self):
        self.assertEqual(self.planted('take = app.allWidgets\n'), [(1, 'allWidgets')])

    def test_a_call_split_over_lines(self):
        self.assertEqual(self.planted('found = (QApplication\n         .allWidgets())\n'),
                         [(2, 'allWidgets')])

    def test_the_application_style_calls(self):
        # #119: every application receiver the tests and the theme use
        self.assertEqual(self.planted('APP.setStyle("Fusion")\n'
                                      'cls.app.setStyleSheet(sheet)\n'
                                      'QApplication.instance().setStyleSheet("")\n'
                                      'self.addCleanup(app.setStyleSheet, old)\n'),
                         [(1, 'setStyle'), (2, 'setStyleSheet'), (3, 'setStyleSheet'),
                          (4, 'setStyleSheet')])

    def test_not_a_widgets_own_style_sheet(self):
        self.assertEqual(self.planted('label.setStyleSheet("")\nself.setStyle(style)\n'
                                      'set_style_sheet(APP, sheet)\n'), [])

    def test_not_a_comment_a_docstring_or_the_helpers(self):
        self.assertEqual(self.planted('"""QApplication.allWidgets() is unsafe."""\n'
                                      '# app.topLevelWidgets() too\n'
                                      'found = all_widgets(app) + top_level_widgets()\n'), [])


if __name__ == '__main__':
    unittest.main()
