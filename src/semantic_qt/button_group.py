# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.buttons`: a segmented group of buttons choosing one of a few states.

The selected option is a primary button. The group is one keyboard stop: Tab focuses it,
Left/Right (and Home/End) move the selection, and the selected button shows the primary
focus colour while the group has focus. No `or` divider: that is for choosing between
actions, not between states.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

from .stylesheet import GROUP_FOCUS, GROUP_POSITION, PRIMARY_VARIANT, VARIANT


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class ButtonGroup(QWidget):
    valueChanged = Signal(object)

    def __init__(self, options, value=None, parent=None):
        """options: values, or (value, label) pairs."""
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._values = []
        self.buttons = []
        options = [o if isinstance(o, tuple) else (o, str(o)) for o in options]
        for i, (option_value, label) in enumerate(options):
            button = QPushButton(label)
            button.setFocusPolicy(Qt.NoFocus)      # the group is the keyboard stop
            button.setCheckable(True)
            if len(options) == 1:
                position = 'only'
            else:
                position = 'first' if i == 0 else 'last' if i == len(options) - 1 else 'middle'
            button.setProperty(GROUP_POSITION, position)
            button.clicked.connect(lambda _checked=False, v=option_value: self._select(v, user=True))
            layout.addWidget(button)
            self._values.append(option_value)
            self.buttons.append(button)
        self._index = -1
        self.set_value(value if value in self._values else (self._values[0] if self._values else None))

    def options(self):
        return list(self._values)

    def value(self):
        return self._values[self._index] if self._index >= 0 else None

    def set_value(self, value):
        self._select(value, user=False)

    def currentText(self):
        """The selected label (compatibility with QComboBox-style callers)."""
        return self.buttons[self._index].text() if self._index >= 0 else ''

    def _select(self, value, user):
        if value not in self._values:
            return
        index = self._values.index(value)
        changed = index != self._index
        self._index = index
        for i, button in enumerate(self.buttons):
            selected = i == index
            button.setChecked(selected)
            button.setProperty(VARIANT, PRIMARY_VARIANT if selected else None)
            button.setProperty(GROUP_FOCUS, selected and self.hasFocus())
            _repolish(button)
        if user:
            self.setFocus(Qt.MouseFocusReason)
        if changed:
            self.valueChanged.emit(value)

    def keyPressEvent(self, event):
        key = event.key()
        if not self._values:
            return super().keyPressEvent(event)
        if key in (Qt.Key_Left, Qt.Key_Up):
            self._select(self._values[max(0, self._index - 1)], user=False)
        elif key in (Qt.Key_Right, Qt.Key_Down):
            self._select(self._values[min(len(self._values) - 1, self._index + 1)], user=False)
        elif key == Qt.Key_Home:
            self._select(self._values[0], user=False)
        elif key == Qt.Key_End:
            self._select(self._values[-1], user=False)
        else:
            super().keyPressEvent(event)

    def _refresh_focus_look(self):
        for i, button in enumerate(self.buttons):
            button.setProperty(GROUP_FOCUS, i == self._index and self.hasFocus())
            _repolish(button)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._refresh_focus_look()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._refresh_focus_look()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.EnabledChange:
            for button in self.buttons:
                button.setEnabled(self.isEnabled())
