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

The ink margin (fomantic-qt 0.12.0, issue 45): Fomantic paints the knob 0.05rem left of the lane
and gives it a shadow, which a widget can only do inside its own rectangle, so the widget holds a
margin of 1 / 0 / 3-4 / 3 px (top / right / bottom / left) around its label box. A layout must
see the label box, not the margin, or a toggle sits 3 px right of the inputs above and below it
and its row is taller than before. So the size hint is the label box's, and the widget is moved
and enlarged by the margin around the rectangle a layout gives it (`_fit`, run from the move and
resize events): the label box lines up with the column, the knob hangs into the room a form leaves
at its left (a field's padding), as it hangs outside the label in a browser.

`paint_toggle` and `toggle_size` are fomantic-qt's, for an item delegate that draws a toggle in
a cell with no widget behind it (the list editor's toggle column).
"""
from fomantic_qt.checkbox import Checkbox, paint_toggle, toggle_size
from fomantic_qt.form import FormField
from PySide6.QtCore import QRect, QSize, Qt

__all__ = ['Toggle', 'paint_toggle', 'toggle_size']


class Toggle(Checkbox):
    def __init__(self, text='', checked=False, parent=None):
        super().__init__(text, variant='toggle', parent=parent)
        self.setCursor(Qt.PointingHandCursor)
        self._fitting = False
        self._fitted = QRect()       # the geometry `_fit` gave, to tell a layout's own from it
        # A change made while the toggle cannot be seen (a settings page being filled, a window
        # not shown yet) takes effect at once instead of sliding: the slide would be running
        # with nobody to watch it, and a picture grabbed right away would catch it half way.
        self.stateChanged.connect(self._settle_if_hidden)
        if checked:
            self.setChecked(True)

    def _in_label_row(self):
        """A widget of a FormField's label row (`add_label_widget`, #16 F4): the field sizes it
        by its own size hint and places its `box_rect()`, ink margin included, so none of the
        label-box fitting of the module's text applies."""
        return isinstance(self.parentWidget(), FormField)

    def sizeHint(self):  # noqa: N802
        """The label box's size: what a layout should reserve (see the module's text)."""
        hint = super().sizeHint()
        if self._in_label_row():
            return hint
        top, right, bottom, left = self.margins()
        return QSize(hint.width() - left - right, hint.height() - top - bottom)

    def minimumSizeHint(self):  # noqa: N802
        return self.sizeHint()

    def _fit(self):
        """A layout gave the label box's rectangle: take the ink margin around it. The widget's
        rectangle is then bigger than the slot, by the margin on the top, left and bottom."""
        if self._fitting or self.isWindow() or self._in_label_row():
            return          # a window is sized by the platform, a label row by its FormField
        given = self.geometry()
        if given == self._fitted:
            return
        top, right, bottom, left = self.margins()
        self._fitted = QRect(given.x() - left, given.y() - top,
                             given.width() + left + right, given.height() + top + bottom)
        self._fitting = True
        try:
            self.setGeometry(self._fitted)
        finally:
            self._fitting = False

    def moveEvent(self, event):  # noqa: N802
        super().moveEvent(event)
        self._fit()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def keyPressEvent(self, event):
        # Fomantic's checkbox module toggles on Enter as well; the app's windows do not: Enter
        # belongs to the window's default button (OK in the settings window), as it did with a
        # QCheckBox (docs/rewrite-specs/settings_window.md, "Enter presses OK"). Space toggles.
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ControlModifier:
            event.ignore()
            return
        super().keyPressEvent(event)

    def _settle_if_hidden(self, _state):
        if not self.isVisible():
            for track in self.tracks():
                track.jump(track.end)
