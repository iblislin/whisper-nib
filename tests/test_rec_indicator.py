# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The recording indicator: a Fomantic label (Phosphor icon + text) that can never take focus.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_rec_indicator
"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from ui import rec_indicator  # noqa: E402
from ui.rec_indicator import RecIndicator  # noqa: E402


class States(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_each_status_shows_its_text_and_phosphor_icon(self):
        expected = {
            'recording': ('REC', 'record'),
            'transcribing': ('轉寫中', 'circle-notch'),
            'error': ('錯誤', 'warning-circle'),
        }
        for status, (text, icon_name) in expected.items():
            self.badge.updateStatus(status)
            self.assertEqual((self.badge.text(), self.badge.icon_name()), (text, icon_name), status)
            self.assertTrue(self.badge.isVisible(), status)


def colours(widget):
    """{'#rrggbb': count} of the fully opaque pixels of a widget's rendering."""
    from collections import Counter
    image = widget.grab().toImage()
    return Counter(image.pixelColor(x, y).name() for x in range(image.width())
                   for y in range(image.height()) if image.pixelColor(x, y).alpha() == 255)


def reddish(widget, x_from=0.0, x_to=1.0):
    """Pixels clearly red (red high, green and blue low) between two fractions of the width."""
    image = widget.grab().toImage()
    n = 0
    for x in range(round(x_from * image.width()), round(x_to * image.width())):
        for y in range(image.height()):
            c = image.pixelColor(x, y)
            if c.alpha() == 255 and c.red() - c.green() > 60 and c.red() - c.blue() > 60:
                n += 1
    return n


class KeptBehaviour(unittest.TestCase):
    """What the badge did before the Fomantic look, and must keep doing."""

    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_an_error_hides_itself(self):
        from PySide6.QtTest import QTest
        with mock.patch.object(rec_indicator, 'ERROR_HIDE_MS', 50):
            self.badge.updateStatus('error')
        self.assertTrue(self.badge.isVisible())
        QTest.qWait(200)
        self.assertFalse(self.badge.isVisible())

    def test_an_unknown_status_hides_it(self):
        self.badge.updateStatus('recording')
        self.badge.updateStatus('idle')
        self.assertFalse(self.badge.isVisible())

    def test_it_can_never_take_focus_or_input(self):
        from PySide6.QtCore import Qt
        flags = self.badge.windowFlags()
        for flag in (Qt.X11BypassWindowManagerHint, Qt.WindowTransparentForInput,
                     Qt.WindowDoesNotAcceptFocus, Qt.WindowStaysOnTopHint):
            self.assertTrue(flags & flag, flag)
        self.assertTrue(self.badge.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(self.badge.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(self.badge.focusPolicy(), Qt.NoFocus)

    def test_centred_at_the_top_of_the_screen_a_rem_based_margin_down(self):
        from PySide6.QtGui import QFontInfo
        self.badge.updateStatus('recording')
        screen = QApplication.primaryScreen().availableGeometry()
        geometry = self.badge.geometry()
        self.assertLessEqual(abs(geometry.center().x() - screen.center().x()), 1)
        margin = round(12 / 14 * QFontInfo(QApplication.font()).pixelSize())
        self.assertEqual(geometry.top(), screen.top() + margin)


class Tokens(unittest.TestCase):
    def test_the_only_colour_literal_is_the_fomantic_red_the_theme_lacks(self):
        import re
        with open(rec_indicator.__file__, encoding='utf-8') as f:
            source = f.read()
        literals = re.findall(r"""['"](#[0-9A-Fa-f]{3,8}|rgba?\(\s*\d[^)]*\))['"]""", source)
        self.assertEqual(literals, ['#DB2828'])
        self.assertIn("RED = '#DB2828'", source)


class Sizes(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_every_length_follows_the_font(self):
        # rem rule: no literal pixel sizes, so a font twice as large gives a badge ~twice as large
        self.badge.updateStatus('recording')
        small = self.badge.size()
        font = self.badge.font()
        font.setPointSize(font.pointSize() * 2)
        self.badge.setFont(font)
        self.badge.updateStatus('recording')
        big = self.badge.size()
        self.assertAlmostEqual(big.width() / small.width(), 2, delta=0.15)
        self.assertAlmostEqual(big.height() / small.height(), 2, delta=0.15)

    def test_the_icon_is_one_em_at_the_screens_pixel_ratio(self):
        # label.css: an icon in a label is 1em; icons.pixmap picks the weight from that x dpr
        from PySide6.QtGui import QFontInfo
        real = rec_indicator.icons.pixmap
        # offscreen is always 1.0, which a hard-coded 1.0 would match: pretend a 150 % screen
        with mock.patch.object(rec_indicator.icons, 'pixmap', side_effect=real) as spy, \
                mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=1.5):
            self.badge.updateStatus('recording')
            self.badge.grab()
        name, logical_px, _, dpr = spy.call_args.args
        self.assertEqual(name, 'record')
        self.assertEqual(logical_px, QFontInfo(self.badge.font()).pixelSize())
        self.assertEqual(dpr, 1.5)


class Look(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_recording_draws_the_record_icon_in_fomantic_red(self):
        # label.css 2.5.0: .ui.red.label / red colour #DB2828. The Thin ring is ~1 px wide,
        # so count antialiased pixels of red hue rather than exact #DB2828.
        self.badge.updateStatus('recording')
        self.assertGreater(reddish(self.badge, 0, 0.4), 30)      # the icon, left of the text
        self.assertEqual(reddish(self.badge, 0.5, 1), 0)         # the label itself is not red
        self.badge.updateStatus('transcribing')
        self.assertEqual(reddish(self.badge), 0, 'control: only recording is red')

    def test_error_is_a_red_basic_label_text_and_border_red(self):
        # label.css: .ui.red.basic.label { background: #FFF; color: #DB2828; border-color: #DB2828 }
        self.badge.updateStatus('error')
        self.assertGreater(reddish(self.badge, 0.5, 1), 30)      # the text
        image = self.badge.grab().toImage()
        mid = image.pixelColor(image.width() // 2, 0)             # the top border
        self.assertGreater(mid.red() - mid.green(), 60, mid.name())
        self.badge.updateStatus('recording')
        self.assertEqual(reddish(self.badge, 0.5, 1), 0, 'control: recording text is not red')


class Motion(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def at(self, animation, fraction):
        animation.setCurrentTime(round(animation.duration() * fraction))
        return self.badge.grab().toImage()

    def test_recording_pulses_the_icon_gently(self):
        from PySide6.QtCore import QAbstractAnimation
        self.badge.updateStatus('recording')
        pulse = self.badge.pulse
        self.assertEqual(pulse.state(), QAbstractAnimation.Running)
        self.assertEqual(pulse.loopCount(), -1)
        self.assertGreaterEqual(pulse.duration(), 1000)     # gentle: at least a second a beat
        self.assertNotEqual(self.at(pulse, 0), self.at(pulse, 0.5))
        self.assertEqual(self.at(pulse, 0), self.at(pulse, 1.0 - 1e-9))   # a smooth loop

    def test_transcribing_spins_the_notch(self):
        from PySide6.QtCore import QAbstractAnimation
        self.badge.updateStatus('transcribing')
        spin = self.badge.spin
        self.assertEqual(spin.state(), QAbstractAnimation.Running)
        self.assertEqual(spin.loopCount(), -1)
        self.assertEqual(spin.duration(), 2000)    # icon.css: i.loading.icon 2s linear infinite
        self.assertNotEqual(self.at(spin, 0), self.at(spin, 0.25))

    def test_only_the_current_status_animates_and_hiding_stops_both(self):
        from PySide6.QtCore import QAbstractAnimation
        running = lambda: (self.badge.pulse.state() == QAbstractAnimation.Running,  # noqa: E731
                           self.badge.spin.state() == QAbstractAnimation.Running)
        self.badge.updateStatus('recording')
        self.badge.updateStatus('transcribing')
        self.assertEqual(running(), (False, True))
        self.badge.updateStatus('error')
        self.assertEqual(running(), (False, False))
        self.badge.updateStatus('recording')
        self.badge.updateStatus('idle')
        self.assertFalse(self.badge.isVisible())
        self.assertEqual(running(), (False, False))
        self.badge.updateStatus('transcribing')
        self.badge.hide()                     # e.g. the error/notice hide timer
        self.assertEqual(running(), (False, False))


if __name__ == '__main__':
    unittest.main()
