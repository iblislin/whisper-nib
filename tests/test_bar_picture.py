# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#544: the bars that `BarPicture` computes look like those that `paint_peak_bars` draws for the status label.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_bar_picture
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.bar_picture import BarPicture  # noqa: E402
from whispernib.ui.widgets.waveform import paint_peak_bars  # noqa: E402

INK = QColor('#2185d0')


def pixels(width, height, draw):
    page = QImage(width, height, QImage.Format.Format_RGB32)
    page.fill(Qt.GlobalColor.white)
    painter = QPainter(page)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw(painter)
    painter.end()
    return np.array(page.constBits(), np.uint8).reshape(height, -1)[:, :width * 4].astype(int)


class LikeTheLabel(unittest.TestCase):
    def test_the_same_pixels_but_for_the_edges(self):
        # the label at the reference size, twice that, small (whole pixels), 125 %, and a narrow gap
        for bar, gap in ((1.75, 1.05), (3.5, 2.1), (1, 1), (2.19, 1.31), (1.6, 0.9)):
            for width, height in ((643, 40), (300, 41)):
                with self.subTest(bar=bar, gap=gap, width=width, height=height):
                    picture = BarPicture(width, height, bar, gap, INK)
                    heights = [abs(math.sin(i / 7)) if i % 40 > 9 else 0.0 for i in range(picture.count)]
                    drawn = pixels(width, height, lambda p: paint_peak_bars(
                        p, QRectF(0, 0, width, height), heights, bar, gap, INK))
                    ours = pixels(width, height, lambda p: p.drawImage(0, 0, picture.image(heights)))
                    self.assertGreater((drawn != 255).mean(), 0.1, 'control: there are bars')
                    self.assertLess(abs(drawn - ours).mean(), 2.0)      # of 255; the round ends differ a little
                    moved = np.roll(drawn, 4, axis=1)
                    self.assertGreater(abs(drawn - moved).mean(), 8.0, 'control: one pixel aside is seen')

    def test_sizes_without_room(self):
        for width, height in ((0, 0), (1, 1), (0, 40), (5, 0)):
            picture = BarPicture(width, height, 1.75, 1.05, INK)
            self.assertEqual(picture.image([1.0] * picture.count).width(), width if height else 0)


if __name__ == '__main__':
    unittest.main()
