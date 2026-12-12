# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#75: the floating label shows what a continuous session has said so far, on as many lines as it
needs, under the REC row, while the user is still talking (nothing is pasted until the end).

The label keeps the width the REC row gives it and grows TALLER; the text wraps inside that width
(a Han text anywhere, a Latin one at word boundaries) and only the newest SESSION_TEXT_MAX_LINES
lines show. The REC row stays where it is, at the top.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rec_indicator_session
"""
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from whisperwriter.ui.rec_indicator import RecIndicator, wrap_lines  # noqa: E402
from whisperwriter.ui.theme import SESSION_TEXT_MAX_LINES  # noqa: E402

HAN = '今天天氣很好我們一起去公園散步順便買一些水果回家做沙拉。' * 6
LATIN = 'the quick brown fox jumps over the lazy dog and keeps running through the field ' * 4


class A_Wrapping(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.font = self.badge.font()
        self.metrics = QFontMetrics(self.font)

    def test_a_han_text_breaks_anywhere_and_every_line_fits(self):
        width = 300
        lines = wrap_lines(HAN, self.font, width)
        self.assertGreater(len(lines), 2)
        self.assertEqual(''.join(lines), HAN)
        for line in lines:
            self.assertLessEqual(self.metrics.horizontalAdvance(line), width, line)

    def test_a_latin_text_breaks_between_words(self):
        width = 260
        lines = wrap_lines(LATIN.strip(), self.font, width)
        self.assertGreater(len(lines), 2)
        for line in lines:
            self.assertLessEqual(self.metrics.horizontalAdvance(line), width, line)
        # no word was cut: every word of the text is whole in one line
        self.assertEqual(' '.join(' '.join(lines).split()), ' '.join(LATIN.split()))

    def test_a_closing_mark_never_starts_a_line_and_an_opening_one_never_ends_one(self):
        text = '他說「今天天氣很好，我們一起去公園散步。」然後她回答「好啊，我也想去。」' * 3
        for width in range(120, 420, 7):
            for line in wrap_lines(text, self.font, width):
                self.assertNotIn(line[:1], '」，。', (width, line))
                self.assertNotIn(line[-1:], '「', (width, line))

    def test_nothing_is_no_lines(self):
        self.assertEqual(wrap_lines('', self.font, 300), [])


class B_The_label(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def recording(self):
        self.badge.updateStatus('recording')

    def test_it_starts_with_no_session_text(self):
        self.assertEqual(self.badge.session_text(), '')
        self.recording()
        self.assertEqual(self.badge.session_lines(), [])

    def test_while_recording_the_label_grows_taller_and_keeps_its_width(self):
        self.recording()
        before = self.badge.sizeHint()
        self.badge.set_session_text(HAN)
        after = self.badge.sizeHint()
        self.assertEqual(after.width(), before.width())
        self.assertGreater(after.height(), before.height())
        self.assertEqual((self.badge.width(), self.badge.height()), (after.width(), after.height()))

    def test_each_visible_line_adds_one_line_of_height(self):
        self.recording()
        base = self.badge.sizeHint().height()
        self.badge.set_session_text('今天')                      # one line
        one = self.badge.sizeHint().height()
        self.badge.set_session_text(HAN)                         # many, capped
        many = self.badge.sizeHint().height()
        line = QFontMetrics(self.badge.font()).height()
        self.assertEqual(len(self.badge.session_lines()), SESSION_TEXT_MAX_LINES)
        self.assertEqual(many - one, (SESSION_TEXT_MAX_LINES - 1) * line)
        self.assertGreater(one - base, line)        # a line and the padding under it

    def test_only_the_newest_lines_show(self):
        self.recording()
        everything = wrap_lines(HAN, self.badge.font(), self.badge.session_wrap_width())
        self.assertGreater(len(everything), SESSION_TEXT_MAX_LINES)
        self.badge.set_session_text(HAN)
        self.assertEqual(self.badge.session_lines(), everything[-SESSION_TEXT_MAX_LINES:])
        self.assertTrue(self.badge.session_lines()[-1].endswith('。'))

    def test_the_lines_fit_inside_the_label(self):
        self.recording()
        self.badge.set_session_text(HAN)
        for line in self.badge.session_lines():
            self.assertLessEqual(QFontMetrics(self.badge.font()).horizontalAdvance(line),
                                 self.badge.session_wrap_width())
        self.assertLessEqual(self.badge.session_wrap_width(), self.badge.width())

    def test_whitespace_is_collapsed(self):
        self.recording()
        self.badge.set_session_text('  one \n two   three ')
        self.assertEqual(self.badge.session_text(), 'one two three')

    def test_the_rec_row_stays_at_the_top(self):
        self.recording()
        baseline = self.badge._text_baseline()
        centre = self.badge.text_ink_center_y()
        self.badge.set_session_text(HAN)
        self.assertEqual(self.badge._text_baseline(), baseline)
        self.assertEqual(self.badge.text_ink_center_y(), centre)

    def test_the_text_is_painted_below_the_row_and_only_with_text(self):
        self.recording()
        row = self.badge._row_height()
        blank = self.painted_below(row)
        self.assertEqual(blank, 0)
        self.badge.set_session_text(HAN)
        self.assertGreater(self.badge._row_height(), 0)
        self.assertEqual(self.badge._row_height(), row)
        self.assertGreater(self.painted_below(row), 50)

    def painted_below(self, row):
        """Opaque white pixels (REC's text colour) in the part of the label under the REC row."""
        image = self.badge.grab().toImage()
        return sum(1 for x in range(image.width()) for y in range(row, image.height())
                   if image.pixelColor(x, y).alpha() >= 200
                   and image.pixelColor(x, y).red() > 240 and image.pixelColor(x, y).green() > 240)

    def test_it_is_not_drawn_and_adds_no_height_when_not_recording(self):
        self.badge.set_session_text(HAN)
        self.badge.updateStatus('transcribing')
        plain = RecIndicator()
        self.addCleanup(plain.deleteLater)
        plain.updateStatus('transcribing')
        self.assertEqual(self.badge.sizeHint(), plain.sizeHint())
        self.assertEqual(self.badge.session_lines(), [])
        self.assertEqual(self.badge.session_text(), HAN)             # kept for REC to come back

    def test_a_mid_session_error_does_not_lose_it(self):
        self.recording()
        self.badge.set_session_text('已經說的話')
        self.badge.updateStatus('error')
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.session_lines(), ['已經說的話'])

    def test_hiding_the_label_ends_the_session_text(self):
        self.recording()
        self.badge.set_session_text('舊的話')
        self.badge.hide()
        self.assertEqual(self.badge.session_text(), '')
        self.recording()
        self.assertEqual(self.badge.session_lines(), [])

    def test_an_empty_text_takes_the_block_away_again(self):
        self.recording()
        base = self.badge.sizeHint()
        self.badge.set_session_text(HAN)
        self.badge.set_session_text('')
        self.assertEqual(self.badge.sizeHint(), base)

    def test_the_label_stays_where_it_is_anchored_while_growing(self):
        self.recording()
        top = self.badge.geometry().top()
        centre = self.badge.geometry().center().x()
        self.badge.set_session_text(HAN)
        self.assertEqual(self.badge.geometry().top(), top)       # 'top': it grows downwards
        self.assertEqual(self.badge.geometry().center().x(), centre)


if __name__ == '__main__':
    unittest.main(verbosity=2)
