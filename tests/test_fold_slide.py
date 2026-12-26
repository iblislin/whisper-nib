# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#328: a table's group opens and closes with one layout of the page, and pictures of the page slide
(ui/widgets/fold_slide.py).

`WhatItShows` compares pixels, at a scale of 100, 125 and 150 %, in a child process each
(tests/fixtures/fold_slide_probe.py). The other classes step the slide by hand (work_counter.FrameClock)
and ask what ends it, what turns it round, and what it costs.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_fold_slide
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fold_page import FoldPage, difference  # noqa: E402
from subpixel_text import environment  # noqa: E402
from whisperwriter.ui import motion  # noqa: E402
from whisperwriter.ui.widgets import fold_slide  # noqa: E402
from whisperwriter.ui.widgets import table as our_table  # noqa: E402
from wait_support import assert_within  # noqa: E402
from work_counter import FrameClock, WorkCounter  # noqa: E402

PROBE = os.path.join(REPO, 'tests', 'fixtures', 'fold_slide_probe.py')


class WhatItShows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found = {}
        for scale in ('1', '1.25', '1.5'):
            cls.found.update(cls.probe(scale, coloured=False))

    @staticmethod
    def probe(scale, coloured):
        with tempfile.TemporaryDirectory() as folder:
            run = subprocess.run([sys.executable, PROBE], capture_output=True, text=True, timeout=240,
                                 env=environment(folder, coloured, QT_SCALE_FACTOR=scale))
        lines = [line for line in run.stdout.splitlines() if line.startswith('{')]
        if run.returncode or not lines:
            raise AssertionError(f'the probe failed at {scale}:\n{run.stderr[-4000:]}')
        return {f'{case}, {name}, scale {scale}': slide
                for case, slides in json.loads(lines[-1]).items() for name, slide in slides.items()}

    @unittest.skipUnless(sys.platform.startswith('linux'), 'fontconfig decides this only on Linux')
    def test_it_begins_and_ends_with_the_page_when_text_has_coloured_edges(self):
        found = self.probe('1.5', True)
        for which, slide in found.items():
            self.assertGreater(slide['coloured'], self.found[which]['coloured'] + 1000,
                               'control: the text has coloured edges')
        self.assert_begins_and_ends_with_the_page(found)

    def test_it_begins_and_ends_with_the_page_itself(self):
        self.assert_begins_and_ends_with_the_page(self.found)

    def assert_begins_and_ends_with_the_page(self, found):
        for which, slide in found.items():
            with self.subTest(which):
                self.assertEqual(slide['phase'], 'open' if ', open' in which else 'closed')
                self.assertGreater(slide['apart'], slide['width'], 'control: the two pages differ')
                # with 125 and 150 % the rows can be half a pixel higher than what is below them has
                # moved: the lines of pixels at the lower edges of the frame and of the next field
                line = 0 if which.endswith('scale 1') else 2 * slide['width']
                self.assertLessEqual(slide['start'], line)
                self.assertLessEqual(slide['end'], line)

    def test_each_frame_is_that_of_the_slide_it_replaces(self):
        for which, slide in self.found.items():
            with self.subTest(which):
                self.assertGreaterEqual(len(slide['unlike']), 20)
                # a frame can round a pixel differently: the edges of what moves, some text
                self.assertLess(max(slide['unlike']), 0.012 * slide['width'] * slide['height'])
                self.assertLess(sorted(slide['unlike'])[len(slide['unlike']) // 2],
                                2 * slide['width'])

    def test_the_scroll_bar_follows_the_height_that_is_shown(self):
        for which, slide in self.found.items():
            with self.subTest(which):
                # (the page of the slide it replaces has its first height only a frame later)
                self.assertLessEqual(max(slide['bar'][1:]), 2)

    def test_a_page_near_its_end_was_scrolled_back(self):
        """The control for the case 'near the end'."""
        for scale in ('1', '1.25', '1.5'):
            self.assertGreater(self.found[f'near the end, close, scale {scale}']['scrolled_back'], 50)


class Sliding(unittest.TestCase):
    """A page whose animations are stepped by hand."""

    def setUp(self):
        clock = FrameClock(APP)
        clock.__enter__()
        self.addCleanup(clock.__exit__)
        self.clock = clock
        patch = mock.patch.object(motion, 'motion_reduced', lambda: False)
        patch.start()
        self.addCleanup(patch.stop)

    def page(self, **arguments):
        page = FoldPage(**arguments)

        def tear_down():
            page.window.hide()
            page.window.deleteLater()
            self.clock.settle()
        self.addCleanup(tear_down)
        self.clock.settle()
        return page

    def halfway(self, page, frames=11):
        page.toggle()
        for _ in range(frames):
            self.clock.frame()
        self.assertIn(page.phase, ('opening', 'closing'), 'control: it slides')
        self.assertIsNotNone(page.table.slide())

    def assert_ended(self, page, phase='open'):
        self.assertIsNone(page.table.slide())
        self.assertEqual(page.phase, phase)
        self.assertEqual([slide for slide in page.area.viewport().findChildren(fold_slide.FoldSlide)
                          if slide.isVisible()], [])
        # the page is the one that the group would have given at once
        shown, values = page.grab(), (page.bar.value(), page.bar.maximum())
        page.table.close_group(page.row, animate=False)
        page.table.open_group(page.row, animate=False)
        if phase == 'closed':
            page.table.close_group(page.row, animate=False)
        self.clock.settle(6)
        page.bar.setValue(values[0])
        self.assertEqual((page.bar.value(), page.bar.maximum()), values)
        self.assertEqual(difference(shown, page.grab()), 0)


class OneLayout(Sliding):
    def test_no_frame_lays_anything_out(self):
        page = self.page()
        for phase in ('open', 'closed'):
            page.toggle()
            slide = page.table.slide()
            with WorkCounter(APP, {'tables': [(our_table.fomantic_table, 'layout')],
                                   'steps': [(fold_slide.FoldSlide, 'paintEvent')]}) as work:
                while page.table.slide() is slide:
                    before = page.table.slide()
                    self.clock.frame()
                    if page.table.slide() is before:
                        frames = work.totals()
            self.assertEqual(page.phase, phase)
            self.assertGreaterEqual(frames['steps'], 20, 'control: a frame each time')
            self.assertEqual({kind: frames.get(kind, 0) for kind in ('resizes', 'tables')},
                             {'resizes': 0, 'tables': 0})
            # Qt tells the viewport that it got a child, once; it has no layout
            self.assertLessEqual(frames.get('layouts', 0), 1)
            # nothing of the page is painted again: only the slide, the scroll bar and what is under it
            often = {name for (kind, name), n in work.counts.items() if kind == 'paints' and n >= 10}
            self.assertIn('FoldSlide', often)
            self.assertEqual(often & {'Table', 'QWidget', 'QPushButton', 'QLabel', 'QLineEdit'}, set())

    def test_pointing_at_the_title_pays_for_the_first_picture(self):
        page = self.page()
        with mock.patch.object(our_table, 'prepare') as prepare:
            QTest.mouseMove(page.table, QPoint(10, 10))
            self.clock.settle()
            prepare.assert_not_called()
            for _ in range(2):
                QTest.mouseMove(page.table, page.title())
                QTest.mouseMove(page.table, page.title() + QPoint(5, 0))
                self.clock.settle()
            prepare.assert_called_once_with(page.area)
            page.window.resize(520, 420)
            self.clock.settle()
            QTest.mouseMove(page.table, page.title())
            self.clock.settle()
            self.assertEqual(prepare.call_count, 2, 'once for each size of the window')


class WhatEndsIt(Sliding):
    def test_the_wheel(self):
        page = self.page()
        self.halfway(page)
        spot = QPointF(50, 50)
        view = page.area.viewport()
        at = page.bar.value()
        QApplication.sendEvent(view, QWheelEvent(
            spot, view.mapToGlobal(spot), QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
            Qt.NoScrollPhase, False))
        self.assertGreater(page.bar.value(), at, 'and the page scrolls')
        self.assert_ended(page)

    def test_a_key_but_not_a_modifier(self):
        page = self.page()
        self.halfway(page)
        QTest.keyPress(page.edit, Qt.Key_Shift)
        self.assertEqual(page.phase, 'opening')
        QTest.keyClick(page.edit, Qt.Key_X)
        self.assert_ended(page)
        self.assertIn('x', page.edit.text().lower())

    def test_another_tab(self):
        page = self.page()
        self.halfway(page)
        page.window.setCurrentIndex(1)
        self.assertIsNone(page.table.slide())
        page.window.setCurrentIndex(0)
        self.clock.settle()
        self.assert_ended(page)

    def test_another_size_of_the_window(self):
        page = self.page()
        self.halfway(page)
        page.window.resize(640, 480)
        self.clock.settle()
        self.assert_ended(page)

    def test_the_scroll_bar(self):
        page = self.page()
        self.halfway(page)
        page.bar.setValue(30)
        self.assert_ended(page)
        self.assertEqual(page.bar.value(), 30)

    def test_new_rows(self):
        page = self.page()
        self.halfway(page)
        page.table.set_rows([('one', 'row')])
        self.assertIsNone(page.table.slide())

    def test_a_table_that_gets_another_height(self):
        page = self.page()
        self.halfway(page)
        page.table.set_row_hidden(0, True)
        self.clock.settle()
        self.assertIsNone(page.table.slide())
        self.assertEqual(page.phase, 'open')

    def test_a_press_below_the_title_which_hits_nothing(self):
        page = self.page(rows=3)
        button = next(b for b in page.area.widget().findChildren(type(page.table.cell_widget(3, 1)))
                      if b.text().startswith('Button 1 '))
        self.halfway(page)
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertEqual(page.clicked, 0, 'the pictures showed something else there')
        self.assert_ended(page)
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertEqual(page.clicked, 1, 'control: the button does work')

    def test_a_double_click_below_the_title_which_hits_nothing(self):
        page = self.page(rows=3)
        button = next(b for b in page.area.widget().findChildren(type(page.table.cell_widget(3, 1)))
                      if b.text().startswith('Button 1 '))

        def click(kind):
            spot = QPointF(button.rect().center())
            for one, held in ((kind, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
                QApplication.sendEvent(button, QMouseEvent(
                    one, spot, button.mapToGlobal(spot), Qt.LeftButton, held, Qt.NoModifier))
        self.halfway(page)
        click(QEvent.MouseButtonPress)
        click(QEvent.MouseButtonDblClick)
        self.assertEqual(page.clicked, 0, 'the second half belongs to the first')
        self.assert_ended(page)
        click(QEvent.MouseButtonPress)
        self.assertEqual(page.clicked, 1, 'a new click')
        click(QEvent.MouseButtonDblClick)
        self.assertEqual(page.clicked, 2, 'control: a double click presses the button twice')

    def test_the_slide_goes_when_no_second_click_comes(self):
        page = self.page(rows=3)
        self.halfway(page)
        QTest.mouseClick(page.edit, Qt.LeftButton)
        self.assertIsNone(page.table.slide())
        assert_within(self, lambda: not page.area.viewport().findChildren(fold_slide.FoldSlide),
                      'the slide to be deleted')

    def test_the_page_dies(self):
        page = FoldPage()
        self.clock.settle()
        self.halfway(page)
        page.window.deleteLater()
        QApplication.sendPostedEvents(None, 0)
        for _ in range(30):
            self.clock.frame()


class ThePageChangesMeanwhile(Sliding):
    """A line that comes to the page or goes while a group slides: the count of the tokens comes from a
    worker, and on a slow computer it ended the slide after its first frame."""

    def with_a_line(self, on_top, shown, **arguments):
        page = self.page(**arguments)
        line = QLabel('a line of its own')
        line.setVisible(shown)
        page.area.widget().layout().insertWidget(0 if on_top else -1, line)
        self.clock.settle(6)
        return page, line

    def test_below_the_table_it_slides_on(self):
        for comes in (True, False):
            for closes in (False, True):
                for scrolled in (0, 10 ** 6):
                    with self.subTest(comes=comes, closes=closes, scrolled=scrolled):
                        # (scrolled to its end the title has to be in sight still)
                        size = {'rows': 3, 'above': 8, 'below': 3} if scrolled else {}
                        page, line = self.with_a_line(False, not comes, **size)
                        if closes:
                            page.table.open_group(page.row, animate=False)
                            self.clock.settle()
                        page.bar.setValue(scrolled)
                        height = page.area.widget().height()
                        self.halfway(page)
                        shown = page.table.slide()._part
                        line.setVisible(comes)
                        self.clock.settle()
                        self.assertNotEqual(page.area.widget().height(), height, 'control')
                        self.clock.frame()
                        self.assertIsNotNone(page.table.slide(), 'it slides on')
                        self.assertNotEqual(page.table.slide()._part, shown)
                        self.clock.run()
                        self.assert_ended(page, 'closed' if closes else 'open')

    def test_above_the_table_it_ends(self):
        page, line = self.with_a_line(True, False)
        self.halfway(page)
        line.show()
        self.clock.settle()
        self.clock.frame()
        self.assert_ended(page)


class TheOtherWay(Sliding):
    def assert_turns(self, again, start='closed'):
        page = self.page()
        if start == 'open':
            page.table.open_group(page.row, animate=False)
            self.clock.settle()
        self.halfway(page, 9)
        slide, before = page.table.slide(), page.grab()
        part = slide._part
        self.assertTrue(0.05 < part < 0.95, part)
        again(page)
        self.assertIs(page.table.slide(), slide)
        self.assertEqual(page.phase, 'closing' if start == 'closed' else 'opening')
        self.assertAlmostEqual(slide._part, part)
        self.assertLess(difference(before, page.grab()), 400, 'it goes on from where it was')
        frames = self.clock.run()
        self.assertLess(frames, 21, 'a shorter way takes a shorter time')
        self.assert_ended(page, start)

    def test_a_second_click_on_the_title(self):
        for start in ('closed', 'open'):
            with self.subTest(start):
                self.assert_turns(lambda page: QTest.mouseClick(page.table, Qt.LeftButton,
                                                                pos=page.title()), start)

    def test_enter_on_the_title(self):
        def enter(page):
            page.window.activateWindow()
            page.table.setFocus(Qt.TabFocusReason)
            self.assertEqual(page.table.focused_group(), page.row, 'control: the title has the focus')
            QTest.keyClick(page.table, Qt.Key_Return)
        self.assert_turns(enter)


class WithoutPictures(Sliding):
    def test_less_motion(self):
        page = self.page()
        with mock.patch.object(motion, 'motion_reduced', lambda: True):
            page.toggle()
        self.assert_ended(page)

    def test_a_title_out_of_sight(self):
        page = self.page()
        page.bar.setValue(page.bar.maximum())
        page.toggle()
        self.assert_ended(page)

    def test_the_scroll_bar_comes_and_goes_with_the_group(self):
        page = self.page(rows=8, below=1, size=(500, 420))
        self.assertEqual(page.bar.maximum(), 0, 'control: the closed page needs none')
        width, policy = page.area.viewport().width(), page.area.verticalScrollBarPolicy()
        for phase in ('open', 'closed'):
            page.toggle()
            self.assertIsNotNone(page.table.slide())
            narrow = page.area.viewport().width()
            self.assertLess(narrow, width)
            for _ in range(10):
                self.clock.frame()
                self.assertEqual(page.area.viewport().width(), narrow, 'one width all the way')
            self.clock.run()
            self.assertEqual(page.area.verticalScrollBarPolicy(), policy)
            self.assertEqual(page.area.viewport().width(), narrow if phase == 'open' else width)
            self.assert_ended(page, phase)

    def test_a_table_outside_of_a_scroll_area_keeps_fomantic_qts_slide(self):
        table = our_table.Table(('Name', 'State'))
        table.set_rows([our_table.group('Older', collapsible=True), ('one', '1'), ('two', '2')])
        table.grow_with_page()
        table.show()
        self.addCleanup(table.deleteLater)
        table.toggle_group(0)
        self.assertIsNone(table.slide())
        self.assertEqual(table.group_phase(0), 'opening')
        self.clock.run()
        self.assertEqual(table.group_phase(0), 'open')


if __name__ == '__main__':
    unittest.main()
