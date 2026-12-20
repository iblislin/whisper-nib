# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.toggle.checkbox`: a sliding switch with its label text to the right (#198, adopt fomantic-qt).

The widget is fomantic-qt's `Checkbox(variant="toggle")`; this adapter keeps the call shape the
app has always used, `Toggle(text, checked)`, with `isChecked()`, `setChecked()` and `toggled(bool)`
(a `QAbstractButton`: Space toggles, a click on the label toggles, a disabled toggle takes no
input). The look, the slide (300 ms, CSS `ease`), the hover and focus colours and the faded
disabled state are fomantic-qt's, verified against Fomantic-UI 2.9.4 by its own harness; the
sizes follow the root em that `ui.theme.configure_fomantic` gives it (the app font).

`paint_toggle` and `toggle_size` are fomantic-qt's, for an item delegate that draws a toggle in
a cell with no widget behind it (the list editor's toggle column).
"""
import math

from fomantic_qt.checkbox import Checkbox, paint_toggle, toggle_size
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetricsF

__all__ = ['Toggle', 'paint_toggle', 'toggle_size']


class Toggle(Checkbox):
    def __init__(self, text='', checked=False, parent=None):
        super().__init__(text, variant='toggle', parent=parent)
        self.setCursor(Qt.PointingHandCursor)
        # A change made while the toggle cannot be seen (a settings page being filled, a window
        # not shown yet) takes effect at once instead of sliding: the slide would be running
        # with nobody to watch it, and a picture grabbed right away would catch it half way.
        self.stateChanged.connect(self._settle_if_hidden)
        if checked:
            self.setChecked(True)

    def keyPressEvent(self, event):
        # Fomantic's checkbox module toggles on Enter as well; the app's windows do not: Enter
        # belongs to the window's default button (OK in the settings window), as it did with a
        # QCheckBox (docs/rewrite-specs/settings_window.md, "Enter presses OK"). Space toggles.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ControlModifier:
            event.ignore()
            return
        super().keyPressEvent(event)

    def sizeHint(self):
        # TEMPORARY, until fomantic-qt measures the label as it paints it: its size hint adds the
        # FULL-HINTING advance of the text (to match Chromium) while it paints with no hinting, so at
        # the app's font the drawn text is up to 3 px wider than the widget and its last letter is
        # cut off (tests/test_widgets_toggle.py::test_toggle_is_as_wide_as_the_text_it_draws).
        # Remove with the pin bump that fixes it. `minimumSizeHint` is the size hint.
        hint = super().sizeHint()
        drawn = self._label_x() + QFontMetricsF(self.font()).horizontalAdvance(self.text())
        return QSize(max(hint.width(), math.ceil(drawn)), hint.height())

    def _settle_if_hidden(self, _state):
        if not self.isVisible():
            for track in self.tracks():
                track.jump(track.end)
