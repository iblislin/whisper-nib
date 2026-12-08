# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ValueBox`: a read-only `ui right labeled input` that doubles as a choice (WhisperNib #73).

It looks like `LabeledInput` (value in the input, its unit in the filled label on the right) but
nothing can be typed or selected in it and it has no caret: the control is a `QLabel`. Pointing
at it shows a hand; a click anywhere on it (control or label), or Enter / Return / Space while it
has keyboard focus (it is one Tab stop), emits `clicked`. The owner decides what a click means;
`set_selected(True)` turns the whole box's border PRIMARY (the chosen one of a few boxes).

Self-contained: imports only PySide6 and this package.
"""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QLabel, QSizePolicy

from .labeled_input import LabeledInput
from .stylesheet import ROLE, VALUE_FOCUS, VALUE_SELECTED

CONTROL_ROLE = 'value-box-control'
_ACTIVATION_KEYS = (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space)


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class _ValueControl(QLabel):
    """The input part: a plain-text label with a tab stop, a hand cursor and an `activated`
    signal for a left click or an activation key."""

    activated = Signal()

    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setProperty(ROLE, CONTROL_ROLE)
        self.setTextFormat(Qt.PlainText)
        self.setTextInteractionFlags(Qt.NoTextInteraction)   # no selection, no caret, no copy
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.setFocusPolicy(Qt.StrongFocus)                  # Tab reaches it, a click focuses it
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activated.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in _ACTIVATION_KEYS and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            if not event.isAutoRepeat():
                self.activated.emit()
            event.accept()
            return
        event.ignore()


class ValueBox(LabeledInput):
    """`text` (read-only, right-aligned) with `unit` in the label on its right."""

    clicked = Signal()

    def __init__(self, text='', unit='', parent=None):
        control = _ValueControl(text)
        super().__init__(control, unit, parent)
        control.setProperty(ROLE, CONTROL_ROLE)    # LabeledInput gave it its QLineEdit role
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._selected = False
        control.activated.connect(self.clicked)
        control.installEventFilter(self)
        # The label is not a tab stop but takes the same clicks and shows the same hand.
        self.label.setCursor(Qt.PointingHandCursor)
        self.label.installEventFilter(self)
        self._sync_accessible_name()

    # -- value ------------------------------------------------------------------------------
    def text(self):
        return self.control.text()

    def set_text(self, text):
        self.control.setText(text)
        self._sync_accessible_name()

    def value(self):
        return self.text()

    def setValue(self, value):
        self.set_text(value)

    def set_unit(self, unit):
        self.label.setText(unit)
        self._sync_accessible_name()

    def _sync_accessible_name(self):
        self.control.setAccessibleName(f'{self.control.text()} {self.label.text()}'.strip())

    def setToolTip(self, text):
        super().setToolTip(text)
        self.control.setToolTip(text)
        self.label.setToolTip(text)

    # -- the chosen state -------------------------------------------------------------------
    def is_selected(self):
        return self._selected

    def set_selected(self, selected):
        selected = bool(selected)
        if selected == self._selected:
            return
        self._selected = selected
        for part in (self.control, self.label):
            part.setProperty(VALUE_SELECTED, selected)
            _repolish(part)

    # -- events -----------------------------------------------------------------------------
    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.label and kind == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton and self.label.rect().contains(event.position().toPoint()):
                self.control.setFocus(Qt.MouseFocusReason)
                self.clicked.emit()
        elif obj is self.control and kind in (QEvent.FocusIn, QEvent.FocusOut):
            # The label cannot see the control's focus: tell it, so the PRIMARY border of the
            # chosen box darkens as one piece.
            self.label.setProperty(VALUE_FOCUS, kind == QEvent.FocusIn)
            _repolish(self.label)
        return False
