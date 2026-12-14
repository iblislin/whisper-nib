# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The dictation-activity calendar heatmap of the 「狀態」 page (#16, user 2026-12-07: PRIMARY blue,
below the table, the last 365 days, no range switching yet).

53 week columns x 7 day rows, weeks start on Monday, the newest day last. A day's colour is one
of 5 levels: level 0 is "nothing dictated", levels 1-4 are the quartiles of the ACTIVE days of
the shown metric (so a little dictation still shows a difference). A tooltip (Fomantic popup
look, the theme's QToolTip) names the date, the weekday and all three numbers of the cell under
the pointer.

Under the grid sit three equal `ui labeled button`s (#73, user 2026-12-08): the 365-day totals of
words (字), dictations (段) and Whisper tokens, each a button with the number and a basic label
with the unit. They are one single-choice group: choosing one (a click, or Left/Right on the
focused group) colours the grid by that metric and makes its button PRIMARY. Their tooltip
carries the number of days with dictation. There is no title and no summary sentence.

The data are `{iso date: counters}` from `daily_stats.DailyStats.snapshot()`. They are fetched
on ONE worker thread (`set_source` + `refresh`), and only while the widget is visible, like the
status page's memory rows; the GUI thread only paints. The geometry and the levels are plain
functions (`geometry`, `thresholds`, `level_of`, ...) so the tests need no pixels.
"""
import datetime
import json
import math
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QVBoxLayout, QWidget

from whisperwriter import app_paths
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import LabeledButtonGroup
from whisperwriter.ui.widgets.colour import popup_text, qcolor
from whisperwriter.ui.widgets.tooltip_popup import hide_tip, show_tip
from whisperwriter.ui import theme

CONTEXT = 'activity_heatmap'
WEEKS = 53                  # 365 days always span 53 Monday-first week columns
DAYS = 365
ROWS = 7

# the three boxes, left to right: (metric, the unit in the box's label)
METRICS = (
    ('words', QT_TRANSLATE_NOOP('activity_heatmap', 'words')),
    ('utterances', QT_TRANSLATE_NOOP('activity_heatmap', 'dictations')),
    ('tokens', QT_TRANSLATE_NOOP('activity_heatmap', 'tokens')),
)
DEFAULT_METRIC = 'words'
DAYS_TIP = QT_TRANSLATE_NOOP(
    'activity_heatmap', '{days} day(s) with dictation in the past 365 days')
TIP = QT_TRANSLATE_NOOP(
    'activity_heatmap', '{date} ({weekday})\n{words} words · {utterances} dictations · {tokens} tokens')
TIP_NONE = QT_TRANSLATE_NOOP('activity_heatmap', '{date} ({weekday})\nno dictation')
MONTHS = (
    QT_TRANSLATE_NOOP('activity_heatmap', 'Jan'), QT_TRANSLATE_NOOP('activity_heatmap', 'Feb'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Mar'), QT_TRANSLATE_NOOP('activity_heatmap', 'Apr'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'May'), QT_TRANSLATE_NOOP('activity_heatmap', 'Jun'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Jul'), QT_TRANSLATE_NOOP('activity_heatmap', 'Aug'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Sep'), QT_TRANSLATE_NOOP('activity_heatmap', 'Oct'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Nov'), QT_TRANSLATE_NOOP('activity_heatmap', 'Dec'),
)
WEEKDAYS = (
    QT_TRANSLATE_NOOP('activity_heatmap', 'Monday'), QT_TRANSLATE_NOOP('activity_heatmap', 'Tuesday'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Wednesday'), QT_TRANSLATE_NOOP('activity_heatmap', 'Thursday'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Friday'), QT_TRANSLATE_NOOP('activity_heatmap', 'Saturday'),
    QT_TRANSLATE_NOOP('activity_heatmap', 'Sunday'),
)
# the row labels: Monday, Wednesday, Friday, Sunday (rows 0, 2, 4, 6)
ROW_LABELS = ((0, QT_TRANSLATE_NOOP('activity_heatmap', 'Mon')),
              (2, QT_TRANSLATE_NOOP('activity_heatmap', 'Wed')),
              (4, QT_TRANSLATE_NOOP('activity_heatmap', 'Fri')),
              (6, QT_TRANSLATE_NOOP('activity_heatmap', 'Sun')))


def tr(text):
    return translate(CONTEXT, text)


# -- the remembered choice ---------------------------------------------------------------------
# The chosen metric survives a restart (#73, user 2026-12-08). It is UI state, not a setting, so
# it is kept the way the correction popup keeps its position: a key in the small JSON
# `app_paths.ui_state_path()`, never in config.yaml (no schema bump, not shown in the settings
# window, not exported).
STATE_KEY = 'heatmap_metric'


def load_metric():
    """The remembered metric; DEFAULT_METRIC when there is none (no file, unreadable, not a
    JSON object, or a value that is not one of METRICS)."""
    try:
        with open(app_paths.ui_state_path(), encoding='utf-8') as f:
            value = json.load(f)[STATE_KEY]
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_METRIC
    return value if isinstance(value, str) and value in dict(METRICS) else DEFAULT_METRIC


def save_metric(metric):
    """Remember `metric`, keeping the other keys of the file. Best effort: failing to write
    must never break the page."""
    path = app_paths.ui_state_path()
    try:
        try:
            with open(path, encoding='utf-8') as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        state[STATE_KEY] = metric
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
    except OSError as e:
        print(f'activity heatmap: could not save the chosen metric: {e}')


# -- pure logic ------------------------------------------------------------------------------

def metric_value(counters, metric):
    """The number a cell stands for. Words are what the user counts as words: Han characters
    plus Latin words (the issue's 字數); the characters in all include punctuation and spaces."""
    if not counters:
        return 0
    if metric == 'words':
        return counters.get('han_chars', 0) + counters.get('latin_words', 0)
    if metric == 'utterances':
        return counters.get('utterances', 0)
    if metric == 'tokens':
        return counters.get('whisper_tokens', 0)
    raise ValueError(f'unknown metric: {metric}')


def first_day(today):
    """The first of the last 365 days."""
    return today - datetime.timedelta(days=DAYS - 1)


def cell_of(day, today):
    """(column, row) of `day` in the grid, or None when it is outside the last 365 days.
    Weeks start on Monday: row 0 is Monday."""
    start = first_day(today)
    if day < start or day > today:
        return None
    first_monday = start - datetime.timedelta(days=start.weekday())
    offset = (day - first_monday).days
    return offset // ROWS, offset % ROWS


def day_of(column, row, today):
    """The date in a cell, or None for a cell before the first day or after today."""
    start = first_day(today)
    first_monday = start - datetime.timedelta(days=start.weekday())
    day = first_monday + datetime.timedelta(days=column * ROWS + row)
    return day if start <= day <= today else None


def thresholds(values):
    """The upper bounds of levels 1-3: the quartiles of the ACTIVE (non-zero) values."""
    active = sorted(v for v in values if v > 0)
    if not active:
        return (0, 0, 0)
    return tuple(active[int(len(active) * fraction)] for fraction in (0.25, 0.5, 0.75))


def level_of(value, bounds):
    """0 for nothing, then 1-4: below the first quartile, from it, from the second, from the
    third. (From, not up to: with ties at the top the busiest day is still the darkest, and
    a lone active day is not the palest.)"""
    if value <= 0:
        return 0
    return 1 + sum(1 for bound in bounds if value >= bound)


def month_labels(today):
    """[(column, month)]: a month is named above the first week column that starts in it (the
    first partial month above column 0)."""
    start = first_day(today)
    labels = [(0, start.month)]
    first_monday = start - datetime.timedelta(days=start.weekday())
    for column in range(1, WEEKS):
        monday = first_monday + datetime.timedelta(days=column * ROWS)
        if monday.day <= ROWS and monday <= today:
            labels.append((column, monday.month))
    return labels


def visible_labels(labels, widths, step, gap):
    """The month labels that fit: scanning from the newest, one is dropped when it would run
    into the next one kept, or past the grid's right edge. `labels` is [(column, text)],
    `widths` their text widths in px."""
    kept, limit, room = [], WEEKS * step, 0       # no gap needed before the grid's own edge
    for (column, text), width in reversed(list(zip(labels, widths))):
        x = column * step
        if x + width + room <= limit:
            kept.append((column, text))
            limit, room = x, gap
    kept.reverse()
    return kept


class Geometry:
    """Where everything is, in logical pixels, for a widget `width` wide."""

    def __init__(self, width, base_px, label_width, text_height):
        self.base = base_px
        self.gap = theme.px(theme.HEATMAP_LABEL_GAP_EM, base_px)
        self.left = label_width + self.gap
        self.text_height = text_height
        free = max(1, width - self.left)
        smallest = theme.px(theme.HEATMAP_STEP_MIN_EM, base_px)
        largest = theme.px(theme.HEATMAP_STEP_MAX_EM, base_px)
        self.step = max(smallest, min(largest, free / WEEKS))
        self.cell = self.step * theme.HEATMAP_CELL_SHARE
        self.top = text_height + self.gap
        # the grid ends with the last row's cell, or with the last row label's text box where
        # that is taller (it is centred on its row, like the paint does): a label is never cut
        # off. The layout's spacing separates the grid from the buttons.
        last_label_row = max(row for row, _text in ROW_LABELS)
        label_bottom = (self.top + last_label_row * self.step + self.cell / 2
                        + self.text_height / 2)
        cells_bottom = self.top + (ROWS - 1) * self.step + self.cell
        self.height = max(int(cells_bottom + 0.5), math.ceil(label_bottom))

    def cell_rect(self, column, row):
        return QRectF(self.left + column * self.step, self.top + row * self.step,
                      self.cell, self.cell)

    def cell_at(self, x, y):
        """(column, row) under a point, or None between cells / outside the grid."""
        column = int((x - self.left) // self.step) if x >= self.left else -1
        row = int((y - self.top) // self.step) if y >= self.top else -1
        if not (0 <= column < WEEKS and 0 <= row < ROWS):
            return None
        return (column, row) if self.cell_rect(column, row).contains(QPointF(x, y)) else None


def level_colours():
    """[level 0 .. 4] as QColors: grey, then PRIMARY mixed with white in four steps."""
    primary, white = qcolor(theme.PRIMARY), QColor('#FFFFFF')
    colours = [qcolor(theme.HEATMAP_EMPTY)]
    for share in theme.HEATMAP_LEVEL_SHARES:
        colours.append(QColor(
            round(white.red() + (primary.red() - white.red()) * share),
            round(white.green() + (primary.green() - white.green()) * share),
            round(white.blue() + (primary.blue() - white.blue()) * share)))
    return colours


# -- the grid --------------------------------------------------------------------------------

class HeatmapGrid(QWidget):
    """The painted part: month names, the grid and the weekday names."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.days = {}
        self.shown = 'words'          # the metric (not `metric`: QPaintDevice has a metric())
        self.today = datetime.date.today
        self._today = self.today()
        self._hover = None            # (column, row) under the pointer
        self.setMouseTracking(True)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    # -- data ------------------------------------------------------------------------------
    def set_data(self, days, metric=None, today=None):
        self.days = dict(days or {})
        if metric is not None:
            self.shown = metric
        self._today = today or self.today()
        self.updateGeometry()
        self.update()

    def set_metric(self, metric):
        self.shown = metric
        self.update()

    def value_on(self, day):
        return metric_value(self.days.get(day.isoformat()), self.shown)

    def values(self):
        """[value of each of the 365 days]"""
        return [self.value_on(self._today - datetime.timedelta(days=n)) for n in range(DAYS)]

    def totals(self):
        """{metric: total over the 365 days} for every metric, whichever one is shown."""
        counters = [self.days.get((self._today - datetime.timedelta(days=n)).isoformat())
                    for n in range(DAYS)]
        return {key: sum(metric_value(c, key) for c in counters) for key, _unit in METRICS}

    def days_with_dictation(self):
        """How many of the 365 days have a dictation (the same test as the tooltip's
        「no dictation」)."""
        return sum(1 for n in range(DAYS)
                   if (self.days.get((self._today - datetime.timedelta(days=n)).isoformat()) or {})
                   .get('utterances'))

    # -- fonts and geometry ----------------------------------------------------------------
    def _base(self):
        return max(1, self.fontInfo().pixelSize())

    def _small_font(self):
        font = QFont(self.font())
        font.setPixelSize(max(1, round(self._base() * theme.HEATMAP_LABEL_FONT_EM)))
        return font

    def _month_name(self, month):
        return tr(MONTHS[month - 1])

    def geometry_for(self, width):
        metrics = QFontMetrics(self._small_font())
        label_width = max(metrics.horizontalAdvance(tr(text)) for _row, text in ROW_LABELS)
        return Geometry(width, self._base(), label_width, metrics.height())

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.geometry_for(width).height

    def minimumSizeHint(self):
        geometry = self.geometry_for(1)
        return QSize(int(geometry.left + WEEKS * geometry.step), geometry.height)

    def sizeHint(self):
        base = self._base()
        width = int(self.geometry_for(1).left + WEEKS * theme.px(theme.HEATMAP_STEP_MAX_EM, base))
        return QSize(width, self.geometry_for(width).height)

    # -- text ------------------------------------------------------------------------------
    def tooltip_for(self, column, row):
        """The popup text of a cell: date, weekday and all three numbers; None outside the range."""
        day = day_of(column, row, self._today)
        if day is None:
            return None
        counters = self.days.get(day.isoformat())
        weekday = tr(WEEKDAYS[day.weekday()])
        if not counters or not counters.get('utterances'):
            return tr(TIP_NONE).format(date=day.isoformat(), weekday=weekday)
        return tr(TIP).format(
            date=day.isoformat(), weekday=weekday,
            words=f"{metric_value(counters, 'words'):,}",
            utterances=f"{metric_value(counters, 'utterances'):,}",
            tokens=f"{metric_value(counters, 'tokens'):,}")

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            geometry = self.geometry_for(self.width())
            cell = geometry.cell_at(event.pos().x(), event.pos().y())
            text = self.tooltip_for(*cell) if cell else None
            if text:
                anchor = geometry.cell_rect(*cell).toRect()
                # the Fomantic popup anchored at the cell (#25); QToolTip when none is installed
                if not show_tip(self, text, anchor):
                    QToolTip.showText(event.globalPos(), popup_text(text, QToolTip.font()), self,
                                      anchor)
            else:
                hide_tip()
                QToolTip.hideText()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):
        cell = self.geometry_for(self.width()).cell_at(event.position().x(), event.position().y())
        if cell is not None and day_of(*cell, self._today) is None:
            cell = None
        if cell != self._hover:
            self._hover = cell
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    # -- painting --------------------------------------------------------------------------
    def paintEvent(self, _event):
        geometry = self.geometry_for(self.width())
        colours = level_colours()
        bounds = thresholds(self.values())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        radius = theme.px(theme.HEATMAP_RADIUS_EM, geometry.base)
        painter.setPen(Qt.NoPen)
        for column in range(WEEKS):
            for row in range(ROWS):
                day = day_of(column, row, self._today)
                if day is None:
                    continue
                painter.setBrush(colours[level_of(self.value_on(day), bounds)])
                painter.drawRoundedRect(geometry.cell_rect(column, row), radius, radius)
        painter.setFont(self._small_font())
        painter.setPen(qcolor(theme.HINT_TEXT))
        metrics = painter.fontMetrics()
        self._paint_months(painter, geometry, metrics)
        for row, text in ROW_LABELS:
            rect = geometry.cell_rect(0, row)
            painter.drawText(QRectF(0, rect.top() - (metrics.height() - rect.height()) / 2,
                                    geometry.left - geometry.gap, metrics.height()),
                             Qt.AlignRight | Qt.AlignVCenter, tr(text))
        if self._hover is not None and day_of(*self._hover, self._today) is not None:
            ring = max(1.0, geometry.step * theme.HEATMAP_RING_SHARE)
            painter.setPen(QPen(qcolor(theme.PRIMARY), ring))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(geometry.cell_rect(*self._hover).adjusted(
                -ring / 2, -ring / 2, ring / 2, ring / 2), radius + ring / 2, radius + ring / 2)
        painter.end()

    def _paint_months(self, painter, geometry, metrics):
        labels = [(column, self._month_name(month)) for column, month in month_labels(self._today)]
        widths = [metrics.horizontalAdvance(text) for _column, text in labels]
        for column, text in visible_labels(labels, widths, geometry.step, geometry.gap):
            painter.drawText(QRectF(geometry.left + column * geometry.step, 0,
                                    metrics.horizontalAdvance(text) + 1, geometry.text_height),
                             Qt.AlignLeft | Qt.AlignVCenter, text)


# -- the widget ------------------------------------------------------------------------------

class _Relay(QObject):
    """Carries a read from the worker thread to the GUI thread (a queued signal) (#116).

    The worker must not emit a signal of the widget: PySide checks the sender is alive, then
    releases the GIL and calls QMetaObject::metacall on it, so a GUI thread deleting the widget
    in that gap left the worker reading freed memory (core 2602666, SIGSEGV in metacall on the
    thread `heatmap_0`). The relay has no parent and the worker holds a reference to it while it
    emits, so the sender cannot be deleted under the emit; the widget's death only disconnects
    the relay, and Qt drops a delivery already queued for it."""
    ready = Signal(object)


class ActivityHeatmap(QWidget):
    """The grid with the three total boxes under it (they choose the metric). `set_source(callable)`
    gives it the `{iso date: counters}` provider; the data are read on a worker thread, never on
    the GUI thread, and only while the widget is visible."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._busy = False
        self._lock = threading.Lock()
        self._relay = _Relay()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='heatmap')
        executor = self._executor
        self.destroyed.connect(lambda *_: executor.shutdown(wait=False))
        gap = theme.px(theme.FIELD_MARGIN_EM, self.fontInfo().pixelSize())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(gap)
        self.grid = HeatmapGrid()
        layout.addWidget(self.grid)
        # three `ui labeled button`s, one equal column each, choosing the metric (#73)
        remembered = load_metric()
        self.metric_group = LabeledButtonGroup(
            [(key, '0', tr(unit)) for key, unit in METRICS], remembered, gap=gap)
        self.metric_group.setObjectName('heatmap_metric')
        self.grid.set_metric(remembered)
        self.metric_group.valueChanged.connect(self._metric_chosen)    # after the first value: no write at build
        layout.addWidget(self.metric_group)
        self._relay.ready.connect(self.set_days)
        self._days = {}
        self._update_totals()

    # -- data ------------------------------------------------------------------------------
    def set_source(self, source):
        self._source = source

    def set_days(self, days, today=None):
        self._days = dict(days or {})
        self.grid.set_data(self._days, self.grid.shown, today)
        self._update_totals()

    def shown_metric(self):
        """words / utterances / tokens (not `metric`: QPaintDevice has a metric())."""
        return self.grid.shown

    def _metric_chosen(self, metric):
        self.grid.set_metric(metric)
        save_metric(metric)

    def select_metric(self, metric):
        """Colour the grid by `metric` and make its button the chosen one."""
        if metric not in self.metric_group.options():
            raise ValueError(f'unknown metric: {metric}')
        self.metric_group.set_value(metric)
        self.grid.set_metric(metric)

    def _update_totals(self):
        totals = self.grid.totals()
        self.metric_group.setToolTip(
            tr(DAYS_TIP).format(days=f'{self.grid.days_with_dictation():,}'))
        for key, _unit in METRICS:
            self.metric_group.set_text(key, f'{totals[key]:,}')

    # -- refreshing, only while visible ----------------------------------------------------
    def refresh(self):
        """Ask for the data on the worker thread. Nothing happens while the widget is not
        visible (another page is shown, the window is hidden or minimised), without a source,
        or while a read is still running."""
        if self._source is None or not self.isVisible():
            return False
        with self._lock:
            if self._busy:
                return False
            self._busy = True
        try:
            self._executor.submit(self._work, self._source, self._relay)
        except RuntimeError:        # shut down
            with self._lock:
                self._busy = False
            return False
        return True

    def _work(self, source, relay):
        # Runs on the worker thread: it touches only Python state of the widget (the lock), never
        # the widget's Qt side, which the GUI thread may be deleting right now; the read goes
        # out through `relay`, which this call keeps alive (#116).
        try:
            days = source()
        except Exception:
            days = None
        with self._lock:
            self._busy = False
        if days is None:
            return
        relay.ready.emit(days)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
