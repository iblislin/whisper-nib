# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Fomantic's custom scrollbar (site.variables, "Scroll Bars") for QScrollBar: 10 px, a square
rgba(0,0,0,.1) track, a rgba(0,0,0,.25) thumb with a 5 px radius, .15 while the window is
inactive, rgba(128,135,139,.8) under the mouse, and a 0.2 s fade between them.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_semantic_scrollbar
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

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QHoverEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollBar, QStyle, QStyleOptionSlider, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.stylesheet import build_stylesheet  # noqa: E402
from whisperwriter.ui.widgets.scrollbar import ScrollbarFade  # noqa: E402
from whisperwriter.ui.widgets.colour import qcolor  # noqa: E402
from wait_support import assert_within  # noqa: E402


def hover(bar, pos):
    event = QHoverEvent(QEvent.HoverMove, QPointF(pos), QPointF(bar.mapToGlobal(pos)), QPointF(pos))
    QApplication.sendEvent(bar, event)


def handle_center(bar):
    opt = QStyleOptionSlider()
    bar.initStyleOption(opt)
    rect = bar.style().subControlRect(QStyle.CC_ScrollBar, opt, QStyle.SC_ScrollBarSlider, bar)
    return rect.center()


class Stylesheet(unittest.TestCase):
    def test_fomantic_scrollbar_values(self):
        sheet = build_stylesheet(17)
        self.assertIn('QScrollBar:vertical', sheet)
        self.assertIn('QScrollBar:horizontal', sheet)
        self.assertIn(f'width: {tokens.SCROLLBAR_WIDTH_PX}px', sheet)
        self.assertIn(f'height: {tokens.SCROLLBAR_WIDTH_PX}px', sheet)
        self.assertIn(f'background: {tokens.SCROLLBAR_TRACK}', sheet)
        self.assertIn(f'background: {tokens.SCROLLBAR_THUMB}', sheet)
        self.assertIn(f'border-radius: {tokens.SCROLLBAR_THUMB_RADIUS_PX}px', sheet)
        self.assertEqual(tokens.SCROLLBAR_WIDTH_PX, 10)
        self.assertEqual(tokens.SCROLLBAR_TRACK, 'rgba(0, 0, 0, 0.1)')
        self.assertEqual(tokens.SCROLLBAR_THUMB, 'rgba(0, 0, 0, 0.25)')
        self.assertEqual(tokens.SCROLLBAR_THUMB_INACTIVE, 'rgba(0, 0, 0, 0.15)')
        self.assertEqual(tokens.SCROLLBAR_THUMB_HOVER, 'rgba(128, 135, 139, 0.8)')
        self.assertEqual(tokens.SCROLLBAR_THUMB_RADIUS_PX, 5)
        self.assertEqual(tokens.SCROLLBAR_FADE_MS, 200)


class Rendered(unittest.TestCase):
    def setUp(self):
        sheet = APP.styleSheet()
        self.addCleanup(lambda: set_style_sheet(APP, sheet))
        set_style_sheet(APP, build_stylesheet(17))
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        layout = QVBoxLayout(self.host)
        self.bar = QScrollBar(Qt.Vertical)
        self.bar.setRange(0, 100)
        self.bar.setPageStep(50)
        layout.addWidget(self.bar)
        self.host.resize(60, 240)
        self.host.show()
        APP.processEvents()

    def test_ten_pixels_wide_and_no_arrow_buttons(self):
        self.assertEqual(self.bar.width(), tokens.SCROLLBAR_WIDTH_PX)
        opt = QStyleOptionSlider()
        self.bar.initStyleOption(opt)
        for control in (QStyle.SC_ScrollBarAddLine, QStyle.SC_ScrollBarSubLine):
            rect = self.bar.style().subControlRect(QStyle.CC_ScrollBar, opt, control, self.bar)
            self.assertLessEqual(rect.height(), 0, control)

    def test_thumb_is_darker_than_the_track(self):
        image = self.bar.grab().toImage()
        thumb = image.pixelColor(handle_center(self.bar))
        track = image.pixelColor(QPoint(5, self.bar.height() - 3))
        self.assertGreater(thumb.alpha(), track.alpha())


class Fade(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        layout = QVBoxLayout(self.host)
        self.bar = QScrollBar(Qt.Vertical)
        self.bar.setRange(0, 100)
        self.bar.setPageStep(50)
        layout.addWidget(self.bar)
        self.host.resize(60, 240)
        self.fade = ScrollbarFade.install(self.bar)
        self.host.show()
        APP.processEvents()

    def wait_for_fade(self):
        """Until the fade has finished, rather than a fixed FADE_MS + 80 ms: on a loaded machine
        the animation's timer can start late (#66: a parallel full run once saw the thumb still
        at its start colour after 280 ms)."""
        QTest.qWait(tokens.SCROLLBAR_FADE_MS)
        assert_within(self, lambda: not self.fade.is_animating(), 'the scrollbar fade to finish')

    def test_hovering_the_thumb_fades_to_the_hover_colour(self):
        self.assertEqual(self.fade.animation.duration(), tokens.SCROLLBAR_FADE_MS)
        hover(self.bar, handle_center(self.bar))
        self.assertTrue(self.fade.is_animating())
        self.wait_for_fade()
        self.assertEqual(self.fade.current().rgba(), qcolor(tokens.SCROLLBAR_THUMB_HOVER).rgba())
        self.assertIn('::handle', self.bar.styleSheet())

    def test_leaving_returns_to_the_app_stylesheet(self):
        hover(self.bar, handle_center(self.bar))
        self.wait_for_fade()
        QApplication.sendEvent(self.bar, QEvent(QEvent.Leave))
        self.wait_for_fade()
        self.assertEqual(self.bar.styleSheet(), '')
        self.assertEqual(self.fade.current().rgba(), qcolor(tokens.SCROLLBAR_THUMB).rgba())

    def test_hovering_the_track_is_not_hovering_the_thumb(self):
        hover(self.bar, QPoint(5, self.bar.height() - 3))
        self.assertFalse(self.fade.is_animating())

    def test_inactive_window_uses_the_inactive_thumb(self):
        self.fade.set_window_active(False)
        self.wait_for_fade()
        self.assertEqual(self.fade.current().rgba(), qcolor(tokens.SCROLLBAR_THUMB_INACTIVE).rgba())
        self.fade.set_window_active(True)
        self.wait_for_fade()
        self.assertEqual(self.bar.styleSheet(), '')


class QtOwnedScrollBar(unittest.TestCase):
    """#54: a scroll bar Qt created (a QScrollArea's) gets its fade from the application's
    Polish filter (`install_theme_helpers`), through a Python wrapper nobody keeps. Once it was
    collected, the fade's own wrapper went with it and Qt's next event reached a fresh
    ScrollbarFade wrapper whose __init__ never ran: `'ScrollbarFade' object has no attribute
    'bar'` at scrollbar.py:88/91 on every hover."""

    def setUp(self):
        import gc
        from PySide6.QtWidgets import QLabel, QScrollArea
        from whisperwriter.ui.widgets.theme_helpers import install_theme_helpers, remove_theme_helpers
        self.gc = gc
        install_theme_helpers(APP)
        self.addCleanup(remove_theme_helpers, APP)
        self.area = QScrollArea()
        self.addCleanup(self.area.deleteLater)
        self.area.setWidget(QLabel('line\n' * 200))
        self.area.resize(200, 100)
        self.area.show()                     # Polish: the helpers install the fade
        APP.processEvents()

    def collect(self):
        self.gc.collect()
        APP.processEvents()

    def test_the_fade_survives_its_bars_wrapper_being_collected(self):
        self.collect()
        bar = self.area.verticalScrollBar()
        fade = ScrollbarFade.of(bar)
        self.assertIsNotNone(fade)
        self.assertEqual(len(bar.findChildren(ScrollbarFade)), 1)
        self.assertIs(fade.bar, bar)

    def test_hover_and_leave_after_collection_raise_nothing(self):
        self.collect()
        bar = self.area.verticalScrollBar()
        errors = []
        previous = sys.excepthook
        sys.excepthook = lambda *info: errors.append(info)
        try:
            hover(bar, handle_center(bar))
            QApplication.sendEvent(bar, QEvent(QEvent.Leave))
        finally:
            sys.excepthook = previous
        self.assertEqual(errors, [])

    def test_installing_again_after_collection_keeps_one_fade(self):
        self.collect()
        bar = self.area.verticalScrollBar()
        self.assertIs(ScrollbarFade.install(bar), ScrollbarFade.of(bar))
        self.assertEqual(len(bar.findChildren(ScrollbarFade)), 1)

    def test_a_destroyed_bar_leaves_no_entry_behind(self):
        from whisperwriter.ui.widgets import scrollbar
        bar = QScrollBar(Qt.Vertical)
        fade = ScrollbarFade.install(bar)
        key = id(fade)
        self.assertIs(scrollbar._fades.get(key), fade)
        del fade
        bar.deleteLater()
        del bar
        def gone():
            APP.sendPostedEvents(None, QEvent.DeferredDelete)
            self.collect()
            return key not in scrollbar._fades

        assert_within(self, gone, 'the destroyed bar to drop its fade entry')
        self.assertNotIn(key, scrollbar._fades)


if __name__ == '__main__':
    unittest.main()
