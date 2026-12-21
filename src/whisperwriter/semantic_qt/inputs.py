# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Semantic UI number inputs (the dropdown and the text input moved to `ui/widgets/inputs.py` with
#16, Task F3; the textarea to `ui/widgets/text_area.py`, #207).

PENDING (#207): this module is one of the few left in `semantic_qt/`. fomantic-qt's
`number_input.NumberInput` is the counterpart; the number-input family has not been migrated yet.

Number inputs change their value with the mouse wheel only while they have keyboard focus;
otherwise the wheel event goes to the parent, so scrolling a long form never edits a value by
accident.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox

from whisperwriter.ui.widgets.form_state import FocusFade


class _WheelOnlyWhenFocused:
    """Mixin: ignore wheel events while unfocused so they scroll the page instead."""

    def _init_wheel_guard(self):
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        if not self.hasFocus():
            event.ignore()     # propagates to the parent (the scroll area)
            return
        super().wheelEvent(event)


class _ResyncOnShow:
    """Mixin for spin boxes: QAbstractSpinBox::showEvent rewrites the text from the value
    with its signals blocked, so a validator listening to textChanged would keep a stale
    verdict on half-typed text that was just replaced; announce the rewritten text. Only a
    real rewrite is announced (#88): a settled text emitted on every show ran every listener,
    the settings window's whole validation among them, each time a tab was opened."""

    def showEvent(self, event):
        before = self.lineEdit().text()
        super().showEvent(event)
        after = self.lineEdit().text()
        if after != before:
            self.lineEdit().textChanged.emit(after)


class NumberInput(_ResyncOnShow, _WheelOnlyWhenFocused, QSpinBox):
    """An integer input with an explicit range and step."""

    def __init__(self, minimum=0, maximum=100, step=1, value=None, suffix='', parent=None):
        super().__init__(parent)
        self._init_wheel_guard()
        self.setRange(minimum, maximum)
        self.setSingleStep(step)
        if suffix:
            self.setSuffix(suffix)
        if value is not None:
            self.setValue(int(value))
        FocusFade.install(self)


class DecimalInput(_ResyncOnShow, _WheelOnlyWhenFocused, QDoubleSpinBox):
    """A decimal input with an explicit range, step and number of decimals."""

    def __init__(self, minimum=0.0, maximum=1.0, step=0.1, decimals=2, value=None, suffix='',
                 parent=None):
        super().__init__(parent)
        self._init_wheel_guard()
        self.setDecimals(decimals)
        self.setRange(minimum, maximum)
        self.setSingleStep(step)
        if suffix:
            self.setSuffix(suffix)
        if value is not None:
            self.setValue(float(value))
        FocusFade.install(self)
