# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #11: while the pointer is inside the floating label, the WHOLE label fades to
LABEL_HOVER_OPACITY (0.25) over DURATION_FAST_MS with EASE_IN_OUT, and fades back when the pointer
leaves. The label stays transparent to input, so the pointer is read with QCursor.pos() in the
EXISTING repaint timer: no timer is added. A label whose background opacity (#10) is below 25 %
does not fade. The tests drive the pointer and the clock by hand.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_status_hover_fade.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QAbstractAnimation, QPoint, QRect, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QFont, QFontInfo, QFontMetricsF, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import motion, tokens  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.widgets.live_animation import animations_of  # noqa: E402

FADE_S = tokens.DURATION_FAST_MS / 1000
CURVE = motion.cubic_bezier_curve(*tokens.EASE_IN_OUT)


def fake_screen(geometry):
    screen = mock.MagicMock()
    screen.geometry.return_value = geometry
    return screen


class Fade(unittest.TestCase):
    def setUp(self):
        self.percent = 80
        self.now = 100.0
        self.cursor = QPoint(-5000, -5000)           # nowhere near the label
        self.badge = RecIndicator(opacity_source=lambda: self.percent, position_source=lambda: 'top',
                                  cursor_source=lambda: self.cursor, clock=lambda: self.now)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.badge.updateStatus('recording')

    # helpers -------------------------------------------------------------------------------
    def inside(self):
        return self.badge.geometry().center()

    def outside(self):
        return self.badge.geometry().bottomRight() + QPoint(60, 60)

    def tick(self, after=0.0):
        """Move the clock on and let the repaint timer's slot run once."""
        self.now += after
        self.badge._repaint_levels()
        return self.badge.hover_opacity()

    def fade_in(self):
        self.cursor = self.inside()
        self.tick()
        return self.tick(FADE_S)

    # the behaviour -------------------------------------------------------------------------
    def test_the_hover_layer_has_the_windows_dpi_so_text_keeps_its_size(self):
        # A screen of 107 dpi (a real one, where the text shrank under the pointer): the layer
        # must resolve point sizes exactly as the window does.
        self.badge.logicalDpiX = lambda: 107
        self.badge.logicalDpiY = lambda: 107
        layer = self.badge._hover_layer()
        self.assertEqual((layer.logicalDpiX(), layer.logicalDpiY()), (107, 107))
        font = QFont(self.badge.font())
        font.setPointSizeF(20)
        plain = QImage(layer.size(), QImage.Format_ARGB32_Premultiplied)   # Qt's default dpi
        self.assertGreater(QFontMetricsF(font, layer).height(), QFontMetricsF(font, plain).height(),
                           'control: a 107 dpi layer draws 20 pt text taller than a default image')
        self.assertEqual(layer.devicePixelRatio(), self.badge.devicePixelRatioF())

    def test_the_text_on_the_hover_layer_uses_the_labels_font(self):
        # The real bug behind "REC shrinks under the pointer": a painter on an image starts with
        # the application's font, not the label's (twice the size), and _paint_label drew text
        # with whatever font the painter had. Record the font in use at every drawText.
        from PySide6.QtGui import QPainter
        used = []
        real = QPainter.drawText

        def spy(painter, *args):
            used.append(QFont(painter.font()))
            return real(painter, *args)
        layer = self.badge._hover_layer()
        painter = QPainter(layer)
        try:
            QPainter.drawText = spy
            self.badge._paint_label(painter)
        finally:
            QPainter.drawText = real
            painter.end()
        self.assertTrue(used, 'control: the label drew its text')
        label_px = QFontInfo(self.badge.font()).pixelSize()
        self.assertGreater(label_px, QFontInfo(QApplication.font()).pixelSize(),
                           'control: the label font is larger than the application font')
        for font in used:
            self.assertEqual(font.family(), self.badge.font().family())
            self.assertEqual(QFontInfo(font).pixelSize(), label_px)

    def test_at_rest_the_label_is_as_shown(self):
        self.assertEqual(self.tick(), 1.0)
        self.assertEqual(self.tick(5.0), 1.0)

    def test_the_token_is_a_quarter(self):
        self.assertEqual(tokens.LABEL_HOVER_OPACITY, 0.25)
        self.assertEqual(rec_indicator.LABEL_HOVER_OPACITY, 0.25)

    def test_under_the_pointer_it_fades_to_a_quarter_in_the_fast_duration(self):
        self.assertEqual(tokens.DURATION_FAST_MS, 300)
        self.cursor = self.inside()
        self.assertEqual(self.tick(), 1.0)                       # the fade starts here
        self.assertLess(self.tick(FADE_S - 0.01), 1.0)           # still under way a hair early
        self.assertGreater(self.badge.hover_opacity(), 0.25)
        self.assertEqual(self.tick(0.01), 0.25)                  # exactly there at 300 ms
        self.assertEqual(self.tick(10.0), 0.25)                  # and it stays

    def test_the_fade_follows_ease_in_out(self):
        self.cursor = self.inside()
        self.tick()
        for progress in (0.1, 0.25, 0.5, 0.75, 0.9):
            self.badge._hover_started = self.now - progress * FADE_S      # the clock reads `progress`
            self.badge._hover_from, self.badge._hover_to = 0.0, 1.0
            got = self.tick()
            want = 1.0 - CURVE.valueForProgress(progress) * 0.75
            self.assertAlmostEqual(got, want, places=6, msg=progress)
        # not linear: an in-out curve starts slow (the early half stays above the straight line)
        self.badge._hover_started = self.now - 0.1 * FADE_S
        self.assertGreater(self.tick(), 1.0 - 0.1 * 0.75)

    def test_leaving_fades_back_over_the_same_time(self):
        self.assertEqual(self.fade_in(), 0.25)
        self.cursor = self.outside()
        self.assertEqual(self.tick(), 0.25)
        mid = self.tick(FADE_S / 2)
        self.assertGreater(mid, 0.25)
        self.assertLess(mid, 1.0)
        self.assertEqual(self.tick(FADE_S / 2), 1.0)

    def test_turning_round_halfway_starts_from_where_it_is(self):
        self.cursor = self.inside()
        self.tick()
        halfway = self.tick(FADE_S / 2)
        self.cursor = self.outside()
        self.assertAlmostEqual(self.tick(), halfway, places=6)    # no jump
        self.assertGreater(self.tick(0.05), halfway)              # now rising again
        self.assertEqual(self.tick(FADE_S), 1.0)

    def test_the_edge_of_the_label_counts_and_one_pixel_beyond_does_not(self):
        g = self.badge.geometry()
        for point, fades in ((g.topLeft(), True), (g.bottomRight(), True),
                             (g.topLeft() - QPoint(1, 0), False), (g.bottomRight() + QPoint(1, 0), False)):
            self.badge._reset_hover()
            self.cursor = point
            self.tick()
            self.assertEqual(self.tick(FADE_S) < 1.0, fades, point)

    def test_every_state_fades_not_only_recording(self):
        for status in ('transcribing', 'error'):
            self.badge.updateStatus(status)
            self.cursor = self.inside()
            self.badge._reset_hover()
            self.tick()
            self.assertEqual(self.tick(FADE_S), 0.25, status)

    def test_the_label_that_morphs_while_faded_stays_faded(self):
        self.assertEqual(self.fade_in(), 0.25)
        self.badge.updateStatus('transcribing')                   # the REC -> Transcribing morph
        self.badge._morph_frame(0.5)
        self.cursor = self.badge.geometry().center()
        self.assertEqual(self.tick(FADE_S), 0.25)

    # the setting of #10 --------------------------------------------------------------------
    def test_below_a_quarter_it_does_not_fade(self):
        self.cursor = self.inside()
        for percent in (24, 10, 1):
            self.percent = percent
            self.badge._reset_hover()
            self.tick()
            self.assertEqual(self.tick(5 * FADE_S), 1.0, percent)

    def test_at_a_quarter_and_above_it_fades(self):
        self.cursor = self.inside()
        for percent in (25, 26, 80, 100):
            self.percent = percent
            self.badge._reset_hover()
            self.tick()
            self.assertEqual(self.tick(FADE_S), 0.25, percent)

    def test_lowering_the_setting_below_a_quarter_while_faded_brings_it_back(self):
        self.assertEqual(self.fade_in(), 0.25)
        self.percent = 10
        self.tick()
        self.assertEqual(self.tick(FADE_S), 1.0)

    # what is painted -----------------------------------------------------------------------
    def alphas(self):
        image = self.badge.grab().toImage()
        fill = image.pixelColor(3, image.height() // 2).alpha()
        top = max(image.pixelColor(x, y).alpha() for x in range(image.width())
                  for y in range(image.height()))
        return fill, top

    def test_the_whole_label_is_painted_at_a_quarter(self):
        self.percent = 100
        fill, top = self.alphas()
        self.assertEqual((fill, top), (255, 255))
        self.fade_in()
        fill, top = self.alphas()
        self.assertAlmostEqual(fill, 255 * 0.25, delta=2)
        self.assertAlmostEqual(top, 255 * 0.25, delta=2)          # text, icon and waveform too

    def test_the_faded_fill_is_the_setting_times_a_quarter(self):
        self.fade_in()
        fill, _top = self.alphas()
        self.assertAlmostEqual(fill, 255 * 0.8 * 0.25, delta=2)

    def test_a_repaint_is_asked_for_only_while_the_fade_moves(self):
        calls = []
        self.cursor = self.inside()
        with mock.patch.object(RecIndicator, 'update', lambda widget, *a: calls.append(1)):
            self.tick()
            self.tick(0.1)
            self.tick(FADE_S)
            moving = len(calls)
            self.tick(1.0)
            self.tick(1.0)
        self.assertGreaterEqual(moving, 2)
        self.assertEqual(len(calls), moving, 'at rest the tick repaints nothing')

    # the label stays inert, with no new timer ------------------------------------------------
    def test_it_is_still_transparent_to_input_and_takes_no_focus(self):
        flags = self.badge.windowFlags()
        self.assertTrue(flags & Qt.WindowTransparentForInput)
        self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(self.badge.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(self.badge.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertFalse(self.badge.hasMouseTracking())

    def test_no_timer_was_added(self):
        # the hide timer and the repaint timer, as before the fade, and the held-preview check
        # (#234), which the fade never starts
        self.assertEqual(len(self.badge.findChildren(QTimer)), 3)
        self.fade_in()
        self.assertEqual(len(self.badge.findChildren(QTimer)), 3)

    def test_the_fade_is_not_a_qt_animation_either(self):
        self.fade_in()
        running = [a for a in animations_of(self.badge) if a.state() == QAbstractAnimation.Running]
        self.assertEqual(running, [self.badge.pulse])

    def test_the_repaint_timer_is_what_checks_the_pointer(self):
        self.assertTrue(self.badge._level_timer.isActive())
        self.cursor = self.inside()
        self.badge._level_timer.timeout.emit()                    # what the timer does each tick
        self.now += FADE_S
        self.badge._level_timer.timeout.emit()
        self.assertEqual(self.badge.hover_opacity(), 0.25)

    def test_the_real_pointer_is_read_with_qcursor_by_default(self):
        badge = RecIndicator(opacity_source=lambda: 80, position_source=lambda: 'top')
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        with mock.patch.object(rec_indicator.QCursor, 'pos', return_value=QPoint(-9000, -9000)):
            badge._repaint_levels()
        self.assertEqual(badge.hover_opacity(), 1.0)

    # hiding, masks and screens --------------------------------------------------------------
    def test_hiding_resets_it_and_the_next_label_starts_unfaded(self):
        self.assertEqual(self.fade_in(), 0.25)
        self.badge.hide()
        self.assertEqual(self.badge.hover_opacity(), 1.0)
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.hover_opacity(), 1.0)

    def test_without_a_compositor_it_does_not_fade(self):
        badge = RecIndicator(platform_name='xcb', compositor_probe=lambda: False,
                             opacity_source=lambda: 100, position_source=lambda: 'top',
                             cursor_source=lambda: self.inside(), clock=lambda: self.now)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        self.assertTrue(badge.masked)
        badge._repaint_levels()
        self.now += 10
        badge._repaint_levels()
        self.assertEqual(badge.hover_opacity(), 1.0)

    def test_the_pointer_is_judged_on_the_screen_the_label_sits_on(self):
        label = self.badge.geometry()
        here = QRect(label.x() - 100, label.y() - 100, label.width() + 200, label.height() + 200)
        elsewhere = QRect(here.right() + 1000, 0, 1920, 1080)
        self.cursor = self.inside()
        self.badge._screen = fake_screen(elsewhere)       # the pointer is not on the label's screen
        self.tick()
        self.assertEqual(self.tick(FADE_S), 1.0)
        self.badge._screen = fake_screen(here)            # now it is
        self.tick()
        self.assertEqual(self.tick(FADE_S), 0.25)

    def test_the_label_uses_its_own_geometry_on_a_screen_that_is_not_at_the_origin(self):
        label = self.badge.geometry()
        shifted = QRect(5000, 300, label.width(), label.height())
        self.badge._screen = fake_screen(QRect(4000, 0, 1920, 1080))
        self.badge.setGeometry(shifted)
        self.cursor = shifted.center()
        self.tick()
        self.assertEqual(self.tick(FADE_S), 0.25)
        self.cursor = QPoint(shifted.center().x() - 3000, shifted.center().y())   # the same offset on screen 0
        self.tick()
        self.assertEqual(self.tick(FADE_S), 1.0)


if __name__ == '__main__':
    unittest.main()
