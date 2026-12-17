# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#75, #89: the line wrapping of the continuous session's text (`wrap_lines`, ui/transcript_box.py): a
Han text breaks anywhere, a Latin one at word boundaries, and a closing mark never starts a line
nor an opening one ends it. Where the text is shown -- the transcript box beside the REC label --
is tests/test_transcript_box.py; the label itself keeps its size whatever the session said.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rec_indicator_session
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from whisperwriter.ui.rec_indicator import RecIndicator, wrap_lines  # noqa: E402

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
        # Qt lets the space a line breaks at hang over the edge, where nothing is drawn: what has to
        # fit is the line without it. Many widths, because whether that space crosses the edge
        # depends on the font, which another test of the same process may have loaded (#149).
        hanging = 0
        for width in range(230, 420):
            lines = wrap_lines(LATIN.strip(), self.font, width)
            self.assertGreater(len(lines), 2)
            for line in lines:
                self.assertLessEqual(self.metrics.horizontalAdvance(line.rstrip(' ')), width, line)
                hanging += self.metrics.horizontalAdvance(line) > width
            # no word was cut: every word of the text is whole in one line
            self.assertEqual(' '.join(' '.join(lines).split()), ' '.join(LATIN.split()))
        self.assertGreater(hanging, 0)      # the case above did occur

    def test_a_closing_mark_never_starts_a_line_and_an_opening_one_never_ends_one(self):
        text = '他說「今天天氣很好，我們一起去公園散步。」然後她回答「好啊，我也想去。」' * 3
        for width in range(120, 420, 7):
            for line in wrap_lines(text, self.font, width):
                self.assertNotIn(line[:1], '」，。', (width, line))
                self.assertNotIn(line[-1:], '「', (width, line))

    def test_nothing_is_no_lines(self):
        self.assertEqual(wrap_lines('', self.font, 300), [])


class B_The_label(unittest.TestCase):
    """The label no longer holds the session's text (#89: it has a box of its own, tests/test_transcript_box.py)."""

    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.badge.transcript_box().hide)

    def test_the_session_text_does_not_change_the_labels_size_in_any_state(self):
        for status in ('recording', 'transcribing', 'error'):
            self.badge.set_session_text('')
            self.badge.updateStatus(status)
            before = self.badge.sizeHint()
            self.badge.set_session_text(HAN)
            self.assertEqual(self.badge.sizeHint(), before, status)

    def test_the_text_is_kept_across_the_labels_states(self):
        self.badge.updateStatus('recording')
        self.badge.set_session_text(HAN)
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.session_text(), HAN)
        self.badge.hide()
        self.assertEqual(self.badge.session_text(), HAN)       # only end_session_text() ends it
        self.badge.end_session_text()
        self.assertEqual(self.badge.session_text(), '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
