# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The dropdown and the text input of the forms (#16, Task F3), over fomantic-qt's `Dropdown` and
`Input`.

What fomantic-qt owns, and this module therefore does not test or repeat: the look of the box
(border, radius, hover, focus, open and error colours, the caret, the raised shadow, the label of
a labeled input), the menu (its 200 ms `slide down`, its scroll bar, opening upward or inside the
window), the dropdown module's keys (Down opens, Up / Down choose, Enter chooses, Escape closes,
Tab closes, type-ahead), disabled and hidden items with their tooltip, the search box with
`allow_additions`, and the input's focus border, placeholder and error colours.

`Dropdown` holds fomantic-qt's box and gives it the call shape of the forms:

* the items are `(value, label)` pairs with any value (a number, `None`, a device name); the box
  is told the index as its value, so two items may share a label;
* `set_items`, `set_item_hidden` and `set_item_enabled(index, enabled, reason)` map to the box's
  own items;
* the mouse wheel changes the value only while the dropdown has the focus (otherwise the wheel
  scrolls the page);
* a label too long for the room is cut with an ellipsis (the box does not clip its text), and
  the minimum width is the dropdown's own 14 em, so a long device name never pushes a window wider;
* `set_label_icon`: an icon label joined to the left of the box (`ui labeled input`);
* the 6 px that the box keeps around its border box for the shadow hang outside this widget, so a
  dropdown lines up with the inputs above and below it in a form.

`EditableDropdown` is `ui search selection dropdown` with `allow_additions`: the items are
suggestions, typed text is a value (it becomes the value when the box loses the focus or Enter is
pressed, and is the value while it is being typed).

`TextInput` is `Input` with `fluid=True` (it takes the width its layout gives, as a line edit
does) and the names of a `QLineEdit` the forms use: `text`, `setText`, `textChanged`,
`placeholderText`, `echoMode`, `setReadOnly`, `returnPressed`. The editor is a real `QLineEdit`
(`field`), so the input method works in it as it does anywhere.
"""
from fomantic_qt.config import root_px
from fomantic_qt.dropdown import Dropdown as FomanticDropdown
from fomantic_qt.dropdown import DropdownItem, item_height, root_width
from fomantic_qt.input import Input
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QFont, QFontMetricsF
from PySide6.QtWidgets import QLineEdit, QSizePolicy, QWidget
from shiboken6 import isValid

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt.detach import detach
from whisperwriter.ui.widgets.buttons import app_icon

__all__ = ['Dropdown', 'EditableDropdown', 'TextInput']

ELLIPSIS_MARGIN_PX = 2   # room kept between a cut label and the caret
# a list longer than this scrolls in a menu of the box's maximum height (the 101 languages)
MAX_MENU_ITEMS = 8

ADD_TEXT = QT_TRANSLATE_NOOP('inputs', 'Add ')
NO_RESULTS_TEXT = QT_TRANSLATE_NOOP('inputs', 'No results found.')


class _BoxHost(QWidget):
    """A fomantic-qt `Dropdown` laid out as the forms want it: it fills this widget, its shadow
    margin hangs outside, the minimum width is its own minimum."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.box = None
        self._error = False
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def _install(self, box):
        """Put `box` (made with this widget as its parent) in place of the one there was."""
        old = self.box
        had_focus = old is not None and isValid(old) and old.hasFocus()
        if old is not None and isValid(old):
            old.close_menu()
            detach(old, delete=True)
        self.box = box
        self._place_box()
        box.set_error(self._error)
        self.setFocusProxy(box)
        box.show()
        self._connect(box)
        if had_focus:
            box.setFocus()
        self.updateGeometry()

    def _connect(self, box):
        """What a subclass hooks up on a new box."""

    def _place_box(self):
        """The box keeps a margin around its border box for the shadow (6 px): hung outside this
        widget, a dropdown lines up with its neighbours in a form (the open shadow is clipped)."""
        top, right, bottom, left = self.box.margins
        self.box.setGeometry(round(-left), round(-top), round(self.width() + left + right),
                             round(self.height() + top + bottom))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self.box is not None:
            self._place_box()

    def _label_font(self):
        font = QFont(self.font())
        font.setPixelSize(max(1, round(root_px())))
        return font

    def _widest_px(self):
        """The widest text the box may show (for the size hint)."""
        return 0.0

    def _margins_v(self):
        return round(self.box.margins[0] + self.box.margins[2])

    def sizeHint(self):  # noqa: N802
        return QSize(round(root_width(self._widest_px()) + self.box.label_width()),
                     self.box.sizeHint().height() - self._margins_v())

    def minimumSizeHint(self):  # noqa: N802
        return QSize(round(root_width(0.0) + self.box.label_width()),
                     self.box.sizeHint().height() - self._margins_v())

    def open(self):
        self.box.open()

    def is_open(self):
        return self.box.is_open()

    def apply_error_state(self, error):
        """The form error state (`set_error_state` calls this)."""
        self._error = bool(error)
        self.box.set_error(self._error)


class Dropdown(_BoxHost):
    """A `.ui.selection.dropdown` with the call shape of the app: items are `(value, label)`
    pairs (a bare string is its own value and label), `value()` returns the value of the chosen
    item, `currentIndexChanged(int)` and `valueChanged(object)` say that it changed.

    `box` is fomantic-qt's `Dropdown`, the widget that draws and takes the keys. `scrolling`
    (default: more than `MAX_MENU_ITEMS` items) is a menu with a maximum height and a scroll
    bar; `label_icon` is the name of one of the app's Phosphor icons, in a label joined to the
    left of the box."""

    currentIndexChanged = Signal(int)
    valueChanged = Signal(object)

    def __init__(self, items=(), value=None, parent=None, *, label_icon=None, scrolling=None):
        super().__init__(parent)
        self._entries = []          # [{'value', 'label', 'hidden', 'enabled', 'tip'}]
        self._current = -1
        self._labels = []           # the labels the box shows now (cut to fit)
        self._muted = False
        self._load(items)
        self._scrolling = len(self._entries) > MAX_MENU_ITEMS if scrolling is None else scrolling
        self._label_icon = label_icon
        self._make_box()
        self.set_value(value)

    # -- the box ---------------------------------------------------------------------------------
    def _make_box(self):
        icon = app_icon(self._label_icon) if self._label_icon else None
        box = FomanticDropdown([DropdownItem('', '-1')], placeholder='', parent=self,
                               scrolling=self._scrolling, label_icon=icon,
                               max_menu_height=self._max_menu_height() if self._scrolling else None)
        self._install(box)
        self._push()

    def _connect(self, box):
        box.changed.connect(self._on_box_changed)

    @staticmethod
    def _max_menu_height():
        """The menu of a scrolling dropdown shows MAX_MENU_ITEMS rows (Fomantic's own maximum
        is four to six at the width of a window, too little for a list of languages)."""
        return MAX_MENU_ITEMS * item_height(True)

    def set_label_icon(self, name):
        """An icon label joined to the left of the box (`ui labeled input`)."""
        self._label_icon = name
        self._make_box()

    def _push(self):
        """Give the box the entries: labels cut to the room, hidden and unselectable rows."""
        self._labels = self._display_labels()
        items = [DropdownItem(self._labels[i], str(i), disabled=not e['enabled'],
                              hidden=e['hidden'], tooltip=e['tip'])
                 for i, e in enumerate(self._entries)]
        self._muted = True
        try:
            self.box.set_items(items, value=str(self._current) if self._current >= 0 else None)
        finally:
            self._muted = False

    def _available_text_px(self):
        """The room for a label in the closed box; None before the box has a width."""
        if self.width() <= 1:
            return None
        icon = self.box.icon_rects()[0]
        return icon.left() - self.box.text_rect().left() - ELLIPSIS_MARGIN_PX

    def _display_labels(self):
        labels = [e['label'] for e in self._entries]
        room = self._available_text_px()
        if room is None or room <= 0:
            return labels
        metrics = QFontMetricsF(self._label_font())
        return [metrics.elidedText(t, Qt.TextElideMode.ElideRight, room) for t in labels]

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if self._display_labels() != self._labels:
            self._push()

    def _widest_px(self):
        metrics = QFontMetricsF(self._label_font())
        return max((metrics.horizontalAdvance(e['label']) for e in self._entries), default=0.0)

    # -- the list ---------------------------------------------------------------------------------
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
        self._push()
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

    # -- hidden and unselectable rows ---------------------------------------------------------------
    def set_item_hidden(self, index, hidden):
        """A hidden row is not in the menu (a chosen one stays chosen and shows its text)."""
        self._entries[index]['hidden'] = bool(hidden)
        self.box.set_item_hidden(str(index), bool(hidden))

    def is_item_hidden(self, index):
        return self._entries[index]['hidden']

    def set_item_enabled(self, index, enabled, tip=''):
        """A row that cannot be chosen by a key or a click (faded, skipped by the arrow keys);
        `tip` is the tooltip that says why."""
        entry = self._entries[index]
        entry['enabled'], entry['tip'] = bool(enabled), '' if enabled else tip
        self.box.set_item_disabled(str(index), not enabled, tooltip=entry['tip'])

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
        self._muted = True
        try:
            self.box.set_value(str(index))
        finally:
            self._muted = False
        self._emit()

    def _emit(self):
        self.currentIndexChanged.emit(self._current)
        self.valueChanged.emit(self.value())

    def _on_box_changed(self, key):
        if self._muted or not key:
            return
        self._current = int(key)
        self._emit()

    # -- the wheel ----------------------------------------------------------------------------------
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


class EditableDropdown(_BoxHost):
    """`ui search selection dropdown` with `allow_additions`: `items` are suggestions (strings),
    typed text is a value. `value()` is the text typed so far, else the chosen item (`''` when
    nothing is); `set_value(text)` shows `text` (a text that is no suggestion becomes an item).
    `valueChanged(object)` and `currentIndexChanged(int)` say that a value was chosen,
    `editTextChanged(str)` that the text changed (also while it is typed)."""

    currentIndexChanged = Signal(int)
    valueChanged = Signal(object)
    editTextChanged = Signal(str)

    def __init__(self, items=(), value=None, parent=None):
        super().__init__(parent)
        suggestions = [str(i[0] if isinstance(i, tuple) else i) for i in items]
        # the first item is hidden: it is "nothing chosen", so a box can be empty
        pairs = [DropdownItem('', '', hidden=True)] + [DropdownItem(s, s) for s in suggestions]
        box = FomanticDropdown(pairs, placeholder='', parent=self, search=True,
                               allow_additions=True, add_on_blur=True,
                               scrolling=len(suggestions) > MAX_MENU_ITEMS,
                               max_menu_height=(MAX_MENU_ITEMS * item_height(True)
                                                if len(suggestions) > MAX_MENU_ITEMS else None),
                               no_results_text=translate('inputs', NO_RESULTS_TEXT),
                               add_text=translate('inputs', ADD_TEXT))
        self._install(box)
        self.set_value(value)

    def _connect(self, box):
        box.changed.connect(self._on_box_changed)
        editor = box.focusProxy()           # the search box's text editor
        if isinstance(editor, QLineEdit):
            editor.textEdited.connect(self.editTextChanged)

    def _editor(self):
        editor = self.box.focusProxy()
        return editor if isinstance(editor, QLineEdit) else None

    def _on_box_changed(self, value):
        self.currentIndexChanged.emit(self.box.chosen_index())
        self.valueChanged.emit(value)
        self.editTextChanged.emit(value)

    def value(self):
        typed = self.box.search_text().strip()
        return typed if typed else self.box.value()

    def set_value(self, value):
        text = '' if value is None else str(value)
        editor = self._editor()
        if editor is not None and editor.text():
            editor.clear()
        if text:
            index = self.box.add_item(text)
            self.box.set_value(self.box.items()[index][1])
        else:
            self.box.set_value('')

    def count(self):
        """The suggestions (and the values added since), not the hidden empty item."""
        return len(self.box.items()) - 1

    def itemData(self, index):  # noqa: N802
        return self.box.items()[index + 1][1] if 0 <= index < self.count() else None

    def itemText(self, index):  # noqa: N802
        return self.box.items()[index + 1][0] if 0 <= index < self.count() else ''

    def _widest_px(self):
        metrics = QFontMetricsF(self._label_font())
        return max((metrics.horizontalAdvance(text) for text, _v in self.box.items()), default=0.0)

    def wheelEvent(self, event):  # noqa: N802
        event.ignore()


class TextInput(Input):
    """A `.ui.input` that fills its layout, with the names of a `QLineEdit` the forms use.
    `field` is the `QLineEdit` that edits the text."""

    textChanged = Signal(str)
    returnPressed = Signal()

    def __init__(self, text='', placeholder='', parent=None):
        super().__init__(parent=parent, fluid=True, placeholder=placeholder or None)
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
