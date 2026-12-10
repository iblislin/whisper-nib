# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.buttons`: a segmented group of buttons choosing one of a few states.

The selected option is a primary button. The group is one keyboard stop: Tab focuses it,
Left/Right (and Home/End) move the selection, and the selected button shows the primary
focus colour while the group has focus. No `or` divider: that is for choosing between
actions, not between states.

`attached='top'` is Fomantic's `top attached buttons` (0.2.1 #59): the group takes the width it
is given, each button an equal share (`.ui.attached.buttons { display: flex }`), and only its
outer top corners are round, so an `AttachedSegment` can sit right under it.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

from .stylesheet import ATTACHED, GROUP_FOCUS, GROUP_POSITION, PRIMARY_VARIANT, VARIANT


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class ButtonGroup(QWidget):
    valueChanged = Signal(object)

    def __init__(self, options, value=None, parent=None, attached=None):
        """options: values, or (value, label) pairs. attached: None, or 'top'."""
        super().__init__(parent)
        self.attached = attached
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding if attached else QSizePolicy.Maximum,
                           QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._values = []
        self.buttons = []
        options = [o if isinstance(o, tuple) else (o, str(o)) for o in options]
        for option_value, label in options:
            button = QPushButton(label)
            button.setFocusPolicy(Qt.NoFocus)      # the group is the keyboard stop
            button.setCheckable(True)
            if attached:
                button.setProperty(ATTACHED, attached)
            button.clicked.connect(lambda _checked=False, v=option_value: self._select(v, user=True))
            layout.addWidget(button, 1 if attached else 0)
            self._values.append(option_value)
            self.buttons.append(button)
        self._index = -1
        self._disabled = set()       # options that cannot be chosen (set_option_enabled)
        self._hidden = set()         # options not offered now (set_option_visible)
        self._refresh_positions()
        self.set_value(value if value in self._values else (self._values[0] if self._values else None))

    def options(self):
        return list(self._values)

    def set_option_enabled(self, value, enabled, tooltip=''):
        """Grey one option out (`.ui.disabled.button`) with the reason as its tooltip. The
        selection is left alone: a stored value stays selected even while it is greyed."""
        if value not in self._values:
            return
        if enabled:
            self._disabled.discard(value)
        else:
            self._disabled.add(value)
        button = self.buttons[self._values.index(value)]
        button.setEnabled(enabled and self.isEnabled())
        button.setToolTip(tooltip)

    def set_option_visible(self, value, visible):
        """Show or hide one option's button (an option not offered now, #51). The visible
        buttons keep the group's rounded outer corners; arrow keys skip a hidden option. The
        selection is left alone."""
        if value not in self._values:
            return
        if visible:
            self._hidden.discard(value)
        else:
            self._hidden.add(value)
        self.buttons[self._values.index(value)].setVisible(visible)
        self._refresh_positions()
        self.updateGeometry()

    def visible_options(self):
        return [v for v in self._values if v not in self._hidden]

    def _refresh_positions(self):
        """`first` / `middle` / `last` (or `only`) among the visible buttons."""
        shown = [b for v, b in zip(self._values, self.buttons) if v not in self._hidden]
        for i, button in enumerate(shown):
            if len(shown) == 1:
                position = 'only'
            else:
                position = 'first' if i == 0 else 'last' if i == len(shown) - 1 else 'middle'
            if button.property(GROUP_POSITION) != position:
                button.setProperty(GROUP_POSITION, position)
                _repolish(button)

    def _step(self, start, direction):
        """The nearest choosable option from `start` in `direction` (or the current one)."""
        i = start
        while 0 <= i < len(self._values):
            if self._values[i] not in self._disabled and self._values[i] not in self._hidden:
                return self._values[i]
            i += direction
        return self.value()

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
            self._select(self._step(self._index - 1, -1), user=False)
        elif key in (Qt.Key_Right, Qt.Key_Down):
            self._select(self._step(self._index + 1, 1), user=False)
        elif key == Qt.Key_Home:
            self._select(self._step(0, 1), user=False)
        elif key == Qt.Key_End:
            self._select(self._step(len(self._values) - 1, -1), user=False)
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
            for value, button in zip(self._values, self.buttons):
                button.setEnabled(self.isEnabled() and value not in self._disabled)
