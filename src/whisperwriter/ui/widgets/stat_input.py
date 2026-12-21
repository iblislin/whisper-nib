# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`StatInput`: a read-only number between an icon and its unit (#16, Task Z, #207).

fomantic-qt's `Input` with a label on each side (`ui labeled right labeled input`): the icon
label (`label_icon`, an icon the application draws, with the weight chosen by its physical
size) before the number and the unit label (`right_label`) after it. The statistics of the
修正 page are four of them (#105). The number box centres its text, takes no focus and no
typing; the whole input is one tooltip and one accessible name.
"""
from fomantic_qt.input import Input
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSizePolicy


class StatInput(Input):
    """An icon label, a read-only centred number and a unit label, in one input that fills its
    layout. `field` is the `QLineEdit` that shows the number."""

    def __init__(self, unit, icon=None, parent=None):
        super().__init__(label_icon=icon if icon is not None else QIcon(), right_label=unit,
                         fluid=True, parent=parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)      # a click does not move the focus border
        self.field.setReadOnly(True)
        self.field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        policy = self.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)

    def unit(self):
        return self.right_label_text

    def text(self):
        return self.field.text()

    def setText(self, text):  # noqa: N802
        self.field.setText(text)

    def set_icon(self, icon):
        """Show another icon (a new pixel ratio or font size)."""
        self.label_icon = icon if icon is not None else QIcon()
        self.updateGeometry()
        self.update()

    def number_floor(self, advance):
        """The least width that shows a text `advance` px wide whole: the two labels, the box's
        borders and padding, and the text."""
        f = self.style_now().field
        box = 2 * f.border_width[1] + f.padding[1] + f.padding[3] + advance
        return round(self.label_width() + self.right_label_width() + box)
