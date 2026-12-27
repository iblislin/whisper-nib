# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A switch, a line under it that says what is there, and actions at the right (#439): the words of an input
method on the page 「詞庫」.

    ⬤━ 候選字也用我教過微軟注音的詞          怎麼匯出 [瀏覽]
    已讀取這個檔案，有 128 個詞可以提供。

Fomantic has no form of its own for a switch with an action. The nearest is an item of `ui list` with a `right
floated content` (list.less): text and description at the left, a button floated at the right. fomantic-qt's
`List` has no floated content, so this is a layout of ours with the library's switch and button in it.

The line is as far from its switch with actions as without: the actions stand in the middle of the switch, and
the line keeps to the left of them, as text beside a float. Where they do not fit beside the switch they go
under the line, at the left (the width decides, as in `ActionRowLayout`).
"""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLayout, QWidget

from whispernib.i18n import join_sentences
from whispernib.ui import tokens
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.colour import set_note
from whispernib.ui.widgets.toggle import InkColumn, InkRoom, Toggle


class SwitchLineLayout(QLayout):
    """Two or three items: the switch, the line, the actions. `gap` is under the switch, `beside` at the left
    of the actions."""

    def __init__(self, gap, beside):
        super().__init__()
        self._items, self._gap, self._beside = [], gap, beside
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):  # noqa: N802
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def _plan(self, width):
        """([the place of each item], the height) for `width`."""
        if len(self._items) < 2:            # while it is being built
            return [QRect(0, 0, width, 0)] * len(self._items), 0
        switch, line = self._items[0].sizeHint(), self._items[1]
        actions = self._items[2].sizeHint() if len(self._items) > 2 else None
        left = width if actions is None else width - actions.width() - self._beside
        beside = switch.width() <= left
        above = max(0, (actions.height() - switch.height()) // 2) if actions is not None and beside else 0
        room = left if beside else width
        below = above + switch.height() + self._gap
        tall = line.heightForWidth(room) if line.hasHeightForWidth() else line.sizeHint().height()
        places = [QRect(0, above, min(switch.width(), width), switch.height()), QRect(0, below, room, tall)]
        height = below + tall
        if actions is not None and beside:
            places.append(QRect(width - actions.width(), 0, actions.width(), actions.height()))
            height = max(height, actions.height())
        elif actions is not None:
            places.append(QRect(0, height + self._gap, min(actions.width(), width), actions.height()))
            height += self._gap + actions.height()
        return places, height

    def heightForWidth(self, width):  # noqa: N802
        return self._plan(width)[1]

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        for item, place in zip(self._items, self._plan(rect.width())[0]):
            item.setGeometry(place.translated(rect.topLeft()))

    def sizeHint(self):  # noqa: N802
        if len(self._items) < 2:
            return QSize(0, 0)
        width = self._items[0].sizeHint().width()
        if len(self._items) > 2:
            width += self._beside + self._items[2].sizeHint().width()
        return QSize(width, self._plan(width)[1])

    def minimumSize(self):  # noqa: N802
        """With the actions under the line, so that a narrow window is not made wider."""
        if len(self._items) < 2:
            return QSize(0, 0)
        hints = [self._items[0].minimumSize(), self._items[1].minimumSize()]
        hints += [item.sizeHint() for item in self._items[2:]]
        return QSize(max(hint.width() for hint in hints), hints[0].height() + self._gap + hints[1].height())


class SwitchWithLine(InkRoom):
    """`switch` (a Toggle), `line` (a QLabel, set with `say`) and `actions`, widgets in one row."""

    def __init__(self, title, tip, actions=(), parent=None):
        super().__init__(parent)
        base = max(1, self.fontInfo().pixelSize())
        beside = tokens.px(tokens.ACTION_GAP_EM, base)
        self._tip = tip
        self.switch = Toggle(title)
        self.switch.setToolTip(tip)
        self.line = QLabel()
        self.line.setProperty(ROLE, 'field-note')
        self.line.setTextFormat(Qt.TextFormat.PlainText)
        self.line.setWordWrap(True)
        column = InkColumn(self)            # (the line wraps)
        column.setContentsMargins(0, 0, 0, 0)
        parts = SwitchLineLayout(tokens.px(tokens.LABELS_GAP_EM, base), beside)
        column.addLayout(parts)
        parts.addWidget(self.switch)
        parts.addWidget(self.line)
        if actions:
            self.actions_widget = QWidget()     # (`actions` is a method of QWidget)
            row = QHBoxLayout(self.actions_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(beside)
            for widget in actions:
                row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
            parts.addWidget(self.actions_widget)
        self.say('')

    def say(self, text, level='normal'):
        """The line, 'normal' or 'error' (`set_note`); a screen reader hears it with the switch too."""
        set_note(self.line, text, level)
        self.switch.setAccessibleDescription(join_sentences((text, self._tip)))
