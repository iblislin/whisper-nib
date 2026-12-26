# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
fomantic-qt #91: nobody asks a layout for its items with `itemAt()` or `itemAtPosition()`. PySide keeps the
item's wrapper, Qt deletes the item when its widget goes, and a later object at the same address dies while
PySide still uses it (`.claude/rules/pyside-pitfalls.md`, rule 13).

The scan reads the `.py` files under src/, tests/, tools/ and server/ as Python tokens, so comments and
strings do not count. ALLOWED: the test modules that did it before the rule; no new one, and an entry that is
not needed fails.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_item_at_scan
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import tokenize
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOTS = ('src', 'tests', 'tools', 'server')
NAMES = frozenset({'itemAt', 'itemAtPosition'})
# Not looked at one by one: whether a widget goes afterwards in one of them is not known.
ALLOWED = {f'tests/{name}.py' for name in (
    'rewrite_specs/test_settings_window_spec', 'test_activity_heatmap', 'test_capture_block',
    'test_correction_training_skill', 'test_correction_unlabelled', 'test_logo_banner', 'test_logo_spin',
    'test_mode_segments', 'test_recent_errors', 'test_review_dialog', 'test_run_as_admin_block',
    'test_settings_layout', 'test_settings_models', 'test_status_page', 'test_transcripts_view',
    'test_updates_tab', 'test_wayland_block', 'test_widgets_form')}


def calls(source):
    """The lines with an attribute `.itemAt` or `.itemAtPosition`, called or not."""
    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    return [name.start[0] for dot, name in zip(tokens, tokens[1:]) if dot.string == '.' and name.string in NAMES]


class ItemAtScan(unittest.TestCase):
    def test_only_the_old_test_modules_do_it(self):
        found, read = {}, 0
        for root in ROOTS:
            for folder, _dirs, files in os.walk(os.path.join(REPO, root)):
                for name in files:
                    if name.endswith('.py'):
                        path = os.path.join(folder, name)
                        with open(path, encoding='utf-8') as handle:
                            lines = calls(handle.read())
                        read += 1
                        if lines:
                            found[os.path.relpath(path, REPO).replace(os.sep, '/')] = lines
        self.assertGreater(read, 500, 'control: the files are read')
        self.assertEqual({path: lines for path, lines in found.items() if path not in ALLOWED}, {},
                         'use takeAt() or removeWidget(), indexOf(), findChildren(), or a list of your own')
        self.assertEqual(ALLOWED - set(found), set(), 'an exception that is not needed any more')

    def test_the_scan_sees_a_planted_call(self):
        planted = 'x = 1\nw = box.itemAt(0).widget()\nask = grid.itemAtPosition\n# box.itemAt(1)\ns = ".itemAt"\n'
        self.assertEqual(calls(planted), [2, 3])
        self.assertEqual(calls('box.takeAt(0)\nbox.indexOf(w)\n'), [])


if __name__ == '__main__':
    unittest.main()
