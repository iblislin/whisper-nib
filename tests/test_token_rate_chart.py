# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.token_rate_chart (#27): the status page's line chart with area fill of the output token rate
per dictation -- Y from exactly 0, X counting dictations from 1, a length the user picks
(50 / 100 / 200 / 500) and the page remembers in ui-state.json, drawn with QPainter.

Synthetic data only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_token_rate_chart
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter import token_rate  # noqa: E402
from whisperwriter.ui import status_page as sp  # noqa: E402
from whisperwriter.ui import token_rate_chart as trc  # noqa: E402


def isolate_state(testcase):
    """Point ui-state.json at a temp file: a test never touches the user's own."""
    folder = tempfile.mkdtemp(prefix='wwtokenchart')
    testcase.addCleanup(shutil.rmtree, folder, True)
    path = os.path.join(folder, 'ui-state.json')
    patch = mock.patch.object(trc.app_paths, 'ui_state_path', return_value=path)
    patch.start()
    testcase.addCleanup(patch.stop)
    return path


def dispose(widget):
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def painted_texts(widget):
    """(rectangle, text) of every drawText call a paint of `widget` makes, in paint order."""
    drawn = []

    class Recording(trc.QPainter):
        def drawText(self, *args):
            drawn.append((args[0], args[-1]))
            return super().drawText(*args)

    with mock.patch.object(trc, 'QPainter', Recording):
        widget.grab()
    return [(rect, text) for rect, text in drawn if isinstance(text, str)]


def synthetic(n):
    return [20.0 + (i * 7) % 31 + i * 0.1 for i in range(n)]


class Axes(unittest.TestCase):
    def test_x_starts_at_1_and_y_starts_at_exactly_0(self):
        axis = trc.axis_for([40.0, 45.0, 50.0], 100)    # nothing near zero: still from 0
        self.assertEqual((axis.x_min, axis.y_min), (1, 0))
        self.assertEqual(axis.x_max, 100)               # the chosen length, not the 3 records

    def test_y_top_is_a_round_number_above_the_largest_rate(self):
        for values, top in (([3.2], 4), ([47.0], 50), ([51.0], 60), ([0.0], 1), ([120.0], 150)):
            axis = trc.axis_for(values, 100)
            self.assertGreaterEqual(axis.y_max, max(values), values)
            self.assertEqual(axis.y_max, top, values)

    def test_an_empty_chart_still_has_a_zero_based_frame(self):
        axis = trc.axis_for([], 100)
        self.assertEqual((axis.x_min, axis.y_min), (1, 0))
        self.assertEqual(axis.x_max, 100)
        self.assertGreater(axis.y_max, 0)

    def test_the_first_point_sits_on_the_left_edge_and_zero_on_the_bottom(self):
        plot = QRectF(10, 5, 200, 100)
        points = trc.plot_points([0.0, 25.0, 50.0], plot, trc.axis_for([0.0, 25.0, 50.0], 3))   # length 3: a full axis
        self.assertEqual(points[0], (10.0, 105.0))          # dictation 1 at x = left, rate 0 at y = bottom
        self.assertEqual(points[-1][0], 210.0)              # the last dictation at the right edge
        self.assertEqual(points[-1][1], 5.0)                # the top tick is the largest rate (50)

    def test_zero_is_not_dictation_0_the_axis_labels_start_at_1(self):
        self.assertEqual(trc.x_ticks(80)[0], 1)
        self.assertNotIn(0, trc.x_ticks(80))
        self.assertEqual(trc.x_ticks(80)[-1], 80)
        self.assertEqual(trc.x_ticks(1), [1])
        self.assertEqual(trc.y_ticks(50)[0], 0)

    def test_few_dictations_still_get_whole_number_ticks_from_1(self):
        # 2 dictations once gave a fractional step and crashed paintEvent (range() step 0)
        for count in range(1, 60):
            ticks = trc.x_ticks(count)
            self.assertEqual(ticks[0], 1, count)
            self.assertTrue(all(isinstance(t, int) and 1 <= t <= max(count, 1) for t in ticks), count)
            self.assertEqual(ticks, sorted(set(ticks)), count)

    def test_a_chart_of_any_small_length_paints(self):
        patched_config(self)
        isolate_state(self)
        chart = trc.TokenRateCanvas()
        self.addCleanup(dispose, chart)
        chart.resize(600, 220)
        for n in (0, 1, 2, 3, 4, 7, 12, 31):
            chart.set_rates(synthetic(n), 100)
            chart.grab()                    # raises through paintEvent on a bad tick

    def test_the_painted_labels_have_a_1_and_a_0_on_the_right_axes(self):
        patched_config(self)
        isolate_state(self)
        chart = trc.TokenRateCanvas()
        self.addCleanup(dispose, chart)
        chart.resize(600, 220)
        chart.set_rates(synthetic(80), 100)
        drawn = painted_texts(chart)
        bottom = max(rect.top() for rect, _t in drawn)
        x_labels = [t for rect, t in drawn if rect.top() == bottom]
        y_labels = [t for rect, t in drawn if rect.top() != bottom]
        self.assertEqual(x_labels[0], '1')
        self.assertNotIn('0', x_labels)
        self.assertIn('0', y_labels)


class Length(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.state_path = isolate_state(self)

    def build(self, rates=None):
        chart = trc.TokenRateChart()
        self.addCleanup(dispose, chart)
        chart.set_source(lambda n: (rates if rates is not None else synthetic(500))[-n:])
        return chart

    def state(self):
        with open(self.state_path, encoding='utf-8') as f:
            return json.load(f)

    def test_the_choices_are_50_100_200_500_with_100_as_the_default(self):
        chart = self.build()
        self.assertEqual(chart.length_group.options(), [50, 100, 200, 500])
        self.assertEqual(chart.length(), 100)

    def test_the_choice_is_remembered_in_ui_state(self):
        chart = self.build()
        self.assertFalse(os.path.exists(self.state_path))       # nothing is written at build
        chart.length_group.set_value(200)
        self.assertEqual(self.state(), {'token_rate_length': 200})
        self.assertEqual(self.build().length(), 200)             # a new page picks it up

    def test_other_keys_of_the_file_are_kept(self):
        with open(self.state_path, 'w', encoding='utf-8') as f:
            json.dump({'heatmap_metric': 'tokens'}, f)
        self.build().length_group.set_value(50)
        self.assertEqual(self.state(), {'heatmap_metric': 'tokens', 'token_rate_length': 50})

    def test_a_remembered_value_that_is_not_a_choice_falls_back_to_100(self):
        for bad in (7, '200', None, True, 1000, [50]):
            with open(self.state_path, 'w', encoding='utf-8') as f:
                json.dump({'token_rate_length': bad}, f)
            self.assertEqual(self.build().length(), 100, bad)

    def test_an_unreadable_state_file_falls_back_to_100(self):
        with open(self.state_path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        self.assertEqual(self.build().length(), 100)

    def test_only_the_chosen_number_of_dictations_is_drawn(self):
        chart = self.build()
        chart.refresh()
        self.assertEqual(len(chart.canvas.rates()), 100)
        chart.length_group.set_value(50)
        self.assertEqual(len(chart.canvas.rates()), 50)
        chart.length_group.set_value(500)
        self.assertEqual(len(chart.canvas.rates()), 500)

    def test_fewer_dictations_than_the_length_are_all_drawn_from_1(self):
        chart = self.build(synthetic(7))
        chart.refresh()
        self.assertEqual(len(chart.canvas.rates()), 7)
        self.assertEqual(chart.canvas.axis().x_max, 100)    # the chosen length; the line has 7 points

    def test_the_x_axis_spans_the_chosen_length_not_the_number_of_dictations(self):
        chart = self.build(synthetic(30))
        chart.length_group.set_value(100)
        chart.refresh()
        axis = chart.canvas.axis()
        self.assertEqual((axis.x_min, axis.x_max), (1, 100))
        plot = QRectF(10, 5, 200, 100)
        points = trc.plot_points(chart.canvas.rates(), plot, axis)
        self.assertEqual(len(points), 30)
        self.assertAlmostEqual(points[-1][0], 10 + (30 - 1) / (100 - 1) * 200)   # dictation 30 of 100
        self.assertLess(points[-1][0], plot.right())                            # not on the right edge

    def test_the_x_ticks_are_derived_from_the_chosen_length(self):
        chart = self.build(synthetic(30))
        chart.canvas.resize(600, 220)
        chart.refresh()
        drawn = painted_texts(chart.canvas)
        bottom = max(rect.top() for rect, _t in drawn)
        x_labels = [t for rect, t in drawn if rect.top() == bottom]
        self.assertEqual(x_labels, [trc.format_tick(t) for t in trc.x_ticks(100)])

    def test_choosing_another_length_rescales_the_x_axis(self):
        chart = self.build(synthetic(30))
        chart.length_group.set_value(50)
        self.assertEqual(chart.canvas.axis().x_max, 50)

    def test_no_dictations_still_gives_the_chosen_length_as_the_x_axis(self):
        chart = self.build([])
        chart.refresh()
        axis = chart.canvas.axis()
        self.assertEqual((axis.x_min, axis.x_max), (1, 100))
        chart.canvas.resize(600, 220)
        chart.canvas.grab()                     # no line to draw, no crash

    def test_a_folder_that_cannot_be_written_never_breaks_the_page(self):
        blocked = os.path.join(os.path.dirname(self.state_path), 'file')
        with open(blocked, 'w', encoding='utf-8') as f:
            f.write('x')
        with mock.patch.object(trc.app_paths, 'ui_state_path',
                               return_value=os.path.join(blocked, 'ui-state.json')):
            chart = self.build()
            chart.length_group.set_value(500)
            self.assertEqual(chart.length(), 500)


class OnTheStatusPage(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        isolate_state(self)

    def test_the_chart_sits_below_the_table_and_above_the_memory_section(self):
        page = sp.StatusPage()
        self.addCleanup(dispose, page)
        layout = page.layout()
        order = [layout.indexOf(w) for w in (page.table, page.token_rate_chart, page.memory_header)]
        self.assertNotIn(-1, order)
        self.assertEqual(order, sorted(order))
        self.assertEqual(order[1] - order[0], 1)
        self.assertEqual(order[2] - order[1], 1)

    def test_the_page_asks_its_source_for_the_chosen_length_when_it_refreshes(self):
        page = sp.StatusPage()
        self.addCleanup(dispose, page)
        asked = []
        page.set_token_rate_source(lambda n: asked.append(n) or [1.0, 2.0])
        del asked[:]
        page.token_rate_chart.refresh()
        self.assertEqual(asked, [100])
        self.assertEqual(page.token_rate_chart.canvas.rates(), [1.0, 2.0])

    def test_the_store_and_the_chart_agree_on_the_lengths(self):
        self.assertEqual(tuple(trc.LENGTHS), token_rate.LENGTHS)
        self.assertEqual(trc.DEFAULT_LENGTH, 100)


if __name__ == '__main__':
    unittest.main()
