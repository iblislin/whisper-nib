# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.Loader (`ui text loader`, loader.css) and the inverted Dimmer it sits in
(`ui active inverted dimmer`, dimmer.css) -- rc.5 item 23.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_loader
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import semantic_qt as sq  # noqa: E402
from whisperwriter.semantic_qt import tokens  # noqa: E402
from whisperwriter.semantic_qt.form import qcolor  # noqa: E402
from whisperwriter.semantic_qt.loader import LoaderRing  # noqa: E402
from test_theme import themed  # noqa: E402


def host(testcase, width=400, height=300):
    w = QWidget()
    testcase.addCleanup(w.deleteLater)
    w.resize(width, height)
    w.show()
    APP.processEvents()
    return w


class LoaderTokens(unittest.TestCase):
    """The numbers are loader.css's / dimmer.css's, Fomantic 2.9.4."""

    def test_values(self):
        self.assertEqual(tokens.LOADER_MS, 600)                  # animation: loader 0.6s linear
        self.assertEqual(tokens.LOADER_SPINNER_EM, 2.28571429)   # .ui.loader::before width
        self.assertEqual(tokens.LOADER_BORDER_EM, 0.2)
        self.assertEqual(tokens.DIMMER_INVERTED_BACKGROUND, 'rgba(255, 255, 255, 0.85)')
        self.assertEqual(tokens.LOADER_RING_ARC, '#767676')
        # text starts 3.07142857rem below the top of the loader: ring plus gap
        self.assertAlmostEqual(tokens.LOADER_SPINNER_EM + tokens.LOADER_TEXT_GAP_EM, 3.07142857, places=6)


class LoaderWidget(unittest.TestCase):
    def setUp(self):
        themed(self)

    def test_it_shows_its_text_under_a_ring(self):
        w = host(self)
        loader = sq.Loader('正在重新載入引擎…', inverted=True, parent=w)
        loader.show()
        APP.processEvents()
        self.assertEqual(loader.text(), '正在重新載入引擎…')
        label = loader.label
        self.assertGreaterEqual(label.geometry().top(), loader.ring.geometry().bottom())
        loader.set_text('第二行\n第三行')
        self.assertEqual(loader.text(), '第二行\n第三行')

    def test_the_ring_is_2_29_em_square(self):
        w = host(self)
        loader = sq.Loader('x', parent=w)
        loader.show()
        APP.processEvents()
        base = max(1, loader.ring.fontInfo().pixelSize())
        side = tokens.px(tokens.LOADER_SPINNER_EM, base)
        self.assertEqual((loader.ring.width(), loader.ring.height()), (side, side))

    def test_the_ring_turns_once_per_600_ms_linear_while_shown_and_rests_when_hidden(self):
        w = host(self)
        loader = sq.Loader('x', parent=w)
        self.assertFalse(loader.is_running())
        loader.show()
        APP.processEvents()
        self.assertTrue(loader.is_running())
        animation = loader.ring.animation
        self.assertEqual(animation.duration(), tokens.LOADER_MS)
        self.assertEqual(animation.loopCount(), -1)
        loader.hide()
        APP.processEvents()
        self.assertFalse(loader.is_running())

    def test_inverted_colours_are_black_text_and_a_grey_arc(self):
        w = host(self)
        loader = sq.Loader('x', inverted=True, parent=w)
        self.assertEqual(loader.ring.arc_color(), tokens.LOADER_RING_ARC)
        self.assertEqual(loader.ring.track_color(), tokens.LOADER_RING_TRACK)
        self.assertEqual(loader.text_color(), tokens.LOADER_TEXT)
        dark = sq.Loader('x', inverted=False, parent=w)
        self.assertEqual(dark.ring.track_color(), tokens.LOADER_RING_TRACK_ON_DARK)
        self.assertEqual(dark.text_color(), tokens.LOADER_TEXT_ON_DARK)

    def test_the_ring_paints_its_arc(self):
        ring = LoaderRing(inverted=True)
        self.addCleanup(ring.deleteLater)
        base = max(1, ring.fontInfo().pixelSize())
        side = tokens.px(tokens.LOADER_SPINNER_EM, base)
        ring.resize(side, side)
        ring.set_phase(0.0)
        img = ring.grab().toImage()
        # 12 o'clock, on the stroke, is the opaque arc grey (#767676); the opposite point is
        # only the faint track (rgba(0,0,0,.1)): a much lower alpha
        top = img.pixelColor(side // 2, 1)
        bottom = img.pixelColor(side // 2, side - 2)
        self.assertGreater(top.alpha(), 200, top.name())
        self.assertLess(bottom.alpha(), 60, bottom.name())
        ring.set_phase(0.5)             # half a turn: the arc is now at 6 o'clock
        img = ring.grab().toImage()
        self.assertGreater(img.pixelColor(side // 2, side - 2).alpha(), 200)
        self.assertLess(img.pixelColor(side // 2, 1).alpha(), 60)


class InvertedDimmer(unittest.TestCase):
    def setUp(self):
        themed(self)

    def test_an_inverted_dimmer_is_85_percent_white(self):
        w = host(self)
        dimmer = sq.Dimmer(w, inverted=True)
        dimmer.fade_in()
        dimmer.finish()
        self.assertAlmostEqual(dimmer.alpha(), 0.85, places=2)
        w.setStyleSheet('')
        w.setAutoFillBackground(True)
        shot = w.grab().toImage().pixelColor(5, 5)
        self.assertGreater(shot.red(), 250)
        self.assertEqual(dimmer.geometry(), w.rect())

    def test_the_default_is_still_85_percent_black(self):
        w = host(self)
        dimmer = sq.Dimmer(w)
        dimmer.finish()
        self.assertEqual(dimmer.background(), tokens.DIMMER_BACKGROUND)
        self.assertEqual(sq.Dimmer(w, inverted=True).background(), tokens.DIMMER_INVERTED_BACKGROUND)

    def test_content_is_centred_in_the_dimmer(self):
        w = host(self, 400, 300)
        dimmer = sq.Dimmer(w, inverted=True)
        loader = sq.Loader('hello', inverted=True)
        dimmer.set_content(loader)
        dimmer.show()
        loader.show()
        APP.processEvents()
        centre = loader.geometry().center()
        self.assertLessEqual(abs(centre.x() - 200), 2)
        self.assertLessEqual(abs(centre.y() - 150), 2)
        dimmer.remove()


if __name__ == '__main__':
    unittest.main()
