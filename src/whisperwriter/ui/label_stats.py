# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The label statistics of the 「修正」 page's toolbar (#105, user 2026-12-13): four read-only numbers
with their units, the same look as the status page's totals.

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

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QWidget

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import LabeledInput
from whisperwriter.ui import theme
from whisperwriter.ui.correction_panel import audio_path, label_statuses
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
# The number's box: wide enough for a count such as 12,345 (six characters with the separator).
NUMBER_EM = 4.0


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
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='label-stats')
        executor = self._executor
        self.destroyed.connect(lambda *_: executor.shutdown(wait=False))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(theme.DURATION_FAST_MS if debounce_ms is None else debounce_ms)
        self._timer.timeout.connect(self._submit)
        self.loaded.connect(self._apply)

        base = max(1, self.fontInfo().pixelSize())
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        flow = FlowLayout(self, spacing=theme.px(theme.FIELD_MARGIN_EM, base),
                          line_spacing=theme.px(theme.LABELS_GAP_EM, base))
        flow.setContentsMargins(0, 0, 0, 0)
        for key, title, unit in ITEMS:
            flow.addWidget(self._item(key, title, unit, base))

        state.labelChanged.connect(self._changed)
        state.historyChanged.connect(self._changed)
        self._changed()

    def _item(self, key, title, unit, base):
        """One stat: its title, then the read-only number with its unit, then (for the two shares)
        the percentage in brackets."""
        item = QWidget()
        item.setAttribute(Qt.WA_TranslucentBackground, True)
        row = QHBoxLayout(item)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.px(theme.LABELS_GAP_EM, base))
        row.addWidget(QLabel(tr(title)))
        control = QLineEdit('—')
        control.setObjectName(f'label_stats_{key}')
        control.setReadOnly(True)
        control.setFocusPolicy(Qt.NoFocus)      # a click does not move the focus border
        control.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        control.setFixedWidth(theme.px(NUMBER_EM, base))
        labeled = LabeledInput(control, tr(unit))
        row.addWidget(labeled)
        self._controls[key] = control
        self._inputs[key] = labeled
        if key in ('corrected', 'exact'):
            share_label = QLabel('')
            share_label.setObjectName(f'label_stats_{key}_share')
            row.addWidget(share_label)
            self._shares[key] = share_label
        return item

    # -- what a test or the page reads -----------------------------------------------------
    def control(self, key):
        return self._controls[key]

    def unit(self, key):
        return self._inputs[key].unit()

    def share_text(self, key):
        return self._shares[key].text()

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
        self._controls['labelled'].setText(f'{result.labelled:,}')
        self._controls['corrected'].setText(f'{result.corrected:,}')
        self._controls['exact'].setText(f'{result.exact:,}')
        self._controls['total'].setText(f'{result.seconds / 60:,.1f}')
        for key, part in (('corrected', result.corrected), ('exact', result.exact)):
            percent = share(part, result.labelled)
            text = NO_SHARE if percent is None else f'{percent}%'
            self._shares[key].setText(tr(SHARE_TEXT).format(share=text))
