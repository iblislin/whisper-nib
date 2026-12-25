# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the correction view shows for a recording that has no text yet (#296), in the place of its two text
boxes and as high as they are: a message that says so, with the button that transcribes it.

It only shows what it is told; CorrectionPanel asks its source (`CorrectionSource.waiting_facts`).

The sentence stands beside the button, not over it: with the two on lines of their own the message is
higher than the two boxes in the Win+Q window, and lies on the list (144 against 139 px, 2026-12-25).
"""
from collections import namedtuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.message import Message

NOT_YET, RUNNING, FAILED, SILENT = 'not yet', 'running', 'failed', 'silent'
# `state`: one of the four; `refusal`: why the button cannot be pressed now ('' when it can); `failed`: the
# recognition failed before, the program did not just end under it; `too_long`: because of the length
Facts = namedtuple('Facts', 'state refusal failed too_long', defaults=(NOT_YET, '', False, False))

HEADER = QT_TRANSLATE_NOOP('correction_popup', 'This recording has no text yet')
FAILED_HEADER = QT_TRANSLATE_NOOP('correction_popup', 'This recording could not be transcribed')
AUDIO_HERE = QT_TRANSLATE_NOOP('correction_popup', 'The audio is still here.')
TOO_LONG = QT_TRANSLATE_NOOP(
    'correction_popup', 'The server says it is too long. You can send it all the same.')
TEXTS = {
    NOT_YET: QT_TRANSLATE_NOOP(
        'correction_popup', 'The program ended during the transcription. The audio is still here.'),
    FAILED: QT_TRANSLATE_NOOP('correction_popup', 'It did not work this time. The audio is still here.'),
    SILENT: QT_TRANSLATE_NOOP('correction_popup', 'No speech was heard.'),
}
TEXTS[RUNNING] = TEXTS[NOT_YET]
# the audio cannot be read, which the timeline says: nothing to promise and nothing to press
NO_AUDIO = QT_TRANSLATE_NOOP('correction_popup', 'The program ended during the transcription.')
TRANSCRIBE_TEXT = QT_TRANSLATE_NOOP('correction_popup', 'Transcribe')


class WaitingNote(QWidget):
    pressed = Signal()

    def __init__(self, font, height, parent=None):
        """`height`: what the two boxes need at least."""
        super().__init__(parent)
        self._least = height
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.message = Message(translate('correction_popup', HEADER))
        self.message.setFont(font)
        self.button = Button(translate('correction_popup', TRANSCRIBE_TEXT), 'primary')
        self.button.clicked.connect(lambda _checked=False: self.pressed.emit())
        self.message.add_action(self.button)
        self.label = QLabel()
        self.label.setFont(font)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row = self.message.actions
        row.insertWidget(1, self.label, 1)
        row.setStretch(row.count() - 1, 0)      # the label takes the room at the end
        layout.addWidget(self.message)
        layout.addStretch(1)
        self.setMinimumHeight(height)
        # its place is that of the boxes, however high the message would like to be
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)

    def text(self):
        return self.label.text()

    def show_facts(self, facts, readable=True):
        """`readable`: whether the recording's audio is there and can be read."""
        source = TEXTS[facts.state] if readable or facts.state == SILENT else NO_AUDIO
        if facts.failed and facts.state in (NOT_YET, RUNNING):
            source = (TOO_LONG if facts.too_long else AUDIO_HERE) if readable else ''
        elif facts.failed and not readable:
            source = ''
        header = FAILED_HEADER if facts.failed and facts.state != SILENT else HEADER
        self.message.set_header(translate('correction_popup', header))
        self.label.setText(translate('correction_popup', source) if source else '')
        self.button.setVisible(readable and facts.state != SILENT)
        running = facts.state == RUNNING
        self.button.set_loading(running)
        self.button.setEnabled(not running and not facts.refusal)
        self.button.setToolTip(facts.refusal)
        self._keep_whole()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._keep_whole()

    def _keep_whole(self):
        """On a narrow page the sentence takes more lines than there is room for: the page, which scrolls,
        gets a little higher. (The Win+Q window is wide enough.)"""
        self.setMinimumHeight(max(self._least, self.message.heightForWidth(self.width())))
