# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The feedback widgets that sit on fomantic-qt (#16 F5, #202): the tiny share bar
(`ui/widgets/tiny_progress.py`), the dimmer of the reload overlay (`ui/widgets/dimmer.py`) and the
loader in it (`ui/widgets/loader.py`). Each takes fomantic-qt's public API only (0.9.0); the last
class pins that.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_widgets_feedback
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget  # noqa: E402
from shiboken6 import isValid  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import dimmer as fomantic_dimmer  # noqa: E402
from fomantic_qt import loader as fomantic_loader  # noqa: E402
from fomantic_qt import progress as fomantic_progress  # noqa: E402

from test_theme import themed  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.widgets.dimmer import Dimmer  # noqa: E402
from whisperwriter.ui.widgets.loader import Loader  # noqa: E402
from whisperwriter.ui.widgets.tiny_progress import TinyProgress  # noqa: E402

WIDGETS = os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'widgets')


def dispose(widget):
    """Hide and really delete now (see test_widgets_modal.dispose)."""
    if isValid(widget):
        widget.hide()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Base(unittest.TestCase):
    def setUp(self):
        themed(self)

    def host(self, width=400, height=300):
        w = QWidget()
        self.addCleanup(dispose, w)
        w.resize(width, height)
        w.show()
        APP.processEvents()
        return w


class TinyBar(Base):
    def bar(self, width=200):
        bar = TinyProgress()
        self.addCleanup(dispose, bar)
        bar.resize(width, bar.sizeHint().height())
        bar.show()
        return bar

    def test_it_is_fomantic_qts_tiny_progress_without_text_in_the_primary_colour(self):
        bar = self.bar()
        self.assertIsInstance(bar, fomantic_progress.Progress)
        self.assertEqual((bar.size_name, bar.show_percent, bar.color(), bar.active),
                         ('tiny', False, 'primary', False))
        self.assertTrue(bar.tiny)

    def test_the_height_is_half_an_em_of_the_tiny_font(self):
        """`.ui.tiny.progress .bar { height: .5em }` of 0.857rem at the app's em: 7 px at 17 px."""
        bar = self.bar()
        em = bar.fontInfo().pixelSize()
        self.assertEqual(bar.sizeHint().height(), round(0.5 * tokens.PROGRESS_TINY_FONT_EM * em))
        self.assertEqual(bar.bar_rect().height(), bar.sizeHint().height())

    def test_it_keeps_its_own_width_where_a_cell_hands_it_only_the_size_hint(self):
        bar = TinyProgress()
        self.addCleanup(dispose, bar)
        em = max(1, round(bar.fontInfo().pixelSize() * tokens.PROGRESS_TINY_FONT_EM))
        self.assertEqual(bar.sizeHint().width(), tokens.px(tokens.PROGRESS_TINY_WIDTH_EM, em))
        self.assertLessEqual(bar.minimumSizeHint().width(), bar.sizeHint().width())

    def test_it_grows_with_a_layout_that_gives_it_more(self):
        w = self.host(600, 100)
        column = QVBoxLayout(w)
        bar = TinyProgress()
        column.addWidget(bar)
        column.addStretch(1)
        w.show()
        APP.processEvents()
        self.assertGreater(bar.width(), bar.sizeHint().width())

    def test_the_bar_moves_with_the_width_transition(self):
        """What the program's own bar did not have: `.bar { transition: width .1s ease }`."""
        bar = self.bar(200)
        track = bar.track('width')
        self.assertEqual(track.value, 0)
        bar.set_percent(80)
        self.assertLess(track.value, 160)                   # not there yet: it is on its way
        assert_within(self, lambda: bar.bar_rect().width() == 160, 'the bar to reach 80 %')

    def test_a_small_share_has_no_minimum_width(self):
        """The `.bar:not(:empty)` minimum is for a bar with text; a tiny share stays small."""
        bar = self.bar(200)
        bar.set_percent(2)
        assert_within(self, lambda: bar.bar_rect().width() == 4, 'the bar to reach 2 %')
        bar.set_percent(0)
        assert_within(self, lambda: bar.bar_rect().width() == 0, 'the bar to be empty')

    def test_it_draws_no_text_in_the_bar(self):
        bar = self.bar(200)
        bar.set_percent(100)
        assert_within(self, lambda: bar.bar_rect().width() == 200, 'the bar to be full')
        image = bar.grab().toImage()
        y = bar.bar_rect().center().y()
        colours = {image.pixelColor(x, y).name() for x in range(6, bar.width() - 6)}
        self.assertEqual(len(colours), 1, 'text in the bar would break the solid colour')
        self.assertLess(QColor(colours.pop()).red(), 80)    # the primary blue, not the track

    def test_the_figure_is_the_tooltip_and_the_percent_is_kept(self):
        bar = self.bar()
        bar.set_percent(37)
        bar.setToolTip('37 %')
        self.assertEqual(bar.toolTip(), '37 %')
        self.assertEqual(bar.percent(), 37)
        self.assertEqual(bar.state(), 'default')


class DimmerWidget(Base):
    def test_an_inverted_dimmer_is_85_percent_white_and_the_default_black(self):
        w = self.host()
        inverted, plain = Dimmer(w, inverted=True), Dimmer(w)
        self.assertTrue(inverted.inverted())
        self.assertEqual(inverted.background().name(), '#ffffff')
        self.assertAlmostEqual(inverted.background().alphaF(), 0.85, places=2)
        self.assertEqual(plain.background().name(), '#000000')
        self.assertIsInstance(inverted, fomantic_dimmer.Dimmer)

    def test_it_fades_in_over_the_modules_500_ms_and_finish_jumps_to_the_end(self):
        w = self.host()
        dimmer = Dimmer(w, inverted=True)
        self.assertEqual(dimmer.phase(), 'hidden')
        dimmer.fade_in()
        self.assertEqual(dimmer.phase(), 'in')
        [animation] = dimmer.animations()
        self.assertEqual(animation.duration(), 500)
        dimmer.finish()
        self.assertEqual((dimmer.phase(), dimmer.opacity()), ('shown', 1.0))
        APP.processEvents()
        w.setAutoFillBackground(True)
        self.assertGreater(w.grab().toImage().pixelColor(5, 5).red(), 250)

    def test_it_covers_the_window_and_follows_its_size(self):
        w = self.host(400, 300)
        dimmer = Dimmer(w, inverted=True)
        self.assertEqual(dimmer.geometry(), w.rect())
        w.resize(600, 420)
        APP.processEvents()
        self.assertEqual(dimmer.geometry(), w.rect())

    def test_it_covers_a_region_beside_what_it_covers_and_follows_it(self):
        w = self.host(500, 300)
        region = QWidget(w)
        region.setGeometry(QRect(100, 10, 380, 250))
        region.show()
        dimmer = Dimmer(w, inverted=True, region=region)
        self.assertEqual(dimmer.geometry(), region.geometry())
        region.setGeometry(QRect(120, 20, 300, 200))
        APP.processEvents()
        self.assertEqual(dimmer.geometry(), region.geometry())

    def test_it_stays_above_a_widget_added_to_the_window_later(self):
        w = self.host()
        dimmer = Dimmer(w, inverted=True)
        dimmer.fade_in()
        late = QWidget(w)
        late.setGeometry(0, 0, 50, 50)
        late.show()
        APP.processEvents()
        self.assertIs(w.childAt(QPoint(10, 10)), dimmer)

    def test_it_takes_the_clicks_of_the_page_under_it(self):
        w = self.host()
        button = QPushButton('under', w)
        button.setGeometry(20, 20, 100, 30)
        button.show()
        clicks = []
        button.clicked.connect(lambda: clicks.append(1))
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertEqual(clicks, [1], 'control: the button works with no dimmer')
        dimmer = Dimmer(w, inverted=True)
        dimmer.fade_in()
        APP.processEvents()
        self.assertIs(w.childAt(button.geometry().center()), dimmer)
        QTest.mouseClick(dimmer, Qt.LeftButton, pos=button.geometry().center())
        self.assertEqual(clicks, [1])

    def test_the_content_is_centred(self):
        w = self.host(400, 300)
        dimmer = Dimmer(w, inverted=True)
        loader = Loader('hello', inverted=True)
        dimmer.set_content(loader)
        dimmer.fade_in()
        loader.show()
        APP.processEvents()
        centre = loader.geometry().center()
        self.assertLessEqual(abs(centre.x() - 200), 2)
        self.assertLessEqual(abs(centre.y() - 150), 2)

    def test_remove_takes_it_away_and_stops_following(self):
        w = self.host()
        dimmer = Dimmer(w, inverted=True)
        dimmer.fade_in()
        dimmer.remove()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(w.findChildren(Dimmer), [])
        w.resize(500, 400)          # nothing left to resize, and nothing fails
        APP.processEvents()


class LoaderWidget(Base):
    def loader(self, **kw):
        w = self.host()
        loader = Loader('正在重新載入引擎…', parent=w, **kw)
        return w, loader

    def test_the_ring_is_fomantic_qts_and_the_words_are_under_it(self):
        w, loader = self.loader(inverted=True)
        loader.show()
        APP.processEvents()
        self.assertIsInstance(loader.ring, fomantic_loader.Loader)
        self.assertEqual(loader.ring.context, 'inverted-dimmer')
        self.assertEqual(loader.text(), '正在重新載入引擎…')
        self.assertGreaterEqual(loader.label.geometry().top(), loader.ring.parentWidget().geometry().bottom())
        self.assertEqual(Loader('x', inverted=False).ring.context, 'dimmer')

    def test_the_text_can_change_and_has_several_lines(self):
        w, loader = self.loader()
        loader.set_text('第一行\n第二行\n第三行')
        self.assertEqual(loader.text(), '第一行\n第二行\n第三行')
        loader.show()
        APP.processEvents()
        self.assertGreaterEqual(loader.label.height(), 3 * loader.label.fontMetrics().height())

    def test_the_ring_is_fomantic_qts_size_and_centred_in_its_place(self):
        w, loader = self.loader()
        loader.show()
        APP.processEvents()
        holder = loader.ring.parentWidget()
        self.assertEqual(holder.size(), loader.ring.sizeHint())
        em = loader.ring.fontInfo().pixelSize()
        self.assertLessEqual(abs(holder.width() - 2.28571429 * em), 2)      # loader.css: 2.2857rem
        self.assertEqual(loader.ring.geometry().center().x() // 1, holder.rect().center().x() // 1)

    def test_the_ring_turns_only_while_shown(self):
        w, loader = self.loader()
        self.assertFalse(loader.is_running())
        loader.show()
        APP.processEvents()
        self.assertTrue(loader.is_running())
        [animation] = loader.ring.animations()
        self.assertEqual(animation.duration(), 600)
        self.assertEqual(animation.loopCount(), -1)
        before = loader.ring.turn()
        assert_within(self, lambda: loader.ring.turn() != before, 'the ring to turn')
        loader.hide()
        APP.processEvents()
        self.assertFalse(loader.is_running())
        loader.show()
        APP.processEvents()
        self.assertTrue(loader.is_running())

    def test_the_text_colour_follows_the_dimmer_it_is_in(self):
        w, loader = self.loader(inverted=True)
        dark = Loader('x', inverted=False, parent=w)
        self.assertEqual(loader.text_color(), tokens.LOADER_TEXT)
        self.assertEqual(dark.text_color(), tokens.LOADER_TEXT_ON_DARK)


class PublicApiOnly(unittest.TestCase):
    """The adapters read no private name of fomantic-qt: a release of the library may rename any."""
    OWN = ('self', 'cls')

    def private_names(self, source):
        tree = ast.parse(source)
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('fomantic_qt'):
                found += [(node.lineno, a.name) for a in node.names if a.name.startswith('_')]
                if any(part.startswith('_') for part in node.module.split('.')):
                    found.append((node.lineno, node.module))
            if isinstance(node, ast.Attribute) and node.attr.startswith('_') and not node.attr.startswith('__'):
                if not (isinstance(node.value, ast.Name) and node.value.id in self.OWN):
                    found.append((node.lineno, node.attr))
        return found

    def test_no_private_name_of_the_library_is_used(self):
        for name in ('tiny_progress.py', 'dimmer.py', 'loader.py'):
            with self.subTest(name):
                with open(os.path.join(WIDGETS, name), encoding='utf-8') as f:
                    source = f.read()
                self.assertGreater(len(source), 500, 'control: the file was read')
                self.assertEqual(self.private_names(source), [])

    def test_the_scan_finds_a_private_name_it_is_given(self):
        """Control: the scan reads a name that is there."""
        found = self.private_names('import fomantic_qt.dimmer as d\nx = d.Dimmer._anim\n'
                                   'from fomantic_qt._textflow import wrap\n')
        self.assertEqual(sorted(name for _line, name in found), ['_anim', 'fomantic_qt._textflow'])


if __name__ == '__main__':
    unittest.main()
