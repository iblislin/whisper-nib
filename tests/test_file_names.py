# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The names that the program proposes or makes, as Windows takes them.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_file_names -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whispernib.file_names import valid_name  # noqa: E402


class Names(unittest.TestCase):
    def test_what_windows_refuses(self):
        for given, taken in (('a<b>c:d"e/f\\g|h?i*j', 'a-b-c-d-e-f-g-h-i-j'), ('a\x00b\nc\x1f', 'a-b-c-'),
                             ('name. ', 'name'), ('...', '_'), ('', '_'), ('CON', '_CON'),
                             ('nul.txt', '_nul.txt'), ('com1 .wav', '_com1 .wav'), ('LPT¹', '_LPT¹')):
            with self.subTest(given):
                self.assertEqual(valid_name(given), taken)

    def test_the_rest_stays(self):
        for name in ('會議 音訊片段', 'console.srt', 'COM10', '.hidden', 'a (2).wav'):
            with self.subTest(name):
                self.assertEqual(valid_name(name), name)


if __name__ == '__main__':
    unittest.main()
