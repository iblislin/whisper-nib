# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
HiDPI (ui-design.md, "Sizes are relative, like CSS rem", decided 2026-12-05): no widget is
sized with a literal pixel number; lengths come from em/rem tokens and the base font, and Qt
multiplies logical pixels by each screen's device pixel ratio.

The scan fails on `setFixedSize(120, ...)`, `setFixedHeight(96)`, `setFixedWidth(40)` and
`resize(640, ...)` anywhere under src/. Files that another track rewrites in this release
are on ALLOWED, each with the wave that fixes it -- an entry is removed when that wave lands.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_hidpi
"""
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

LITERAL_SIZE = re.compile(r'\b(setFixed(?:Size|Height|Width)|resize)\(\s*\d')

# path relative to the repo -> why it is allowed for now (and which wave removes it)
ALLOWED = {
    # rc.4 wave 1 track B rewrites the correction popup (waveform timeline, 10-row list
    # layout, Phosphor play button) and owns this file; it replaces setFixedHeight(96) and
    # setFixedWidth(40) with rem tokens there.
    'src/ui/correction_popup.py': 'rc.4 wave 1 track B',
}


def literal_sizes():
    """[(relative path, line number, line)] for every literal-size call under src/."""
    hits = []
    for root, _dirs, files in os.walk(SRC):
        for name in files:
            if not name.endswith('.py'):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, REPO).replace(os.sep, '/')
            with open(path, encoding='utf-8') as f:
                for number, line in enumerate(f, 1):
                    code = line.split('#', 1)[0]
                    if LITERAL_SIZE.search(code):
                        hits.append((rel, number, line.strip()))
    return hits


class LiteralSizes(unittest.TestCase):
    def test_the_pattern_matches_what_it_is_meant_to(self):
        # control: the instrument finds each form, and leaves token-based calls alone
        for positive in ('w.setFixedSize(120, 60)', 'x.setFixedHeight(96)', 'b.setFixedWidth( 40)',
                         'self.resize(640, 480)'):
            self.assertTrue(LITERAL_SIZE.search(positive), positive)
        for negative in ('w.setFixedSize(size, size)', 'x.setFixedHeight(px(7, base))',
                         'self.resize(width, height)', 'header.resizeSection(i, 40)'):
            self.assertFalse(LITERAL_SIZE.search(negative), negative)

    def test_the_corpus_is_the_source_tree(self):
        count = sum(len([f for f in files if f.endswith('.py')]) for _r, _d, files in os.walk(SRC))
        self.assertGreater(count, 30, 'control: src/ is scanned')
        # control: the allowed file really has hits today, so the scan does reach into it
        allowed_hits = [h for h in literal_sizes() if h[0] in ALLOWED]
        if not allowed_hits:
            self.fail('ALLOWED lists files without literal sizes; remove them from the list: '
                      + ', '.join(sorted(ALLOWED)))

    def test_no_literal_pixel_sizes_outside_the_allow_list(self):
        offenders = [h for h in literal_sizes() if h[0] not in ALLOWED]
        self.assertEqual(offenders, [], 'size with rem tokens (semantic_qt.tokens.px) instead')


class WindowsUseRemSizes(unittest.TestCase):
    """The frameless windows scale with the base font, not a pixel number."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication(sys.argv)

    def test_main_and_status_windows_follow_the_font(self):
        from PySide6.QtGui import QFont
        from ui.main_window import MainWindow
        from ui.status_window import StatusWindow
        sizes = {}
        font = self.app.font()
        self.addCleanup(lambda: self.app.setFont(font))
        for pt in (10, 20):
            f = QFont(font)
            f.setPointSize(pt)
            self.app.setFont(f)
            main, status = MainWindow(), StatusWindow()
            self.addCleanup(main.deleteLater)
            self.addCleanup(status.deleteLater)
            sizes[pt] = (main.width(), main.height(), status.width(), status.height())
        for small, big in zip(sizes[10], sizes[20]):
            self.assertGreater(big, small * 1.5, sizes)


if __name__ == '__main__':
    unittest.main()
