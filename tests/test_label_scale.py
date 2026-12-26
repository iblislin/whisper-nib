# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#253: the floating label and its transcript box are as large as their screen asks for.

- the factor: the FULL height of the label's screen (logical px) over 1440, never below a half; an
  upright screen counts by its width;
- one factor for everything: font, padding, corner radius, margin, progress groove, transcript box;
- a screen 1440 px high gives exactly the sizes the label had before;
- the factor is taken with the place, from the screen the label keeps while it is shown (#72);
- small labels stay sharp (whole-pixel wave bars, logo and groove on device pixels), and
  Transcribing is no taller than REC by more than at the reference size.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_scale
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QFont, QFontInfo, QFontMetrics, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.label_scale import label_scale  # noqa: E402
from whisperwriter.ui.rec_indicator import WAVE_PEAKS, RecIndicator  # noqa: E402
from whisperwriter.ui.theme import LABEL_PADDING_EM, SESSION_TEXT_MAX_LINES  # noqa: E402

TASKBAR = 48
RATIOS = (1.0, 1.25, 1.5)
# (width, height) in logical px -> the factor: the issue's table, then an ultrawide, a 4K, two
# upright screens and one too small
SCREENS = {
    (2560, 1440): 1.0, (1920, 1080): 0.75, (1536, 864): 0.6, (1280, 720): 0.5,
    (1280, 1024): 1024 / 1440, (1024, 768): 768 / 1440,
    (3440, 1440): 1.0, (3840, 2160): 1.5,
    (1080, 1920): 0.75, (1440, 2560): 1.0,
    (960, 540): 0.5,
}
TEXT = '今天天氣很好我們一起去公園散步順便買一些水果回家做沙拉。' * 20


class Screen:
    """A screen with a taskbar: the available area is lower than the full one."""

    def __init__(self, width, height, x=0):
        self.full = QRect(x, 0, width, height)

    def geometry(self):
        return self.full

    def availableGeometry(self):    # noqa: N802
        return self.full.adjusted(0, 0, 0, -TASKBAR)

    def refreshRate(self):    # noqa: N802
        return 60.0


class Factor(unittest.TestCase):
    def test_the_height_of_the_screen_over_1440_with_its_limits(self):
        for (width, height), factor in SCREENS.items():
            self.assertAlmostEqual(label_scale(QRect(0, 0, width, height)), factor, msg=(width, height))

    def test_the_reference_is_exactly_one(self):
        self.assertEqual(label_scale(QRect(0, 0, 2560, 1440)), 1.0)

    def test_the_smallest_text_is_the_programs_own_size(self):
        smallest = rec_indicator.plain_label_font(label_scale(QRect(0, 0, 640, 360)))
        self.assertEqual(smallest.pointSizeF(), rec_indicator.BASE_FONT_PT)


class Case(unittest.TestCase):
    masked = False

    def setUp(self):
        self.screen = Screen(2560, 1440)
        self.clock = 0.0
        self.badge = RecIndicator(platform_name='xcb' if self.masked else None,
                                  compositor_probe=lambda: False,
                                  position_source=lambda: 'bottom', playful_source=lambda: False,
                                  opacity_source=lambda: 80, cursor_source=lambda: QPoint(-9, -9),
                                  clock=lambda: self.clock, transcript_font_source=lambda: 'label',
                                  transcript_typing_source=lambda: 0)
        self.badge._screen_for_label = lambda: self.screen
        self.box = self.badge.transcript_box()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.box.hide)
        self.addCleanup(self.badge.hide)

    def show_on(self, width, height, status='recording'):
        self.badge.end_session_text()
        self.badge.updateStatus('idle')
        self.screen = Screen(width, height)
        self.badge.updateStatus(status)

    def ratio(self, dpr):
        patcher = mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=dpr)
        patcher.start()
        self.addCleanup(patcher.stop)

    def picture(self, dpr):
        """The label in device pixels at `dpr` (grab() ignores the patched ratio)."""
        image = QImage(round(self.badge.width() * dpr), round(self.badge.height() * dpr),
                       QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(0)
        self.badge.pulse.stop()
        self.badge.render(image)
        return image


def base_px():
    base = QFont()
    base.setPointSize(rec_indicator.BASE_FONT_PT)
    return QFontInfo(base).pixelSize()


class EverythingFollows(Case):
    def test_the_font_the_radius_and_the_margin(self):
        for size, factor in SCREENS.items():
            with self.subTest(size=size):
                self.show_on(*size)
                self.assertAlmostEqual(self.badge.font().pointSizeF(), 26 * factor, places=3)
                self.assertAlmostEqual(self.badge.corner_radius(), 4 * base_px() / 14 * factor)
                margin = round(12 / 14 * QFontInfo(APP.font()).pixelSize() * factor)
                g, area = self.badge.geometry(), self.screen.availableGeometry()
                self.assertEqual(g.y() + g.height(), area.y() + area.height() - margin)

    def test_the_transcript_box(self):
        for size, factor in SCREENS.items():
            with self.subTest(size=size):
                self.show_on(*size)
                self.badge.set_session_text(TEXT)
                self.assertAlmostEqual(self.box.font().pointSizeF(), 26 * factor, places=3)
                self.assertAlmostEqual(self.box.corner_radius(), self.badge.corner_radius())
                margin = round(12 / 14 * QFontInfo(APP.font()).pixelSize() * factor)
                self.assertEqual(self.box.geometry().left(), margin)
                self.assertEqual(self.box.width(), size[0] - 2 * margin)
                pad_v = round(LABEL_PADDING_EM[0] * QFontInfo(self.box.font()).pixelSize())
                line = QFontMetrics(self.box.font()).height()
                self.assertEqual(self.box.height(), len(self.box.lines()) * line + 2 * pad_v)
                self.assertEqual(self.box.geometry().bottom() + 1, self.badge.geometry().top())

    def test_the_number_of_lines_stays(self):
        for size in ((2560, 1440), (1024, 768)):
            self.show_on(*size)
            self.badge.set_session_text(TEXT * 3)
            self.assertEqual(len(self.box.lines()), SESSION_TEXT_MAX_LINES, size)

    def test_a_label_keeps_its_share_of_a_16_to_9_screen(self):
        self.show_on(2560, 1440)
        share = self.badge.width() / 2560
        for width, height in ((1920, 1080), (1536, 864), (1280, 720), (3840, 2160)):
            self.show_on(width, height)
            self.assertAlmostEqual(self.badge.width() / width, share, delta=0.01, msg=width)


class TheReferenceIsUnchanged(Case):
    def test_the_sizes_are_the_ones_from_before(self):
        # the formulas of the label before #253, written out
        for dpr in RATIOS + (2.0,):
            with self.subTest(dpr=dpr):
                self.ratio(dpr)
                self.show_on(2560, 1440)
                font = QFont()
                font.setPointSize(26)
                font.setBold(True)
                self.assertEqual(self.badge.font(), font)
                em, metrics = QFontInfo(font).pixelSize(), QFontMetrics(font)
                wave = 100 * (0.05 * em + 0.03 * em) - 0.03 * em
                gap = 0.75 * em
                width = (2 * round(0.833 * em) + metrics.horizontalAdvance('REC') + em + round(gap)
                         + round(gap + wave))
                self.assertAlmostEqual(self.badge.width(), width, delta=1)      # (float rounding)
                self.assertAlmostEqual(self.badge._wave_metrics()[2], wave)
                self.assertEqual(self.badge.height(), 2 * round(0.5833 * em) + max(metrics.height(), em))
                self.badge.updateStatus('transcribing')
                logo = round(self.badge._logo_size(font)[1])
                self.assertEqual(self.badge.height(),
                                 2 * round(0.5833 * em) + max(metrics.height(), logo))


class OneScreenPerAppearance(unittest.TestCase):
    """With the real choice of the screen (#72): two screens, a pointer that moves."""

    def setUp(self):
        self.small, self.large = Screen(1280, 720), Screen(2560, 1440, x=1280)
        self.screens = [self.small, self.large]
        self.pointer = QPoint(100, 100)

        def at(point):
            return next((s for s in self.screens if s.geometry().contains(point)), None)

        cursor = mock.MagicMock()
        cursor.pos.side_effect = lambda: self.pointer
        for patcher in (
                mock.patch.object(rec_indicator, 'QCursor', cursor),
                mock.patch.object(RecIndicator, '_live_screen', lambda badge: badge._screen),
                mock.patch.object(rec_indicator.QApplication, 'screenAt', side_effect=at),
                mock.patch.object(rec_indicator.QApplication, 'primaryScreen',
                                  side_effect=lambda: self.screens[0]),
                mock.patch.object(rec_indicator.QGuiApplication, 'screens',
                                  side_effect=lambda: list(self.screens))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.badge = RecIndicator(position_source=lambda: 'top', playful_source=lambda: False,
                                  cursor_source=lambda: self.pointer)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.transcript_box().hide)
        self.addCleanup(self.badge.hide)

    def test_a_notice_in_place_of_an_error_keeps_the_size_of_its_screen(self):
        self.badge.updateStatus('error')
        self.pointer = QPoint(2000, 100)
        self.badge.show_notice('已複製', '#21BA45')
        self.assertEqual((self.badge.text(), self.badge.scale()), ('已複製', 0.5))

    def test_the_size_is_the_one_of_the_screen_it_is_on_until_it_hides(self):
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.scale(), 0.5)
        self.pointer = QPoint(2000, 100)            # the pointer goes to the large screen
        for status in ('transcribing', 'error'):
            self.badge.updateStatus(status)
            self.assertEqual(self.badge.scale(), 0.5, status)
        self.badge.updateStatus('idle')
        self.badge.updateStatus('recording')        # the next appearance is on the large one
        self.assertEqual(self.badge.scale(), 1.0)
        self.assertEqual(self.badge.font().pointSizeF(), 26)

    def test_a_removed_screen_gives_way_with_its_size(self):
        self.badge.updateStatus('recording')
        self.screens.remove(self.small)
        self.pointer = QPoint(2000, 100)
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.scale(), 1.0)
        self.assertTrue(self.large.geometry().contains(self.badge.geometry().center()))

    def test_a_changed_resolution_counts_from_the_next_state_and_the_box_agrees(self):
        self.badge.updateStatus('recording')
        self.small.full = QRect(0, 0, 1920, 1080)
        self.badge.set_session_text('今天')         # still the label's size and place of now
        self.assertAlmostEqual(self.badge.transcript_box().font().pointSizeF(), 13)
        self.badge.updateStatus('error')
        self.assertEqual(self.badge.scale(), 0.75)
        self.assertAlmostEqual(self.badge.transcript_box().font().pointSizeF(), 26 * 0.75)


class NoJump(Case):
    def test_transcribing_is_not_taller_than_rec_by_more_than_at_the_reference_size(self):
        for dpr in RATIOS:
            self.ratio(dpr)
            grown = {}
            for height in [1440] + list(range(720, 2161, 48)):
                self.show_on(2 * height, height)
                rec = self.badge.height()
                self.show_on(2 * height, height, 'transcribing')
                grown[height] = self.badge.height() - rec
            for height, more in grown.items():
                self.assertLessEqual(more, max(1, round(grown[1440] * height / 1440)), (dpr, height))
            self.ratio(1.0)

    def test_a_logo_rounded_up_at_a_small_size_does_not_make_the_label_taller(self):
        """Whatever fonts are installed: a logo 1 px taller than a line at the reference size and
        3 px at a small one (measured with a hinted CJK font at 0.54 to 0.64)."""
        def slot(badge, font=None):
            font = font or badge.font()
            taller = 1 if font.pointSizeF() == 26 else 3
            return 10, QFontMetrics(font).height() + taller

        with mock.patch.object(RecIndicator, '_icon_slot', slot):
            for size, expected in (((2560, 1440), 1), ((1408, 792), 1), ((1280, 720), 0),
                                   ((3840, 2160), 2)):
                self.show_on(*size, status='transcribing')
                line = (2 * round(LABEL_PADDING_EM[0] * self.badge._em())
                        + QFontMetrics(self.badge.font()).height())
                self.assertEqual(self.badge.height() - line, expected, size)

    def test_the_morph_goes_from_recs_width_to_transcribings_around_the_same_anchor(self):
        for size in ((1024, 768), (3840, 2160)):
            with self.subTest(size=size):
                self.show_on(*size)
                rec = self.badge.geometry()
                self.badge.updateStatus('transcribing')
                self.assertEqual(self.badge.width(), rec.width())       # the first frame
                self.badge._morph_frame(0.5)
                half = self.badge.geometry()
                self.badge._morph_frame(1.0)
                end = self.badge.geometry()
                self.badge.morph.stop()
                self.assertTrue(rec.width() > half.width() > end.width())
                self.assertEqual(end.width(), self.badge.sizeHint().width())
                for geometry in (half, end):
                    self.assertEqual(geometry.bottom(), rec.bottom())
                    self.assertLessEqual(abs(geometry.center().x() - rec.center().x()), 1)


class WithoutACompositor(Case):
    masked = True

    def test_both_windows_are_cut_to_the_new_size(self):
        for size in ((2560, 1440), (1024, 768), (3840, 2160)):
            self.show_on(*size)
            self.badge.set_session_text('今天天氣很好')
            for window in (self.badge, self.box):
                self.assertEqual(window.mask().boundingRect(), window.rect(), size)


class Sharp(Case):
    SMALL = ((1280, 720), (1024, 768), (1536, 864), (1280, 1024), (1920, 1080))

    def test_the_bars_of_a_small_label_fill_whole_pixels(self):
        """Between two bars the red is untouched and on a bar it is white, all along the wave:
        antialiased bars came out as bands of bright and pale ones."""
        whole = 0
        for dpr in RATIOS:
            for size in self.SMALL:
                self.ratio(dpr)
                self.show_on(*size)
                bar, gap, width = self.badge._wave_metrics()
                if (bar + gap) * dpr >= rec_indicator.WAVE_MIN_PITCH_PX:
                    continue
                whole += 1
                self.assertAlmostEqual(bar * dpr, 1)
                self.assertAlmostEqual(gap * dpr, 1)
                for _ in range(WAVE_PEAKS):
                    self.badge.push_level(1.0)
                image = self.picture(dpr)
                right = image.width() - round(round(0.833 * self.badge._em()) * dpr)
                y = image.height() // 2
                greens = [image.pixelColor(x, y).green()
                          for x in range(right - round(width * dpr) + 6, right - 6)]
                pale = [g for g in greens if 70 < g < 235]
                self.assertEqual(pale, [], (dpr, size))
                self.assertAlmostEqual(greens.count(255), len(greens) / 2, delta=2, msg=(dpr, size))
        self.assertGreater(whole, 4, 'control: small labels were looked at')

    def test_whole_pixel_bars_never_widen_the_label(self):
        for dpr in RATIOS:
            for size in self.SMALL:
                self.ratio(dpr)
                self.show_on(*size)
                em = self.badge._em()
                self.assertLessEqual(self.badge._wave_metrics()[2], 100 * 0.08 * em, (dpr, size))

    def test_the_logo_is_drawn_on_device_pixels_without_resampling(self):
        for dpr in RATIOS:
            for size in SCREENS:
                self.ratio(dpr)
                self.show_on(*size, status='transcribing')
                rect, pixmap = self.badge.logo_rect(), self.badge._engraved_logo(dpr)
                where = (dpr, size)
                self.assertAlmostEqual(rect.width() * dpr, pixmap.width(), msg=where)
                self.assertAlmostEqual(rect.height() * dpr, pixmap.height(), msg=where)
                self.assertAlmostEqual(rect.top() * dpr, round(rect.top() * dpr), msg=where)
                self.assertGreaterEqual(rect.top(), 0, where)
                self.assertLessEqual(rect.bottom(), self.badge.height(), where)

    def test_the_progress_groove_fits_the_padding_and_keeps_its_three_layers(self):
        for dpr in RATIOS:
            for size in SCREENS:
                self.ratio(dpr)
                self.show_on(*size, status='transcribing')
                self.badge.set_progress(0.5)
                track = self.badge.progress_rect()
                where = (dpr, size)
                height, top = track.height() * dpr, track.top() * dpr
                self.assertAlmostEqual(height, round(height), msg=where)
                self.assertAlmostEqual(top, round(top), msg=where)
                depth = rec_indicator.groove.depth_for(round(height))
                self.assertGreater(round(height), 2 * depth, where)     # more floor than wall
                pad_v = round(LABEL_PADDING_EM[0] * self.badge._em())
                self.assertGreaterEqual(track.top(), self.badge.height() - pad_v - 1e-6, where)
                extent = rec_indicator.groove.extent_for(round(height))
                self.assertLessEqual(track.top() + extent / dpr, self.badge.height() + 1e-6, where)

    def test_the_groove_grows_with_the_label(self):
        heights = []
        for size in ((1280, 720), (2560, 1440), (3840, 2160)):
            self.show_on(*size, status='transcribing')
            self.badge.set_progress(0.5)
            heights.append(self.badge.progress_rect().height())
        self.assertTrue(heights[0] < heights[1] < heights[2], heights)


if __name__ == '__main__':
    unittest.main()
