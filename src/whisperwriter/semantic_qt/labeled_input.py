# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui right labeled input`: an input followed by a filled label carrying its unit (「秒」, 「ms」).

Fomantic 2.9.4: the label is a plain `.ui.label` (#E8E8E8, rgba(0,0,0,.6), bold) with the
labeled-input padding `.78571429em .833em`; the input's right corners are square and its right
border transparent (it turns the focus colour on focus); in the form error state the label is
tinted #ECD1D1 with #9F3A38 text and a #E0B4B4 border. The label is as tall as the input.

A label on BOTH sides is `ui labeled right labeled input` (an icon label first, the unit label
last): the input's four corners are square and both its side borders transparent (#105).
"""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from .inputs import DecimalInput, NumberInput
from .stylesheet import ROLE

CONTROL_ROLE = 'labeled-input-control'
LABEL_ROLE = 'input-label'
# `ui labeled input`: the label comes first (before the input), so the square corners and the
# transparent border seam are on the input's LEFT side.
LEFT_CONTROL_ROLE = 'left-labeled-input-control'
LEFT_LABEL_ROLE = 'left-input-label'
# A label on both sides: the input has square corners and a transparent seam on each side.
BOTH_CONTROL_ROLE = 'both-labeled-input-control'


class LabeledInput(QWidget):
    """`control` (a number input or line edit) with `unit` in a filled label on its right, and,
    when `icon` is given, a filled label holding only that icon on its LEFT (`ui labeled right
    labeled input`; `icon_side` is the icon's logical px). `icon_label` is the left label, or None.

    `value()` / `setValue()` and every other attribute the wrapper lacks reach the control,
    so a caller can treat it like the control itself; `set_error_state(labeled, ...)` tints
    the labels together with the control.
    """

    def __init__(self, control, unit, parent=None, icon=None, icon_side=None):
        super().__init__(parent)
        self.control = control
        control.setProperty(ROLE, CONTROL_ROLE if icon is None else BOTH_CONTROL_ROLE)
        self.label = QLabel(unit)
        self.label.setProperty(ROLE, LABEL_ROLE)
        self.label.setAlignment(Qt.AlignCenter)
        # Ignored vertically: the label takes the input's height instead of its own.
        self.label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Ignored)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.icon_label = None
        if icon is not None:
            self.icon_label = IconLabel(icon, icon_side)
            layout.addWidget(self.icon_label, 0)
        layout.addWidget(control, 1)
        layout.addWidget(self.label, 0)
        self.setFocusProxy(control)
        self.setSizePolicy(control.sizePolicy().horizontalPolicy(), QSizePolicy.Fixed)

    def error_parts(self):
        """The widgets `set_error_state` puts into the error state with this one."""
        parts = [self.control, self.label]
        if self.icon_label is not None:
            parts.append(self.icon_label)
        return parts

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


class IconLabel(QLabel):
    """The filled label of a `ui labeled input` that holds only an icon (label.css .ui.label with
    the labeled-input padding): an empty label the stylesheet pads, with `icon` painted in the
    middle of its content box, greyed while the label is disabled."""

    def __init__(self, icon, side, parent=None):
        super().__init__('', parent)
        self.icon = icon if icon is not None else QIcon()
        self.side = int(side)
        self.setProperty(ROLE, LEFT_LABEL_ROLE)
        self.setAlignment(Qt.AlignCenter)
        # An invisible pixmap of the icon's size makes QLabel's own size hint the icon plus the
        # stylesheet's padding and border; the icon itself is painted in paintEvent.
        blank = QPixmap(self.side, self.side)
        blank.fill(Qt.transparent)
        self.setPixmap(blank)
        # Ignored vertically: the label takes the input's height instead of its own.
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Ignored)

    def set_icon(self, icon, side):
        """Show another icon (a new pixel ratio or font size): the label is resized to fit it."""
        self.icon = icon if icon is not None else QIcon()
        self.side = int(side)
        blank = QPixmap(self.side, self.side)
        blank.fill(Qt.transparent)
        self.setPixmap(blank)
        self.updateGeometry()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)       # background, border, radii and padding of the stylesheet
        target = QRect(0, 0, self.side, self.side)
        target.moveCenter(self.contentsRect().center())
        painter = QPainter(self)
        self.icon.paint(painter, target, Qt.AlignCenter,
                        QIcon.Normal if self.isEnabled() else QIcon.Disabled)
        painter.end()


class IconPrefixedInput(QWidget):
    """`ui labeled input`: `control` (a dropdown or a line edit) after a filled label that holds
    only `icon` (Fomantic input.css `.ui.labeled.input > .label:first-child`).

    Like `LabeledInput`, every attribute the wrapper lacks reaches the control, and the error
    state tints the label together with the control (`set_error_state`). `side` is the icon's
    logical px (1em of the base font; label.css).
    """

    def __init__(self, control, icon, side, parent=None):
        super().__init__(parent)
        self.control = control
        control.setProperty(ROLE, LEFT_CONTROL_ROLE)
        self.label = IconLabel(icon, side)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.label, 0)
        layout.addWidget(control, 1)
        self.setFocusProxy(control)
        self.setSizePolicy(control.sizePolicy().horizontalPolicy(), QSizePolicy.Fixed)

    def error_parts(self):
        return [self.control, self.label]

    def __getattr__(self, name):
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
