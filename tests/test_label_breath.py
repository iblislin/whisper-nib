# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#260: the breath of the record icon repaints the icon, not the whole REC label.

- a step of the breath asks for the icon's area and paints none of the 100 bars;
- the label then looks exactly as if all of it had been painted, with the transcript box's drifting
  edge under the icon and under the pointer too;
- the icon's file is read once, not at every paint.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_breath
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from PySide6.QtCore import QAbstractAnimation, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter, QPaintEvent, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter.ui import motion, rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

RATIOS = (1.0, 1.25, 1.5, 2.0)


def setUpModule():  # noqa: N802
    from label_scale_support import reference_label_size
    reference_label_size()


class Case(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        still = mock.patch.object(motion, 'motion_reduced', lambda: False)
        still.start()
        self.addCleanup(still.stop)
        self.badge = RecIndicator(position_source=lambda: 'bottom', playful_source=lambda: False,
                                  opacity_source=lambda: 80, cursor_source=lambda: QPoint(-9, -9),
                                  clock=lambda: self.now, transcript_typing_source=lambda: 0,
                                  today_source=lambda: datetime.date(2026, 6, 15))   # (no seasonal icon)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.transcript_box().hide)
        self.addCleanup(self.badge.hide)
        self.badge.updateStatus('recording')
        self.badge._level_timer.stop()          # the tests move it by hand
        self.badge.pulse.pause()
        for i in range(120):
            self.badge.push_level((i % 9) / 12)
        # the breath stands still at the moments set here, and still counts as running
        running = mock.patch.object(self.badge.pulse, 'state', lambda: QAbstractAnimation.Running)
        running.start()
        self.addCleanup(running.stop)

    def ratio(self, dpr):
        patcher = mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=dpr)
        patcher.start()
        self.addCleanup(patcher.stop)

    def breathe_to(self, share):
        with mock.patch.object(self.badge, 'update'):
            self.badge.pulse.setCurrentTime(round(share * self.badge.pulse.duration()))

    def paint(self, dpr, image=None, area=None):
        """The label as paintEvent draws it: all of it, or `area` over what `image` holds."""
        badge = self.badge
        image = QImage(badge.size() * dpr, QImage.Format_ARGB32_Premultiplied) if image is None else QImage(image)
        image.setDevicePixelRatio(dpr)
        region = QRegion(area if area is not None else badge.rect())

        class Painter(QPainter):
            """What a paint event's painter is: clipped to the event's region, on cleared pixels."""

            def __init__(self, device):
                super().__init__(image if device is badge else device)
                if device is badge:
                    self.setClipRegion(region)
                    self.setCompositionMode(QPainter.CompositionMode_Source)
                    self.fillRect(badge.rect(), Qt.transparent)
                    self.setCompositionMode(QPainter.CompositionMode_SourceOver)

        with mock.patch.object(rec_indicator, 'QPainter', Painter):
            badge.paintEvent(QPaintEvent(region))
        return image


class TheBreath(Case):
    def test_a_step_asks_for_the_icon_only(self):
        asked = []
        with mock.patch.object(self.badge, 'update', lambda *area: asked.append(area)):
            self.badge.pulse.setCurrentTime(700)
        self.assertEqual(asked, [(self.badge.icon_area(),)])
        area = self.badge.icon_area()
        self.assertLess(area.width() * area.height(), 0.05 * self.badge.width() * self.badge.height())

    def test_a_step_paints_no_bar_and_a_whole_paint_does(self):
        with mock.patch.object(rec_indicator, 'paint_peak_bars') as bars:
            self.paint(1.0, area=self.badge.icon_area())
            bars.assert_not_called()
            self.paint(1.0)
            bars.assert_called_once()

    def test_an_area_beyond_the_icon_paints_everything_in_it(self):
        with mock.patch.object(rec_indicator, 'paint_peak_bars') as bars:
            self.paint(1.0, area=self.badge.icon_area().united(QRect(200, 10, 20, 20)))
            bars.assert_called_once()

    def test_every_step_looks_as_if_the_whole_label_had_been_painted(self):
        for dpr in RATIOS:
            self.ratio(dpr)
            self.breathe_to(0.0)
            kept = first = self.paint(dpr)
            for share in (0.1, 0.25, 0.5, 0.8):
                self.breathe_to(share)
                kept = self.paint(dpr, kept, self.badge.icon_area())
                self.assertEqual(kept, self.paint(dpr), (dpr, share))
                self.assertNotEqual(kept, first, 'control: the icon breathes')

    def test_so_it_does_for_every_icon_a_recording_can_have(self):
        for name in ('record', 'snowflake', 'santa-hat'):
            self.badge._icon_name = name
            self.breathe_to(0.0)
            kept = self.paint(1.0)
            self.breathe_to(0.5)
            self.assertEqual(self.paint(1.0, kept, self.badge.icon_area()), self.paint(1.0), name)

    def test_so_it_does_while_the_label_fades_under_the_pointer(self):
        self.badge._hover = 0.6
        self.breathe_to(0.0)
        kept = self.paint(1.0)
        self.breathe_to(0.5)
        self.assertEqual(self.paint(1.0, kept, self.badge.icon_area()), self.paint(1.0))


class TheDriftingEdge(Case):
    def setUp(self):
        super().setUp()
        self.badge.set_session_text('今天下午三點開會')

    def test_the_icon_does_not_run_ahead_of_the_edge_around_it(self):
        self.breathe_to(0.0)
        before = self.paint(1.0)
        self.now += 3.0                         # the edge has drifted since the last whole paint
        self.breathe_to(0.5)
        step = self.paint(1.0, before, self.badge.icon_area())
        self.now -= 3.0
        self.assertEqual(step, self.paint(1.0))
        self.now += 3.0
        self.assertNotEqual(self.paint(1.0), step, 'control: the edge drifts')

    def test_without_new_levels_the_timer_moves_the_edge(self):
        for dirty, areas in ((False, [(self.badge.water_band_rect(),)]), (True, [()])):
            self.now += 1.0
            self.badge._levels_dirty = dirty
            asked = []
            with mock.patch.object(self.badge, 'update', lambda *area: asked.append(area)):
                self.badge._repaint_levels()
            self.assertEqual(asked, areas, dirty)


class TheIcon(Case):
    def test_its_file_is_read_once_and_again_when_it_changes(self):
        self.badge._icon_cache = None
        with mock.patch.object(rec_indicator.icons, 'pixmap', wraps=rec_indicator.icons.pixmap) as read:
            for _ in range(5):
                self.paint(1.0)
                self.paint(1.0, area=self.badge.icon_area())
            self.assertEqual(read.call_count, 1)
            self.badge._icon_name = 'snowflake'
            self.paint(1.0)
            self.assertEqual(read.call_count, 2)
            self.ratio(2.0)
            self.paint(2.0)
            self.assertEqual(read.call_count, 3)


if __name__ == '__main__':
    unittest.main()
