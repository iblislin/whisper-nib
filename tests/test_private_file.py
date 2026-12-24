# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/private_file.py: a file with private texts is for its owner only, whatever had its name before.

Run:  python -m unittest tests.test_private_file
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import stat  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'gpu-train'))

import decode_round  # noqa: E402
import private_file  # noqa: E402


@unittest.skipIf(os.name == 'nt', 'the training scripts run on Linux; Windows has no such modes')
class PrivateFile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.target, self.other = os.path.join(folder.name, 'target'), os.path.join(folder.name, 'other')
        self.folder = folder.name

    def put(self, path, text):
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(path, 0o644)

    def read(self, path):
        with open(path, encoding='utf-8') as f:
            return f.read()

    def mode(self, path):
        return stat.S_IMODE(os.lstat(path).st_mode)

    def test_an_older_file_loses_its_wider_rights(self):
        self.put(self.target, 'old')
        private_file.write(self.target, '新')
        self.assertEqual((self.read(self.target), self.mode(self.target)), ('新', 0o600))
        self.assertEqual(os.listdir(self.folder), ['target'])

    def test_a_link_is_replaced_and_not_followed(self):
        self.put(self.other, 'old')
        os.symlink(self.other, self.target)
        private_file.write(self.target, 'new')
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual((self.read(self.target), self.mode(self.target)), ('new', 0o600))
        self.assertEqual((self.read(self.other), self.mode(self.other)), ('old', 0o644))

    def test_after_a_failure_the_old_file_is_there_and_nothing_else(self):
        self.put(self.target, 'old')
        with mock.patch.object(private_file.os, 'replace', side_effect=OSError), self.assertRaises(OSError):
            private_file.write(self.target, 'new')
        self.assertEqual((os.listdir(self.folder), self.read(self.target)), (['target'], 'old'))

    def test_more_text_for_an_older_file(self):
        self.put(self.target, 'one ')
        with private_file.append(self.target) as f:
            self.assertEqual(self.mode(self.target), 0o600)
            f.write('two')
        self.assertEqual(self.read(self.target), 'one two')

    def test_an_unfinished_file_that_is_a_link_is_refused_and_not_cut(self):
        self.put(self.other, '{"a": 1}\n{"a"')
        os.symlink(self.other, self.target)
        for use in (private_file.append, decode_round.whole_lines):
            with self.subTest(use=use.__name__), self.assertRaises(OSError):
                use(self.target)
        self.assertEqual((self.read(self.other), self.mode(self.other)), ('{"a": 1}\n{"a"', 0o644))


if __name__ == '__main__':
    unittest.main()
