# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui top attached tabular menu` over the parts of one page (#224, the 「詞庫」 page): fomantic-qt's `Menu`
with the keyboard. In Fomantic a tab's `a.item` without an `href` takes no focus, so its menu does
not either; here the menu is one tab stop, Left / Right / Home / End choose, and the chosen tab shows
the focus with the border colour of a focused input.
"""
from fomantic_qt.menu import ItemSpec, Menu
from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtGui import QPainter, QPen

from whisperwriter.ui import tokens
from whisperwriter.ui.widgets.colour import qcolor

FOCUS_INSET_PX = 4      # the focus frame inside the tab, clear of its border


class TabMenu(Menu):
    currentChanged = Signal(int)

    def __init__(self, titles, parent=None):
        super().__init__([ItemSpec(title) for title in titles], 'tabular', active=0, parent=parent)
        self._titles = list(titles)
        self.setFocusPolicy(Qt.TabFocus)        # a click chooses without a focus frame
        self.itemClicked.connect(self.set_current)
        self._name()

    def current(self):
        return self.active_index()

    def set_current(self, index):
        if index == self.active_index() or not 0 <= index < self.count():
            return
        self.set_active_index(index)
        self._name()
        self.currentChanged.emit(index)

    def _name(self):
        index = self.active_index()
        self.setAccessibleName(QCoreApplication.translate(
            'widgets', '{title}, tab {number} of {count}').format(
                title=self._titles[index], number=index + 1, count=self.count()))

    def keyPressEvent(self, event):
        steps = {Qt.Key_Left: self.current() - 1, Qt.Key_Right: self.current() + 1,
                 Qt.Key_Home: 0, Qt.Key_End: self.count() - 1}
        if event.key() not in steps:
            super().keyPressEvent(event)
            return
        self.set_current(steps[event.key()])
        event.accept()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.hasFocus():
            return
        painter = QPainter(self)
        painter.setPen(QPen(qcolor(tokens.FOCUS_INPUT), 1))
        inset = FOCUS_INSET_PX
        painter.drawRect(self.item_rect(self.current()).adjusted(inset, inset, -inset, -inset))
        painter.end()
