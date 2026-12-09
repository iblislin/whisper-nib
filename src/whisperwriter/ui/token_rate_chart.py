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

The geometry (`axis_for`, `x_ticks`, `y_ticks`, `plot_points`) is plain functions, so the tests
need no pixels.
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


# -- the canvas --------------------------------------------------------------------------------

class TokenRateCanvas(QWidget):
    """The painted part: the plot, its grid and the tick names."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rates = []
        self._length = DEFAULT_LENGTH  # the chosen N: the X axis always runs to it
        self._hover = None            # index of the point under the pointer
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # -- data ------------------------------------------------------------------------------
    def set_rates(self, rates, length):
        rates = list(rates or [])
        if rates != self._rates or length != self._length:
            self._rates = rates
            self._length = length
            self._hover = None
            self.update()

    def rates(self):
        return list(self._rates)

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
        return QSize(theme.px(40, self._base()), theme.px(theme.CHART_HEIGHT_EM, self._base()))

    def minimumSizeHint(self):
        return QSize(theme.px(12, self._base()), theme.px(theme.CHART_HEIGHT_EM, self._base()))

    def plot_rect(self):
        """The plot area: room on the left for the Y names, below for the X names, half a name
        at the top and right so the end names are not cut off."""
        metrics = QFontMetrics(self._small_font())
        gap = theme.px(theme.CHART_LABEL_GAP_EM, self._base())
        axis = self.axis()
        left = max(metrics.horizontalAdvance(format_tick(t)) for t in y_ticks(axis.y_max)) + gap
        right = metrics.horizontalAdvance(format_tick(x_ticks(axis.x_max)[-1])) / 2
        top = metrics.height() / 2
        bottom = metrics.height() + gap
        return QRectF(left, top, max(1.0, self.width() - left - right),
                      max(1.0, self.height() - top - bottom))

    # -- text ------------------------------------------------------------------------------
    def _nearest(self, x):
        if not self._rates:
            return None
        points = plot_points(self._rates, self.plot_rect(), self.axis())
        return min(range(len(points)), key=lambda i: abs(points[i][0] - x))

    def tooltip_for(self, index):
        return tr(POINT_TIP).format(index=index + 1, rate=f'{self._rates[index]:.1f}')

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
        if not self._rates:
            painter.drawText(plot, Qt.AlignCenter, tr(EMPTY))
        painter.end()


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
