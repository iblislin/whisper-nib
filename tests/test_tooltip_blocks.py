# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#55: a tooltip is plain text with two bits of structure, and the popup draws both.

- a blank line is a paragraph break (Fomantic's `p` margin, 1em);
- a line that starts with '• ' is a bullet item, and the consecutive ones are one Fomantic
  `ui bulleted list` (fomantic-qt's `List`, drawn with list.css's own metrics).

`parse_tip` splits a tooltip into those blocks; `TipPopup` shows a tooltip that is one plain
paragraph exactly as before (the library's text popup) and any other as a `Popup` holding a
`TipBody`, a stack of paragraphs and lists, in Fomantic's `wide` width.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tooltip_blocks
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import list as fomantic_list  # noqa: E402
from fomantic_qt import popup as fomantic_popup  # noqa: E402

from test_theme import dispose, themed  # noqa: E402
from test_tooltip_popup import hover, shown  # noqa: E402
from whisperwriter.ui.widgets.tip_body import (  # noqa: E402
    BULLET, ParagraphBlock, TipBody, parse_tip)

P, UL = 'p', 'ul'


class ParseTip(unittest.TestCase):
    def test_one_line_is_one_paragraph(self):
        self.assertEqual(parse_tip('Does the thing.'), [(P, 'Does the thing.')])

    def test_a_single_newline_is_a_line_break_inside_the_paragraph(self):
        self.assertEqual(parse_tip('one\ntwo'), [(P, 'one\ntwo')])

    def test_a_blank_line_is_a_paragraph_break(self):
        self.assertEqual(parse_tip('one\n\ntwo\nthree'), [(P, 'one'), (P, 'two\nthree')])

    def test_several_blank_lines_are_one_break_and_the_ends_are_trimmed(self):
        self.assertEqual(parse_tip('\n\none\n\n\n\ntwo\n\n'), [(P, 'one'), (P, 'two')])

    def test_bullet_lines_are_one_list(self):
        self.assertEqual(parse_tip('Intro.\n\n• a: first\n• b: second\n\nOutro.'),
                         [(P, 'Intro.'), (UL, ['a: first', 'b: second']), (P, 'Outro.')])

    def test_a_list_needs_no_blank_line_around_it(self):
        self.assertEqual(parse_tip('Intro.\n• a\n• b\nOutro.'),
                         [(P, 'Intro.'), (UL, ['a', 'b']), (P, 'Outro.')])

    def test_a_blank_line_between_bullets_does_not_split_the_list_in_two_blocks_of_text(self):
        # two lists with a paragraph between them stay two lists
        self.assertEqual(parse_tip('• a\n\ntext\n\n• b'), [(UL, ['a']), (P, 'text'), (UL, ['b'])])

    def test_the_bullet_needs_its_space(self):
        self.assertEqual(parse_tip('•a\n• b'), [(P, '•a'), (UL, ['b'])])

    def test_the_marker_is_the_bullet_of_list_css(self):
        # control: the marker the text protocol uses is the one fomantic-qt draws
        self.assertEqual(BULLET, fomantic_list.BULLET + ' ')

    def test_empty_text_has_no_blocks(self):
        self.assertEqual(parse_tip(''), [])
        self.assertEqual(parse_tip('\n \n'), [])


class TooltipPopupBody(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.window = QWidget()
        self.window.resize(900, 600)
        self.window.move(40, 40)
        self.button = QPushButton('b', self.window)
        self.button.setGeometry(380, 300, 100, 30)
        self.window.show()
        self.addCleanup(dispose, self.window)
        APP.processEvents()

    def tip(self, text):
        self.button.setToolTip(text)
        hover(self.button)
        popups = shown(self.window)
        self.assertEqual(len(popups), 1, text)
        return popups[0]

    def test_a_plain_paragraph_stays_the_libraries_text_popup(self):
        popup = self.tip('Does the thing.\nOn two lines.')
        self.assertIsNone(popup.widget())
        self.assertEqual(popup.layout().content_lines, ['Does the thing.', 'On two lines.'])

    def test_a_blank_line_makes_a_body_of_two_paragraphs(self):
        popup = self.tip('First paragraph.\n\nSecond paragraph.')
        body = popup.widget()
        self.assertIsInstance(body, TipBody)
        self.assertEqual([type(b) for b in body.blocks()], [ParagraphBlock, ParagraphBlock])

    def test_bullets_make_a_bulleted_list_of_fomantic_qt(self):
        popup = self.tip('Intro.\n\n• Alpha: does a\n• Beta: does b')
        blocks = popup.widget().blocks()
        self.assertIsInstance(blocks[0], ParagraphBlock)
        self.assertIsInstance(blocks[1], fomantic_list.List)
        self.assertEqual(blocks[1].variant, 'bulleted')
        self.assertEqual(blocks[1].count(), 2)

    def test_a_structured_tooltip_is_a_wide_popup_a_plain_one_is_not(self):
        wide = self.tip('Intro.\n\n• a\n• b')
        self.assertEqual(wide.style_now().max_width,
                         fomantic_popup.max_width('wide', self.window.width()))
        plain = self.tip('Intro, no structure.')
        self.assertEqual(plain.style_now().max_width, fomantic_popup.max_width('default'))

    def test_the_gap_between_blocks_is_one_em(self):
        popup = self.tip('One.\n\nTwo.')
        body = popup.widget()
        first, second = body.blocks()
        em = popup.style_now().box.font_px
        self.assertAlmostEqual(second.y() - (first.y() + first.height()), em, delta=1.0)

    def test_the_body_is_as_high_as_its_blocks_and_gaps(self):
        popup = self.tip('One.\n\n• a\n• b\n\nThree.')
        body = popup.widget()
        em = popup.style_now().box.font_px
        blocks = body.blocks()
        self.assertEqual(len(blocks), 3)
        total = sum(b.height() for b in blocks) + em * (len(blocks) - 1)
        self.assertAlmostEqual(body.height(), total, delta=1.5)
        # control: the blocks do not overlap and are laid top to bottom
        ys = [b.y() for b in blocks]
        self.assertEqual(ys, sorted(ys))

    def test_a_long_paragraph_wraps_inside_the_width_and_gets_taller(self):
        short = self.tip('Word.\n\nWord.').widget()
        short_height = short.height()
        long_popup = self.tip(('word ' * 60).strip() + '\n\nWord.')
        body = long_popup.widget()
        self.assertGreater(body.height(), short_height + 40)
        for block in body.blocks():
            self.assertLessEqual(block.width(), body.width())

    def test_a_word_wider_than_the_popup_is_broken_in_a_paragraph(self):
        word = 'abcdefghij' * 20
        popup = self.tip(word + '\n\nSecond.')
        paragraph = popup.widget().blocks()[0]
        self.assertGreater(len(paragraph.lines(paragraph.width())), 1)
        for line in paragraph.lines(paragraph.width()):
            self.assertLessEqual(paragraph.advance(line), paragraph.width() + 1)
        self.assertEqual(''.join(paragraph.lines(paragraph.width())), word)

    def test_chinese_wraps_between_characters_in_a_paragraph(self):
        popup = self.tip('這是一段很長的中文說明，句子之間沒有任何空白。' * 3 + '\n\n第二段。')
        paragraph = popup.widget().blocks()[0]
        self.assertGreater(len(paragraph.lines(paragraph.width())), 1)
        for line in paragraph.lines(paragraph.width()):
            self.assertLessEqual(paragraph.advance(line), paragraph.width() + 1)

    def test_it_follows_the_widest_block(self):
        narrow = self.tip('a\n\nb').widget()
        narrow_width = narrow.width()
        wide = self.tip('a\n\n• ' + 'word ' * 12).widget()
        self.assertGreater(wide.width(), narrow_width)


if __name__ == '__main__':
    unittest.main()
