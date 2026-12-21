# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The drop zone of the 「逐字稿」 page (#98): a `ui placeholder segment` that says recordings can be
dropped on the page. A light box in a dashed border with a large Phosphor `file-arrow-up` over a
`ui icon header` (「把影音檔拖到這裡開始轉寫」), the file types it takes and 「選擇檔案」, the same
action as the page's 「加入檔案」 button. While a drag is over the page the box changes colour, its
border turns solid and the header reads 「放開以加入佇列」; a drag of files it does not take says
「不支援這種檔案」. With files in the queue it shrinks to one slim line above the queue.

The zone only shows. The page decides what a drag is (`TranscriptsView`: it owns the drop events,
so the whole page is the target, not only this box) and tells the zone its `state`.

One set of widgets: the compact form re-arranges the same icon, header and button (a box layout
that changes direction, the file types hidden), so showing the page again, or the queue filling,
builds nothing (ui-design.md, 'Pages are built once').
"""
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QLabel, QSizePolicy

from whisperwriter.ui.widgets.buttons import Button
from whisperwriter import icons
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.colour import qcolor

CONTEXT = 'transcripts'

IDLE, OVER, REFUSED = 'idle', 'over', 'refused'
REFUSED_MS = 4000          # how long 「不支援這種檔案」 stays after a drop that held such files

HEADER = QT_TRANSLATE_NOOP('transcripts', 'Drop recordings here to start transcribing')
HEADER_OVER = QT_TRANSLATE_NOOP('transcripts', 'Release to add them to the queue')
HEADER_REFUSED = QT_TRANSLATE_NOOP('transcripts', 'This file type is not supported')
TYPES = QT_TRANSLATE_NOOP('transcripts', 'Audio and video files: {types}')
CHOOSE = QT_TRANSLATE_NOOP('transcripts', 'Choose files')
CHOOSE_TIP = QT_TRANSLATE_NOOP('transcripts', 'Choose one or more recordings to transcribe')
ICON_NAME = 'file-arrow-up'
TEXTS = {IDLE: HEADER, OVER: HEADER_OVER, REFUSED: HEADER_REFUSED}


class DropZone(QFrame):
    chooseRequested = Signal()

    def __init__(self, extensions, parent=None):
        super().__init__(parent)
        self.setObjectName('transcripts_drop_zone')
        self._extensions = tuple(extensions)
        self._state = IDLE
        self._compact = False
        self._available = True
        self._reason = ''
        self.setProperty('dropState', IDLE)
        base = max(1, self.fontInfo().pixelSize())
        border = max(1, tokens.px(tokens.DROP_ZONE_BORDER_EM, base))
        self.setStyleSheet(
            f'QFrame#transcripts_drop_zone {{ background: {tokens.BODY_BACKGROUND};'
            f' border: {border}px dashed {tokens.BORDER_HOVER};'
            f' border-radius: {tokens.RADIUS_PX}px; }}'
            f'QFrame#transcripts_drop_zone[dropState="over"] {{'
            f' background: {tokens.SELECTION_BACKGROUND}; border: {border}px solid {tokens.PRIMARY}; }}'
            f'QFrame#transcripts_drop_zone[dropState="refused"] {{'
            f' background: {tokens.ERROR_BACKGROUND}; border: {border}px solid {tokens.ERROR_BORDER};'
            f' }}'
            f'QFrame#transcripts_drop_zone[dropState="refused"] QLabel {{'
            f' color: {tokens.ERROR_TEXT}; }}')
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignCenter)
        self.header_label = QLabel()
        self.header_label.setProperty(ROLE, 'field-label')
        self.header_label.setWordWrap(True)
        self.types_label = QLabel(translate(CONTEXT, TYPES).format(
            types=', '.join(self._extensions)))
        self.types_label.setProperty(ROLE, 'field-hint')
        self.types_label.setWordWrap(True)
        self.choose_button = Button(translate(CONTEXT, CHOOSE))
        self.choose_button.setObjectName('transcripts_choose_button')
        self.choose_button.clicked.connect(lambda _=False: self.chooseRequested.emit())

        self._layout = QBoxLayout(QBoxLayout.TopToBottom, self)
        for widget in (self.icon_label, self.header_label, self.types_label, self.choose_button):
            self._layout.addWidget(widget)
        self._refused_timer = QTimer(self)
        self._refused_timer.setSingleShot(True)
        self._refused_timer.setInterval(REFUSED_MS)
        self._refused_timer.timeout.connect(lambda: self.set_state(IDLE))
        self._arrange()
        self._show_state()

    # -- what it looks like ----------------------------------------------------------------------

    def compact(self):
        return self._compact

    def set_compact(self, compact):
        """The slim strip (files in the queue) or the full box (an empty queue)."""
        compact = bool(compact)
        if compact != self._compact:
            self._compact = compact
            self._arrange()
            self.render_icons()

    def _arrange(self):
        base = max(1, self.fontInfo().pixelSize())
        pad = tokens.px(tokens.SEGMENT_PADDING_EM, base)
        gap = tokens.px(tokens.DROP_ZONE_ICON_GAP_EM, base)
        self.types_label.setVisible(not self._compact)
        if self._compact:
            self._layout.setDirection(QBoxLayout.LeftToRight)
            self._layout.setContentsMargins(pad, pad // 2, pad, pad // 2)
            self._layout.setSpacing(gap)
            for widget in (self.icon_label, self.header_label, self.types_label,
                           self.choose_button):
                self._layout.setAlignment(widget, Qt.Alignment())
            self._layout.setStretchFactor(self.header_label, 1)
            self.header_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.types_label.setAlignment(Qt.AlignLeft)
        else:
            self._layout.setDirection(QBoxLayout.TopToBottom)
            self._layout.setContentsMargins(pad * 2, pad * 2, pad * 2, pad * 2)
            self._layout.setSpacing(gap)
            # the icon and the button keep their size in the middle; the two labels take the
            # whole width and centre their text (a wrapped label squeezed to its hint is clipped)
            for widget in (self.icon_label, self.choose_button):
                self._layout.setAlignment(widget, Qt.AlignHCenter)
            for widget in (self.header_label, self.types_label):
                self._layout.setAlignment(widget, Qt.Alignment())
            self._layout.setStretchFactor(self.header_label, 0)
            self.header_label.setAlignment(Qt.AlignHCenter)
            self.types_label.setAlignment(Qt.AlignHCenter)
        self.updateGeometry()

    def header_text(self):
        return self.header_label.text()

    def state(self):
        return self._state

    def set_state(self, state):
        """IDLE, OVER (a drag the page will take is over it) or REFUSED."""
        self._refused_timer.stop()
        self._state = state
        self._show_state()
        if state == REFUSED:
            self._refused_timer.start()

    def flash_refused(self):
        """「不支援這種檔案」 for a moment: a drop or a choice held files the page does not take."""
        self.set_state(REFUSED)

    def _show_state(self):
        self.setProperty('dropState', self._state)
        self.style().unpolish(self)
        self.style().polish(self)
        self.header_label.setText(translate(CONTEXT, TEXTS[self._state]))
        self.render_icons()

    def set_available(self, available, reason=''):
        """Greyed (with the reason as its tooltip) while the page cannot start a transcript."""
        self._available = available
        self._reason = reason
        self.setEnabled(available)
        self.setToolTip('' if available else reason)
        self.choose_button.setToolTip(
            translate(CONTEXT, CHOOSE_TIP) if available else reason)

    # -- the icon ----------------------------------------------------------------------------------

    def render_icons(self, dpr=None):
        base = max(1, self.fontInfo().pixelSize())
        side = tokens.px(tokens.DROP_ZONE_STRIP_ICON_EM if self._compact
                         else tokens.DROP_ZONE_ICON_EM, base)
        ratio = self.devicePixelRatioF() if dpr is None else dpr
        colour = {IDLE: tokens.BUTTON_TEXT, OVER: tokens.PRIMARY,
                  REFUSED: tokens.ERROR_TEXT}[self._state]
        self.icon_label.setPixmap(icons.pixmap(ICON_NAME, side, qcolor(colour), ratio))
        self.icon_label.setFixedSize(QSize(side, side))
