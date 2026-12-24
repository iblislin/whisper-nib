# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Number inputs over fomantic-qt's `number_input.NumberInput` (#16, Task Z, #207).

`NumberInput` (whole numbers) and `DecimalInput` (a fixed number of decimals) keep the call
shapes the forms use (`NumberInput(minimum, maximum, step, value, suffix)`, the names of a
`QSpinBox`: `minimum()`, `maximum()`, `setRange()`, `setSpecialValueText()`, `lineEdit()` ...) over
a fomantic-qt input: Fomantic's box, focus and error look, its right label for a unit
(`unit='秒'`: `ui right labeled input`) and its spin button. The wheel changes the value only while
the input has the keyboard focus (fomantic-qt's editor does it); otherwise the page scrolls.

The box fills the width its layout gives, like every input of a form (`fluid`).
"""
from fomantic_qt.number_input import NumberInput as _FomanticNumberInput
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QSizePolicy


class _AnnounceRewrite(QObject):
    """A spin box rewrites its text from its value when it is first shown, with its signals
    blocked, so a validator listening to `textChanged` would keep a stale verdict on half-typed
    text that was just replaced: announce the rewritten text (and only a real rewrite, #88: a
    settled text emitted on every show ran every listener, the settings window's whole
    validation among them, each time a tab was opened)."""

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() != QEvent.Type.Show:
            return False
        line_edit = obj.lineEdit()
        before = line_edit.text()
        obj.event(event)                # the spin box's own show handling, rewrite included
        after = line_edit.text()
        if after != before:
            line_edit.textChanged.emit(after)
        return True


class _EmptyIsAutomatic(QObject):
    """A number whose minimum stands for "automatic" and reads as a text (the special value
    text). Emptying the input chooses it too (a spin box would put the old number back), and a
    click on the text selects all of it, so that the first digit typed replaces it."""

    def __init__(self, number):
        super().__init__(number)
        self.number = number
        number.field.installEventFilter(self)
        number.lineEdit().installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802
        kind = event.type()
        number = self.number
        if kind == QEvent.Type.FocusOut or (
                kind == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            if not number.lineEdit().text():
                number.field.setValue(number.field.minimum())
        elif kind == QEvent.Type.MouseButtonRelease and obj is number.lineEdit():
            if obj.text() == number.field.specialValueText() and not obj.hasSelectedText():
                obj.selectAll()
        return False


class _SpinInput(_FomanticNumberInput):
    """The `QSpinBox` names of a number input, over the editor `field` of fomantic-qt's."""

    def __init__(self, minimum, maximum, step, value, decimals, suffix, unit, parent):
        super().__init__(minimum, maximum, step, value, decimals, unit=unit or None,
                         fluid=True, parent=parent)
        policy = self.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)
        if suffix:
            self.field.setSuffix(suffix)
        self._announce = _AnnounceRewrite(self)
        self.field.installEventFilter(self._announce)

    # -- the spin box's names ----------------------------------------------------------------
    def lineEdit(self):  # noqa: N802
        return self.field.lineEdit()

    def setRange(self, minimum, maximum):  # noqa: N802
        self.field.setRange(minimum, maximum)

    def setSingleStep(self, step):  # noqa: N802
        self.field.setSingleStep(step)

    def singleStep(self):  # noqa: N802
        return self.field.singleStep()

    def setSpecialValueText(self, text):  # noqa: N802
        self.field.setSpecialValueText(text)

    def specialValueText(self):  # noqa: N802
        return self.field.specialValueText()

    def hasAcceptableInput(self):  # noqa: N802
        return self.field.hasAcceptableInput()

    def setSuffix(self, suffix):  # noqa: N802
        self.field.setSuffix(suffix)

    def suffix(self):
        return self.field.suffix()

    def unit(self):
        """The text of the unit label ('' without one)."""
        return self.label_text or ''

    def apply_error_state(self, error):
        """`set_error_state` calls this: the input's own error colours."""
        self.set_error(error)


class NumberInput(_SpinInput):
    """An integer input with an explicit range and step."""

    def __init__(self, minimum=0, maximum=100, step=1, value=None, suffix='', parent=None,
                 unit=None):
        super().__init__(minimum, maximum, step, value, 0, suffix, unit, parent)

    def set_automatic_text(self, text):
        """Make the minimum mean "automatic", shown as `text` (see is_automatic)."""
        self.setSpecialValueText(text)
        self._automatic = _EmptyIsAutomatic(self)

    def is_automatic(self):
        return not self.lineEdit().text() or (self.value() == self.minimum()
                                              and self.lineEdit().text()
                                              == self.specialValueText())


class DecimalInput(_SpinInput):
    """A decimal input with an explicit range, step and number of decimals."""

    def __init__(self, minimum=0.0, maximum=1.0, step=0.1, decimals=2, value=None, suffix='',
                 parent=None, unit=None):
        super().__init__(minimum, maximum, step, value, decimals, suffix, unit, parent)

    def setDecimals(self, decimals):  # noqa: N802
        self.field.setDecimals(decimals)

    def decimals(self):
        return self.field.decimals()


def number_with_unit(minimum, maximum, step, value, unit, decimals=None, parent=None):
    """A NumberInput (or, with `decimals`, a DecimalInput) with its unit in a right label."""
    if decimals is None:
        return NumberInput(minimum, maximum, step, value, parent=parent, unit=unit)
    return DecimalInput(minimum, maximum, step, decimals, value, parent=parent, unit=unit)
