# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The repaint counter of the 診斷 page (#331: src/whisperwriter/event_counter.py and
ui/event_counter_block.py).

- off: no event filter on the application and no timer, before the start and after every kind of
  stop (the button, the window closed, the program's end);
- on: paints, layouts, resizes and polishes of each widget, the longest pause, and nothing that the
  counter's own controls cause;
- never a text, a title or a tooltip;
- the page has it in developer mode only.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_event_counter
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
import weakref
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import event_counter, i18n  # noqa: E402
from whisperwriter.ui import app_window, event_counter_block  # noqa: E402
from test_theme import themed  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402
from wait_support import assert_within  # noqa: E402

SECRETS = ('SECRET TEXT', 'SECRET TIP', 'SECRET TITLE')
PAINT, LAYOUT, RESIZE, POLISH, MOVE = 1, 2, 3, 4, 5     # columns of a row


class Base(unittest.TestCase):
    """A window with the block and one label beside it. The application's event filters are
    recorded, so that "none is installed" is a fact and not a guess."""

    def setUp(self):
        self.filters = []
        install, remove = APP.installEventFilter, APP.removeEventFilter
        for name, record in (('installEventFilter', lambda f: (self.filters.append(f), install(f))),
                             ('removeEventFilter', lambda f: (self.filters.remove(f), remove(f)))):
            patch = mock.patch.object(APP, name, record)
            patch.start()
            self.addCleanup(patch.stop)
        self.window = QWidget()
        self.window.setObjectName('main')
        self.window.setWindowTitle(SECRETS[2])
        layout = QVBoxLayout(self.window)
        self.label = QLabel(SECRETS[0])
        self.label.setObjectName('plain')
        self.label.setToolTip(SECRETS[1])
        layout.addWidget(self.label)
        self.block = event_counter_block.EventCounterBlock()
        layout.addWidget(self.block)
        self.counter = self.block.counter
        self.window.resize(700, 500)
        self.window.show()
        self.addCleanup(lambda: APP.sendPostedEvents(None, QEvent.Type.DeferredDelete))
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.counter.stop)
        self.settle()

    def settle(self):
        """Every event that is already posted, and those that they post."""
        for _ in range(20):
            APP.processEvents()

    def row(self, name):
        rows = {row[0]: row for row in self.counter.result.rows}
        return rows.get(name, (name, 0, 0, 0, 0, 0))

    def assert_off(self):
        self.assertFalse(self.counter.active)
        self.assertEqual(self.filters, [])
        self.assertEqual([t for t in self.block.findChildren(QTimer) if t.isActive()], [])


class OffCostsNothing(Base):
    def test_nothing_is_installed_before_the_start(self):
        self.assert_off()

    def test_on_there_is_one_filter_and_the_stop_button_takes_it_away(self):
        self.block.start_button.click()
        self.assertEqual(self.filters, [self.counter])      # the control of assert_off
        self.assertTrue([t for t in self.block.findChildren(QTimer) if t.isActive()])
        self.block.stop_button.click()
        self.assert_off()

    def test_closing_the_window_stops_it(self):
        self.block.start_button.click()
        self.window.close()
        self.assert_off()
        self.assertIsNotNone(self.counter.result)

    def test_leaving_the_page_does_not_stop_it(self):
        self.block.start_button.click()
        self.block.hide()
        self.settle()
        self.assertTrue(self.counter.active)

    def test_the_end_of_the_program_stops_it(self):
        self.block.start_button.click()
        APP.aboutToQuit.emit()
        self.assert_off()


class Counts(Base):
    def test_what_a_widget_did(self):
        self.block.start_button.click()
        for _ in range(3):
            self.label.repaint()
        self.label.setText('a much longer text, SECRET TEXT as well')
        self.label.setStyleSheet('color: red')
        self.settle()
        self.window.resize(720, 520)
        self.settle()
        self.label.move(self.label.x() + 5, self.label.y())
        self.block.stop_button.click()
        row = self.row('QLabel#plain')
        self.assertGreaterEqual(row[MOVE], 1)
        self.assertGreaterEqual(row[PAINT], 3)
        self.assertGreaterEqual(row[RESIZE], 1)
        self.assertGreaterEqual(row[POLISH], 1)
        self.assertGreaterEqual(self.row('QWidget#main')[LAYOUT], 1)

    def test_the_most_events_come_first(self):
        result = event_counter.Result(1, 0, {'few': [1, 0, 0, 0, 0], 'many': [2, 3, 0, 0, 0],
                                             'also few': [0, 0, 1, 0, 0]})
        self.assertEqual([row[0] for row in result.rows], ['many', 'also few', 'few'])

    def test_it_does_not_count_itself(self):
        """Its own buttons and texts change at the start and are drawn again meanwhile; the window
        behind them is drawn too, because they are transparent."""
        self.block.start_button.click()
        self.settle()
        self.block.stop_button.update()
        self.block.state_label.update()
        self.settle()
        self.block.stop_button.click()
        self.assertEqual(self.counter.result.rows, [])
        self.assertTrue(self.block.table.isHidden())

    def test_no_text_no_title_no_tooltip(self):
        self.block.start_button.click()
        self.label.setText(SECRETS[0] + ' longer')
        self.window.setWindowTitle(SECRETS[2] + ' longer')
        self.window.repaint()
        self.settle()
        self.block.stop_button.click()
        text = event_counter_block.as_text(self.counter.result)
        self.assertIn('QLabel#plain', text)
        self.assertNotIn('SECRET', text)

    def test_the_longest_pause(self):
        now = [10.0]
        counter = event_counter.EventCounter(self.block, clock=lambda: now[0])
        self.addCleanup(counter.deleteLater)
        counter.start()
        for step in (0.016, 0.35, 0.02):
            now[0] += step
            counter._beat()
        now[0] += 0.1
        counter.stop()
        self.assertAlmostEqual(counter.result.longest_pause_ms, 350, places=3)
        self.assertAlmostEqual(counter.result.seconds, 0.486, places=6)

    def test_the_timer_beats(self):
        beats = []
        beat = self.counter._beat
        self.counter._timer.timeout.connect(lambda: beats.append(beat))
        self.block.start_button.click()
        assert_within(self, lambda: len(beats) > 2, 'the heartbeat')


class OurBox(QWidget):
    pass


class WhereAWidgetIs(Base):
    def test_a_widget_without_a_name_says_what_it_is_in(self):
        named = QWidget(self.window)
        named.setObjectName('model_list')
        box = OurBox(named)
        inner = QWidget(box)
        inner.setObjectName('qt_scrollarea_viewport')       # Qt's name, not ours
        self.assertEqual(event_counter.place(named), 'QWidget#model_list')
        self.assertEqual(event_counter.place(QLabel(inner)), 'QLabel in QWidget#model_list')
        self.assertEqual(event_counter.place(inner),
                         'QWidget#qt_scrollarea_viewport in QWidget#model_list')

    def test_without_any_name_the_nearest_class_of_ours(self):
        outer = OurBox()
        self.addCleanup(outer.deleteLater)
        between = QWidget(outer)
        self.assertEqual(event_counter.place(QLabel(between)), 'QLabel in OurBox')
        self.assertEqual(event_counter.place(outer), 'OurBox')

    def test_two_widgets_in_the_same_place_are_one_row(self):
        labels = [QLabel('a', self.window), QLabel('b', self.window)]
        labels[1].move(0, 200)          # apart: a widget over another one has both painted
        for label in labels:
            label.show()
        self.settle()
        self.block.start_button.click()
        for label in labels:
            label.repaint()
        self.block.stop_button.click()
        self.assertEqual(self.row('QLabel in QWidget#main')[PAINT], 2)

    def test_a_deleted_widget_does_not_stay_alive(self):
        self.block.start_button.click()
        label = QLabel('a', self.window)
        label.show()
        label.repaint()
        self.assertIn(label, self.counter._places)          # the control
        gone = weakref.ref(label)
        label.deleteLater()
        del label
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(gone())
        self.block.stop_button.click()
        self.assertEqual(len(self.counter._places), 0)
        self.assertGreaterEqual(self.row('QLabel in QWidget#main')[PAINT], 1)


class Shown(Base):
    def fill(self, count):
        self.counter._counts = {f'Widget{i}': [i + 1, 0, 0, 0, 0] for i in range(count)}

    def test_the_table_and_the_copy(self):
        self.block.start_button.click()
        self.assertFalse(self.block.start_button.isEnabled())
        self.fill(event_counter_block.SHOWN_ROWS + 5)
        self.block.stop_button.click()
        self.assertTrue(self.block.start_button.isEnabled())
        self.assertEqual(self.block.table.row_count(), event_counter_block.SHOWN_ROWS)
        self.assertEqual(self.block.table.cell(0, 0), 'Widget24')
        self.assertIn('5', self.block.more_label.text())
        self.block.copy_button.click()
        copied = QGuiApplication.clipboard().text()
        self.assertEqual(copied, event_counter_block.as_text(self.counter.result))
        self.assertIn('Widget0\t1\t0\t0\t0\t0', copied)        # a row the page does not show

    def test_a_second_measurement_starts_from_zero(self):
        self.block.start_button.click()
        self.fill(3)
        self.block.stop_button.click()
        self.block.start_button.click()
        self.block.stop_button.click()
        self.assertEqual([r for r in self.counter.result.rows if r[0].startswith('Widget')], [])


class OnThePage(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        themed(self)

    def page(self, dev_mode):
        page = app_window.DiagnosticsPage(dev_mode=dev_mode,
                                          cursor_tracer=mock.MagicMock(active=False))
        self.addCleanup(lambda: APP.sendPostedEvents(None, QEvent.Type.DeferredDelete))
        self.addCleanup(page.deleteLater)
        return page

    def test_only_in_developer_mode(self):
        self.assertIsNone(self.page(False).event_counter)
        self.assertEqual(self.page(False).findChildren(event_counter_block.EventCounterBlock), [])
        self.assertIsInstance(self.page(True).event_counter, event_counter_block.EventCounterBlock)

    def test_the_words_in_chinese(self):
        i18n.install('zh_TW', APP, [os.path.join(REPO, 'translations')])
        self.addCleanup(i18n.uninstall, APP)
        self.assertEqual([event_counter_block.tr(t) for t in event_counter_block.HEADERS],
                         ['元件', '重繪', '排版', '改變大小', '套用樣式', '移動'])


if __name__ == '__main__':
    unittest.main()
