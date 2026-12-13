# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Semantic UI inputs: number inputs, dropdowns (`.ui.selection.dropdown`, plain and
`search`/editable), and the form textarea.

Number inputs and dropdowns change their value with the mouse wheel only while they have
keyboard focus; otherwise the wheel event goes to the parent, so scrolling a long form never
edits a value by accident.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QFontMetrics
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QPlainTextEdit, QSpinBox, QStyledItemDelegate

from . import tokens
from .fonts import pin_base_font
from .form import FocusFade, qcolor
from .stylesheet import ROLE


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


class Dropdown(_WheelOnlyWhenFocused, QComboBox):
    """`.ui.selection.dropdown`. Items are (value, label) pairs; `value()` returns the value.

    With `editable=True` it is Semantic's `search selection` used as a combo: the items are
    suggestions and any typed text is accepted as the value.
    """

    def __init__(self, items=(), value=None, editable=False, parent=None):
        super().__init__(parent)
        self._init_wheel_guard()
        # Fusion draws a combo box's list with a private delegate that ignores the
        # stylesheet's item padding and colours; a QStyledItemDelegate honours them.
        self.setItemDelegate(QStyledItemDelegate(self))
        pin_base_font(self.view())      # the list is a list view: a platform may give it a font
        self.setEditable(editable)
        self.set_items(items)
        if value is not None or not editable:
            self.set_value(value)
        self.currentIndexChanged.connect(self._mark_current)
        self.editTextChanged.connect(self._mark_current)
        self._mark_current()
        FocusFade.install(self)

    def _mark_current(self, *_):
        """dropdown.css `.ui.dropdown .menu .active.item`: the current value is bold and .95
        black in the open list. (A stylesheet cannot pick one item, so the model carries it.)"""
        model = self.model()
        current = self.currentIndex()
        if self.isEditable() and current >= 0 and self.currentText() != self.itemText(current):
            current = -1        # typed text that matches no item marks none
        bold = self.font()
        bold.setBold(True)
        strong = QBrush(qcolor(tokens.TEXT_STRONG))
        # dataChanged on the current row makes an editable combo box reset its line edit to the
        # item's text, which would eat what the user typed; the open list repaints from the
        # model anyway, so the signal is held back.
        model.blockSignals(True)
        try:
            for row in range(self.count()):
                index = model.index(row, 0)
                model.setData(index, bold if row == current else None, Qt.FontRole)
                model.setData(index, strong if row == current else None, Qt.ForegroundRole)
        finally:
            model.blockSignals(False)

    def set_items(self, items):
        """Replace the items with (value, label) pairs (a bare string is its own label)."""
        current = self.value() if self.count() or self.isEditable() else None
        self.blockSignals(True)
        self.clear()
        for item in items:
            value, label = item if isinstance(item, tuple) else (item, item)
            self.addItem(label, value)
        self.blockSignals(False)
        if current is not None:
            self.set_value(current)
        self._mark_current()

    def index_of_value(self, value):
        for i in range(self.count()):
            if self.itemData(i) == value:
                return i
        return -1

    def set_value(self, value):
        index = self.index_of_value(value)
        if index >= 0:
            self.setCurrentIndex(index)
        elif self.isEditable():
            self.setEditText('' if value is None else str(value))
        elif self.count():
            self.setCurrentIndex(0)

    def value(self):
        if self.isEditable():
            text = self.currentText()
            index = self.findText(text)
            if index >= 0 and self.itemText(index) == text:
                return self.itemData(index)
            return text
        index = self.currentIndex()
        return self.itemData(index) if index >= 0 else None


class TextArea(QPlainTextEdit):
    """`.ui.form textarea`: Semantic padding and line height, `rows` lines tall.

    Tab moves the focus on (a form field, not a code editor).
    """

    def __init__(self, text='', rows=4, parent=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'textarea')
        self.setTabChangesFocus(True)
        self.setPlainText(text or '')
        self._rows = rows
        FocusFade.install(self)
        self._fit_rows()

    def _fit_rows(self):
        fm = QFontMetrics(self.font())
        base_px = max(1, self.fontInfo().pixelSize())
        line = max(fm.lineSpacing(), round(base_px * tokens.TEXTAREA_LINE_HEIGHT))
        pad = 2 * tokens.px(tokens.TEXTAREA_PADDING_EM[0], base_px)
        self.setFixedHeight(self._rows * line + pad + 2 * self.frameWidth() + 2 * round(self.document().documentMargin()))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.FontChange:
            self._fit_rows()

    def text(self):
        return self.toPlainText()
