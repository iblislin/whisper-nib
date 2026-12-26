# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.widgets.waveform: a waveform that is its own scrubber, and the audio timeline around it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_waveform
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QRegion  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.widgets.waveform import AudioTimeline, Waveform, format_time, peaks_for_bars  # noqa: E402


def icon(colour):
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor(colour))
    return QIcon(pixmap)


class WaveformCase(unittest.TestCase):
    def setUp(self):
        self.wave = Waveform()
        self.wave.resize(400, 40)
        self.wave.setDuration(10000)
        self.wave.setPeaks([0.5] * 100)
        self.seeks = []
        self.wave.seekRequested.connect(self.seeks.append)

    def test_depends_only_on_pyside6_and_the_app_theme(self):
        """The waveform is the app's own widget (#16, Task A2 moved it to ui/widgets): it may use
        the app's tokens, stylesheet and motion, and must not lean on the in-repo Semantic UI package, which is
        being replaced."""
        path = os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'widgets', 'waveform.py')
        with open(path, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                modules.add(node.module)
        self.assertTrue(modules, 'control: imports were found')
        self.assertIn('PySide6.QtCore', modules)
        self.assertEqual({m for m in modules if m.startswith('whisperwriter')},
                         {'whisperwriter.ui', 'whisperwriter.ui.tokens'})

    def test_click_seeks_to_the_time_under_the_pointer(self):
        QTest.mouseClick(self.wave, Qt.LeftButton, Qt.NoModifier, QPoint(100, 20))
        self.assertEqual(self.seeks, [2500])
        self.assertEqual(self.wave.position(), 2500)   # the playhead follows at once

    def test_drag_keeps_seeking_and_clamps_to_the_ends(self):
        QTest.mousePress(self.wave, Qt.LeftButton, Qt.NoModifier, QPoint(40, 20))
        QTest.mouseMove(self.wave, QPoint(200, 20))
        QTest.mouseMove(self.wave, QPoint(900, 20))
        QTest.mouseRelease(self.wave, Qt.LeftButton, Qt.NoModifier, QPoint(900, 20))
        self.assertEqual(self.seeks[0], 1000)
        self.assertIn(5000, self.seeks)
        self.assertEqual(self.seeks[-1], 10000)

    def test_arrow_keys_seek_one_second_when_focused(self):
        self.assertEqual(self.wave.focusPolicy() & Qt.TabFocus, Qt.TabFocus)
        self.wave.setPosition(3000)
        QTest.keyClick(self.wave, Qt.Key_Right)
        QTest.keyClick(self.wave, Qt.Key_Left)
        QTest.keyClick(self.wave, Qt.Key_Left)
        self.assertEqual(self.seeks, [4000, 3000, 2000])
        self.wave.setPosition(500)
        QTest.keyClick(self.wave, Qt.Key_Left)
        self.assertEqual(self.seeks[-1], 0)

    def test_nothing_to_seek_without_a_duration(self):
        self.wave.setDuration(0)
        QTest.mouseClick(self.wave, Qt.LeftButton, Qt.NoModifier, QPoint(100, 20))
        QTest.keyClick(self.wave, Qt.Key_Right)
        self.assertEqual(self.seeks, [])

    def test_played_part_is_primary_and_the_rest_unplayed_grey(self):
        self.wave.setPosition(5000)
        image = self.wave.grab().toImage()
        mid = image.height() // 2
        played = [image.pixelColor(x, mid) for x in range(10, 150)]
        unplayed = [image.pixelColor(x, mid) for x in range(250, 390)]
        primary = QColor(tokens.PRIMARY)
        self.assertIn(primary.name(), {c.name() for c in played})
        self.assertNotIn(primary.name(), {c.name() for c in unplayed})
        self.assertTrue(any(c.name() != QColor('white').name() for c in unplayed))

    def test_a_step_of_the_playhead_paints_a_strip_and_gives_the_whole_picture(self):
        """#407: it moves in every frame of the screen, so a frame may not paint all the bars."""
        asked = []
        self.wave.update = lambda *region: asked.append(region)
        for scale in (1.0, 1.25, 1.5):
            def picture(kept=None, part=None):
                image = kept.copy() if kept else QImage(round(400 * scale), round(40 * scale),
                                                        QImage.Format_ARGB32_Premultiplied)
                image.setDevicePixelRatio(scale)
                if kept is None:
                    image.fill(QColor('white'))
                    part = self.wave.rect()
                else:               # Qt clears the part before it is painted again
                    painter = QPainter(image)
                    painter.fillRect(part, QColor('white'))
                    painter.end()
                self.wave.render(image, part.topLeft(), QRegion(part), QWidget.DrawChildren)
                return image
            self.wave.setPosition(0)
            kept = picture()
            for ms in (120, 260, 5000, 5014, 9990, 10000, 3000):
                asked.clear()
                self.wave.setPosition(ms)
                (region,), = asked
                kept = picture(kept, region.intersected(self.wave.rect()))
                self.assertEqual(kept, picture(), (scale, ms))
            asked.clear()
            self.wave.setPosition(3014)             # a frame: half a pixel
            self.assertLess(asked[0][0].width(), 20)
            self.wave.setPosition(3014)
            self.assertEqual(len(asked), 1, 'the same place again asks for nothing')

    def test_peaks_for_bars_keeps_the_loudest_peak_of_each_bar(self):
        self.assertEqual(peaks_for_bars([0.1, 0.9, 0.2, 0.3], 2), [0.9, 0.3])
        self.assertEqual(peaks_for_bars([0.5], 3), [0.5, 0.5, 0.5])
        self.assertEqual(peaks_for_bars([], 3), [0.0, 0.0, 0.0])


class TimelineCase(unittest.TestCase):
    def setUp(self):
        self.timeline = AudioTimeline()
        self.timeline.resize(500, 50)
        self.timeline.setDuration(12500)

    def test_time_label_reads_position_slash_duration(self):
        self.timeline.setPosition(3400)
        self.assertEqual(self.timeline.time_label.text(), '0:03 / 0:12')
        self.assertEqual(format_time(61000), '1:01')

    def test_play_button_is_circular_primary_and_takes_no_focus(self):
        button = self.timeline.play_button
        self.timeline.show()
        self.addCleanup(self.timeline.hide)
        self.assertEqual(button.width(), button.height())
        self.assertEqual(button.kind, 'primary')
        self.assertTrue(button.is_circular())
        self.assertEqual(button.focusPolicy(), Qt.NoFocus)
        clicks = []
        self.timeline.playPauseRequested.connect(lambda: clicks.append(1))
        button.click()
        self.assertEqual(clicks, [1])

    def test_icon_follows_the_playing_state(self):
        button = self.timeline.play_button
        self.assertEqual(button.icon_name(), 'play')
        size = button.sizeHint()
        self.timeline.setPlaying(True)
        self.assertEqual(button.icon_name(), 'pause')
        self.assertEqual(button.sizeHint(), size, 'the same circle with the other icon')
        self.timeline.setPlaying(False)
        self.assertEqual(button.icon_name(), 'play')

    def test_seek_from_the_waveform_is_forwarded(self):
        seeks = []
        self.timeline.seekRequested.connect(seeks.append)
        self.timeline.waveform.seekRequested.emit(4000)
        self.assertEqual(seeks, [4000])

    def test_message_replaces_the_waveform_and_disables_play(self):
        self.timeline.show()
        self.timeline.setMessage('找不到音檔')
        self.assertTrue(self.timeline.message_label.isVisible())
        self.assertFalse(self.timeline.waveform.isVisible())
        self.assertFalse(self.timeline.play_button.isEnabled())
        self.assertEqual(self.timeline.message_label.text(), '找不到音檔')
        self.timeline.setMessage('')
        self.assertTrue(self.timeline.waveform.isVisible())
        self.assertTrue(self.timeline.play_button.isEnabled())
        self.timeline.hide()


if __name__ == '__main__':
    unittest.main()
