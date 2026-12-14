# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#105: the ratio bar of the 修正 page (`ui/ratio_bar.py`), Fomantic's `ui multiple progress`: a
track with two coloured segments as wide as their shares, no text, a tooltip on each segment,
an empty track when nothing is counted. Also what the page's LabelStats puts into it: the blue
(corrected) and green (exactly right) segments and their tooltips.

Run: QT_QPA_PLATFORM=offscreen /home/iblis/venv/whisper-nib-314/bin/python tests/test_ratio_bar.py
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.ui import label_stats as ls  # noqa: E402
from whisperwriter.ui import ratio_bar as rb  # noqa: E402
from whisperwriter.ui import theme, tokens  # noqa: E402
from test_correction_label_stats import Lengths, Recordings, apply_real_theme, settle  # noqa: E402


def colour_at(bar, x, y=None):
    image = bar.grab().toImage()
    return image.pixelColor(x, image.height() // 2 if y is None else y)


def close(a, b, tolerance=3):
    return all(abs(x - y) <= tolerance for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


class SegmentWidths(unittest.TestCase):
    def test_the_first_takes_its_rounded_share_and_the_second_the_rest(self):
        self.assertEqual(rb.segment_widths(1000, 215, 351), (380, 620))
        self.assertEqual(sum(rb.segment_widths(333, 1, 2)), 333)

    def test_nothing_counted_is_two_zero_widths_and_no_division(self):
        self.assertEqual(rb.segment_widths(500, 0, 0), (0, 0))
        self.assertEqual(rb.segment_widths(0, 3, 4), (0, 0))

    def test_one_count_zero_fills_the_whole_bar_with_the_other(self):
        self.assertEqual(rb.segment_widths(400, 0, 7), (0, 400))
        self.assertEqual(rb.segment_widths(400, 7, 0), (400, 0))


class Bar(unittest.TestCase):
    def setUp(self):
        apply_real_theme(self)
        self.bar = rb.RatioBar((theme.BLUE, theme.GREEN))
        self.addCleanup(self.bar.close)

    def show_at(self, width):
        self.bar.resize(width, self.bar.sizeHint().height())
        self.bar.show()
        settle(lambda: False, timeout=0.1)

    def test_the_two_segment_widths_are_proportional_to_the_counts(self):
        self.show_at(1001)
        self.bar.set_counts(215, 351)
        rects = dict(self.bar.segment_rects())
        self.assertAlmostEqual(rects[0].width(), 1001 * 215 / 566, delta=1)
        self.assertAlmostEqual(rects[1].width(), 1001 * 351 / 566, delta=1)
        self.assertEqual(rects[0].width() + rects[1].width(), 1001)
        self.assertEqual(rects[1].left(), rects[0].right() + 1, 'the segments touch')

    def test_the_segments_are_blue_then_green(self):
        self.show_at(600)
        self.bar.set_counts(215, 351)
        self.bar.settle()
        rects = dict(self.bar.segment_rects())
        blue = colour_at(self.bar, rects[0].width() // 2)
        green = colour_at(self.bar, rects[1].left() + rects[1].width() // 2)
        self.assertTrue(close(blue, QColor(theme.BLUE)), blue.name())
        self.assertTrue(close(green, QColor(theme.GREEN)), green.name())

    def test_the_pixels_agree_with_the_widths_at_the_joint(self):
        self.show_at(600)
        self.bar.set_counts(215, 351)
        self.bar.settle()
        joint = dict(self.bar.segment_rects())[0].width()
        self.assertTrue(close(colour_at(self.bar, joint - 2), QColor(theme.BLUE)))
        self.assertTrue(close(colour_at(self.bar, joint + 2), QColor(theme.GREEN)))

    def test_nothing_counted_is_an_empty_track(self):
        self.show_at(600)
        self.bar.set_counts(0, 0)
        self.bar.settle()
        self.assertEqual(self.bar.segment_rects(), [])
        middle = colour_at(self.bar, 300)
        self.assertFalse(close(middle, QColor(theme.BLUE)))
        self.assertFalse(close(middle, QColor(theme.GREEN)))
        self.assertGreater(middle.alpha(), 0, 'the track itself is drawn')
        # control: with counts the same pixel is a segment colour, so the empty look is real
        self.bar.set_counts(1, 1)
        self.bar.settle()
        self.assertFalse(close(colour_at(self.bar, 150), middle))

    def test_the_track_is_the_progress_track_colour_with_rounded_ends(self):
        self.show_at(600)
        self.bar.set_counts(0, 0)
        # inside the track: rgba(0,0,0,.1) over the white test background is a light grey
        image = self.bar.grab().toImage()
        inside = image.pixelColor(300, image.height() // 2)
        self.assertEqual(inside.alpha(), 255)
        self.assertTrue(190 <= inside.red() <= 240, inside.name())

    def test_the_outer_ends_are_round_and_the_joint_is_straight(self):
        self.show_at(600)
        self.bar.set_counts(300, 300)
        self.bar.settle()
        image = self.bar.grab().toImage()
        corner = image.pixelColor(0, 0)
        self.assertFalse(close(corner, QColor(theme.BLUE), 10), 'the outer corner is cut away')
        joint = dict(self.bar.segment_rects())[0].width()
        top = image.pixelColor(joint - 2, 0)
        self.assertTrue(close(top, QColor(theme.BLUE)), 'the joint is not rounded')

    def test_the_height_is_the_small_progress_bar(self):
        self.show_at(600)
        small = max(1, round(self.bar._base * tokens.PROGRESS_SMALL_FONT_EM))
        self.assertEqual(self.bar.height(), tokens.px(tokens.PROGRESS_SMALL_BAR_HEIGHT_EM, small))

    def test_each_segment_has_its_own_tooltip_and_the_gap_none(self):
        self.show_at(600)
        self.bar.set_counts(1, 1, ('blue tip', 'green tip'))
        self.assertEqual(self.bar.tip_at(10), 'blue tip')
        self.assertEqual(self.bar.tip_at(590), 'green tip')
        self.bar.set_counts(0, 0, ('x', 'y'))
        self.assertEqual(self.bar.tip_at(10), '')

    def test_a_change_eases_and_settle_finishes_it(self):
        self.show_at(600)
        self.bar.set_counts(100, 100)
        self.bar.settle()
        self.bar.set_counts(300, 100)
        self.assertEqual(self.bar._animation.state(), self.bar._animation.State.Running)
        self.bar.settle()
        self.assertAlmostEqual(self.bar._shown_first, 0.75)


class StatsBar(Recordings):
    """What LabelStats puts into the bar."""

    def setUp(self):
        super().setUp()
        apply_real_theme(self)

    def stats(self, corrected=215, exact=351):
        statuses = {f'e{i}.wav': 'edit' for i in range(corrected)}
        statuses.update({f'a{i}.wav': 'accept' for i in range(exact)})
        stats = ls.LabelStats(self.state, read=lambda: statuses, durations=Lengths(3.97),
                              debounce_ms=0)
        self.addCleanup(stats.close)
        stats.resize(theme.px(100, 16), stats.sizeHint().height())
        stats.show()
        self.assertTrue(settle(lambda: stats.control('labelled').text() == f'{corrected + exact:,}'))
        stats.bar.settle()
        return stats

    def test_the_bar_shares_are_the_two_counts_of_the_labelled_clips(self):
        stats = self.stats()
        self.assertEqual(stats.bar.counts(), (215, 351))
        rects = dict(stats.bar.segment_rects())
        total = stats.bar.width()
        self.assertAlmostEqual(rects[0].width(), total * 215 / 566, delta=1)
        self.assertAlmostEqual(rects[1].width(), total * 351 / 566, delta=1)

    def test_the_colours_are_the_lists_edit_blue_and_accept_green(self):
        stats = self.stats()
        rects = dict(stats.bar.segment_rects())
        blue = colour_at(stats.bar, rects[0].width() // 2)
        green = colour_at(stats.bar, rects[1].left() + rects[1].width() // 2)
        self.assertTrue(close(blue, QColor(theme.BLUE)), blue.name())
        self.assertTrue(close(green, QColor(theme.GREEN)), green.name())
        self.assertEqual(theme.BLUE, cpn.STATUS_ICONS['edit'][1])
        self.assertEqual(theme.GREEN, cpn.STATUS_ICONS['accept'][1])

    def test_the_tooltips_give_the_count_and_the_percentage(self):
        stats = self.stats()
        bar = stats.bar
        self.assertEqual(bar.tip_at(2), '修正過 215 段（38%）')
        self.assertEqual(bar.tip_at(bar.width() - 3), '完全正確 351 段（62%）')

    def test_no_labelled_clip_is_an_empty_track(self):
        stats = self.stats(0, 0)
        self.assertEqual(stats.bar.segment_rects(), [])
        self.assertEqual(stats.bar.tip_at(5), '')

    def test_the_bar_draws_no_text_of_its_own(self):
        stats = self.stats()
        self.assertEqual(stats.bar.toolTip(), '')
        self.assertFalse(hasattr(stats.bar, 'text'))

    def test_the_old_share_texts_are_gone(self):
        stats = self.stats()
        for label in stats.findChildren(QLabel):
            self.assertNotIn('%', label.text())
            self.assertNotIn('（', label.text())


if __name__ == '__main__':
    unittest.main()
