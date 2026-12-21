# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The dropdown and the text input of the forms (#16, Task F3), over fomantic-qt's `Dropdown` and
`Input`; the combo box that is still a Qt widget (an editable one, one with a label joined to
it) lives here too.

What fomantic-qt owns, and this module therefore does not test or repeat: the look of the box
(border, radius, hover, focus and open colours, the caret, the raised shadow), the menu and its
200 ms `slide down`, the keys of the dropdown module (Down opens, Up / Down move the highlight
and choose while it is open, Enter chooses, Escape closes, Tab closes) and of the input (the
focus border, the placeholder colours, the error colours).

`Dropdown` is a thin widget that holds fomantic-qt's box and adds what the forms of the app
need and fomantic-qt has no counterpart for. The box has one fixed list of text values, so every
change of the list builds a new box:

* the items are `(value, label)` pairs with any value (a number, `None`, a device name); the
  box is told the index as its value;
* `set_items`, `set_item_hidden` (a row leaves the list) and `set_item_enabled` (a row that
  cannot be chosen: a key or a click that lands on it moves on to the next one that can, or
  changes nothing);
* the keyboard search a combo box has (typing letters selects the item that starts with them)
  and the mouse wheel changing the value only while the dropdown has the focus (otherwise the
  wheel scrolls the page);
* a label too long for the room is cut with an ellipsis (fomantic-qt does not clip text), and
  the minimum width is the dropdown's own 14 em, so a long device name never pushes a window
  wider;
* `apply_error_state`, which draws the form error border around the box (fomantic-qt's
  `Dropdown` has no error state);
* room for the menu: it is a child of the window, lists every item and opens only downward, so
  a dropdown low in a scrolled page scrolls the page up before it opens, and a list longer than
  `MAX_MENU_ITEMS` (`choose_dropdown`: the 101 languages) is a `QssDropdown`, whose list is a
  window of its own and scrolls.

`TextInput` is `Input` with `fluid=True` (it takes the width its layout gives, as a line edit
does) and the names of a `QLineEdit` the forms use: `text`, `setText`, `textChanged`,
`placeholderText`, `echoMode`, `setReadOnly`, `returnPressed`. The editor is a real `QLineEdit`
(`field`), so the input method works in it as it does anywhere.

`EditableDropdown` and `QssDropdown` are the old `QComboBox` dropdown, styled by the stylesheet:
the one that takes typed text (`ui search selection dropdown`, which fomantic-qt has no module
for yet) and the one that sits behind an icon label (`ui labeled input`; fomantic-qt's dropdown
cannot join a label). They keep the wheel guard, the bold current item and the focus fade.
"""
import time

from fomantic_qt.config import root_px
from fomantic_qt.dropdown import Dropdown as FomanticDropdown
from fomantic_qt.dropdown import root_width
from fomantic_qt.input import Input
from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractScrollArea, QComboBox, QSizePolicy, QStyledItemDelegate, QWidget,
)
from shiboken6 import isValid

from whisperwriter.semantic_qt.detach import detach
from whisperwriter.semantic_qt.form import FocusFade
from whisperwriter.semantic_qt.inputs import _WheelOnlyWhenFocused
from whisperwriter.ui import tokens
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.fonts import pin_base_font

__all__ = ['Dropdown', 'EditableDropdown', 'QssDropdown', 'TextInput', 'choose_dropdown']

TYPE_AHEAD_MS = 1000     # a combo box's keyboard search forgets what was typed after this
ELLIPSIS_MARGIN_PX = 2   # room kept between a cut label and the caret
# fomantic-qt's menu lists every item, never scrolls and never opens upward, so a list longer
# than this (the 101 languages) is a stylesheet combo box, whose popup is a window of its own
# and scrolls. Eight rows are about 360 px at the app's font.
MAX_MENU_ITEMS = 8


class _ErrorFrame(QWidget):
    """The form error border over a dropdown box (`.ui.form .field.error .ui.dropdown`'s
    `#e0b4b4` border), drawn on top because fomantic-qt's `Dropdown` has no error state."""

    def __init__(self, owner):
        super().__init__(owner)         # no Python reference back: a cycle is the collector's
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def paintEvent(self, _event):
        rect = self.rect()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(qcolor(tokens.ERROR_BORDER), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        radius = tokens.px(0.28571429, root_px())
        painter.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        painter.end()


class Dropdown(QWidget):
    """A `.ui.selection.dropdown` with the call shape of the app: items are `(value, label)`
    pairs (a bare string is its own value and label), `value()` returns the value of the chosen
    item, `currentIndexChanged(int)` and `valueChanged(object)` say that it changed.

    `box` is fomantic-qt's `Dropdown`, the widget that draws and takes the keys; it is replaced
    whenever the list changes, so keep no reference to it."""

    currentIndexChanged = Signal(int)
    valueChanged = Signal(object)

    def __init__(self, items=(), value=None, parent=None):
        super().__init__(parent)
        self._entries = []          # [{'value', 'label', 'hidden', 'enabled', 'tip'}]
        self._current = -1
        self._shown = []            # the entry indexes the box lists
        self._labels = []           # the labels the box shows (cut to fit)
        self._muted = False
        self._typed = ''
        self._typed_at = 0.0
        self._error = False
        self.box = None
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._frame = _ErrorFrame(self)
        self._load(items)
        self._rebuild()
        self.set_value(value)

    # -- the list ---------------------------------------------------------------------------
    def _load(self, items):
        self._entries = []
        for item in items:
            value, label = item if isinstance(item, tuple) else (item, item)
            self._entries.append({'value': value, 'label': str(label), 'hidden': False,
                                  'enabled': True, 'tip': ''})

    def set_items(self, items):
        """Replace the items with `(value, label)` pairs, keeping the chosen value when the new
        list has it (else the first item)."""
        before = (self._current, self.value())
        self._load(items)
        # a chosen value is looked up even when it is None (an item may stand for "default")
        self._current = self.index_of_value(before[1]) if before[0] >= 0 else -1
        if self._current < 0 and self._entries:
            self._current = 0
        self._rebuild()
        if (self._current, self.value()) != before:
            self._emit()

    def count(self):
        return len(self._entries)

    def itemData(self, index):  # noqa: N802
        return self._entries[index]['value'] if 0 <= index < len(self._entries) else None

    def itemText(self, index):  # noqa: N802
        return self._entries[index]['label'] if 0 <= index < len(self._entries) else ''

    def index_of_value(self, value):
        for i, entry in enumerate(self._entries):
            if entry['value'] == value:
                return i
        return -1

    # -- hidden and disabled rows -------------------------------------------------------------
    def set_item_hidden(self, index, hidden):
        """A hidden row is not in the list (the chosen value stays, shown as a placeholder
        while its row is hidden)."""
        if self._entries[index]['hidden'] != bool(hidden):
            self._entries[index]['hidden'] = bool(hidden)
            self._rebuild()

    def is_item_hidden(self, index):
        return self._entries[index]['hidden']

    def set_item_enabled(self, index, enabled, tip=''):
        """A row that cannot be chosen: it stays in the list, and a key or a click that lands
        on it moves on to the next row that can be (or changes nothing). `tip` is the reason."""
        self._entries[index]['enabled'] = bool(enabled)
        self._entries[index]['tip'] = '' if enabled else tip

    def is_item_enabled(self, index):
        return self._entries[index]['enabled']

    def item_tip(self, index):
        return self._entries[index]['tip']

    def visible_values(self):
        return [e['value'] for e in self._entries if not e['hidden']]

    # -- the value -----------------------------------------------------------------------------
    def currentIndex(self):  # noqa: N802
        return self._current

    def currentText(self):  # noqa: N802
        return self.itemText(self._current)

    def value(self):
        return self.itemData(self._current)

    def setCurrentIndex(self, index):  # noqa: N802
        if 0 <= index < len(self._entries):
            self._set_current(index)

    def set_value(self, value):
        index = self.index_of_value(value)
        if index >= 0:
            self._set_current(index)
        elif self._entries:
            self._set_current(0)

    def _set_current(self, index):
        if index == self._current:
            return
        self._current = index
        if index in self._shown:
            self._muted = True
            try:
                self.box.set_value(str(index))
            finally:
                self._muted = False
        else:
            self._rebuild()
        self._emit()

    def _emit(self):
        self.currentIndexChanged.emit(self._current)
        self.valueChanged.emit(self.value())

    def _on_box_changed(self, key):
        if self._muted:
            return
        index = int(key)
        if self._entries[index]['enabled']:
            self._current = index
            self._emit()
            return
        # a row that cannot be chosen: carry on in the direction of travel, else stay
        step = 1 if index > self._current else -1
        target = index + step
        while 0 <= target < len(self._entries):
            entry = self._entries[target]
            if entry['enabled'] and not entry['hidden']:
                self._set_box(target)
                self._current = target
                self._emit()
                return
            target += step
        self._set_box(self._current)

    def _set_box(self, index):
        self._muted = True
        try:
            if index in self._shown:
                self.box.set_value(str(index))
        finally:
            self._muted = False

    # -- the box --------------------------------------------------------------------------------
    def _available_text_px(self):
        """The room for a label in the closed box; None before the box has a width."""
        if self.box is None or self.width() <= 1:
            return None
        box = self.box
        icon = box.icon_rects()[0]
        text = box.text_rect()
        return icon.left() - text.left() - ELLIPSIS_MARGIN_PX

    def _display_labels(self):
        labels = [self._entries[i]['label'] for i in self._shown]
        room = self._available_text_px()
        if room is None or room <= 0:
            return labels
        metrics = QFontMetricsF(self._label_font())
        return [metrics.elidedText(t, Qt.TextElideMode.ElideRight, room) for t in labels]

    def _label_font(self):
        font = QFont(self.font())
        font.setPixelSize(max(1, round(root_px())))
        return font

    def _place_box(self):
        """The box fills the widget; fomantic-qt's `Dropdown` keeps a margin around its border
        box for the shadow (6 px), which would indent it from its neighbours in a form, so the
        margin hangs outside this widget (the open shadow is clipped to it)."""
        top, right, bottom, left = self.box.margins
        self.box.setGeometry(round(-left), round(-top), round(self.width() + left + right),
                             round(self.height() + top + bottom))

    def _make_box(self, labels, placeholder, chosen):
        """A box listing `labels` for the entries in `self._shown`, put in place of the old one."""
        pairs = [(label, str(i)) for label, i in zip(labels, self._shown or [-1])]
        old = self.box
        had_focus = old is not None and isValid(old) and old.hasFocus()
        if old is not None and isValid(old):
            old.close_menu()
            detach(old, delete=True)
        self.box = FomanticDropdown(pairs, placeholder=placeholder, value=chosen, parent=self)
        self._place_box()
        self.box.changed.connect(self._on_box_changed)
        self.box.clicked.connect(self._make_room)       # emitted just before the menu opens
        self.box.installEventFilter(self)               # Down opens it too
        self.setFocusProxy(self.box)
        self.box.show()
        self._frame.raise_()
        self._labels = labels
        if had_focus:
            self.box.setFocus()

    def _rebuild(self):
        """A new box for the visible rows; the old one is closed and dropped."""
        self._shown = [i for i, e in enumerate(self._entries) if not e['hidden']]
        labels = [self._entries[i]['label'] for i in self._shown] or ['']
        chosen = str(self._current) if self._current in self._shown else None
        placeholder = self.currentText() if chosen is None else ''
        self._make_box(labels, placeholder, chosen)
        shown = self._display_labels()
        if shown != labels and self._shown:
            self._make_box(shown, placeholder, chosen)       # cut to the room there is
        self._frame.setGeometry(self.rect())
        self.updateGeometry()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self.box is not None:
            self._place_box()
            self._frame.setGeometry(self.rect())
            if self._display_labels() != self._labels:
                self._rebuild()

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.FontChange and self.box is not None:
            self.updateGeometry()

    def sizeHint(self):  # noqa: N802
        hint = self.box.sizeHint()
        metrics = QFontMetricsF(self._label_font())
        widest = max((metrics.horizontalAdvance(e['label']) for e in self._entries), default=0.0)
        return QSize(round(root_width(widest)), hint.height() - self._margins_v())

    def minimumSizeHint(self):  # noqa: N802
        return QSize(round(root_width(0.0)), self.box.sizeHint().height() - self._margins_v())

    def _margins_v(self):
        return round(self.box.margins[0] + self.box.margins[2])

    def eventFilter(self, obj, event):  # noqa: N802
        if (obj is self.box and event.type() == QEvent.Type.KeyPress
                and event.key() == Qt.Key.Key_Down and not self.box.is_open()):
            self._make_room()
        return False

    def _make_room(self):
        """The menu is a child of the window and opens downward only: when the page is a scroll
        area and the dropdown sits so low that the menu would run past the window, scroll the
        page up by what is missing (never so far that the dropdown itself leaves the view)."""
        if self.box.is_open():
            return
        area = self.parentWidget()
        while area is not None and not isinstance(area, QAbstractScrollArea):
            area = area.parentWidget()
        if area is None:
            return
        window = self.window()
        top = self.mapTo(window, QPoint(0, 0)).y()
        below = window.height() - (top + self.height())
        missing = round(self.box.menu_box().height()) - below
        if missing <= 0:
            return
        bar = area.verticalScrollBar()
        in_view = self.mapTo(area.viewport(), QPoint(0, 0)).y()
        bar.setValue(bar.value() + min(missing, max(0, in_view)))

    def open(self):
        self._make_room()
        self.box.open()

    def is_open(self):
        return self.box.is_open()

    # -- error ----------------------------------------------------------------------------------
    def apply_error_state(self, error):
        """The form error border (`set_error_state` calls this)."""
        self._error = bool(error)
        self._frame.setVisible(self._error)
        self._frame.raise_()

    # -- input ------------------------------------------------------------------------------------
    def wheelEvent(self, event):  # noqa: N802
        # only while the dropdown has the focus (else the wheel scrolls the page)
        if not self.box.hasFocus() or self.box.is_open():
            event.ignore()
            return
        step = -1 if event.angleDelta().y() > 0 else 1
        target = self._current + step
        while 0 <= target < len(self._entries):
            entry = self._entries[target]
            if entry['enabled'] and not entry['hidden']:
                self._set_current(target)
                break
            target += step
        event.accept()

    def keyPressEvent(self, event):  # noqa: N802
        text = event.text()
        if (not text or not text.isprintable() or text == ' '
                or event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                        | Qt.KeyboardModifier.AltModifier
                                        | Qt.KeyboardModifier.MetaModifier)):
            super().keyPressEvent(event)
            return
        now = time.monotonic()
        if (now - self._typed_at) * 1000 > TYPE_AHEAD_MS:
            self._typed = ''
        self._typed_at = now
        self._typed += text.lower()
        for index, entry in enumerate(self._entries):
            if entry['enabled'] and not entry['hidden'] \
                    and entry['label'].lower().startswith(self._typed):
                self._set_current(index)
                break
        event.accept()


# The application stylesheet gives every `QLineEdit` a border, a background and padding; the
# editor inside a fomantic-qt `Input` is only the caret and the text over a box the `Input`
# paints itself, and takes its text colour per state from its palette. A stylesheet of the
# editor's own wins over the application's whatever the specificity.
EDITOR_SHEET = (
    'QLineEdit { background: transparent; border: none; border-radius: 0; padding: 0; '
    'margin: 0; min-height: 0; color: palette(text); }')


class TextInput(Input):
    """A `.ui.input` that fills its layout, with the names of a `QLineEdit` the forms use.
    `field` is the `QLineEdit` that edits the text."""

    textChanged = Signal(str)
    returnPressed = Signal()

    def __init__(self, text='', placeholder='', parent=None):
        super().__init__(parent=parent, fluid=True, placeholder=placeholder or None)
        self.field.setStyleSheet(EDITOR_SHEET)
        policy = self.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)
        self.field.textChanged.connect(self.textChanged)
        self.field.returnPressed.connect(self.returnPressed)
        if text:
            self.field.setText(text)

    def text(self):
        return self.field.text()

    def setText(self, text):  # noqa: N802
        self.field.setText(text)

    def placeholderText(self):  # noqa: N802
        return self.placeholder()

    def setPlaceholderText(self, text):  # noqa: N802
        self.set_placeholder(text)

    def echoMode(self):  # noqa: N802
        return self.field.echoMode()

    def setEchoMode(self, mode):  # noqa: N802
        self.field.setEchoMode(mode)

    def setReadOnly(self, read_only):  # noqa: N802
        self.field.setReadOnly(read_only)

    def isReadOnly(self):  # noqa: N802
        return self.field.isReadOnly()

    def selectAll(self):  # noqa: N802
        self.field.selectAll()

    def apply_error_state(self, error):
        """`set_error_state` calls this: the input's own error colours."""
        self.set_error(error)


class QssDropdown(_WheelOnlyWhenFocused, QComboBox):
    """The `QComboBox` dropdown the stylesheet draws, for a dropdown that sits behind an icon
    label (`IconPrefixedInput`: fomantic-qt's dropdown has no square left edge to join a label).
    Items are `(value, label)` pairs; `value()` returns the value.

    With `editable=True` (`EditableDropdown`) it is Semantic's `search selection` used as a
    combo: the items are suggestions and any typed text is accepted as the value.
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
        strong = QBrush(QColor(qcolor(tokens.TEXT_STRONG)))
        # dataChanged on the current row makes an editable combo box reset its line edit to the
        # item's text, which would eat what the user typed; the open list repaints from the
        # model anyway, so the signal is held back.
        model.blockSignals(True)
        try:
            for row in range(self.count()):
                index = model.index(row, 0)
                model.setData(index, bold if row == current else None, Qt.ItemDataRole.FontRole)
                model.setData(index, strong if row == current else None,
                              Qt.ItemDataRole.ForegroundRole)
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

    # the names `Dropdown` has for hidden and unselectable rows, so the settings window treats
    # the two alike
    def set_item_hidden(self, index, hidden):
        self.view().setRowHidden(index, bool(hidden))

    def is_item_hidden(self, index):
        return self.view().isRowHidden(index)

    def set_item_enabled(self, index, enabled, tip=''):
        item = self.model().item(index)
        item.setEnabled(bool(enabled))
        item.setToolTip('' if enabled else tip)

    def is_item_enabled(self, index):
        return self.model().item(index).isEnabled()

    def item_tip(self, index):
        return self.model().item(index).toolTip()


class EditableDropdown(QssDropdown):
    """`ui search selection dropdown`: typed text is a value; the items are suggestions."""

    def __init__(self, items=(), value=None, parent=None):
        super().__init__(items, value, editable=True, parent=parent)


def choose_dropdown(items, value=None, parent=None):
    """The dropdown for `items`: fomantic-qt's, or, for a list longer than `MAX_MENU_ITEMS`
    (the languages), the stylesheet's, whose list scrolls. Both have one API."""
    cls = Dropdown if len(items) <= MAX_MENU_ITEMS else QssDropdown
    return cls(items, value, parent=parent)

