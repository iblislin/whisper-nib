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


def is_orange(image, x, y):
    """Is the pixel orange-ish (the median colour, antialiased onto white or the blue area): red
    well above blue and not below green. Grey, the blue data line and the green trend are not."""
    pixel = image.pixelColor(int(round(x)), int(round(y)))
    return pixel.red() - pixel.blue() >= 40 and pixel.red() >= pixel.green()


def is_green(image, x, y):
    """Is the pixel green-ish (the trend colour, antialiased): green well above red, not below blue."""
    pixel = image.pixelColor(int(round(x)), int(round(y)))
    return pixel.green() - pixel.red() >= 40 and pixel.green() >= pixel.blue()


class MedianAndTrendLines(unittest.TestCase):
    """#95: the dashed median line and the rolling-median curve, where the data say."""

    # a steady 30 with one slow take (the outlier) and a step up to 50 at the end
    RATES = [30.0, 31.0, 29.0, 30.0, 2.0, 30.0, 31.0, 29.0, 30.0, 30.0,
             50.0, 51.0, 49.0, 50.0, 50.0, 50.0, 51.0, 49.0, 50.0, 50.0]

    def setUp(self):
        patched_config(self)
        isolate_state(self)

    def canvas(self, rates=None, length=100, width=700):
        canvas = trc.TokenRateCanvas()
        self.addCleanup(dispose, canvas)
        canvas.set_rates(self.RATES if rates is None else rates, length)
        canvas.resize(width, canvas.heightForWidth(width))
        return canvas

    def test_the_median_is_not_pulled_by_the_outlier_and_the_mean_would_be(self):
        canvas = self.canvas(self.RATES[:10])
        self.assertEqual(canvas.median(), 30.0)
        self.assertLess(token_rate.mean(self.RATES[:10]), 28.0)

    def test_the_median_line_is_one_horizontal_line_across_the_plot_at_the_median(self):
        canvas = self.canvas()
        plot, axis = canvas.plot_rect(), canvas.axis()
        (x1, y1), (x2, y2) = canvas.median_line()
        self.assertEqual((x1, x2), (plot.left(), plot.right()))
        self.assertEqual(y1, y2)
        self.assertAlmostEqual(y1, plot.bottom() - 40.0 / axis.y_max * plot.height())   # 30..50 -> 40
        self.assertEqual(token_rate.median(self.RATES), 40.0)

    def test_the_median_line_follows_the_axis_scale_not_the_data_size(self):
        plot = QRectF(10, 5, 200, 100)
        axis = trc.axis_for([0.0, 50.0], 100)                       # 0 .. 50
        self.assertEqual(trc.value_y(0.0, plot, axis), 105.0)       # the bottom edge
        self.assertEqual(trc.value_y(25.0, plot, axis), 55.0)       # half way
        self.assertEqual(trc.value_y(50.0, plot, axis), 5.0)        # the top edge
        self.assertEqual(trc.median_line([0.0, 25.0, 50.0], plot, axis),
                         ((10.0, 55.0), (210.0, 55.0)))
        self.assertIsNone(trc.median_line([], plot, axis))

    def test_the_trend_has_a_point_per_dictation_on_the_data_own_x(self):
        canvas = self.canvas()
        trend = canvas.trend_points()
        data = trc.plot_points(canvas.rates(), canvas.plot_rect(), canvas.axis())
        self.assertEqual(len(trend), len(self.RATES))
        self.assertEqual([x for x, _y in trend], [x for x, _y in data])

    def test_the_trend_y_is_the_rolling_median_and_ignores_the_outlier(self):
        canvas = self.canvas()
        plot, axis = canvas.plot_rect(), canvas.axis()
        trend = canvas.trend_points()
        rolling = token_rate.rolling_median(self.RATES)
        for index in (0, 4, 9, 14, 19):
            self.assertAlmostEqual(trend[index][1], trc.value_y(rolling[index], plot, axis), msg=index)
        self.assertEqual(rolling[4], 30.0)             # the 2.0 is not followed
        self.assertEqual(rolling[19], 50.0)            # the step is

    def paint(self, canvas):
        return canvas.grab().toImage()

    def test_the_median_line_is_painted_in_the_median_colour_at_its_y(self):
        canvas = self.canvas()
        image = self.paint(canvas)
        (x1, y), (x2, _y) = canvas.median_line()
        row = round(y)
        orange = [sum(is_orange(image, x, r) for x in range(int(x1), int(x2)))
                  for r in range(image.height())]
        self.assertGreater(orange[row] + orange[row - 1] + orange[row + 1], (x2 - x1) * 0.4)
        busiest = max(range(len(orange)), key=orange.__getitem__)
        self.assertLessEqual(abs(busiest - row), 1)
        far = [n for r, n in enumerate(orange) if abs(r - row) > 3 and r > canvas.plot_rect().top()]
        self.assertLess(max(far), (x2 - x1) * 0.1)      # nothing else of that colour in the plot

    def test_the_trend_is_painted_in_its_colour_on_every_point(self):
        canvas = self.canvas()
        image = self.paint(canvas)
        for index in (2, 7, 12, 18):
            x, y = canvas.trend_points()[index]
            self.assertTrue(any(is_green(image, x, y + dy) for dy in (-1, 0, 1)), index)
            self.assertFalse(is_green(image, x, y + 12), index)     # and not 12 px away

    def test_a_mean_in_place_of_a_median_would_move_the_line(self):
        canvas = self.canvas(self.RATES[:10])
        y_median = canvas.median_line()[0][1]
        plot, axis = canvas.plot_rect(), canvas.axis()
        self.assertGreater(trc.value_y(token_rate.mean(self.RATES[:10]), plot, axis), y_median + 1)

    def test_nothing_is_drawn_for_a_line_without_data(self):
        canvas = self.canvas([])
        self.assertIsNone(canvas.median_line())
        self.assertEqual(canvas.trend_points(), [])
        self.assertIsNone(canvas.median())
        self.paint(canvas)                              # and it paints

    def test_one_dictation_draws_both_lines(self):
        canvas = self.canvas([33.0])
        self.assertEqual(canvas.median(), 33.0)
        self.assertEqual(len(canvas.trend_points()), 1)
        self.paint(canvas)


class Legend(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        isolate_state(self)

    def canvas(self, rates, width=700):
        canvas = trc.TokenRateCanvas()
        self.addCleanup(dispose, canvas)
        canvas.set_rates(rates, 100)
        canvas.resize(width, canvas.heightForWidth(width))
        return canvas

    def test_rows_fill_in_order_and_wrap_when_the_next_does_not_fit(self):
        self.assertEqual(trc.legend_rows([50, 50, 50], 400, 10), [[0, 1, 2]])
        self.assertEqual(trc.legend_rows([50, 50, 50], 120, 10), [[0, 1], [2]])     # 50+10+50=110
        self.assertEqual(trc.legend_rows([50, 50, 50], 100, 10), [[0], [1], [2]])
        self.assertEqual(trc.legend_rows([500], 100, 10), [[0]])        # too wide: still shown
        self.assertEqual(trc.legend_rows([], 100, 10), [])

    def test_the_median_is_named_with_its_value_in_the_interface_language(self):
        canvas = self.canvas([10.0, 40.0, 25.0])
        texts = [text for _kind, text in canvas.legend_entries()]
        self.assertIn('中位數 25.0 tokens/s', texts)
        self.assertIn('移動中位數（10 次）', texts)
        self.assertIn('每次口述', texts)

    def test_the_english_legend(self):
        from i18n_support import back_to_source, use_language
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        canvas = self.canvas([10.0, 40.0, 25.0])
        self.assertEqual([text for _kind, text in canvas.legend_entries()],
                         ['Each dictation', 'Rolling median (10 dictations)',
                          'Median 25.0 tokens/s'])

    def test_the_legend_is_painted_above_the_plot(self):
        canvas = self.canvas(synthetic(30))
        drawn = painted_texts(canvas)
        plot_top = canvas.plot_rect().top()
        names = {text: rect for rect, text in drawn}
        for _kind, text in canvas.legend_entries():
            self.assertIn(text, names)
            self.assertLess(names[text].bottom(), plot_top)

    def test_a_narrow_chart_wraps_the_legend_and_grows_taller_instead_of_overlapping(self):
        wide, narrow = self.canvas(synthetic(30), 900), self.canvas(synthetic(30), 260)
        self.assertGreater(narrow.height(), wide.height())
        for canvas in (wide, narrow):
            plot_top = canvas.plot_rect().top()
            for rect, text in painted_texts(canvas):
                if text in [t for _k, t in canvas.legend_entries()]:
                    self.assertLess(rect.bottom(), plot_top)
        narrow.grab()

    def test_the_plot_keeps_the_same_height_whatever_the_legend_takes(self):
        wide, narrow = self.canvas(synthetic(30), 900), self.canvas(synthetic(30), 260)
        self.assertAlmostEqual(wide.plot_rect().height(), narrow.plot_rect().height(), delta=1.5)

    def test_the_height_does_not_jump_when_the_first_data_arrive(self):
        canvas = self.canvas([])
        empty = canvas.heightForWidth(700)
        canvas.set_rates(synthetic(5), 100)
        self.assertEqual(canvas.heightForWidth(700), empty)

    def test_the_tooltip_carries_the_rolling_median_the_median_and_the_mean(self):
        canvas = self.canvas([10.0, 20.0, 60.0])
        text = canvas.tooltip_for(2)
        lines = text.split('\n')
        self.assertEqual(lines[0], '第 3 次口述：60.0 token/秒')
        self.assertIn('移動中位數：20.0 token/秒', lines)          # median of 10, 20, 60
        self.assertIn('圖上各次的中位數：20.0 token/秒', lines)
        self.assertIn('圖上各次的平均值：30.0 token/秒', lines)
        self.assertNotIn('', lines)             # no blank line: it stays a plain, one-block tip

    def test_the_mean_is_only_in_the_tooltip(self):
        canvas = self.canvas([10.0, 20.0, 60.0])
        for _kind, text in canvas.legend_entries():
            self.assertNotIn('平均', text)
            self.assertNotIn('ean', text)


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
