# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 診斷 page's repaint counter (#331, `event_counter`), in developer mode only.

「開始」, use the program, 「停止」: then a table of the widgets with the most work, above it how long
was measured and the longest pause. 「複製」 copies all rows as plain text; the page shows the first
`SHOWN_ROWS`. While it counts, nothing here changes, so the page has no work because of it.
"""
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whispernib.event_counter import EventCounter
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui import theme
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.clipboard_calls import copy_text
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui.widgets.table import Table

CONTEXT = 'event_counter_block'
SHOWN_ROWS = 20
TITLE = QT_TRANSLATE_NOOP('event_counter_block', 'Count repaints (for developers)')
START = QT_TRANSLATE_NOOP('event_counter_block', 'Start')
STOP = QT_TRANSLATE_NOOP('event_counter_block', 'Stop')
COPY = QT_TRANSLATE_NOOP('event_counter_block', 'Copy')
TIP = QT_TRANSLATE_NOOP(
    'event_counter_block',
    'Counts how often each widget is painted, laid out, resized, polished and moved, until you press '
    'Stop or close the window. It keeps only the class and the internal name of a widget, never a text.')
IDLE = QT_TRANSLATE_NOOP('event_counter_block', 'Press Start, use the program, then press Stop.')
# measured 2026-12-25: 3 to 10 % more processor time for the same work (every page, scrolled; resized)
RUNNING = QT_TRANSLATE_NOOP('event_counter_block',
                            'Counting. The program is up to 10 % slower meanwhile. Come back here and '
                            'press Stop.')
SUMMARY = QT_TRANSLATE_NOOP('event_counter_block',
                            'Counted for {seconds} s. Longest pause: {pause} ms.')
NOTHING = QT_TRANSLATE_NOOP('event_counter_block', 'No widget had any work.')
MORE = QT_TRANSLATE_NOOP('event_counter_block', 'Rows only in the copied text: {count}')
HEADERS = (QT_TRANSLATE_NOOP('event_counter_block', 'Widget'),
           QT_TRANSLATE_NOOP('event_counter_block', 'Paints'),
           QT_TRANSLATE_NOOP('event_counter_block', 'Layouts'),
           QT_TRANSLATE_NOOP('event_counter_block', 'Resizes'),
           QT_TRANSLATE_NOOP('event_counter_block', 'Polishes'),
           QT_TRANSLATE_NOOP('event_counter_block', 'Moves'))


def tr(text):
    return translate(CONTEXT, text)


def _label(text, role):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty(ROLE, role)
    return label


def summary(result):
    return tr(SUMMARY).format(seconds=f'{result.seconds:.1f}', pause=round(result.longest_pause_ms))


def as_text(result):
    """The whole measurement as plain text: the summary, then one line for each widget."""
    lines = [tr(TITLE), summary(result), '', '\t'.join(tr(title) for title in HEADERS)]
    lines += ['\t'.join(map(str, row)) for row in result.rows] or [tr(NOTHING)]
    return '\n'.join(lines) + '\n'


class EventCounterBlock(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.counter = EventCounter(self, parent=self)
        self.counter.stopped.connect(self._show_result)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = max(1, self.fontInfo().pixelSize())
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        layout.addWidget(DividingHeader(tr(TITLE)))
        row = QHBoxLayout()
        self.start_button = self._button(row, START, 'event_counter_start_button', self.start)
        self.stop_button = self._button(row, STOP, 'event_counter_stop_button', self.counter.stop)
        self.copy_button = self._button(row, COPY, 'event_counter_copy_button', self.copy)
        self.start_button.setToolTip(tr(TIP))
        self.stop_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        row.addStretch(1)
        layout.addLayout(row)
        self.state_label = _label(tr(IDLE), 'count')
        layout.addWidget(self.state_label)
        self.table = Table([tr(title) for title in HEADERS], collapsing=(1, 2, 3, 4, 5),
                           overflow_wrap='anywhere')
        layout.addWidget(self.table)
        self.table.setVisible(False)
        self.more_label = _label('', 'count')
        layout.addWidget(self.more_label)
        self.more_label.setVisible(False)

    @staticmethod
    def _button(row, text, name, slot):
        button = Button(tr(text))
        button.setObjectName(name)
        button.clicked.connect(lambda _checked=False: slot())
        row.addWidget(button)
        return button

    def start(self):
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.copy_button.setEnabled(False)
        self.table.setVisible(False)
        self.more_label.setVisible(False)
        self.state_label.setText(tr(RUNNING))
        # The layouts these changes ask for come first, or they would be counted. One call sends the
        # request of one widget; its layout then posts one to the widget around it.
        widget = self
        while widget is not None:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            widget = widget.parentWidget()
        self.counter.start()

    def _show_result(self):
        result = self.counter.result
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.copy_button.setEnabled(True)
        rows = result.rows
        self.state_label.setText(summary(result) if rows else f'{summary(result)} {tr(NOTHING)}')
        self.table.set_rows([tuple(map(str, row)) for row in rows[:SHOWN_ROWS]])
        self.table.setVisible(bool(rows))
        hidden = len(rows) - SHOWN_ROWS
        self.more_label.setText(tr(MORE).format(count=hidden))
        self.more_label.setVisible(hidden > 0)

    def copy(self):
        if self.counter.result is not None:
            copy_text(as_text(self.counter.result))
