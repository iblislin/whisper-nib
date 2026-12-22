# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#16 (Task F7): `ui.widgets.header.DividingHeader`, the dividing header drawn by fomantic-qt's
`Header` inside the margins header.css gives it.

Values (the rule's colour, the font size, the padding under the text) are fomantic-qt's harness's;
what is pinned here is what the app depends on: the header follows the width of its column, it
grows with the app font, it holds zh-TW text, and its margins are header.css's.

fomantic-qt's em size is process-wide and frozen by the first widget, so the font test runs in
interpreters of its own (as tests/test_fomantic_theme.py does).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_header
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')
sys.path.insert(0, SRC)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.header import Header  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.widgets.header import DividingHeader  # noqa: E402

ZH = '本機模型與辨識設定的進階選項'


def hosted(case, text, width):
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    header = DividingHeader(text)
    layout.addWidget(header)
    host.resize(width, 300)
    host.show()
    APP.processEvents()
    case.addCleanup(host.deleteLater)
    return host, header


class DividingHeaderIsFomanticQts(unittest.TestCase):
    def test_it_holds_a_dividing_header_with_the_text(self):
        _, header = hosted(self, 'Model', 400)
        self.assertIsInstance(header.header, Header)
        self.assertTrue(header.header.variant['dividing'])
        self.assertEqual(header.text(), 'Model')
        self.assertEqual(header.header.accessibleName(), 'Model')

    def test_the_margins_are_header_csss(self):
        _, header = hosted(self, 'Model', 400)
        margins = header.layout().contentsMargins()
        from fomantic_qt.config import root_px
        top, bottom = tokens.DIVIDING_HEADER_MARGIN_REM
        self.assertEqual((margins.top(), margins.bottom()),
                         (tokens.px(top, root_px()), tokens.px(bottom, root_px())))
        self.assertGreater(margins.top(), margins.bottom(), 'control: more room above than under')
        self.assertEqual((margins.left(), margins.right()), (0, 0))

    def test_a_caller_can_give_its_own_margins(self):
        header = DividingHeader('x', margin_em=(0.5, 0.25), side_em=1.0)
        self.addCleanup(header.deleteLater)
        margins = header.layout().contentsMargins()
        from fomantic_qt.config import root_px
        self.assertEqual((margins.left(), margins.right()), (round(root_px()),) * 2)
        self.assertEqual(margins.top(), tokens.px(0.5, root_px()))

    def test_it_follows_its_layouts_width(self):
        host, header = hosted(self, 'Model', 400)
        narrow = header.header.layout_now().width
        host.resize(900, 300)
        APP.processEvents()
        self.assertEqual(round(header.header.layout_now().width - narrow), 500)
        self.assertEqual(header.header.width(), header.width())

    def test_it_fits_zh_tw_text_and_wraps_when_narrow(self):
        host, header = hosted(self, ZH, 900)
        lay = header.header.layout_now()
        self.assertEqual(lay.lines, [ZH], 'one line when there is room')
        self.assertLessEqual(lay.text.width(), lay.width)
        wide_height = header.sizeHint().height()
        host.resize(header.header.min_layout_width() + 10, 300)
        APP.processEvents()
        narrow = header.header.layout_now()
        self.assertGreater(len(narrow.lines), 1, 'the text wraps in a narrow column')
        for line in narrow.lines:
            self.assertGreater(len(line), 0)
        self.assertGreater(header.heightForWidth(int(narrow.width)), wide_height)

    def test_the_column_can_ask_for_its_natural_width(self):
        _, header = hosted(self, 'Settings', 400)
        self.assertEqual(header.sizeHint().width(), header.header.sizeHint().width()
                         + header.layout().contentsMargins().left()
                         + header.layout().contentsMargins().right())


class DividingHeaderGrowsWithTheAppFont(unittest.TestCase):
    PROBE = '''
        import fomantic_qt
        fomantic_qt.configure(em_px={em})
        from whisperwriter.ui.widgets.header import DividingHeader
        header = DividingHeader({text!r})
        print(header.sizeHint().width(), header.sizeHint().height())
    '''

    def size_at(self, em, text):
        out = run_probe(self.PROBE.format(em=em, text=text))
        return tuple(int(x) for x in out[-1].split())

    def test_the_header_grows_with_the_configured_em_size(self):
        for text in ('Model', ZH):
            small, large = self.size_at(14.0, text), self.size_at(17.0, text)
            self.assertGreater(large[0], small[0], text)
            self.assertGreater(large[1], small[1], text)


if __name__ == '__main__':
    unittest.main()
