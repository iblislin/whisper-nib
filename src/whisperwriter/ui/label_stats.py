# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The label statistics of the 「修正」 page's toolbar (#105, user 2026-12-13): four read-only numbers
with their units, the same look as the status page's totals. Each stat's title is an icon (the
full title is its tooltip and accessible name): the history list's edit and accept icons for
修正過 and 完全正確, neutral grey Phosphor icons for 已標註 and 錄音總長. Each number box is as wide
as its text (never narrower than NUMBER_EM), so a five-digit value is not clipped.

- 已標註: the clips labelled `edit` or `accept` (the training data), counted over the WHOLE
  corrections data, not only the history list. Each clip counts once, by its last label
  (`correction_panel.label_statuses`, corrections.jsonl winning over the weak file).
- 修正過: `edit`, with its share of 已標註.
- 完全正確: `accept`, with its share of 已標註. A share with nothing labelled is an em dash.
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

from PySide6.QtCore import QEvent, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QStyle, QStyleOptionFrame, QWidget

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import LabeledInput
from whisperwriter.ui import theme
from whisperwriter.ui.correction_panel import (STATUS_ICONS, audio_path, label_statuses,
                                               phosphor_icon, status_icon)
from whisperwriter.ui.widgets.flow_layout import FlowLayout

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
SHARE_TEXT = QT_TRANSLATE_NOOP('label_stats', '({share})')
NO_SHARE = '—'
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
    """The four totals, each a read-only `ui right labeled input` (the number, then its unit),
    with the share of 已標註 beside 修正過 and 完全正確. The items are one flow: they wrap onto
    the next line when the row is narrow, and each item wraps as a whole.

    `read` returns wav -> action (default: every labelled clip); `durations` is a DurationCache.
    `debounce_ms` is how long to wait after the last change before reading again."""

    loaded = Signal(object)     # a Tally, delivered to the GUI thread by a queued connection

    def __init__(self, state, read=None, durations=None, debounce_ms=None, parent=None):
        super().__init__(parent)
        self._read = read or label_statuses
        self._durations = durations or DurationCache()
        self._controls = {}
        self._inputs = {}
        self._shares = {}
        self._icons = {}
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='label-stats')
        executor = self._executor
        self.destroyed.connect(lambda *_: executor.shutdown(wait=False))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(theme.DURATION_FAST_MS if debounce_ms is None else debounce_ms)
        self._timer.timeout.connect(self._submit)
        self.loaded.connect(self._apply)

        self._base = max(1, self.fontInfo().pixelSize())
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        flow = FlowLayout(self, spacing=theme.px(theme.FIELD_MARGIN_EM, self._base),
                          line_spacing=theme.px(theme.LABELS_GAP_EM, self._base))
        flow.setContentsMargins(0, 0, 0, 0)
        for key, title, unit in ITEMS:
            flow.addWidget(self._item(key, title, unit, self._base))
        self._render_icons()

        state.labelChanged.connect(self._changed)
        state.historyChanged.connect(self._changed)
        self._changed()

    def _item(self, key, title, unit, base):
        """One stat: its icon (the title is its tooltip), then the read-only number with its unit,
        then (for the two shares) the percentage in brackets. The number and the icon both carry
        the full title as tooltip and accessible name (#105)."""
        item = QWidget()
        item.setAttribute(Qt.WA_TranslucentBackground, True)
        row = QHBoxLayout(item)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.px(theme.LABELS_GAP_EM, base))
        icon = QLabel()
        icon.setObjectName(f'label_stats_{key}_icon')
        icon.setToolTip(tr(title))
        icon.setAccessibleName(tr(title))
        row.addWidget(icon)
        control = QLineEdit('—')
        control.setObjectName(f'label_stats_{key}')
        control.setReadOnly(True)
        control.setFocusPolicy(Qt.NoFocus)      # a click does not move the focus border
        control.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        control.setToolTip(tr(title))
        control.setAccessibleName(tr(title))
        self._fit_number(control)
        labeled = LabeledInput(control, tr(unit))
        row.addWidget(labeled)
        self._controls[key] = control
        self._inputs[key] = labeled
        self._icons[key] = icon
        if key in ('corrected', 'exact'):
            share_label = QLabel('')
            share_label.setObjectName(f'label_stats_{key}_share')
            row.addWidget(share_label)
            self._shares[key] = share_label
        return item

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
        for key, label in self._icons.items():
            if key in ICON_ACTIONS:
                icon = status_icon(ICON_ACTIONS[key], side, ratio)
            else:
                icon = phosphor_icon(NEUTRAL_ICONS[key], NEUTRAL_COLOUR, side, ratio)
            label.setPixmap(icon.pixmap(QSize(side, side)))
            label.setFixedSize(side, side)

    def _fit_number(self, control):
        """The read-only box is as wide as its text needs (#105): the text's advance plus the
        style's frame, border and padding (the part of the box the text does not get), plus Qt's
        text margin on both sides; never narrower than NUMBER_EM. The FlowLayout reflows after it."""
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
        control.setFixedWidth(max(theme.px(NUMBER_EM, self._base), needed))

    # -- what a test or the page reads -----------------------------------------------------
    def control(self, key):
        return self._controls[key]

    def unit(self, key):
        return self._inputs[key].unit()

    def labeled(self, key):
        """The LabeledInput of a stat: its box and its unit label."""
        return self._inputs[key]

    def share_text(self, key):
        return self._shares[key].text()

    def icon(self, key):
        """The QLabel that shows the stat's icon (its tooltip is the stat's title)."""
        return self._icons[key]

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
            self._executor.submit(self._work)
        except RuntimeError:        # shut down with the widget
            pass

    def _work(self):
        """On the worker thread: the labels, then the length of each labelled clip."""
        try:
            result = tally(self._read(), self._durations.seconds)
        except Exception:
            log.exception('the label statistics could not be read')
            return
        try:
            self.loaded.emit(result)
        except RuntimeError:        # the widget was deleted while reading
            pass

    def _apply(self, result):
        texts = {
            'labelled': f'{result.labelled:,}',
            'corrected': f'{result.corrected:,}',
            'exact': f'{result.exact:,}',
            'total': f'{result.seconds / 60:,.1f}',
        }
        for key, text in texts.items():
            self._controls[key].setText(text)
            self._fit_number(self._controls[key])
        for key, part in (('corrected', result.corrected), ('exact', result.exact)):
            percent = share(part, result.labelled)
            text = NO_SHARE if percent is None else f'{percent}%'
            self._shares[key].setText(tr(SHARE_TEXT).format(share=text))
        self._reflow()

    def _reflow(self):
        """Re-place the items after a box changed width (#105). A child's size change reaches its
        parent layout only as a queued LayoutRequest, so the FlowLayout measured the rows before
        the new widths were in (measured: a 197 px row given 172 px and its unit squeezed). Each
        row is invalidated now, and the flow is activated at once."""
        # Bottom-up: each row's own layout, then the row, then the flow; each is the top-level
        # layout of its own widget, so activate() re-measures it now and not on the next event.
        for labeled in self._inputs.values():
            labeled.layout().invalidate()
            labeled.layout().activate()
            row = labeled.parentWidget()
            row.layout().invalidate()
            row.layout().activate()
        self.layout().invalidate()
        self.layout().activate()
