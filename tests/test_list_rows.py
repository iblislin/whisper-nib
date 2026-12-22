# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The rows of the Correction list and of the transcript's sentence list (#245): a row holds its
whole text and is cut to the width it really has, when it is painted and only then.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_list_rows -v
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAccessible, QFontMetrics  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from test_correction_popup import FakeStream  # noqa: E402
from test_theme import themed  # noqa: E402

ENGLISH = 'the quick brown fox jumps over the lazy dog and then keeps on running ' * 4
CHINESE = '這是一段用來測試清單寬度的很長的中文句子，內容完全是合成的。' * 6


class Source(cpn.CorrectionSource):
    def __init__(self, texts):
        super().__init__()
        self.entries = [(f'k{i}', text) for i, text in enumerate(texts)]

    def reload(self):
        self.historyChanged.emit()

    def load_audio(self, key, done):
        done(key, None, '')


class Rows(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.measured = []      # (the text measured, the room, what came out)
        real = cpn._RowDelegate._measure

        def measure(delegate, line, font, room):
            shown = real(delegate, line, font, room)
            self.measured.append((line, room, shown))
            return shown
        patch = mock.patch.object(cpn._RowDelegate, '_measure', measure)
        patch.start()
        self.addCleanup(patch.stop)

    def panel(self, texts, width=500):
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        panel = cpn.CorrectionPanel(state=Source(texts), shortcuts=False,
                                    player=AudioPlayer(stream_factory=factory))
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.close)
        panel.resize(width, 600)
        panel.show()
        panel.show_history()
        self.paint(panel)
        return panel

    def paint(self, panel):
        APP.processEvents()
        panel.list.viewport().repaint()
        APP.processEvents()

    def shown(self, start):
        """The last drawn form of the row whose text starts with `start`, and its room."""
        found = [(shown, room) for line, room, shown in self.measured if line.startswith(start)]
        self.assertTrue(found, f'{start!r} was never measured')
        return found[-1]

    def width(self, panel, text):
        return QFontMetrics(panel.list.font()).horizontalAdvance(text)

    def test_english_and_chinese_rows_use_the_row_and_do_not_pass_it(self):
        panel = self.panel([ENGLISH, CHINESE])
        viewport = panel.list.viewport().width()
        for start in ('the quick', '這是一段'):
            shown, room = self.shown(start)
            self.assertTrue(shown.endswith('…'), shown)
            self.assertGreater(room, viewport - 60, 'the room is the row, less icon and margins')
            self.assertLessEqual(self.width(panel, shown), room)
            self.assertGreater(self.width(panel, shown), room - 30, 'nothing left free')
        self.assertGreater(len(self.shown('the quick')[0]), 45, 'no fixed number of characters')
        self.assertFalse(panel.list.horizontalScrollBar().isVisible())

    def test_a_wider_window_shows_more_and_a_narrower_one_less(self):
        panel = self.panel([ENGLISH], width=450)
        first = len(self.shown('the quick')[0])
        panel.resize(900, 600)
        self.paint(panel)
        wide = len(self.shown('the quick')[0])
        self.assertGreater(wide, first + 30)
        panel.resize(350, 600)
        self.paint(panel)
        self.assertLess(len(self.shown('the quick')[0]), first)

    def test_the_row_keeps_the_whole_text_for_copy_and_screen_readers(self):
        panel = self.panel([ENGLISH])
        self.assertEqual(panel.list.item(0).text(), ENGLISH)
        interface = QAccessible.queryAccessibleInterface(panel.list)
        names = [interface.child(i).text(QAccessible.Name) for i in range(interface.childCount())]
        self.assertIn(ENGLISH, names)
        panel.list.setFocus()
        QApplication.clipboard().clear()
        QTest.keyClick(panel.list, Qt.Key_C, Qt.ControlModifier)
        self.assertEqual(QApplication.clipboard().text(), ENGLISH)

    def test_only_the_rows_on_screen_are_measured_and_each_once(self):
        panel = self.panel([f'{i:05d} {ENGLISH}' for i in range(3000)])
        visible = panel.list.viewport().height() // panel.row_px() + 2
        self.assertLessEqual(len(self.measured), visible)
        count = len(self.measured)
        self.assertGreater(count, 2, 'control: rows were painted')
        for _ in range(3):
            self.paint(panel)
        self.assertEqual(len(self.measured), count, 'an unchanged row is not measured again')
        panel.list.item(1).setText('changed ' + ENGLISH)
        self.paint(panel)
        self.assertEqual(len(self.measured), count + 1, 'only the changed row')

    def test_a_very_long_text_is_not_measured_whole(self):
        # not longer: the two text boxes below compare the whole text of the selected row
        panel = self.panel(['word ' * 2000])
        line, room, shown = self.measured[-1]
        self.assertLess(len(line), 3 * room)
        self.assertTrue(shown.endswith('…'))
        self.assertEqual(len(panel.list.item(0).text()), 10000)

    def test_a_text_with_line_breaks_is_drawn_on_one_line(self):
        panel = self.panel(['first\nsecond\nthird'])
        self.assertEqual(self.shown('first')[0], 'first second third')
        self.assertEqual(panel.list.item(0).text(), 'first\nsecond\nthird')


if __name__ == '__main__':
    unittest.main()
