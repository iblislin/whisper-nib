# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The output token rate chart of the 「狀態」 page (#27): a line chart with area fill of tokens per
second for each of the last N dictations, below the facts table and above the memory section.

The Y axis starts at exactly 0; the X axis always runs from dictation 1 to the chosen N, so with
fewer dictations than N the line is shorter and the rest of the axis stays empty. N is one of
50 / 100 / 200 / 500 (`token_rate.LENGTHS`, 100 by default), chosen with a button group and
remembered in `ui-state.json` like the heatmap's metric, not in config.yaml. The data are the
ring of `token_rate.TokenRateStore`, handed over through `set_source(callable(n) -> rates)`; a
read is a copy of at most 500 floats, so it happens on the GUI thread, but only while the page
is visible. It is painted with QPainter, no QtCharts.

Two lines read the data for the user (#95): a dashed horizontal MEDIAN line ("the usual speed",
labelled with its value in the legend) and a rolling-median curve over the last
`token_rate.ROLLING_WINDOW` dictations (the trend: a real change, such as a slower version, shows as
a step). No regression line: the X axis is the count of dictations, not time, and the data mixes
GPU, CPU retries and models. The mean is only in the tooltip text. The numbers come from
`token_rate` (no Qt); a three-entry legend above the plot names the lines.

The geometry (`axis_for`, `x_ticks`, `y_ticks`, `plot_points`, `value_y`, `median_line`,
`legend_rows`) is plain functions, so the tests need no pixels.
"""
import json
import math
import os
from collections import namedtuple

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from whisperwriter import app_paths
from whisperwriter import token_rate
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import ButtonGroup, DividingHeader
from whisperwriter.ui.widgets.colour import popup_text, qcolor
from whisperwriter.ui.widgets.tooltip_popup import hide_tip, show_tip
from whisperwriter.ui import theme

CONTEXT = 'token_rate_chart'
LENGTHS = token_rate.LENGTHS
DEFAULT_LENGTH = token_rate.DEFAULT_LENGTH

HEADING = QT_TRANSLATE_NOOP('token_rate_chart', 'Output token rate')
SUBTITLE = QT_TRANSLATE_NOOP('token_rate_chart', 'Tokens per second, last {n} dictations')
LENGTH_TIP = QT_TRANSLATE_NOOP('token_rate_chart', 'How many recent dictations the chart shows')
EMPTY = QT_TRANSLATE_NOOP('token_rate_chart', 'No dictation with a token count yet')
POINT_TIP = QT_TRANSLATE_NOOP('token_rate_chart', 'Dictation {index}: {rate} tokens/s')
TREND_TIP = QT_TRANSLATE_NOOP('token_rate_chart', 'Rolling median: {value} tokens/s')
MEDIAN_TIP = QT_TRANSLATE_NOOP('token_rate_chart', 'Median of those shown: {value} tokens/s')
MEAN_TIP = QT_TRANSLATE_NOOP('token_rate_chart', 'Mean of those shown: {value} tokens/s')
LEGEND_DATA = QT_TRANSLATE_NOOP('token_rate_chart', 'Each dictation')
LEGEND_TREND = QT_TRANSLATE_NOOP('token_rate_chart', 'Rolling median ({n} dictations)')
LEGEND_MEDIAN = QT_TRANSLATE_NOOP('token_rate_chart', 'Median {value} tokens/s')


def tr(text):
    return translate(CONTEXT, text)


# -- the remembered choice ---------------------------------------------------------------------
# Kept the way the heatmap keeps its metric: a key in the small JSON `app_paths.ui_state_path()`.
STATE_KEY = 'token_rate_length'


def load_length():
    """The remembered length; DEFAULT_LENGTH when there is none (no file, unreadable, not a JSON
    object, or a value that is not one of LENGTHS)."""
    try:
        with open(app_paths.ui_state_path(), encoding='utf-8') as f:
            value = json.load(f)[STATE_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_LENGTH
    if isinstance(value, int) and not isinstance(value, bool) and value in LENGTHS:
        return value
    return DEFAULT_LENGTH


def save_length(length):
    """Remember `length`, keeping the other keys of the file. Best effort: failing to write must
    never break the page."""
    path = app_paths.ui_state_path()
    try:
        try:
            with open(path, encoding='utf-8') as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state[STATE_KEY] = length
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
    except OSError as e:
        print(f'token rate chart: could not save the chosen length: {e}')


# -- pure geometry -----------------------------------------------------------------------------

Axis = namedtuple('Axis', 'x_min x_max y_min y_max')

_CEILINGS = (1, 1.5, 2, 3, 4, 5, 6, 8, 10)      # mantissas the Y axis may end at
_STEPS = (1, 2, 5)                              # mantissas a tick step may have
MAX_TICK_INTERVALS = 5


def nice_ceiling(value):
    """The smallest round number (1, 1.5, 2, 3, 4, 5, 6, 8 times a power of ten) that is not
    below `value`; 1 for anything not above 0."""
    if not (value > 0) or not math.isfinite(value):
        return 1
    exponent = math.floor(math.log10(value))
    for mantissa in _CEILINGS:
        top = mantissa * 10 ** exponent
        if top >= value * (1 - 1e-12):
            return round(top, 10) if exponent < 0 else int(round(top))
    return 10 ** (exponent + 1)


def tick_step(top):
    """A step of 1, 2 or 5 times a power of ten that divides [0, top] into at most
    MAX_TICK_INTERVALS parts."""
    exponent = math.floor(math.log10(top))
    for e in (exponent - 1, exponent, exponent + 1):
        for mantissa in _STEPS:
            step = mantissa * 10 ** e
            if top / step <= MAX_TICK_INTERVALS + 1e-9:
                return step
    return top


def axis_for(rates, length):
    """The frame of `rates` on a chart of `length` dictations: X from dictation 1 to `length`
    whatever the count (fewer dictations leave the rest of the axis empty), Y from exactly 0 to
    a round number above the largest rate."""
    top = max(rates) if rates else 0
    return Axis(1, length, 0, nice_ceiling(top) if rates else 10)


def y_ticks(top):
    """0 and round steps up to `top`."""
    step = tick_step(top)
    count = round(top / step)
    return [round(i * step, 10) for i in range(count + 1)]


def x_ticks(count):
    """Dictation numbers to name under the X axis: 1, then round multiples. Never 0."""
    if count <= 1:
        return [1]
    step = max(1, math.ceil(tick_step(count)))       # whole dictations: never a fractional step
    return [1] + [m for m in range(step, count + 1, step) if m - 1 >= step / 2]


def format_tick(value):
    return f'{value:g}'


def plot_points(rates, plot, axis):
    """[(x, y)] in pixels of dictation 1.. in `plot` (a QRectF): dictation `axis.x_min` is on the
    left edge, the rate `axis.y_min` on the bottom edge, `axis.y_max` on the top edge."""
    width_x = (axis.x_max - axis.x_min) or 1
    width_y = (axis.y_max - axis.y_min) or 1
    return [(plot.left() + (i + 1 - axis.x_min) / width_x * plot.width(),
             plot.bottom() - (rate - axis.y_min) / width_y * plot.height())
            for i, rate in enumerate(rates)]


def value_y(value, plot, axis):
    """The pixel row of the rate `value` in `plot` (the same scale as `plot_points`)."""
    width_y = (axis.y_max - axis.y_min) or 1
    return plot.bottom() - (value - axis.y_min) / width_y * plot.height()


def median_line(rates, plot, axis):
    """((x1, y), (x2, y)) of the median line across the whole `plot`, or None without data."""
    value = token_rate.median(rates)
    if value is None:
        return None
    y = value_y(value, plot, axis)
    return (plot.left(), y), (plot.right(), y)


def trend_points(rates, plot, axis, window=token_rate.ROLLING_WINDOW):
    """[(x, y)] in pixels of the rolling median: one per dictation, on the data's own X."""
    return plot_points(token_rate.rolling_median(rates, window), plot, axis)


def legend_rows(widths, available, gap):
    """Which legend entries (indices into `widths`) go on which row: in order, `gap` between
    two on a row, a new row when the next would pass `available`. An entry wider than a whole row
    still gets a row of its own."""
    rows, row, used = [], [], 0
    for index, width in enumerate(widths):
        need = width if not row else gap + width
        if row and used + need > available:
            rows.append(row)
            row, used, need = [], 0, width
        row.append(index)
        used += need
    if row:
        rows.append(row)
    return rows


DATA, TREND, MEDIAN = 'data', 'trend', 'median'     # the three things a legend entry can name


# -- the canvas --------------------------------------------------------------------------------

class TokenRateCanvas(QWidget):
    """The painted part: the plot, its grid and the tick names."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rates = []
        self._median = None           # the median of the shown rates (#95)
        self._trend = []              # their rolling median, one per rate
        self._length = DEFAULT_LENGTH  # the chosen N: the X axis always runs to it
        self._hover = None            # index of the point under the pointer
        self.setMouseTracking(True)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)          # the legend wraps onto more rows when narrow
        self.setSizePolicy(policy)

    # -- data ------------------------------------------------------------------------------
    def set_rates(self, rates, length):
        rates = list(rates or [])
        if rates != self._rates or length != self._length:
            self._rates = rates
            self._median = token_rate.median(rates)
            self._trend = token_rate.rolling_median(rates)
            self._length = length
            self._hover = None
            self.update()

    def rates(self):
        return list(self._rates)

    def median(self):
        """The median of the shown rates; None without any."""
        return self._median

    def trend(self):
        """The rolling median of the shown rates, one value per rate."""
        return list(self._trend)

    def axis(self):
        return axis_for(self._rates, self._length)

    # -- geometry --------------------------------------------------------------------------
    def _base(self):
        return max(1, self.fontInfo().pixelSize())

    def _small_font(self):
        font = QFont(self.font())
        font.setPixelSize(max(1, round(self._base() * theme.CHART_LABEL_FONT_EM)))
        return font

    def sizeHint(self):
        width = theme.px(40, self._base())
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):
        width = theme.px(12, self._base())
        return QSize(width, self.heightForWidth(width))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        """The plot's height plus the legend's rows at this `width` (the legend wraps)."""
        return theme.px(theme.CHART_HEIGHT_EM, self._base()) + self._legend_block(width)

    def _frame(self):
        """(font metrics, gap, left margin, right margin) of the plot, from the data's axis."""
        metrics = QFontMetrics(self._small_font())
        gap = theme.px(theme.CHART_LABEL_GAP_EM, self._base())
        axis = self.axis()
        left = max(metrics.horizontalAdvance(format_tick(t)) for t in y_ticks(axis.y_max)) + gap
        right = metrics.horizontalAdvance(format_tick(x_ticks(axis.x_max)[-1])) / 2
        return metrics, gap, left, right

    # -- the legend: what each line is -------------------------------------------------------
    def legend_entries(self):
        """[(kind, text)] of the legend, in order. The median's value is part of its text; with no
        data the entries still exist (the space is kept, nothing is drawn)."""
        median = self._median if self._median is not None else 0.0
        return [(DATA, tr(LEGEND_DATA)),
                (TREND, tr(LEGEND_TREND).format(n=token_rate.ROLLING_WINDOW)),
                (MEDIAN, tr(LEGEND_MEDIAN).format(value=f'{median:.1f}'))]

    def _legend_widths(self, metrics):
        base = self._base()
        sample = theme.px(theme.CHART_LEGEND_SWATCH_EM, base)
        gap = theme.px(theme.CHART_LABEL_GAP_EM, base)
        return [sample + gap + metrics.horizontalAdvance(text) + 1
                for _kind, text in self.legend_entries()]

    def _legend_layout(self, width):
        """(rows of entry indices, their widths) for a canvas `width`: the legend starts at the
        plot's left edge and may use the rest."""
        metrics, _gap, left, right = self._frame()
        widths = self._legend_widths(metrics)
        available = max(1, width - left - right)
        gap = theme.px(theme.CHART_LEGEND_GAP_EM, self._base())
        return legend_rows(widths, available, gap), widths

    def _legend_block(self, width):
        """Height of the legend and the gap under it."""
        metrics, gap, _left, _right = self._frame()
        rows, _widths = self._legend_layout(width)
        return len(rows) * metrics.height() + (len(rows) - 1) * (gap // 2) + gap

    def plot_rect(self):
        """The plot area: the legend on top, room on the left for the Y names, below for the X
        names, half a name at the top and right so the end names are not cut off."""
        metrics, gap, left, right = self._frame()
        top = self._legend_block(self.width()) + metrics.height() / 2
        bottom = metrics.height() + gap
        return QRectF(left, top, max(1.0, self.width() - left - right),
                      max(1.0, self.height() - top - bottom))

    # -- the lines the plot holds, in pixels (what paintEvent draws) -----------------------------
    def median_line(self):
        """((x1, y), (x2, y)) of the median line, or None without data."""
        return median_line(self._rates, self.plot_rect(), self.axis())

    def trend_points(self):
        """[(x, y)] of the rolling-median curve, one per dictation."""
        return trend_points(self._rates, self.plot_rect(), self.axis())

    # -- text ------------------------------------------------------------------------------
    def _nearest(self, x):
        if not self._rates:
            return None
        points = plot_points(self._rates, self.plot_rect(), self.axis())
        return min(range(len(points)), key=lambda i: abs(points[i][0] - x))

    def tooltip_for(self, index):
        """The point's rate, then the rolling median there, the median and the MEAN of the shown
        rates, one per line -- the mean is only ever in this text (#95). Plain lines, no blank line
        or bullet: that would make it a structured tip whose TipBody takes the mouse (the
        popup must stay transparent for it, tests/test_tooltip_popup.py)."""
        return '\n'.join([
            tr(POINT_TIP).format(index=index + 1, rate=f'{self._rates[index]:.1f}'),
            tr(TREND_TIP).format(value=f'{self._trend[index]:.1f}'),
            tr(MEDIAN_TIP).format(value=f'{self._median:.1f}'),
            tr(MEAN_TIP).format(value=f'{token_rate.mean(self._rates):.1f}')])

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            index = self._nearest(event.pos().x())
            if index is not None and self.plot_rect().adjusted(
                    -4, -4, 4, 4).contains(QPointF(event.pos())):
                text = self.tooltip_for(index)
                x, y = plot_points(self._rates, self.plot_rect(), self.axis())[index]
                anchor = QRectF(x - 4, y - 4, 8, 8).toRect()    # the point under the pointer
                if not show_tip(self, text, anchor):    # the Fomantic popup (#25)
                    QToolTip.showText(event.globalPos(), popup_text(text, QToolTip.font()), self)
            else:
                hide_tip()
                QToolTip.hideText()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):
        index = self._nearest(event.position().x())
        if index != self._hover:
            self._hover = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    # -- painting --------------------------------------------------------------------------
    def paintEvent(self, _event):
        base = self._base()
        axis = self.axis()
        plot = self.plot_rect()
        points = [QPointF(x, y) for x, y in plot_points(self._rates, plot, axis)]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        hairline = max(1.0, theme.px(theme.CHART_LINE_EM, base) / 2)

        painter.setPen(QPen(qcolor(theme.CHART_GRID), hairline))
        for tick in y_ticks(axis.y_max)[1:]:
            y = plot.bottom() - tick / axis.y_max * plot.height()
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

        if len(points) > 1:
            area = QPainterPath(QPointF(points[0].x(), plot.bottom()))
            for point in points:
                area.lineTo(point)
            area.lineTo(QPointF(points[-1].x(), plot.bottom()))
            area.closeSubpath()
            fill = qcolor(theme.PRIMARY)
            fill.setAlphaF(theme.CHART_AREA_ALPHA)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawPath(area)
            line = QPainterPath(points[0])
            for point in points[1:]:
                line.lineTo(point)
            pen = QPen(qcolor(theme.PRIMARY), max(1.0, theme.px(theme.CHART_LINE_EM, base)))
            pen.setJoinStyle(Qt.RoundJoin)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(line)

        if self._rates:
            self._paint_median(painter, base)
            self._paint_trend(painter, base)

        painter.setPen(QPen(qcolor(theme.CHART_AXIS), hairline))
        painter.drawLine(plot.bottomLeft(), plot.bottomRight())
        painter.drawLine(plot.topLeft(), plot.bottomLeft())

        radius = theme.px(theme.CHART_POINT_EM, base)
        shown = self._hover if self._hover is not None and self._hover < len(points) else (
            0 if len(points) == 1 else None)
        if shown is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(qcolor(theme.PRIMARY))
            painter.drawEllipse(points[shown], radius, radius)

        painter.setFont(self._small_font())
        painter.setPen(qcolor(theme.HINT_TEXT))
        metrics = painter.fontMetrics()
        gap = theme.px(theme.CHART_LABEL_GAP_EM, base)
        for tick in y_ticks(axis.y_max):
            y = plot.bottom() - tick / axis.y_max * plot.height()
            painter.drawText(QRectF(0, y - metrics.height() / 2, plot.left() - gap, metrics.height()),
                             Qt.AlignRight | Qt.AlignVCenter, format_tick(tick))
        for tick in x_ticks(axis.x_max):
            x = plot.left() + (tick - axis.x_min) / ((axis.x_max - axis.x_min) or 1) * plot.width()
            width = metrics.horizontalAdvance(format_tick(tick)) + 2
            painter.drawText(QRectF(x - width / 2, plot.bottom() + gap, width, metrics.height()),
                             Qt.AlignHCenter | Qt.AlignVCenter, format_tick(tick))
        if self._rates:
            self._paint_legend(painter, metrics)
        else:
            painter.drawText(plot, Qt.AlignCenter, tr(EMPTY))
        painter.end()

    # -- the lines and their legend ----------------------------------------------------------
    def _pen(self, kind, base):
        """The pen of a line: the data's, the trend's or the median's (dashed). One place, so
        the legend's sample is the line itself."""
        if kind == MEDIAN:
            pen = QPen(qcolor(theme.CHART_MEDIAN),
                       max(1.0, theme.px(theme.CHART_MEDIAN_LINE_EM, base)))
            pen.setDashPattern(list(theme.CHART_MEDIAN_DASH))
            pen.setCapStyle(Qt.FlatCap)
        elif kind == TREND:
            pen = QPen(qcolor(theme.CHART_TREND),
                       max(1.0, theme.px(theme.CHART_TREND_LINE_EM, base)))
            pen.setCapStyle(Qt.RoundCap)
        else:
            pen = QPen(qcolor(theme.PRIMARY), max(1.0, theme.px(theme.CHART_LINE_EM, base)))
            pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        return pen

    def _paint_median(self, painter, base):
        (x1, y), (x2, _y) = self.median_line()
        painter.setPen(self._pen(MEDIAN, base))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(x1, y), QPointF(x2, y))

    def _paint_trend(self, painter, base):
        points = [QPointF(x, y) for x, y in self.trend_points()]
        painter.setPen(self._pen(TREND, base))
        painter.setBrush(Qt.NoBrush)
        if len(points) == 1:
            painter.drawPoint(points[0])
        elif points:
            curve = QPainterPath(points[0])
            for point in points[1:]:
                curve.lineTo(point)
            painter.drawPath(curve)

    def _paint_legend(self, painter, metrics):
        """One sample of each line, then its name, in rows from the plot's left edge."""
        base = self._base()
        entries = self.legend_entries()
        rows, widths = self._legend_layout(self.width())
        _m, label_gap, left, _right = self._frame()
        sample = theme.px(theme.CHART_LEGEND_SWATCH_EM, base)
        between = theme.px(theme.CHART_LEGEND_GAP_EM, base)
        for row_number, row in enumerate(rows):
            top = row_number * (metrics.height() + label_gap // 2)
            x = float(left)
            for index in row:
                kind, text = entries[index]
                painter.setPen(self._pen(kind, base))
                y = top + metrics.height() / 2
                painter.drawLine(QPointF(x, y), QPointF(x + sample, y))
                painter.setPen(qcolor(theme.HINT_TEXT))
                painter.drawText(QRectF(x + sample + label_gap, top, widths[index], metrics.height()),
                                 Qt.AlignLeft | Qt.AlignVCenter, text)
                x += widths[index] + between


# -- the widget --------------------------------------------------------------------------------

class TokenRateChart(QWidget):
    """The heading, the length choice and the canvas. `set_source(callable(n))` gives it the
    store's last `n` rates; `refresh()` reads them (the status page calls it while visible)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        base = max(1, self.fontInfo().pixelSize())
        gap = theme.px(theme.FIELD_MARGIN_EM, base)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(gap)
        self.header = DividingHeader(tr(HEADING))
        layout.addWidget(self.header)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(gap)
        self.subtitle = QLabel()
        self.subtitle.setTextFormat(Qt.PlainText)
        self.subtitle.setProperty(theme.ROLE, 'field-hint')
        row.addWidget(self.subtitle, 1)
        remembered = load_length()
        self.length_group = ButtonGroup([(n, str(n)) for n in LENGTHS], remembered)
        self.length_group.setObjectName('token_rate_length')
        self.length_group.setToolTip(tr(LENGTH_TIP))
        row.addWidget(self.length_group, 0)
        layout.addLayout(row)
        self.canvas = TokenRateCanvas()
        layout.addWidget(self.canvas)
        self._length = remembered
        self._update_subtitle()
        self.length_group.valueChanged.connect(self._length_chosen)   # after the first value: no write at build

    def length(self):
        return self._length

    def _update_subtitle(self):
        self.subtitle.setText(tr(SUBTITLE).format(n=self._length))

    def _length_chosen(self, length):
        self._length = length
        self._update_subtitle()
        save_length(length)
        self.refresh()

    def set_source(self, source):
        self._source = source

    def refresh(self):
        if self._source is None:
            return
        try:
            rates = self._source(self._length)
        except Exception:
            return
        self.canvas.set_rates(rates, self._length)
