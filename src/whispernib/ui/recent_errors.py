# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「最近的錯誤」 on the 診斷 page (0.3.0 #69): the last 50 failures, kept in a small file in the user
data folder (error_log.py) so they are still there after a restart.

A Fomantic `ui table` (ui-design.md: tabular data): the time, the category (GPU, model load,
transcription, paste, network, microphone) and one plain line saying what happened, newest first.
A row's 「詳細」 expands it in place to what to do about it and the full exception and traceback;
its 「複製」 puts the whole entry on the clipboard as plain text, ready to paste into a bug report;
「清除紀錄」 empties the list and the file. A take that was retried on the CPU and went through is
listed too, marked as such.

It is a Qt item view (#110): `ErrorsModel` (below) over the log's entries and, in `error_list`, a
`QListView` whose delegate paints the table, so only the rows on screen are painted and opening or
closing a row changes that row alone. A failure that arrives is inserted on top; nothing is
rebuilt when the page is shown again (#88).

Dev mode only (`simulate.dev_mode()`: `--simulate-error`, `--dev` or WHISPERNIB_DEV=1): a
「觸發測試錯誤」 menu that arms one simulated failure (simulate.py) so each path can be shown
without breaking the real GPU. It is not part of the page otherwise: no setting, no menu item.
`simulateRequested(kind)` tells main.py, which reloads the engine for the `model-load` kind.
"""
from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget,
)

from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.clipboard_calls import copy_text
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui.widgets.left_click_menu import left_click_only
from whispernib import error_log, simulate
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui import error_list, theme
from whispernib.ui.stylesheet import ROLE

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
    'export': QT_TRANSLATE_NOOP('recent_errors', 'export: a file cannot be saved'),
    'skill': QT_TRANSLATE_NOOP('recent_errors', 'skill: the server setup skill cannot be prepared'),
    'skill-remove': QT_TRANSLATE_NOOP(
        'recent_errors', 'skill-remove: the skill cannot be removed from Claude Code'),
    'screen-locked': QT_TRANSLATE_NOOP('recent_errors', 'screen-locked: the screen is locked'),
    'own-window': QT_TRANSLATE_NOOP(
        'recent_errors', 'own-window: a window of WhisperNib is in front'),
    'model-delete': QT_TRANSLATE_NOOP(
        'recent_errors', 'model-delete: a downloaded model cannot be deleted'),
    'clipboard-not-kept': QT_TRANSLATE_NOOP(
        'recent_errors', 'clipboard-not-kept: the old clipboard cannot be restored'),
    'another-window': QT_TRANSLATE_NOOP(
        'recent_errors', 'another-window: another window comes to the front (Windows)'),
    'transcript-delete': QT_TRANSLATE_NOOP(
        'recent_errors', 'transcript-delete: a transcript cannot be deleted'),
    'record-delete': QT_TRANSLATE_NOOP(
        'recent_errors', 'record-delete: a dictation cannot be deleted'),
    'transcript-save': QT_TRANSLATE_NOOP(
        'recent_errors', 'transcript-save: a transcript cannot be saved'),
    'copy-delete': QT_TRANSLATE_NOOP(
        'recent_errors', 'copy-delete: a kept copy of a transcript cannot be deleted'),
    'label-save': QT_TRANSLATE_NOOP('recent_errors', 'label-save: a correction cannot be saved'),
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
    'export': QT_TRANSLATE_NOOP(
        'recent_errors', 'The next file you save (the server setup skill zip) fails as a full disk does.'),
    'skill': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next save or install of the server setup skill fails as a damaged skill file does.'),
    'skill-remove': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next removal of the skill from Claude Code fails as a folder that is in use does.'),
    'screen-locked': QT_TRANSLATE_NOOP(
        'recent_errors', 'The next paste finds the screen locked and leaves the text on the clipboard.'),
    'own-window': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next paste finds a window of WhisperNib in front and leaves the text on the clipboard.'),
    'model-delete': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next deletion of a model fails as a file that is in use does, and removes nothing.'),
    'clipboard-not-kept': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next paste says that what you had copied could not be restored; it is restored all the same.'),
    'another-window': QT_TRANSLATE_NOOP(
        'recent_errors',
        'On Windows the next paste finds another window in front and leaves the text on the clipboard.'),
    'transcript-delete': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next deletion of a transcript fails as a folder that is in use does, and removes nothing.'),
    'record-delete': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next deletion on the Correction page fails as a file that is in use does, and removes nothing.'),
    'transcript-save': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next two times a transcript is saved fail as a full disk does. It is saved 30 seconds later.'),
    'copy-delete': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next deletion of the kept copies fails as a file that is in use does, and removes nothing.'),
    'label-save': QT_TRANSLATE_NOOP(
        'recent_errors',
        'The next correction you save fails as a full disk does. Its text stays in the list.'),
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


def _advice_line(entry):
    """'What to do: ...', '' when the entry has no advice of its own."""
    advice = error_log.entry_advice(entry)
    return tr(ADVICE).format(advice=advice) if advice else ''


def _exception_line(entry):
    """'ExceptionType: message'; only the message of an entry that keeps no type (a failed
    transcript's: the text that is stored with it)."""
    kind = entry.get('error_type')
    return f'{kind}: {entry.get("message")}' if kind else str(entry.get('message'))


def entry_text(entry):
    """The whole entry as plain text, for the clipboard: when, what, what to do, the exception
    and the traceback."""
    lines = [f'{shown_time(entry)} {error_log.category_name(entry["category"])}',
             error_log.entry_summary(entry),
             _advice_line(entry),
             error_log.entry_fallback_note(entry)]
    body = str(entry.get('traceback') or '')
    if not entry.get('error_type'):     # a traceback does not say the text as it is stored
        body = '\n'.join(filter(None, (_exception_line(entry), body)))
    return '\n'.join([line for line in lines if line] + ['', body or _exception_line(entry)])


def detail_lines(entry):
    """What an open row shows under its line: (what to do, the note of a retry on the CPU or '',
    'ExceptionType: message', the traceback)."""
    return (_advice_line(entry),
            error_log.entry_fallback_note(entry) or '',
            _exception_line(entry),
            str(entry.get('traceback') or ''))


def _keys(entries):
    """What identifies each of `entries` (newest first) across refreshes, as its place in the list
    changes: the time, the code and the message, and for failures that look alike (the same
    second, the same message: a retry storm) their ordinal counted OLDEST first, so a newer
    failure arriving on top never renames the ones already listed."""
    seen, keys = {}, []
    for entry in reversed(entries):
        base = (entry.get('time'), entry.get('code'), entry.get('message'))
        keys.append(base + (seen.get(base, 0),))
        seen[base] = seen.get(base, 0) + 1
    keys.reverse()
    return keys


def _row_texts(entry):
    """(time, category, the plain line) of a row, as the table shows them."""
    return shown_time(entry), error_log.category_name(entry['category']), summary_line(entry)


class ErrorsModel(QAbstractListModel):
    """The recent failures as a list model, newest first (`error_list`'s roles).

    `set_entries(entries)` takes the log as it is now and tells the view only what changed: a
    failure that came is inserted on top (and the oldest one that fell off the end of a full list
    removed), an emptied list is a reset, and the same list sends nothing. Which rows are open is
    the model's too (`toggle`), kept by the failure's key, so an open row stays open as newer
    failures push it down."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries = []
        self._keys = []
        self._texts = []        # (time, category, summary) of each row, worked out once
        self._open = set()

    # -- the list ----------------------------------------------------------------------------------
    def entries(self):
        return list(self._entries)

    def set_entries(self, entries):
        entries = list(entries)
        if entries == self._entries:
            return
        keys = _keys(entries)
        news = self._news_on_top(entries, keys)
        if news is None:
            self.beginResetModel()
            self._entries, self._keys = entries, keys
            self._texts = [_row_texts(entry) for entry in entries]
            self._open &= set(keys)
            self.endResetModel()
            return
        kept = len(entries) - news
        if kept < len(self._entries):       # the oldest ones fell off the end of a full list
            self.beginRemoveRows(QModelIndex(), kept, len(self._entries) - 1)
            del self._entries[kept:], self._keys[kept:], self._texts[kept:]
            self.endRemoveRows()
        if news:
            self.beginInsertRows(QModelIndex(), 0, news - 1)
            self._entries[0:0], self._keys[0:0] = entries[:news], keys[:news]
            self._texts[0:0] = [_row_texts(entry) for entry in entries[:news]]
            self.endInsertRows()
        self._open &= set(keys)

    def _news_on_top(self, entries, keys):
        """How many of `entries` are new on top when the rest is the old list (or its head, the
        oldest ones having dropped off); None when it is some other list."""
        if not entries:
            return None
        if not self._entries:
            return len(entries)
        for news in range(len(entries) + 1):
            rest = len(entries) - news
            if rest <= len(self._entries) and keys[news:] == self._keys[:rest] \
                    and entries[news:] == self._entries[:rest]:
                return news if rest else None
        return None

    # -- the rows that are open --------------------------------------------------------------------
    def is_expanded(self, row):
        return 0 <= row < len(self._keys) and self._keys[row] in self._open

    def toggle(self, row):
        """Open a closed row, close an open one; only that row's data changes."""
        if not 0 <= row < len(self._keys):
            return
        self._open ^= {self._keys[row]}
        index = self.index(row)
        self.dataChanged.emit(index, index, [error_list.EXPANDED_ROLE, error_list.DETAIL_ROLE])

    # -- the item model ----------------------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index, role=Qt.DisplayRole):
        row = index.row()
        if not index.isValid() or not 0 <= row < len(self._entries):
            return None
        if role == error_list.SIGNATURE_ROLE:       # asked of every row at every layout: first
            return self._keys[row], self._keys[row] in self._open
        time, category, summary = self._texts[row]
        if role == error_list.TIME_ROLE:
            return time
        if role == error_list.CATEGORY_ROLE:
            return category
        if role in (error_list.SUMMARY_ROLE, Qt.DisplayRole, Qt.ToolTipRole):
            return summary          # the tooltip is the whole line, as the cell's was
        if role == Qt.AccessibleTextRole:
            return f'{time}, {category}, {summary}'
        if role == error_list.EXPANDED_ROLE:
            return self.is_expanded(row)
        if role == error_list.DETAIL_ROLE:
            return detail_lines(self._entries[row]) if self.is_expanded(row) else None
        if role == error_list.KEY_ROLE:
            return self._keys[row]
        return None


def _label(text, role=None):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty(ROLE, role)
    return label


class RecentErrorsBlock(QWidget):
    """The block; see the module docstring.

    log: the ErrorLog to show (default: the app's); dev_mode: whether the test-error menu is
    there (default: simulate.dev_mode())."""

    simulateRequested = Signal(str)

    def __init__(self, log=None, dev_mode=None, parent=None):
        super().__init__(parent)
        self._log = log
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = max(1, self.fontInfo().pixelSize())
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        self.heading = DividingHeader(tr(TITLE))
        layout.addWidget(self.heading)
        buttons = QHBoxLayout()
        self.clear_button = Button(tr(CLEAR), 'red')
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
        self.model = ErrorsModel(self)
        self.table = error_list.ErrorTable([tr(TIME_HEADER), tr(CATEGORY_HEADER), tr(WHAT_HEADER), ''])
        self.view = self.table.view
        self.view.set_labels(tr(DETAILS), tr(COLLAPSE), tr(COPY))
        self.view.setModel(self.model)
        self.view.detailsRequested.connect(self.toggle_details)
        self.view.copyRequested.connect(self.copy_entry)
        layout.addWidget(self.table)
        self.table.setVisible(False)

    # -- the dev menu ------------------------------------------------------------------------------
    def _make_trigger(self, buttons):
        self.trigger_button = Button(tr(TRIGGER))
        self.trigger_button.setObjectName('recent_errors_trigger_button')
        self._trigger_menu = left_click_only(QMenu(self.trigger_button))
        for kind in simulate.KINDS:
            action = QAction(kind_title(kind), self._trigger_menu)
            action.setData(kind)
            action.triggered.connect(lambda _checked=False, k=kind: self._arm(k))
            self._trigger_menu.addAction(action)
        self.trigger_button.set_menu(self._trigger_menu)         # a press opens it under the button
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
        """Show the log as it is now, updating the list in place (#88, #110): a failure that came
        is inserted on top, the oldest one that fell off a full list is removed, a row that is open
        stays open, and the same list as before touches nothing -- not the model, not the view."""
        self.model.set_entries(self.log().entries())
        has_rows = self.model.rowCount() > 0
        self.empty_label.setVisible(not has_rows)
        self.clear_button.setEnabled(has_rows)
        self.table.setVisible(has_rows)

    def row_count(self):
        return self.model.rowCount()

    def header_titles(self):
        return self.table.header.titles()

    # -- actions -----------------------------------------------------------------------------------
    def toggle_details(self, row):
        """Open row `row` to its detail, or close it: only that row changes."""
        self.model.toggle(row)

    def copy_entry(self, row):
        """Put the whole failure of row `row` on the clipboard as plain text."""
        if 0 <= row < self.model.rowCount():
            copy_text(entry_text(self.model.entries()[row]))

    def clear(self):
        self.log().clear()
        self.refresh()
