# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Resolution-independent fallback icons (Phosphor's line geometry painted by QPainter) and the
weight rule: Thin at >= 24 physical px, Regular below (ui-design.md, decided 2026-12-05).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_semantic_icons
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.icons import PHOSPHOR_STROKE, line_icon, phosphor_weight  # noqa: E402


def ink(image):
    """How many pixels carry any paint."""
    return sum(1 for y in range(image.height()) for x in range(image.width())
               if image.pixelColor(x, y).alpha() > 40)


class Weight(unittest.TestCase):
    def test_by_physical_size(self):
        self.assertEqual(phosphor_weight(16), 'regular')
        self.assertEqual(phosphor_weight(20), 'regular')
        self.assertEqual(phosphor_weight(24), 'thin')
        self.assertEqual(phosphor_weight(32), 'thin')
        # 16 logical px on a 150 % screen is 24 physical px
        self.assertEqual(phosphor_weight(16, 1.5), 'thin')
        self.assertEqual(phosphor_weight(12, 1.5), 'regular')

    def test_phosphor_stroke_widths(self):
        self.assertEqual(PHOSPHOR_STROKE, {'thin': 8, 'regular': 16})


class LineIcon(unittest.TestCase):
    def test_known_names_paint(self):
        for name in ('x', 'plus'):
            pixmap = line_icon(name, '#000000').pixmap(QSize(16, 16))
            self.assertFalse(pixmap.isNull(), name)
            self.assertGreater(ink(pixmap.toImage()), 10, name)

    def test_unknown_name_is_an_error(self):
        with self.assertRaises(KeyError):
            line_icon('no-such-icon', '#000000')

    def test_high_dpi_pixmap_is_rendered_at_the_physical_size(self):
        pixmap = line_icon('x', '#000000').pixmap(QSize(16, 16), 2.0)
        self.assertEqual(pixmap.devicePixelRatio(), 2.0)
        self.assertEqual(pixmap.size(), QSize(32, 32))

    def test_thin_strokes_at_large_physical_sizes(self):
        # At 23 px the Regular stroke is used, at 24 px Thin (half as wide): less ink.
        regular = ink(line_icon('plus', '#000000').pixmap(QSize(23, 23)).toImage())
        thin = ink(line_icon('plus', '#000000').pixmap(QSize(24, 24)).toImage())
        self.assertLess(thin, regular)


if __name__ == '__main__':
    unittest.main()
