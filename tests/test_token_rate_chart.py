# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.token_rate_chart (#27): the status page's line chart with area fill of the output token rate
per dictation -- Y from exactly 0, X counting dictations from 1, a length the user picks
(50 / 100 / 200 / 500) and the page remembers in ui-state.json, drawn with QPainter.

Synthetic data only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_token_rate_chart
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
    patch = mock.patch.object(trc.ui_state.app_paths, 'ui_state_path', return_value=path)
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


def is_grey(image, x, y):
    """Is the pixel the median line's grey (#767676, antialiased onto white or the pale area): dark
    and without a hue. The blue data line, the pale blue area, the light grid and the axis are not."""
    pixel = image.pixelColor(int(round(x)), int(round(y)))
    return (max(pixel.red(), pixel.green(), pixel.blue()) - min(pixel.red(), pixel.green(), pixel.blue()) <= 12
            and pixel.red() <= 190)


class MedianLine(unittest.TestCase):
    """#95: the dashed median line, where the data say (#193: grey; the rolling-median curve is gone)."""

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

    def paint(self, canvas):
        return canvas.grab().toImage()

    def test_the_median_line_is_painted_in_the_median_colour_at_its_y(self):
        canvas = self.canvas()
        image = self.paint(canvas)
        (x1, y), (x2, _y) = canvas.median_line()
        row = round(y)
        grey = [sum(is_grey(image, x, r) for x in range(int(x1), int(x2)))
                for r in range(image.height())]
        self.assertGreater(grey[row] + grey[row - 1] + grey[row + 1], (x2 - x1) * 0.4)
        busiest = max(range(len(grey)), key=grey.__getitem__)
        self.assertLessEqual(abs(busiest - row), 1)
        far = [n for r, n in enumerate(grey) if abs(r - row) > 3 and r > canvas.plot_rect().top()
               and r < canvas.plot_rect().bottom() - 2]
        self.assertLess(max(far), (x2 - x1) * 0.1)      # nothing else of that colour in the plot

    def test_a_mean_in_place_of_a_median_would_move_the_line(self):
        canvas = self.canvas(self.RATES[:10])
        y_median = canvas.median_line()[0][1]
        plot, axis = canvas.plot_rect(), canvas.axis()
        self.assertGreater(trc.value_y(token_rate.mean(self.RATES[:10]), plot, axis), y_median + 1)

    def test_nothing_is_drawn_for_a_line_without_data(self):
        canvas = self.canvas([])
        self.assertIsNone(canvas.median_line())
        self.assertEqual(canvas.curve_segments(), [])
        self.assertIsNone(canvas.median())
        self.paint(canvas)                              # and it paints

    def test_one_dictation_draws_the_median_and_no_curve(self):
        canvas = self.canvas([33.0])
        self.assertEqual(canvas.median(), 33.0)
        self.assertEqual(canvas.curve_segments(), [])
        self.paint(canvas)

    def test_the_median_line_is_fomantic_grey_dashed_and_the_trend_is_gone(self):
        from whisperwriter.ui import theme
        self.assertEqual(theme.CHART_MEDIAN, theme.GREY)
        self.assertEqual(theme.CHART_MEDIAN.upper(), '#767676')
        self.assertTrue(theme.CHART_MEDIAN_DASH)
        self.assertFalse(hasattr(theme, 'CHART_TREND'))
        self.assertFalse(hasattr(theme, 'CHART_TREND_LINE_EM'))
        canvas = self.canvas()
        pen = canvas._pen(trc.MEDIAN, canvas._base())
        self.assertEqual(pen.color().name().upper(), '#767676')
        self.assertEqual(pen.style(), trc.Qt.PenStyle.CustomDashLine)

    def test_nothing_of_the_rolling_median_is_left(self):
        self.assertFalse(hasattr(trc, 'trend_points'))
        self.assertFalse(hasattr(trc, 'TREND'))
        self.assertFalse(hasattr(trc, 'TREND_TIP'))
        self.assertFalse(hasattr(token_rate, 'rolling_median'))
        canvas = self.canvas()
        self.assertFalse(hasattr(canvas, 'trend'))
        self.assertFalse(hasattr(canvas, 'trend_points'))


def is_blue(image, x, y):
    """Is the pixel the data line's blue (antialiased): blue well above red."""
    pixel = image.pixelColor(int(round(x)), int(round(y)))
    return pixel.blue() - pixel.red() >= 60


class SmoothCurve(unittest.TestCase):
    """#193: the data line is a monotone cubic (Fritsch-Carlson) through the points: it bends, and
    it never leaves the band between two neighbouring rates (no invented peak, never below 0)."""

    SERIES = {
        'a spike': [40.0, 41.0, 39.0, 70.0, 40.0, 41.0],
        'a deep dip to nearly nothing': [40.0, 41.0, 0.5, 0.0, 40.0, 41.0],
        'a step then a plateau': [10.0, 10.0, 60.0, 61.0, 61.0, 60.5],
        'a steep rise then a slow crawl': [0.0, 10.0, 10.5, 11.0, 11.2],
        'a fall then a flat run': [50.0, 5.0, 4.0, 4.0, 4.0, 4.0],
        'a zig-zag': [10.0, 50.0, 10.0, 50.0, 10.0],
        'a straight ramp': [10.0, 20.0, 30.0, 40.0],
        'noise': [20.0 + (i * 37) % 23 for i in range(60)],
        'real-looking': synthetic(100),
    }
    PLOT = QRectF(10, 5, 400, 120)

    def points(self, rates, length=None):
        axis = trc.axis_for(rates, length or max(len(rates), 2))
        return trc.plot_points(rates, self.PLOT, axis)

    def samples(self, points, steps=40):
        """[(segment index, t, x, y)] along every Bezier piece of the curve."""
        out = []
        for i, segment in enumerate(trc.smooth_segments(points)):
            for step in range(steps + 1):
                x, y = trc.bezier_point(points[i], segment, step / steps)
                out.append((i, step / steps, x, y))
        return out

    def test_a_segment_never_leaves_the_band_between_its_two_end_values(self):
        for name, rates in self.SERIES.items():
            points = self.points(rates)
            for i, t, x, y in self.samples(points):
                low, high = sorted((points[i][1], points[i + 1][1]))
                self.assertGreaterEqual(y, low - 1e-6, (name, i, t))
                self.assertLessEqual(y, high + 1e-6, (name, i, t))

    def test_the_curve_never_goes_below_zero_or_above_the_top_of_the_data(self):
        for name, rates in self.SERIES.items():
            axis = trc.axis_for(rates, max(len(rates), 2))
            floor = trc.value_y(0.0, self.PLOT, axis)               # the bottom edge, in pixels
            ceiling = trc.value_y(max(rates), self.PLOT, axis)      # the largest rate
            for _i, _t, _x, y in self.samples(self.points(rates)):
                self.assertLessEqual(y, floor + 1e-6, name)
                self.assertGreaterEqual(y, ceiling - 1e-6, name)

    def test_the_curve_runs_left_to_right_and_through_every_point(self):
        for name, rates in self.SERIES.items():
            points = self.points(rates)
            segments = trc.smooth_segments(points)
            self.assertEqual(len(segments), len(points) - 1, name)
            for i, (c1, c2, end) in enumerate(segments):
                self.assertEqual(end, points[i + 1], name)
                self.assertLessEqual(points[i][0], c1[0], name)
                self.assertLessEqual(c1[0], c2[0], name)
                self.assertLessEqual(c2[0], end[0], name)
            xs = [x for _i, _t, x, _y in self.samples(points)]
            self.assertEqual(xs, sorted(xs), name)                  # a function of x: no loops

    def test_a_flat_run_stays_exactly_flat(self):
        points = self.points([30.0, 30.0, 30.0, 30.0, 55.0, 55.0, 55.0, 20.0])
        segments = trc.smooth_segments(points)
        for i in (0, 1, 2, 4, 5):                                   # 30 -> 30, 55 -> 55: flat
            c1, c2, end = segments[i]
            self.assertEqual({points[i][1], c1[1], c2[1], end[1]}, {points[i][1]}, i)
        for i, t, _x, y in self.samples(points):
            if i in (0, 1, 2, 4, 5):
                self.assertAlmostEqual(y, points[i][1], places=9)

    def test_a_turning_point_is_flat_there_so_a_peak_is_a_peak_not_an_overshoot(self):
        points = self.points([20.0, 70.0, 20.0])
        segments = trc.smooth_segments(points)
        self.assertAlmostEqual(segments[0][1][1], points[1][1])     # the control before the peak: level
        self.assertAlmostEqual(segments[1][0][1], points[1][1])     # and after it
        self.assertEqual(min(y for _i, _t, _x, y in self.samples(points)), points[1][1])

    def test_it_really_bends_it_is_not_the_straight_polyline(self):
        points = self.points([10.0, 40.0, 45.0, 20.0, 25.0, 60.0])
        deviation = 0.0
        for i, t, x, y in self.samples(points):
            (x0, y0), (x1, y1) = points[i], points[i + 1]
            deviation = max(deviation, abs(y - (y0 + (y1 - y0) * (x - x0) / (x1 - x0))))
        self.assertGreater(deviation, 2.0)          # pixels off the chord

    def test_a_ramp_is_a_straight_line(self):
        points = self.points([10.0, 20.0, 30.0, 40.0])
        for i, t, x, y in self.samples(points):
            (x0, y0), (x1, y1) = points[i], points[i + 1]
            self.assertAlmostEqual(y, y0 + (y1 - y0) * (x - x0) / (x1 - x0), places=6)

    def test_fewer_than_three_points_fall_back_to_the_straight_line(self):
        self.assertEqual(trc.smooth_segments([]), [])
        self.assertEqual(trc.smooth_segments([(5.0, 5.0)]), [])
        (c1, c2, end), = trc.smooth_segments([(0.0, 10.0), (30.0, 40.0)])
        self.assertEqual(end, (30.0, 40.0))
        self.assertEqual((c1, c2), ((10.0, 20.0), (20.0, 30.0)))   # on the chord, a third apart

    def test_the_canvas_curve_ends_on_the_plotted_points_so_the_hover_still_lands(self):
        patched_config(self)
        isolate_state(self)
        canvas = trc.TokenRateCanvas()
        self.addCleanup(dispose, canvas)
        rates = synthetic(30)
        canvas.set_rates(rates, 100)
        canvas.resize(700, canvas.heightForWidth(700))
        points = trc.plot_points(rates, canvas.plot_rect(), canvas.axis())
        self.assertEqual([end for _c1, _c2, end in canvas.curve_segments()], points[1:])
        text = canvas.tooltip_for(canvas._nearest(points[7][0]))
        self.assertTrue(text.startswith('第 8 次口述'))

    def test_the_painted_line_follows_the_curve_and_the_area_is_under_it(self):
        patched_config(self)
        isolate_state(self)
        canvas = trc.TokenRateCanvas()
        self.addCleanup(dispose, canvas)
        rates = [10.0, 60.0, 62.0, 62.0, 61.0, 20.0, 22.0, 60.0]
        canvas.set_rates(rates, len(rates))
        canvas.resize(700, canvas.heightForWidth(700))
        image = canvas.grab().toImage()
        points = trc.plot_points(rates, canvas.plot_rect(), canvas.axis())
        best = None
        for i, t, x, y in self.samples(points, 20):
            (x0, y0), (x1, y1) = points[i], points[i + 1]
            off = abs(y - (y0 + (y1 - y0) * (x - x0) / (x1 - x0)))
            if best is None or off > best[0]:
                best = (off, x, y, y0 + (y1 - y0) * (x - x0) / (x1 - x0))
        off, x, y, chord_y = best
        self.assertGreater(off, 4.0)
        self.assertTrue(any(is_blue(image, x, y + dy) for dy in (-1, 0, 1)))        # on the curve
        self.assertFalse(any(is_blue(image, x, chord_y + dy) for dy in (-1, 0, 1)))  # not on the chord
        floor = canvas.plot_rect().bottom()
        self.assertGreater(image.pixelColor(int(x), int(floor) - 3).blue(),
                           image.pixelColor(int(x), int(floor) - 3).red())          # the area fill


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
        self.assertIn('中位數 25.0 token/秒', texts)
        self.assertEqual(len(texts), 2)
        self.assertFalse([t for t in texts if '移動' in t])
        self.assertIn('每次口述', texts)

    def test_the_english_legend(self):
        from i18n_support import back_to_source, use_language
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        canvas = self.canvas([10.0, 40.0, 25.0])
        self.assertEqual([text for _kind, text in canvas.legend_entries()],
                         ['Each dictation', 'Median 25.0 tokens/s'])

    def test_the_legend_is_painted_above_the_plot(self):
        canvas = self.canvas(synthetic(30))
        drawn = painted_texts(canvas)
        plot_top = canvas.plot_rect().top()
        names = {text: rect for rect, text in drawn}
        for _kind, text in canvas.legend_entries():
            self.assertIn(text, names)
            self.assertLess(names[text].bottom(), plot_top)

    def test_a_narrow_chart_wraps_the_legend_and_grows_taller_instead_of_overlapping(self):
        wide, narrow = self.canvas(synthetic(30), 900), self.canvas(synthetic(30), 200)
        self.assertGreater(narrow.height(), wide.height())
        for canvas in (wide, narrow):
            plot_top = canvas.plot_rect().top()
            for rect, text in painted_texts(canvas):
                if text in [t for _k, t in canvas.legend_entries()]:
                    self.assertLess(rect.bottom(), plot_top)
        narrow.grab()

    def test_the_plot_keeps_the_same_height_whatever_the_legend_takes(self):
        wide, narrow = self.canvas(synthetic(30), 900), self.canvas(synthetic(30), 200)
        self.assertAlmostEqual(wide.plot_rect().height(), narrow.plot_rect().height(), delta=1.5)

    def test_the_height_does_not_jump_when_the_first_data_arrive(self):
        canvas = self.canvas([])
        empty = canvas.heightForWidth(700)
        canvas.set_rates(synthetic(5), 100)
        self.assertEqual(canvas.heightForWidth(700), empty)

    def test_the_tooltip_carries_the_point_the_median_and_the_mean(self):
        canvas = self.canvas([10.0, 20.0, 60.0])
        text = canvas.tooltip_for(2)
        lines = text.split('\n')
        self.assertEqual(lines[0], '第 3 次口述：60.0 token/秒')
        self.assertEqual(len(lines), 3)
        self.assertFalse([line for line in lines if '移動' in line])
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
        with mock.patch.object(trc.ui_state.app_paths, 'ui_state_path',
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
