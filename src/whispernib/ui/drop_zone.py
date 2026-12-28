# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The drop zone of the 「逐字稿」 page (#98, #459): fomantic-qt's `ui placeholder segment` with its `ui icon
header`, which says that recordings can be dropped on the page and which file types it takes. It has no
button: its words name the 「＋」 below it (「加入檔案」), which a keyboard and a screen reader reach.

While a drag is over the page the segment and its header are blue and the words are 「放開以加入佇列」; a
drag of files it does not take makes them red with 「不支援這種檔案」. While the page cannot start a
transcript the header is the disabled one.

With files in the queue the zone is one slim line above the queue. Fomantic has no form for that: it is
a plain `ui segment` with a `ui header` in it, and the same colours.

The zone only shows. The page decides what a drag is (`TranscriptsView`: it owns the drop events,
so the whole page is the target, not only this box) and tells the zone its `state`.

Both forms are built once and one of them is shown, so showing the page again, or the queue filling,
builds nothing (ui-design.md, 'Pages are built once').
"""
from fomantic_qt.header import Header
from fomantic_qt.segment import Segment
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui.widgets.buttons import app_icon

CONTEXT = 'transcripts'

IDLE, OVER, REFUSED = 'idle', 'over', 'refused'
REFUSED_MS = 4000          # how long 「不支援這種檔案」 stays after a drop that held such files

HEADER = QT_TRANSLATE_NOOP('transcripts', 'Drop audio or video files here')
HEADER_OVER = QT_TRANSLATE_NOOP('transcripts', 'Release to add them to the queue')
HEADER_REFUSED = QT_TRANSLATE_NOOP('transcripts', 'This file type is not supported')
TYPES = QT_TRANSLATE_NOOP('transcripts', 'Audio and video files: {types}')
ICON_NAME = 'file-arrow-up'
TEXTS = {IDLE: HEADER, OVER: HEADER_OVER, REFUSED: HEADER_REFUSED}
COLOURS = {IDLE: None, OVER: 'blue', REFUSED: 'red'}


class DropZone(QWidget):
    def __init__(self, extensions, parent=None):
        super().__init__(parent)
        self.setObjectName('transcripts_drop_zone')
        self._state = IDLE
        self._types = translate(CONTEXT, TYPES).format(types=', '.join(extensions))
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        icon = app_icon(ICON_NAME)
        self.segment = Segment(variant='placeholder', width=None, flush=True)
        self.header = self.segment.set_header(self.header_text(), icon, self._types)
        self.strip = Segment(width=None, flush=True)
        # one for each state, one of them shown: the text of a Header cannot be changed
        self.strip_headers = {
            state: Header(translate(CONTEXT, text), size='small', icon=icon, width=None, colour=COLOURS[state])
            for state, text in TEXTS.items()}
        for state, header in self.strip_headers.items():
            header.setAccessibleName(header.text())
            self.strip.content_layout.addWidget(header)
            header.setVisible(state == self._state)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.segment)
        layout.addWidget(self.strip)
        self.strip.hide()
        self._refused_timer = QTimer(self)
        self._refused_timer.setSingleShot(True)
        self._refused_timer.setInterval(REFUSED_MS)
        self._refused_timer.timeout.connect(lambda: self.set_state(IDLE))

    # -- what it looks like ----------------------------------------------------------------------

    def compact(self):
        return self.segment.isHidden()

    def set_compact(self, compact):
        """The slim strip (files in the queue) or the full box (an empty queue)."""
        compact = bool(compact)
        if compact != self.compact():
            goes, comes = (self.segment, self.strip) if compact else (self.strip, self.segment)
            goes.hide()
            comes.show()

    def header_text(self):
        return translate(CONTEXT, TEXTS[self._state])

    def state(self):
        return self._state

    def set_state(self, state):
        """IDLE, OVER (a drag the page will take is over it) or REFUSED (one that it does not take); a drag that
        leaves is told as IDLE."""
        self._refused_timer.stop()
        self._state = state
        self.segment.set_header(self.header_text(), self.header.icon_name(), self._types)
        for part in (self.segment, self.header, self.strip):
            part.set_colour(COLOURS[state])
        for shown in (False, True):         # the old one goes first, so the strip is never two lines high
            for key, header in self.strip_headers.items():
                if (key == state) == shown:
                    header.setVisible(shown)

    def flash_refused(self):
        """「不支援這種檔案」 for a moment: a drop or a choice held files the page does not take."""
        self.set_state(REFUSED)
        self._refused_timer.start()

    def set_available(self, available, reason=''):
        """Greyed (with the reason as its tooltip) while the page cannot start a transcript."""
        self.setEnabled(available)
        for header in (self.header, *self.strip_headers.values()):
            header.set_disabled(not available)
        self.setToolTip('' if available else reason)
