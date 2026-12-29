# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""No file of the program's own folder stays open so that Windows Installer cannot move it (#533)."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import char_ngram, install_files, lexicon, shared_file     # noqa: E402


class WhoMapsAFile(unittest.TestCase):
    def test_both_files_of_the_candidates_are_opened_shared(self):
        class Asked(OSError):       # what the two let through as it is
            pass
        for module, make in ((char_ngram, char_ngram.CharNgram), (lexicon, lexicon.CompactLexicon)):
            with self.subTest(module=module.__name__), mock.patch.object(module, 'open_shared', side_effect=Asked), \
                    self.assertRaises(Asked):
                make(__file__)

    def test_no_module_maps_a_file_that_it_opened_otherwise(self):
        """A new `mmap.mmap(f.fileno(), ...)` has its `f` from `open_shared`. A mapping without a file (-1) is
        no file at all."""
        found = {}
        package = os.path.join(REPO, 'src', 'whispernib')
        for where, _dirs, names in os.walk(package):
            for name in names:
                if name.endswith('.py'):
                    path = os.path.join(where, name)
                    with open(path, encoding='utf-8') as f:
                        tree = ast.parse(f.read())
                    for ways in self.ways(tree):
                        found.setdefault(os.path.relpath(path, package), []).append(ways)
        self.assertEqual(found, {'char_ngram.py': ['open_shared'], 'lexicon.py': ['open_shared'],
                                 'single_instance.py': ['no file']})

    @staticmethod
    def ways(tree):
        """For each mmap.mmap call: the function that opened its file."""
        def name(call):
            return getattr(call.func, 'id', None) or getattr(call.func, 'attr', None)

        def search(node, opened):
            if isinstance(node, ast.With):
                opened = opened | {item.optional_vars.id: name(item.context_expr) for item in node.items
                                   if isinstance(item.optional_vars, ast.Name) and isinstance(item.context_expr, ast.Call)}
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'mmap':
                first = node.args[0]
                if isinstance(first, ast.Call):
                    yield opened.get(getattr(first.func.value, 'id', None), 'unknown')
                else:
                    yield 'no file'
            for child in ast.iter_child_nodes(node):
                yield from search(child, opened)
        return list(search(tree, {}))

    def test_the_search_sees_pythons_own_open(self):
        self.assertEqual(self.ways(ast.parse("with open(p, 'rb') as f:\n    m = mmap.mmap(f.fileno(), 0)")), ['open'])


class WhatCannotBeMoved(unittest.TestCase):
    def test_only_a_sharing_violation_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('free', 'held', 'denied'):
                open(os.path.join(folder, name), 'wb').close()
            answers = {'free': 0, 'held': 32, 'denied': 5}
            self.assertEqual(install_files.held_files(folder, lambda path: answers[os.path.basename(path)]),
                             [os.path.join(folder, 'held')])

    @unittest.skipIf(sys.platform == 'win32', 'not Windows')
    def test_nothing_off_windows(self):
        with tempfile.TemporaryDirectory() as folder, open(os.path.join(folder, 'a'), 'wb'):
            self.assertEqual(install_files.held_files(folder), [])

    @unittest.skipUnless(sys.platform == 'win32', 'only Windows refuses')
    def test_on_windows_a_mapped_file_can_be_moved_when_it_was_opened_shared(self):
        import mmap
        with tempfile.TemporaryDirectory() as folder:
            path, moved = os.path.join(folder, 'a'), os.path.join(folder, 'b')
            with open(path, 'wb') as f:
                f.write(b'old' * 5000)
            for opens, held in ((lambda p: open(p, 'rb'), [path]), (shared_file.open_shared, [])):
                with opens(path) as f:
                    view = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
                self.assertEqual(install_files.held_files(folder), held)
                if not held:
                    os.rename(path, moved)
                    self.assertEqual(view[:3], b'old', 'the map goes on')
                view.close()


if __name__ == '__main__':
    unittest.main()
