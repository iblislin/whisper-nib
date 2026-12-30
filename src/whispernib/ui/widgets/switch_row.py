# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A switch with a few words at the right end of its row (#439): the words of an input method on the page 「詞庫」.

    ⬤━ 直接讀取微軟注音的詞                              128 個詞

The nearest in Fomantic is an item of `ui list` with a `right floated content` (list.less). fomantic-qt's `List` has
no floated content, so this is a layout of ours with the library's switch in it.
"""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy

from whispernib.i18n import join_sentences
from whispernib.ui import tokens
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.colour import set_note
from whispernib.ui.widgets.toggle import InkRoom, Toggle


class StateLabel(QLabel):
    """One line at the right, with a tooltip. A text that is too wide ends in '…' and is whole in the tooltip."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._said = None           # what `say` got
        self.setProperty(ROLE, 'field-note')
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def say(self, text, detail, level):
        if (text, detail, level) == self._said:
            return
        self._said = text, detail, level
        self.setAccessibleName(text)
        set_note(self, text, level)         # first: an error is bold, so wider
        self._fit()
        self.updateGeometry()

    def _fit(self):
        text, detail, _level = self._said or ('', '', '')
        shown = self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(0, self.width()))
        self.setText(shown)
        self.setToolTip(detail if shown == text else join_sentences((text, detail)))
        if self.toolTip():
            self.setCursor(Qt.CursorShape.WhatsThisCursor)
        else:
            self.unsetCursor()

    def minimumSizeHint(self):  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):  # noqa: N802
        text = self._said[0] if self._said else ''
        return QSize(self.fontMetrics().horizontalAdvance(text), super().sizeHint().height())

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class SwitchRow(InkRoom):
    """`switch` (a Toggle with the tooltip `tip`) and `state` (a StateLabel, set with `say`)."""

    def __init__(self, title, tip, parent=None):
        super().__init__(parent)
        self._tip = tip
        self.switch = Toggle(title)
        self.switch.setToolTip(tip)
        self.state = StateLabel()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(tokens.px(tokens.ACTION_GAP_EM, max(1, self.fontInfo().pixelSize())))
        row.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.state, 1, Qt.AlignmentFlag.AlignVCenter)
        self.say('')

    def say(self, text, detail='', level='normal'):
        """The words at the right end, what their tooltip explains, and 'normal' or 'error' (`set_note`). A screen
        reader hears them with the switch."""
        self.state.say(text, detail, level)
        self.switch.setAccessibleDescription(join_sentences((text, detail, self._tip)))
