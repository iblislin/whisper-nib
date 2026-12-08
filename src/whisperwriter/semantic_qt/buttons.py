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

    def add_button(self, button):
        """Append a QPushButton; every button's position in the group is set again."""
        self.layout().addWidget(button)
        self.buttons.append(button)
        count = len(self.buttons)
        for i, each in enumerate(self.buttons):
            if count == 1:
                position = 'only'
            else:
                position = 'first' if i == 0 else 'last' if i == count - 1 else 'middle'
            each.setProperty(GROUP_POSITION, position)
            _repolish(each)
        return button

    def button(self, index):
        return self.buttons[index]

