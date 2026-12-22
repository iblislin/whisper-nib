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
and enlarged by the margin around the rectangle a layout gives it (`InkOverhang`): the label box
lines up with the column and the knob hangs outside it, as it hangs outside the label in a browser.

Unlike a browser, Qt cuts a child at the edge of its parent, and of every ancestor (#249). The
overhang shows only where the parent has that room beside the toggle: inside a padding, or after
another control. A container that is as narrow as the toggle, with no padding of its own, has to
hang over its own slot as well, up to an ancestor that has the room (a `Field`, a page): make it an
`InkRoom`. `tests/test_toggle_ink.py` looks at every toggle of the app and fails when one is cut.

All of this is the app's until fomantic-qt #55 (FormField places a control by its `box_rect()` and
gives its ink margin room). Then `_ToggleForm` and the margins of `_Host` in `form.py` go, and so does
`Toggle.moveEvent`; an `InkRoom` outside a FormField goes when #55 has a helper for it.

`paint_toggle` and `toggle_size` are fomantic-qt's, for an item delegate that draws a toggle in
a cell with no widget behind it (the list editor's toggle column).
"""
from fomantic_qt.checkbox import Checkbox, paint_toggle, toggle_ink_margins, toggle_size
from fomantic_qt.form import FormField
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

__all__ = ['InkColumn', 'InkOverhang', 'InkRoom', 'Toggle', 'paint_toggle', 'toggle_ink_margins',
           'toggle_size']


class InkOverhang:
    """Mixin, before the widget class: the widget is larger than the slot its layout gives it, by the
    ink margin on every side. Its size hints are the slot's, so no layout sees the difference; what
    the margin holds is painted over the padding around the slot.

    Qt calls these overrides in the middle of a layout pass, where an exception ends the process: PySide
    6.12.1 then takes a reference too many from the override functions of the other widgets of the
    pass, until one is freed. So they only do sums on constants, and no name of this class may hide
    one of the widget's: the first draft had a method `margins`, a tuple in fomantic-qt's BoxWidget."""

    _fitted = QRect()       # the geometry `_fit` gave, to tell a layout's own from it
    _fitting = False

    def _ink(self):
        """The ink margin (top, right, bottom, left), in px."""
        return toggle_ink_margins()

    def _overhangs(self):
        return not self.isWindow()          # a window is sized by the platform

    def _slot(self, hint):
        if not self._overhangs() or not hint.isValid():
            return hint
        top, right, bottom, left = self._ink()
        return QSize(hint.width() - left - right, hint.height() - top - bottom)

    def sizeHint(self):  # noqa: N802
        return self._slot(super().sizeHint())

    def minimumSizeHint(self):  # noqa: N802
        return self._slot(super().minimumSizeHint())

    def heightForWidth(self, width):  # noqa: N802
        if not self._overhangs():
            return super().heightForWidth(width)
        top, right, bottom, left = self._ink()
        height = super().heightForWidth(width + left + right)
        return height if height < 0 else height - top - bottom

    def _fit(self):
        """A layout gave the slot: take the ink margin around it. True when that moved the widget
        (its own events have then been handled)."""
        if self._fitting or not self._overhangs():
            return False
        given = self.geometry()
        if given == self._fitted:
            return False
        top, right, bottom, left = self._ink()
        self._fitted = given.adjusted(-left, -top, right, bottom)
        self._fitting = True
        try:
            self.setGeometry(self._fitted)
        finally:
            self._fitting = False
        return True

    def moveEvent(self, event):  # noqa: N802
        if not self._fit():
            super().moveEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        if not self._fit():             # else the content was laid out at the final size already
            super().resizeEvent(event)


class InkRoom(InkOverhang, QWidget):
    """A container that is as narrow as a toggle in it: its layout has the slot, as in a plain
    QWidget, and the margin around it is room for the knob (see the module's text). With content
    whose height follows its width (a label that wraps) its layout has to be an `InkColumn`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        top, right, bottom, left = self._ink()
        self.setContentsMargins(left, top, right, bottom)

    def heightForWidth(self, width):  # noqa: N802
        if isinstance(self.layout(), InkColumn):
            return QWidget.heightForWidth(self, width)      # the slot's already
        return super().heightForWidth(width)


class InkColumn(QVBoxLayout):
    """The layout of an `InkRoom` whose height follows its width. The outer layout asks this layout,
    not the widget, for that height (QWidgetItem.heightForWidth), and adds the widget's margins;
    so the answer for the slot has to come from here."""

    def _for_slot(self, height_of, width):
        room = self.parentWidget()
        if room is None or not room._overhangs():
            return height_of(width)
        top, right, bottom, left = room._ink()
        height = height_of(width + left + right)
        return height if height < 0 else height - top - bottom

    def heightForWidth(self, width):  # noqa: N802
        return self._for_slot(super().heightForWidth, width)

    def minimumHeightForWidth(self, width):  # noqa: N802
        return self._for_slot(super().minimumHeightForWidth, width)


class Toggle(InkOverhang, Checkbox):
    def __init__(self, text='', checked=False, parent=None):
        super().__init__(text, variant='toggle', parent=parent)
        self.setCursor(Qt.PointingHandCursor)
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

    def _ink(self):
        return self.margins()

    def _overhangs(self):
        return super()._overhangs() and not self._in_label_row()

    def _slot(self, hint):
        """The label box's size, also before a layout has taken the toggle."""
        if self._in_label_row():
            return hint
        top, right, bottom, left = self._ink()
        return QSize(hint.width() - left - right, hint.height() - top - bottom)

    def minimumSizeHint(self):  # noqa: N802
        return self.sizeHint()

    def moveEvent(self, event):  # noqa: N802
        super().moveEvent(event)
        # fomantic-qt 0.14.1's FormField puts the label box at the top of its label row, so the ink
        # margin is above the field and cut: at 125 % and 150 % that takes a row of pixels off the
        # lane. Until it leaves room there (fomantic-qt #55) the toggle stays inside, 1 px lower (#249).
        if self._in_label_row() and self.y() < 0:
            self.move(self.x(), 0)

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
