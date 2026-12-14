# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.buttons` for ACTIONS: buttons that touch, with the inner corners square (button.css).

`ButtonGroup` is the other `ui buttons`: one tab stop that chooses between states. Here every
button is its own action and its own tab stop, e.g. the 「套用」 (grey) and 「確定」 (primary)
pair of a form's action bar. No `or` divider.
"""
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .stylesheet import GROUP_POSITION


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class Buttons(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.buttons = []
        self._hidden = set()        # ids of the buttons not offered now (set_visible)

    def add_button(self, button):
        """Append a QPushButton; every button's position in the group is set again."""
        self.layout().addWidget(button)
        self.buttons.append(button)
        self._refresh_positions()
        return button

    def set_visible(self, button, visible):
        """Show or hide one button of the group (#122: the folder button joins 「匯出…」 only once
        something was exported). The shown buttons keep the group's rounded outer corners."""
        if visible:
            self._hidden.discard(id(button))
        else:
            self._hidden.add(id(button))
        button.setVisible(visible)
        self._refresh_positions()
        self.updateGeometry()

    def _refresh_positions(self):
        """`first` / `middle` / `last` (or `only`) among the shown buttons."""
        shown = [b for b in self.buttons if id(b) not in self._hidden]
        for i, each in enumerate(shown):
            if len(shown) == 1:
                position = 'only'
            else:
                position = 'first' if i == 0 else 'last' if i == len(shown) - 1 else 'middle'
            if each.property(GROUP_POSITION) != position:
                each.setProperty(GROUP_POSITION, position)
                _repolish(each)

    def button(self, index):
        return self.buttons[index]
