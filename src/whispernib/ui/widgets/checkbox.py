# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui checkbox`: fomantic-qt's `Checkbox` (a 17 px box with Fomantic's own check and dash), for a list or
a dialog that ticks entries (#460). A setting is a switch instead (`toggle.py`).

The look, the states and the keys are the library's, with one difference that `Toggle` has in part too:
Enter and Esc belong to the window (the default button of a dialog, the way out of it), as they did with
a QCheckBox. Space toggles.

`setCheckState(Qt.PartiallyChecked)` is the dash. A click then ticks the box, as in Fomantic. While
the signals of the box are blocked, use `setCheckState` and not `setChecked`: only that one restyles the
box without them.
"""
from fomantic_qt.checkbox import Checkbox as FomanticCheckbox
from PySide6.QtCore import Qt

__all__ = ['Checkbox']


class Checkbox(FomanticCheckbox):
    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            event.ignore()
            return
        super().keyPressEvent(event)
