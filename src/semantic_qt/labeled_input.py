# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui right labeled input`: an input followed by a filled label carrying its unit (「秒」, 「ms」).

Fomantic 2.9.4: the label is a plain `.ui.label` (#E8E8E8, rgba(0,0,0,.6), bold) with the
labeled-input padding `.78571429em .833em`; the input's right corners are square and its right
border transparent (it turns the focus colour on focus); in the form error state the label is
tinted #ECD1D1 with #9F3A38 text and a #E0B4B4 border. The label is as tall as the input.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from .inputs import DecimalInput, NumberInput
from .stylesheet import ROLE

CONTROL_ROLE = 'labeled-input-control'
LABEL_ROLE = 'input-label'


class LabeledInput(QWidget):
    """`control` (a number input or line edit) with `unit` in a filled label on its right.

    `value()` / `setValue()` and every other attribute the wrapper lacks reach the control,
    so a caller can treat it like the control itself; `set_error_state(labeled, ...)` tints
    the label together with the control.
    """

    def __init__(self, control, unit, parent=None):
        super().__init__(parent)
        self.control = control
        control.setProperty(ROLE, CONTROL_ROLE)
        self.label = QLabel(unit)
        self.label.setProperty(ROLE, LABEL_ROLE)
        self.label.setAlignment(Qt.AlignCenter)
        # Ignored vertically: the label takes the input's height instead of its own.
        self.label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Ignored)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(control, 1)
        layout.addWidget(self.label, 0)
        self.setFocusProxy(control)
        self.setSizePolicy(control.sizePolicy().horizontalPolicy(), QSizePolicy.Fixed)

    def error_parts(self):
        """The widgets `set_error_state` puts into the error state with this one."""
        return [self.control, self.label]

    def unit(self):
        return self.label.text()

    def value(self):
        return self.control.value()

    def setValue(self, value):
        self.control.setValue(value)

    def __getattr__(self, name):
        # Only reached for names QWidget does not have (valueChanged, setRange, ...).
        control = self.__dict__.get('control')
        if control is None:
            raise AttributeError(name)
        return getattr(control, name)


def number_with_unit(minimum, maximum, step, value, unit, decimals=None, parent=None):
    """A NumberInput (or, with `decimals`, a DecimalInput) in a right labeled input."""
    if decimals is None:
        control = NumberInput(minimum, maximum, step, value)
    else:
        control = DecimalInput(minimum, maximum, step, decimals, value)
    return LabeledInput(control, unit, parent)
