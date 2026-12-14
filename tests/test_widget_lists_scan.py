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

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_widget_lists_scan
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
HELPER = 'src/whisperwriter/ui/widgets/widget_lists.py'
ALLOWED = {
    HELPER: 'the helpers themselves',
    'tests/test_all_widgets_gc.py': "the oracle: the helpers' result equals Qt's own call",
    'tests/fixtures/all_widgets_gc_probe.py': 'the unprotected arm that shows the crash, run by hand',
}


def bare_calls(source):
    """(line, name) of every `.allWidgets` / `.topLevelWidgets` attribute in Python source."""
    found = []
    previous = None
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                        tokenize.DEDENT):
            continue
        if (tok.type == tokenize.NAME and tok.string in NAMES and previous is not None
                and previous.type == tokenize.OP and previous.string == '.'):
            found.append((tok.start[0], tok.string))
        previous = tok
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
        self.assertEqual(outside, {}, 'use all_widgets() / top_level_widgets() from '
                         'whisperwriter.ui.widgets.widget_lists (#115, #116)')

    def test_control_the_helper_itself_is_found(self):
        # the scan really reads the helper module and really recognises both calls in it
        self.assertEqual(sorted(name for _, name in self.hits.get(HELPER, [])),
                         ['allWidgets', 'topLevelWidgets'])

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

    def test_not_a_comment_a_docstring_or_the_helpers(self):
        self.assertEqual(self.planted('"""QApplication.allWidgets() is unsafe."""\n'
                                      '# app.topLevelWidgets() too\n'
                                      'found = all_widgets(app) + top_level_widgets()\n'), [])


if __name__ == '__main__':
    unittest.main()
