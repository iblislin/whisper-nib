# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The label statistics of the 「修正」 page (#105, user 2026-12-13, laid out again 2026-12-14): four
read-only numbers and, under them, one ratio bar. Each stat is ONE `ui labeled right labeled input`
(`semantic_qt.labeled_input.LabeledInput` with an icon): a filled label with the stat's icon on the left (the full
title is its tooltip and accessible name, with the number's): the history list's edit and accept
icons for 修正過 and 完全正確, neutral grey Phosphor icons for 已標註 and 錄音總長; the read-only
number; and the unit in a filled label on the right. The four sit in equal columns that use the
whole width (`EqualColumnsLayout`). A number box is never narrower than its text (nor NUMBER_EM), so
a five-digit value is not clipped, and stretches with its column. The bar (`RatioBar`) is the two
shares of 已標註: a blue segment for 修正過 and a green one for 完全正確, no numbers on it; a tooltip
on each segment gives the count and the percentage.

- 已標註: the clips labelled `edit` or `accept` (the training data), counted over the WHOLE
  corrections data, not only the history list. Each clip counts once, by its last label
  (`correction_panel.label_statuses`, corrections.jsonl winning over the weak file).
- 修正過: `edit`; its share of 已標註 is the blue segment of the bar.
- 完全正確: `accept`; its share is the green segment. With nothing labelled the bar is an empty track.
- 錄音總長: the length of the labelled clips' audio, in minutes, read from each wav header
  (the stdlib `wave` module, nothing decoded). Each file name is measured once (DurationCache).

`tally` and `share` are plain functions. The widget reads the labels and the lengths on ONE worker
thread, never the GUI thread, and it reads again, debounced, whenever the shared CorrectionState
reports a label change or a reload, so a label set in the floating popup shows here at once.
"""
import logging
import wave
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QEvent, QSize, QTimer, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionFrame, QVBoxLayout, QWidget

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt.labeled_input import LabeledInput
from whisperwriter.ui import theme
from whisperwriter.ui.correction_panel import (STATUS_ICONS, audio_path, label_statuses,
                                               phosphor_icon, status_icon)
from whisperwriter.ui.ratio_bar import RatioBar
from whisperwriter.ui.widgets.equal_columns_layout import EqualColumnsLayout
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

log = logging.getLogger('label_stats')

# The labels that make a clip training data (edit + accept); weak and exclude are not counted.
LABELLED_ACTIONS = ('edit', 'accept')
CORRECTED_ACTION = 'edit'
EXACT_ACTION = 'accept'

Tally = namedtuple('Tally', 'labelled corrected exact seconds')

# The four items, in order: (key, title, unit). Titles and units are the app's words.
ITEMS = (
    ('labelled', QT_TRANSLATE_NOOP('label_stats', 'Labelled'), QT_TRANSLATE_NOOP('label_stats', 'dictations')),
    ('corrected', QT_TRANSLATE_NOOP('label_stats', 'Corrected'), QT_TRANSLATE_NOOP('label_stats', 'dictations')),
    ('exact', QT_TRANSLATE_NOOP('label_stats', 'Exactly right'), QT_TRANSLATE_NOOP('label_stats', 'dictations')),
    ('total', QT_TRANSLATE_NOOP('label_stats', 'Total audio'), QT_TRANSLATE_NOOP('label_stats', 'minutes')),
)
# The tooltip of each ratio-bar segment: the count and its share of 已標註 ({share} is a whole
# percentage, or an em dash when nothing is labelled, which leaves no segment to point at).
CORRECTED_TIP = QT_TRANSLATE_NOOP('label_stats', 'Corrected {count} dictations ({share}%)')
EXACT_TIP = QT_TRANSLATE_NOOP('label_stats', 'Exactly right {count} dictations ({share}%)')
# The number's box is never narrower than this (about a count of four digits); a longer text
# widens it (#105), see LabelStats._fit_number.
NUMBER_EM = 4.0
# QLineEdit draws its text this far inside its text rect on each side (Qt's own horizontal text
# margin, logical px, not a layout value of ours).
TEXT_MARGIN_PX = 2
# The icons (#105): a stat with a label action carries that action's icon of the history list,
# drawn by the same status_icon helper in the same colour; the two others are neutral Phosphor
# icons in grey (the list's colour for `weak`).
ICON_ACTIONS = {'corrected': CORRECTED_ACTION, 'exact': EXACT_ACTION}
NEUTRAL_ICONS = {'labelled': 'tag', 'total': 'clock'}
NEUTRAL_COLOUR = theme.GREY


def tr(text):
    return translate('label_stats', text)


def tally(statuses, seconds_of):
    """The totals over `statuses` (wav -> action). `seconds_of(wav)` is asked only for the labelled
    clips, so the audio of a weak or excluded clip is never read."""
    labelled = {wav: action for wav, action in statuses.items() if action in LABELLED_ACTIONS}
    return Tally(
        labelled=len(labelled),
        corrected=sum(1 for action in labelled.values() if action == CORRECTED_ACTION),
        exact=sum(1 for action in labelled.values() if action == EXACT_ACTION),
        seconds=sum(seconds_of(wav) for wav in labelled),
    )


def share(part, whole):
    """`part` as a whole percentage of `whole`, or None when there is nothing to divide by."""
    if whole == 0:
        return None
    return round(part * 100 / whole)


def wav_seconds(path):
    """The length of a wav file, from its header alone."""
    with wave.open(path, 'rb') as w:
        rate = w.getframerate()
        return w.getnframes() / rate if rate else 0.0


class DurationCache:
    """The length of each clip, keyed by its file name, so a label change never re-reads every
    file (#105). A clip whose audio is missing counts 0 and is NOT cached (the audio may turn up);
    a file whose header cannot be read counts 0 and is cached (the header will not change).
    Used on the worker thread only."""

    def __init__(self, locate=audio_path, read=wav_seconds):
        self._locate = locate
        self._read = read
        self._seconds = {}

    def seconds(self, wav):
        if wav in self._seconds:
            return self._seconds[wav]
        path = self._locate(wav)
        if path is None:
            return 0.0
        try:
            value = self._read(path)
        except (OSError, EOFError, wave.Error):
            value = 0.0
        self._seconds[wav] = value
        return value


class LabelStats(QWidget):
    """The four totals and the ratio bar under them (#105). Each total is ONE `ui labeled right
    labeled input`: the stat's icon in a filled label on the left (the full title is its tooltip
    and accessible name), the read-only number, and the unit in a filled label on the right. The
    four sit in equal columns that use the whole width (2 x 2 and then one column when the page
    is too narrow, never wider than it), and the bar below them spans the full width: a blue
    segment for 修正過 and a green one for 完全正確, as wide as their shares of 已標註.

    `read` returns wav -> action (default: every labelled clip); `durations` is a DurationCache.
    `debounce_ms` is how long to wait after the last change before reading again."""

    def __init__(self, state, read=None, durations=None, debounce_ms=None, parent=None):
        super().__init__(parent)
        self._read = read or label_statuses
        self._durations = durations or DurationCache()
        self._controls = {}
        self._inputs = {}
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='label-stats')
        executor = self._executor
        self.destroyed.connect(lambda *_: executor.shutdown(wait=False))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(theme.DURATION_FAST_MS if debounce_ms is None else debounce_ms)
        self._timer.timeout.connect(self._submit)
        # #117: the worker delivers a Tally on this relay (queued to the GUI thread), never with
        # a signal of the widget, which the GUI thread may be deleting right now
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._apply)

        self._base = max(1, self.fontInfo().pixelSize())
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(theme.px(theme.FIELD_MARGIN_EM, self._base))
        self._grid = EqualColumnsLayout(spacing=theme.px(theme.FIELD_MARGIN_EM, self._base),
                                        line_spacing=theme.px(theme.LABELS_GAP_EM, self._base))
        page.addLayout(self._grid)
        for key, title, unit in ITEMS:
            self._grid.addWidget(self._item(key, title, unit))
        self.bar = RatioBar((theme.BLUE, theme.GREEN))
        self.bar.setObjectName('label_stats_bar')
        page.addWidget(self.bar)
        self._render_icons()
        self._show_counts(Tally(0, 0, 0, 0.0))

        state.labelChanged.connect(self._changed)
        state.historyChanged.connect(self._changed)
        self._changed()

    def _item(self, key, title, unit):
        """One stat: the read-only number between its icon and its unit. The number and the icon
        both carry the full title as tooltip and accessible name (#105)."""
        side = self.fontMetrics().lineSpacing()
        control = QLineEdit('—')
        control.setObjectName(f'label_stats_{key}')
        control.setReadOnly(True)
        control.setFocusPolicy(Qt.NoFocus)      # a click does not move the focus border
        control.setAlignment(Qt.AlignCenter)    # centred between icon and unit (maintainer 2026-12-14)
        control.setToolTip(tr(title))
        control.setAccessibleName(tr(title))
        self._fit_number(control)
        labeled = LabeledInput(control, tr(unit), icon=QIcon(), icon_side=side)
        labeled.setObjectName(f'label_stats_{key}_input')
        icon = labeled.icon_label
        icon.setObjectName(f'label_stats_{key}_icon')
        icon.setToolTip(tr(title))
        icon.setAccessibleName(tr(title))
        self._controls[key] = control
        self._inputs[key] = labeled
        return labeled

    # -- the icons and the number boxes (#105) ---------------------------------------------
    def event(self, event):
        if event.type() in (QEvent.DevicePixelRatioChange, QEvent.FontChange):
            self.refit()
        return super().event(event)

    def refit(self):
        """The icons and the number boxes follow the font and the screen's pixel ratio."""
        self._base = max(1, self.fontInfo().pixelSize())
        self._render_icons()
        for control in self._controls.values():
            self._fit_number(control)
        self._reflow()

    def _render_icons(self):
        """Each icon one line of the toolbar text tall, drawn for the screen's pixel ratio: the
        weight follows the physical size (ui-design.md)."""
        side = self.fontMetrics().lineSpacing()
        ratio = self.devicePixelRatioF()
        for key, labeled in self._inputs.items():
            if key in ICON_ACTIONS:
                icon = status_icon(ICON_ACTIONS[key], side, ratio)
            else:
                icon = phosphor_icon(NEUTRAL_ICONS[key], NEUTRAL_COLOUR, side, ratio)
            labeled.icon_label.set_icon(icon, side)

    def _fit_number(self, control):
        """The read-only box is NEVER narrower than its text needs (#105): the text's advance plus
        the style's frame, border and padding (the part of the box the text does not get), plus
        Qt's text margin on both sides; and never narrower than NUMBER_EM. Wider than that the
        box stretches with its column, the number stays right-aligned."""
        control.ensurePolished()        # the style sheet's padding is known only once polished
        advance = control.fontMetrics().horizontalAdvance(control.text())
        option = QStyleOptionFrame()
        option.initFrom(control)
        option.rect = control.rect()
        option.lineWidth = control.style().pixelMetric(QStyle.PM_DefaultFrameWidth, option, control)
        text_rect = control.style().subElementRect(QStyle.SubElement.SE_LineEditContents,
                                                   option, control)
        chrome = control.width() - text_rect.width()
        needed = advance + chrome + 2 * TEXT_MARGIN_PX
        control.setMinimumWidth(max(theme.px(NUMBER_EM, self._base), needed))

    # -- what a test or the page reads -----------------------------------------------------
    def control(self, key):
        return self._controls[key]

    def unit(self, key):
        return self._inputs[key].unit()

    def labeled(self, key):
        """The LabeledInput of a stat: its icon label, its box and its unit label."""
        return self._inputs[key]

    def icon(self, key):
        """The label that shows the stat's icon (its tooltip is the stat's title)."""
        return self._inputs[key].icon_label

    def icon_pixmap(self, key):
        """The pixmap the stat's icon label paints, one line tall."""
        label = self.icon(key)
        return label.icon.pixmap(QSize(label.side, label.side))

    def icon_name(self, key):
        """The Phosphor name of the stat's icon."""
        if key in ICON_ACTIONS:
            return STATUS_ICONS[ICON_ACTIONS[key]][0]
        return NEUTRAL_ICONS[key]

    def icon_colour(self, key):
        """The colour token of the stat's icon."""
        if key in ICON_ACTIONS:
            return STATUS_ICONS[ICON_ACTIONS[key]][1]
        return NEUTRAL_COLOUR

    # -- reading ---------------------------------------------------------------------------
    def _changed(self, *_args):
        """A label or the history changed: read again once the changes stop for a moment."""
        self._timer.start()

    def _submit(self):
        try:
            self._executor.submit(self._work, self._read, self._durations, self._relay)
        except RuntimeError:        # shut down with the widget
            pass

    @staticmethod
    def _work(read, durations, relay):
        """On the worker thread: the labels, then the length of each labelled clip. Static on
        purpose: a bound method would make the worker hold the widget, and when that is the last
        reference the widget is destroyed at a moment nobody chose (#131). The result goes out
        through `relay`, which this call keeps alive (#117)."""
        try:
            result = tally(read(), durations.seconds)
        except Exception:
            log.exception('the label statistics could not be read')
            return
        relay.deliver(result)

    def _apply(self, result):
        self._show_counts(result)

    def _show_counts(self, result):
        texts = {
            'labelled': f'{result.labelled:,}',
            'corrected': f'{result.corrected:,}',
            'exact': f'{result.exact:,}',
            'total': f'{result.seconds / 60:,.1f}',
        }
        for key, text in texts.items():
            self._controls[key].setText(text)
            self._fit_number(self._controls[key])
        self.bar.set_counts(result.corrected, result.exact, (
            self._segment_tip(CORRECTED_TIP, result.corrected, result.labelled),
            self._segment_tip(EXACT_TIP, result.exact, result.labelled)))
        self._reflow()

    @staticmethod
    def _segment_tip(template, count, labelled):
        percent = share(count, labelled)
        return tr(template).format(count=f'{count:,}', share='—' if percent is None else percent)

    def _reflow(self):
        """Re-place the stats after a box changed width (#105). A child's size change reaches its
        parent layout only as a queued LayoutRequest, so the grid measured its columns before the
        new widths were in (measured: a 197 px row given 172 px and its unit squeezed). Each
        input is invalidated now, and the layouts are activated at once."""
        for labeled in self._inputs.values():
            labeled.layout().invalidate()
            labeled.layout().activate()
        self.layout().invalidate()
        self.layout().activate()
