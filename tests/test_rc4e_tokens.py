# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 wave E, item 6: the eval tool's colours come from the theme tokens (A and D flagged its
own #fafafa / #212121 / #c62828 / #37474f).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_rc4e_tokens
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

COLOUR = re.compile(r'#[0-9a-fA-F]{3,8}\b|rgba?\(')


def colour_literals(path):
    with open(path, encoding='utf-8') as f:
        return [(n, line.strip()) for n, line in enumerate(f, 1)
                if COLOUR.search(line.split('#  ', 1)[0]) and not line.lstrip().startswith('#')]


class EvalToolColours(unittest.TestCase):
    def test_the_pattern_finds_colours(self):
        # control: the scan sees a literal where there is one
        self.assertTrue(COLOUR.search("ERROR_STYLE = 'color: #c62828;'"))
        self.assertTrue(COLOUR.search("x = 'rgba(0, 0, 0, 0.6)'"))
        self.assertGreater(len(colour_literals(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'tokens.py'))), 10)

    def test_no_colour_literal_in_the_eval_ui(self):
        self.assertEqual(colour_literals(os.path.join(REPO, 'src', 'whisperwriter', 'evalset', 'ui.py')), [])

    def test_status_colours_are_tokens(self):
        from whisperwriter.evalset import ui
        from whisperwriter.semantic_qt import tokens
        self.assertIn(tokens.ERROR_TEXT, ui.ERROR_STYLE)
        self.assertIn(tokens.LABEL_TEXT, ui.INFO_STYLE)


if __name__ == '__main__':
    unittest.main()
