# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.activity_heatmap (#16): the dictation calendar of the 「狀態」 page -- 53 Monday-first week
columns, quartile levels, a metric button group, the tooltip, and a data read that happens on a
worker thread and only while the widget is visible.

Synthetic data only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_activity_heatmap
"""
import datetime
import os
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import patched_config  # noqa: E402
from ui import activity_heatmap as ah  # noqa: E402
from ui import theme  # noqa: E402

TODAY = datetime.date(2026, 12, 7)          # a Monday
DAY = datetime.date(2026, 11, 3)            # a Tuesday


def counters(words=0, utterances=0, tokens=0):
    return {'utterances': utterances, 'han_chars': words, 'latin_words': 0,
            'total_chars': words, 'whisper_tokens': tokens}


def dispose(widget):
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def pump(until, limit=300):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Grid(unittest.TestCase):
    def test_365_days_fill_53_monday_first_columns(self):
        for offset in range(7):                       # every weekday of "today"
            today = TODAY + datetime.timedelta(days=offset)
            cells = {}
            for n in range(ah.DAYS):
                day = today - datetime.timedelta(days=n)
                cell = ah.cell_of(day, today)
                self.assertIsNotNone(cell, day)
                cells[day] = cell
            self.assertEqual(len(set(cells.values())), ah.DAYS)
            self.assertEqual(max(c for c, _r in cells.values()), ah.WEEKS - 1)
            self.assertEqual(min(c for c, _r in cells.values()), 0)
            self.assertEqual(cells[today][0], ah.WEEKS - 1)

    def test_rows_are_weekdays_with_monday_on_top(self):
        for n in range(ah.DAYS):
            day = TODAY - datetime.timedelta(days=n)
            self.assertEqual(ah.cell_of(day, TODAY)[1], day.weekday())

    def test_a_day_outside_the_year_has_no_cell_and_a_cell_outside_has_no_day(self):
        self.assertIsNone(ah.cell_of(TODAY + datetime.timedelta(days=1), TODAY))
        self.assertIsNone(ah.cell_of(TODAY - datetime.timedelta(days=ah.DAYS), TODAY))
        for today in (TODAY, TODAY + datetime.timedelta(days=3)):
            valid = [(c, r) for c in range(ah.WEEKS) for r in range(ah.ROWS)
                     if ah.day_of(c, r, today) is not None]
            self.assertEqual(len(valid), ah.DAYS)
            for c, r in valid:
                self.assertEqual(ah.cell_of(ah.day_of(c, r, today), today), (c, r))

    def test_the_first_partial_month_is_named_and_a_month_starts_a_label(self):
        labels = ah.month_labels(TODAY)
        self.assertEqual(labels[0], (0, 12))              # 2025-12-08 .. : December, partial
        self.assertEqual([m for _c, m in labels][:4], [12, 1, 2, 3])
        self.assertEqual(len({c for c, _m in labels}), len(labels))

    def test_overlapping_month_labels_are_dropped_older_first(self):
        labels = [(0, 'Dec'), (1, 'Jan'), (5, 'Feb')]
        kept = ah.visible_labels(labels, [20, 20, 20], step=10, gap=4)
        self.assertEqual([t for _c, t in kept], ['Jan', 'Feb'])      # Dec would run into Jan

    def test_a_label_that_would_leave_the_grid_is_dropped(self):
        labels = [(52, 'Dec')]
        self.assertEqual(ah.visible_labels(labels, [30], step=10, gap=4), [])
        self.assertEqual(ah.visible_labels([(50, 'Dec')], [30], step=10, gap=4), [(50, 'Dec')])


class Levels(unittest.TestCase):
    def test_thresholds_are_the_quartiles_of_the_active_days(self):
        values = [0, 0, 0] + list(range(1, 101))
        self.assertEqual(ah.thresholds(values), (26, 51, 76))

    def test_levels_follow_the_thresholds(self):
        bounds = (10, 20, 30)
        self.assertEqual([ah.level_of(v, bounds) for v in (0, -1, 1, 9, 10, 19, 20, 29, 30, 99)],
                         [0, 0, 1, 1, 2, 2, 3, 3, 4, 4])

    def test_a_lone_active_day_is_the_darkest_not_the_palest(self):
        self.assertEqual(ah.level_of(5, ah.thresholds([0, 0, 5])), 4)

    def test_a_little_dictation_still_shows_a_difference(self):
        values = [0] * 300 + [2, 4, 6, 8] * 10
        bounds = ah.thresholds(values)
        self.assertEqual({ah.level_of(v, bounds) for v in (2, 4, 6, 8)}, {1, 2, 3, 4})

    def test_no_active_day_means_every_cell_is_level_zero(self):
        bounds = ah.thresholds([0] * 365)
        self.assertEqual({ah.level_of(0, bounds)}, {0})

    def test_the_metrics(self):
        row = {'utterances': 3, 'han_chars': 10, 'latin_words': 4, 'total_chars': 99,
               'whisper_tokens': 21}
        self.assertEqual(ah.metric_value(row, 'words'), 14)         # Han characters + Latin words
        self.assertEqual(ah.metric_value(row, 'utterances'), 3)
        self.assertEqual(ah.metric_value(row, 'tokens'), 21)
        self.assertEqual(ah.metric_value(None, 'words'), 0)
        with self.assertRaises(ValueError):
            ah.metric_value(row, 'bytes')

    def test_five_colours_from_grey_to_primary(self):
        colours = ah.level_colours()
        self.assertEqual(len(colours), 5)
        self.assertEqual(colours[0].name().upper(), theme.HEATMAP_EMPTY)
        self.assertEqual(colours[4].name().upper(), theme.PRIMARY)
        lightness = [c.lightness() for c in colours[1:]]
        self.assertEqual(lightness, sorted(lightness, reverse=True))     # darker with more


class Widget(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.heatmap = ah.ActivityHeatmap()
        self.addCleanup(dispose, self.heatmap)
        self.heatmap.grid.today = lambda: TODAY
        self.days = {
            DAY.isoformat(): counters(words=4677, utterances=167, tokens=5100),
            (DAY + datetime.timedelta(days=1)).isoformat(): counters(words=100, utterances=4, tokens=130),
            TODAY.isoformat(): counters(words=2000, utterances=60, tokens=2500),
        }
        self.heatmap.set_days(self.days, TODAY)

    def test_the_metric_buttons_switch_the_data(self):
        grid = self.heatmap.grid
        self.assertEqual(grid.value_on(DAY), 4677)
        self.heatmap.metric_buttons.set_value('utterances')
        self.assertEqual(self.heatmap.shown_metric(), 'utterances')
        self.assertEqual(grid.value_on(DAY), 167)
        self.heatmap.metric_buttons.set_value('tokens')
        self.assertEqual(grid.value_on(DAY), 5100)
        self.assertEqual([b.text() for b in self.heatmap.metric_buttons.buttons],
                         ['字數', '段數', 'token'])

    def test_the_summary_follows_the_metric(self):
        self.assertEqual(self.heatmap.summary_label.text(), '過去一年口述 3 天、共 6,777 字')
        self.heatmap.metric_buttons.set_value('utterances')
        self.assertEqual(self.heatmap.summary_label.text(), '過去一年口述 3 天、共 231 段')
        self.heatmap.metric_buttons.set_value('tokens')
        self.assertEqual(self.heatmap.summary_label.text(), '過去一年口述 3 天、共 7,730 token')

    def test_the_tooltip_of_a_known_day_names_date_weekday_and_the_numbers(self):
        column, row = ah.cell_of(DAY, TODAY)
        self.assertEqual(self.heatmap.grid.tooltip_for(column, row),
                         '2026-11-03（週二）\n4,677 字・167 段・5,100 token')

    def test_the_tooltip_of_a_quiet_day_and_of_a_cell_outside_the_year(self):
        quiet = ah.cell_of(DAY - datetime.timedelta(days=1), TODAY)
        self.assertEqual(self.heatmap.grid.tooltip_for(*quiet), '2026-11-02（週一）\n沒有口述')
        self.assertIsNone(self.heatmap.grid.tooltip_for(ah.WEEKS - 1, 3))     # after today

    def test_the_tooltip_event_shows_a_popup_for_a_cell_and_none_between_cells(self):
        self.heatmap.resize(800, 400)
        self.heatmap.show()
        APP.processEvents()
        grid = self.heatmap.grid
        geometry = grid.geometry_for(grid.width())
        centre = geometry.cell_rect(*ah.cell_of(DAY, TODAY)).center().toPoint()
        with mock.patch.object(ah.QToolTip, 'showText') as show, \
                mock.patch.object(ah.QToolTip, 'hideText') as hide:
            grid.event(QHelpEvent(QEvent.ToolTip, centre, grid.mapToGlobal(centre)))
            self.assertEqual(show.call_count, 1)
            self.assertIn('2026-11-03（週二）', show.call_args.args[1])
            self.assertIn('4,677 字', show.call_args.args[1])
            outside = QPoint(1, 1)
            grid.event(QHelpEvent(QEvent.ToolTip, outside, grid.mapToGlobal(outside)))
            self.assertEqual(show.call_count, 1)
            hide.assert_called_once_with()

    def test_a_cell_is_found_at_its_centre_and_not_in_the_gap(self):
        grid = self.heatmap.grid
        geometry = grid.geometry_for(800)
        rect = geometry.cell_rect(10, 3)
        self.assertEqual(geometry.cell_at(rect.center().x(), rect.center().y()), (10, 3))
        self.assertIsNone(geometry.cell_at(rect.right() + geometry.step * 0.1, rect.center().y()))
        self.assertIsNone(geometry.cell_at(0, 0))

    def test_the_grid_fits_the_width_it_is_given_and_grows_in_height_with_it(self):
        grid = self.heatmap.grid
        for width in (500, 700, 900, 1400):
            geometry = grid.geometry_for(width)
            self.assertLessEqual(geometry.left + ah.WEEKS * geometry.step, width + geometry.step)
        self.assertGreater(grid.heightForWidth(900), grid.heightForWidth(500))
        self.assertEqual(grid.heightForWidth(1400), grid.heightForWidth(2000))     # capped step

    def test_it_paints_without_error_and_the_hover_ring_follows_the_pointer(self):
        self.heatmap.resize(800, 400)
        self.heatmap.show()
        APP.processEvents()
        grid = self.heatmap.grid
        before = grid.grab().toImage()
        grid._hover = ah.cell_of(DAY, TODAY)
        grid.update()
        after = grid.grab().toImage()
        self.assertNotEqual(before, after)


class Refresh(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.heatmap = ah.ActivityHeatmap()
        self.addCleanup(dispose, self.heatmap)
        self.heatmap.grid.today = lambda: TODAY
        self.calls = []
        self.threads = []

        def source():
            self.calls.append(1)
            self.threads.append(threading.current_thread())
            return {DAY.isoformat(): counters(words=500, utterances=3, tokens=600)}
        self.source = source

    def test_nothing_is_read_while_the_widget_is_not_visible(self):
        self.heatmap.set_source(self.source)
        self.assertFalse(self.heatmap.isVisible())
        self.assertFalse(self.heatmap.refresh())
        APP.processEvents()
        self.assertEqual(self.calls, [])

    def test_showing_it_reads_once_on_a_worker_thread_and_shows_the_result(self):
        self.heatmap.set_source(self.source)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        self.assertNotEqual(self.threads[0], threading.main_thread())
        self.assertTrue(pump(lambda: self.heatmap.grid.days))
        self.assertEqual(self.heatmap.grid.value_on(DAY), 500)

    def test_hiding_it_stops_the_reads_again(self):
        self.heatmap.set_source(self.source)
        self.heatmap.show()
        pump(lambda: self.calls)
        pump(lambda: not self.heatmap._busy)
        self.heatmap.hide()
        count = len(self.calls)
        self.assertFalse(self.heatmap.refresh())
        APP.processEvents()
        self.assertEqual(len(self.calls), count)

    def test_a_request_during_a_read_is_dropped(self):
        release = threading.Event()

        def slow():
            self.calls.append(1)
            release.wait(5)
            return {}
        self.heatmap.set_source(slow)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        self.assertFalse(self.heatmap.refresh())
        release.set()
        self.assertTrue(pump(lambda: not self.heatmap._busy))
        self.assertEqual(len(self.calls), 1)

    def test_a_failing_source_leaves_the_data_alone(self):
        def broken():
            self.calls.append(1)
            raise OSError('gone')
        self.heatmap.set_days({DAY.isoformat(): counters(words=7, utterances=1)}, TODAY)
        self.heatmap.set_source(broken)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        pump(lambda: not self.heatmap._busy)
        APP.processEvents()
        self.assertEqual(self.heatmap.grid.value_on(DAY), 7)


class OnTheStatusPage(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        from ui import status_page as sp
        self.page = sp.StatusPage()
        self.addCleanup(dispose, self.page)

    def test_it_sits_below_the_table_and_the_download_button(self):
        layout = self.page.layout()
        order = [layout.itemAt(i).widget() or layout.itemAt(i).layout() for i in range(layout.count())]
        self.assertLess(order.index(self.page.table), order.index(self.page.heatmap))
        self.assertTrue(any(i for i in order if i is not None and
                            getattr(i, 'indexOf', None) and i.indexOf(self.page.download_button) >= 0))

    def test_the_page_timer_refreshes_it_only_while_the_page_is_shown(self):
        calls = []
        self.page.set_activity_source(lambda: calls.append(1) or {})
        self.page.timer.timeout.emit()              # a tick while hidden: the window is not shown
        APP.processEvents()
        self.assertEqual(calls, [])
        self.page.show()
        self.assertTrue(pump(lambda: calls))


if __name__ == '__main__':
    unittest.main()
