# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「最近的錯誤」 on the 診斷 page (0.3.0 #69): the last 50 failures, kept in a small file in the user
data folder (error_log.py) so they are still there after a restart.

A Fomantic `ui table` (ui-design.md: tabular data): the time, the category (GPU, model load,
transcription, paste, network, microphone) and one plain line saying what happened, newest first.
A row's 「詳細」 expands it in place (`semantic_qt.Table` details) to what to do about it and the
full exception and traceback, selectable with the mouse; its 「複製」 puts the whole entry on the
clipboard as plain text, ready to paste into a bug report; 「清除紀錄」 empties the list and the
file. A take that was retried on the CPU and went through is listed too, marked as such.

Dev mode only (`simulate.dev_mode()`: `--simulate-error`, `--dev` or WHISPERNIB_DEV=1): a
「觸發測試錯誤」 menu that arms one simulated failure (simulate.py) so each path can be shown
without breaking the real GPU. It is not part of the page otherwise: no setting, no menu item.
`simulateRequested(kind)` tells main.py, which reloads the engine for the `model-load` kind.
"""
import shiboken6
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget,
)

from whisperwriter import error_log, simulate
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Table
from whisperwriter.ui import theme
from whisperwriter.ui.stylesheet import ROLE

# English source texts (context 'recent_errors'); shown through tr().
TITLE = QT_TRANSLATE_NOOP('recent_errors', 'Recent errors')
EMPTY = QT_TRANSLATE_NOOP('recent_errors', 'No errors recorded')
TIME_HEADER = QT_TRANSLATE_NOOP('recent_errors', 'Time')
CATEGORY_HEADER = QT_TRANSLATE_NOOP('recent_errors', 'Category')
WHAT_HEADER = QT_TRANSLATE_NOOP('recent_errors', 'What happened')
DETAILS = QT_TRANSLATE_NOOP('recent_errors', 'Details')
COLLAPSE = QT_TRANSLATE_NOOP('recent_errors', 'Collapse')
COPY = QT_TRANSLATE_NOOP('recent_errors', 'Copy')
CLEAR = QT_TRANSLATE_NOOP('recent_errors', 'Clear the list')
TRIGGER = QT_TRANSLATE_NOOP('recent_errors', 'Trigger a test error')
WITH_NOTE = QT_TRANSLATE_NOOP('recent_errors', '{summary} ({note})')
ADVICE = QT_TRANSLATE_NOOP('recent_errors', 'What to do: {advice}')

_KIND_TITLES = {
    'cuda-oom': QT_TRANSLATE_NOOP('recent_errors', 'cuda-oom: the GPU runs out of memory'),
    'cuda-device': QT_TRANSLATE_NOOP('recent_errors', 'cuda-device: the GPU is not usable'),
    'model-load': QT_TRANSLATE_NOOP('recent_errors', 'model-load: the model does not load'),
    'paste': QT_TRANSLATE_NOOP('recent_errors', 'paste: the text cannot be pasted'),
    'network': QT_TRANSLATE_NOOP('recent_errors', 'network: the connection is lost'),
    'dead-mic': QT_TRANSLATE_NOOP('recent_errors', 'dead-mic: the microphone sends no sound'),
    'target-gone': QT_TRANSLATE_NOOP(
        'recent_errors', 'target-gone: the window of a continuous dictation was closed'),
    'font': QT_TRANSLATE_NOOP('recent_errors', 'font: the interface font does not load'),
}
_KIND_NOTES = {
    'cuda-oom': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next transcription fails with a GPU out-of-memory error and is retried on the CPU.'),
    'cuda-device': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next transcription fails with an invalid device ordinal and is retried on the CPU.'),
    'model-load': QT_TRANSLATE_NOOP(
        'recent_errors', 'The model is being reloaded now, and this load fails once.'),
    'paste': QT_TRANSLATE_NOOP('recent_errors', 'The next paste fails.'),
    'network': QT_TRANSLATE_NOOP(
        'recent_errors', 'The next transcription fails as if the connection was lost.'),
    'dead-mic': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next recording opens a microphone that sends no sound, and ends after 2 seconds.'),
    'target-gone': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next continuous dictation finds the window it started in closed when it pastes.'),
    'font': QT_TRANSLATE_NOOP(
        'recent_errors', 'The next start of the program cannot load its font and uses the system one.'),
}


def tr(text):
    return translate('recent_errors', text)


def kind_title(kind):
    return tr(_KIND_TITLES[kind])


def kind_note(kind):
    return tr(_KIND_NOTES[kind])


def shown_time(entry):
    """'2026-12-11 10:00:00' from the stored ISO time."""
    return str(entry.get('time', '')).replace('T', ' ')


def summary_line(entry):
    """One plain line: what happened, and that the take was retried on the CPU when it was."""
    summary = error_log.entry_summary(entry)
    if entry.get('fallback') == error_log.FALLBACK_CPU:
        return tr(WITH_NOTE).format(summary=summary, note=error_log.entry_hint(entry))
    return summary


def entry_text(entry):
    """The whole entry as plain text, for the clipboard: when, what, what to do, the exception
    and the traceback."""
    lines = [f'{shown_time(entry)} {error_log.category_name(entry["category"])}',
             error_log.entry_summary(entry),
             tr(ADVICE).format(advice=error_log.entry_advice(entry))]
    note = error_log.entry_fallback_note(entry)
    if note:
        lines.append(note)
    lines += ['', str(entry.get('traceback') or f'{entry.get("error_type")}: {entry.get("message")}')]
    return '\n'.join(lines)


def _key(entry, ordinal=0):
    """What identifies an entry across refreshes (its place in the list changes); `ordinal` tells
    apart failures that look alike (the same second, the same message), counted newest first."""
    return (entry.get('time'), entry.get('code'), entry.get('message'), ordinal)


def _keys(entries):
    """The key of each of `entries` (newest first), alike ones told apart by their ordinal."""
    seen, keys = {}, []
    for entry in entries:
        base = _key(entry)[:3]
        keys.append(base + (seen.get(base, 0),))
        seen[base] = seen.get(base, 0) + 1
    return keys


def _label(text, role=None, selectable=False):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty(ROLE, role)
    if selectable:
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


class RecentErrorsBlock(QWidget):
    """The block; see the module docstring.

    log: the ErrorLog to show (default: the app's); dev_mode: whether the test-error menu is
    there (default: simulate.dev_mode())."""

    simulateRequested = Signal(str)

    def __init__(self, log=None, dev_mode=None, parent=None):
        super().__init__(parent)
        self._log = log
        self._expanded = set()
        self._entries = []
        self._row_keys = []
        self._shown = None      # (entries, expanded flags) the table was built from; None: never
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = max(1, self.fontInfo().pixelSize())
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        self.title_label = _label(tr(TITLE), 'field-label')
        layout.addWidget(self.title_label)
        buttons = QHBoxLayout()
        self.clear_button = QPushButton(tr(CLEAR))
        self.clear_button.setObjectName('recent_errors_clear_button')
        self.clear_button.clicked.connect(self.clear)
        buttons.addWidget(self.clear_button)
        self.trigger_button = None
        self._trigger_menu = None
        if simulate.dev_mode() if dev_mode is None else dev_mode:
            self._make_trigger(buttons)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.armed_label = _label('', 'count')
        self.armed_label.setVisible(False)
        layout.addWidget(self.armed_label)
        self.empty_label = _label(tr(EMPTY), 'count')
        layout.addWidget(self.empty_label)
        self.table = Table([tr(TIME_HEADER), tr(CATEGORY_HEADER), tr(WHAT_HEADER), ''],
                           stretch=(3, 2, 6, 3))
        layout.addWidget(self.table)

    # -- the dev menu ------------------------------------------------------------------------------
    def _make_trigger(self, buttons):
        self.trigger_button = QPushButton(tr(TRIGGER))
        self.trigger_button.setObjectName('recent_errors_trigger_button')
        self._trigger_menu = QMenu(self.trigger_button)
        for kind in simulate.KINDS:
            action = QAction(kind_title(kind), self._trigger_menu)
            action.setData(kind)
            action.triggered.connect(lambda _checked=False, k=kind: self._arm(k))
            self._trigger_menu.addAction(action)
        self.trigger_button.setMenu(self._trigger_menu)
        buttons.addWidget(self.trigger_button)

    def trigger_actions(self):
        """The menu's actions, one per simulate.KINDS, each carrying its kind as data."""
        return self._trigger_menu.actions() if self._trigger_menu is not None else []

    def _arm(self, kind):
        simulate.arm(kind)
        self.armed_label.setText(kind_note(kind))
        self.armed_label.setVisible(True)
        self.simulateRequested.emit(kind)

    # -- the list ----------------------------------------------------------------------------------
    def log(self):
        return self._log if self._log is not None else error_log.default()

    def refresh(self):
        """Show the log as it is now. An expanded row stays expanded (the list is read again).

        Built once (#88): the table is rebuilt only when what it shows changed (an entry came or
        went, or a row was expanded or collapsed). Revisiting the page with the same list touches
        nothing: rebuilding 50 rows (~350 widgets, each polished and laid out) took half a second
        on every visit."""
        entries = self.log().entries()
        row_keys = _keys(entries)
        expanded = tuple(key in self._expanded for key in row_keys)
        shown = (entries, expanded)
        if shown == self._shown:
            return
        self._shown = shown
        self._entries = entries
        self._row_keys = row_keys
        rows, details = [], {}
        for index, entry in enumerate(self._entries):
            rows.append((shown_time(entry), error_log.category_name(entry['category']),
                         summary_line(entry), self._actions(index, entry)))
            if self._row_keys[index] in self._expanded:
                details[index] = self._detail(entry)
        self.table.set_rows(rows, details=details)
        self.empty_label.setVisible(not self._entries)
        self.clear_button.setEnabled(bool(self._entries))
        self.table.setVisible(bool(self._entries))

    def _actions(self, index, entry):
        cell = QWidget()
        row = QHBoxLayout(cell)
        row.setContentsMargins(0, 0, 0, 0)
        details = QPushButton(tr(COLLAPSE if self._row_keys[index] in self._expanded else DETAILS))
        details.setObjectName(f'recent_error_details_{index}')
        details.clicked.connect(lambda _checked=False, i=index: self._toggle(i))
        copy = QPushButton(tr(COPY))
        copy.setObjectName(f'recent_error_copy_{index}')
        copy.clicked.connect(lambda _checked=False, e=entry: self._copy(e))
        row.addWidget(details)
        row.addWidget(copy)
        return cell

    def _detail(self, entry):
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_label(tr(ADVICE).format(advice=error_log.entry_advice(entry))))
        note = error_log.entry_fallback_note(entry)
        if note:
            layout.addWidget(_label(note))
        layout.addWidget(_label(f'{entry.get("error_type")}: {entry.get("message")}',
                                selectable=True))
        trace = _label(str(entry.get('traceback') or ''), selectable=True)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(theme.BASE_FONT_PT)
        trace.setFont(font)
        layout.addWidget(trace)
        return box

    def _button(self, prefix, index):
        cell = self.table.cell_widget(index, 3)
        if cell is None or not shiboken6.isValid(cell):
            return None
        return cell.findChild(QPushButton, f'{prefix}_{index}')

    def details_button(self, index):
        """The 「詳細」 / 「收合」 button of row `index`."""
        return self._button('recent_error_details', index)

    def copy_button(self, index):
        """The 「複製」 button of row `index`."""
        return self._button('recent_error_copy', index)

    # -- actions -----------------------------------------------------------------------------------
    def _toggle(self, index):
        key = self._row_keys[index]
        if key in self._expanded:
            self._expanded.discard(key)
        else:
            self._expanded.add(key)
        self.refresh()

    def _copy(self, entry):
        QApplication.clipboard().setText(entry_text(entry))

    def clear(self):
        self._expanded.clear()
        self.log().clear()
        self.refresh()
