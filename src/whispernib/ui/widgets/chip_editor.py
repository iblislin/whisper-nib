# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A chip-grid editor for a list of single values stored as one delimited string: each value is a
Fomantic `.ui.label` chip in a grid of equal columns, with a delete x; chips are dragged to
reorder; a `plus` icon button joined to the field (`ui action input`, #460) or Enter adds; the item
count sits at the bottom right.

The keycap variant (`keycap=True`) draws each chip as a key (a `.ui.basic.label` with the
button's darker bottom edge) and shows a chord's keys as `ctrl + shift + space`. Its add
action is the caller's: pass `adder=False, add_widget=<a 「錄製」 key-capture button>` and have
that button call `add_row((chord,))` when it has recorded one -- this package knows nothing
about key listeners.

The API mirrors `ListEditor` (set_text / text / rows / add_row / remove_row / move_row /
set_add_error / error / is_valid / flush, `tools`, `count_label`, `add_inputs`, `add_button`,
`add_prompt`, `changed`, `validityChanged`), so a caller can swap one for the other. As there,
the caller supplies `parse` / `serialise` / `validate_row`, and `text()` returns the original
string byte for byte while the items are unchanged.
"""
from PySide6.QtCore import QByteArray, QCoreApplication, QMimeData, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QPainter
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget,
)

from whispernib.ui.widgets.detach import detach
from whispernib.ui.widgets.form_state import PromptLabel, set_error_state
from whispernib.ui import tokens
from whispernib.ui.stylesheet import ERROR, ROLE
from .flow_layout import FlowLayout
from .buttons import Button
from .icons import line_icon
from .inputs import TextInput

CHIP_MIME = 'application/x-semantic-qt-chip'


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class _ElidedLabel(QLabel):
    """A label that shows as much of its text as fits, ending in '…'."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setProperty(ROLE, 'chip-text')

    def full_text(self):
        return self._full

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full), super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(0, self.width())))


class _DeleteButton(QPushButton):
    """`.ui.label > .delete.icon`: the icon at opacity .5. Under the mouse, and while its chip (the
    parent) has the keyboard, where Delete does the same, it is full and red (#309)."""

    def __init__(self, icon, size, parent=None):
        super().__init__(parent)
        self._red = line_icon('x', tokens.RED)
        self.setProperty(ROLE, 'chip-delete')
        self.setIcon(icon)
        self.setIconSize(QSize(size, size))
        self.setFixedSize(size, size)
        self.setFocusPolicy(Qt.NoFocus)        # the chip is the keyboard stop (Delete key)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(QCoreApplication.translate('widgets', 'Delete'))
        self.setAttribute(Qt.WA_Hover, True)

    def paintEvent(self, _event):
        painter = QPainter(self)
        if self.underMouse() or self.parentWidget().hasFocus():
            self._red.paint(painter, self.rect())
            return
        painter.setOpacity(tokens.LABEL_DELETE_OPACITY)
        self.icon().paint(painter, self.rect())


class Chip(QFrame):
    """One value: a Fomantic label (or keycap) with a delete x; drag it to move it."""

    def __init__(self, editor, value, keycap, delete_icon, parts=None, parent=None):
        super().__init__(parent)
        self.editor = editor
        self._value = value
        # With `parts` (value -> key labels) a chord is one chip holding a keycap per key.
        self.key_labels = []
        self.setProperty(ROLE, 'keycap' if keycap and parts is None else 'chip')
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)
        # A chord's keys (`parts`) wrap onto a new line rather than squeeze (0.2.1 #36), so the
        # chip's minimum width is its widest key; a plain chip elides its text instead.
        self.fit_content = parts is not None
        self.setSizePolicy(QSizePolicy.Preferred if self.fit_content else QSizePolicy.Ignored,
                           QSizePolicy.Preferred if self.fit_content else QSizePolicy.Fixed)
        base = max(1, self.fontInfo().pixelSize())
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.px(tokens.LABEL_DELETE_GAP_EM, base))
        if parts is not None:
            gap = tokens.px(tokens.KEYCAP_GAP_EM, base)
            keys = FlowLayout(spacing=gap)
            for n, part in enumerate(parts(value)):
                # "+ Key" is one unit, so a line never ends in a lone "+"
                unit = QWidget()
                unit_layout = QHBoxLayout(unit)
                unit_layout.setContentsMargins(0, 0, 0, 0)
                unit_layout.setSpacing(gap)
                if n:
                    plus = QLabel('+')
                    plus.setProperty(ROLE, 'key-plus')
                    unit_layout.addWidget(plus)
                cap = QLabel(part)
                cap.setProperty(ROLE, 'key')
                cap.setAlignment(Qt.AlignCenter)
                cap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)   # a key never clips
                unit_layout.addWidget(cap)
                keys.addWidget(unit)
                self.key_labels.append(cap)
            layout.addLayout(keys, 1)
            self.label = None
        else:
            shown = ' + '.join(part.strip() for part in value.split('+')) if keycap else value
            self.label = _ElidedLabel(shown)
            layout.addWidget(self.label, 1)
        self.delete_button = _DeleteButton(delete_icon, tokens.px(tokens.LABEL_DELETE_FONT_EM, base))
        self.delete_button.clicked.connect(lambda: self.editor.remove_chip(self))
        layout.addWidget(self.delete_button, 0, Qt.AlignVCenter)
        self._press = None
        self._message = ''
        self._update_tooltip()

    def text(self):
        return self._value

    def keys(self):
        """The keycap labels shown for a chord ([] for a plain chip)."""
        return [cap.text() for cap in self.key_labels]

    def draggable(self):
        return True

    def set_error(self, message):
        self._message = message or ''
        if bool(self.property(ERROR)) != bool(self._message):
            self.setProperty(ERROR, bool(self._message))
            _repolish(self)
            for label in [self.label] + self.key_labels:
                if label is not None:
                    _repolish(label)
        self._update_tooltip()

    def _update_tooltip(self):
        self.setToolTip(f'{self._value}\n{self._message}' if self._message else self._value)

    # dragging ------------------------------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.position().toPoint()
            self.setFocus(Qt.MouseFocusReason)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is None or not (event.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(event)
        if (event.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        mime = QMimeData()
        mime.setData(CHIP_MIME, self.editor.drag_payload(self.editor.index_of(self)))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.setHotSpot(event.position().toPoint())
        drag.exec(Qt.MoveAction)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if not self.editor.chip_key(self, event):
            super().keyPressEvent(event)


class _ChipArea(QWidget):
    """The grid; accepts drops of this editor's own chips."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setAcceptDrops(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.editor.area_resized(event.size().width())

    def dragEnterEvent(self, event):
        if self.editor.payload_index(event.mimeData()) is not None:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if self.editor.payload_index(event.mimeData()) is not None:
            event.acceptProposedAction()

    def dropEvent(self, event):
        source = self.editor.payload_index(event.mimeData())
        if source is None:
            event.ignore()
            return
        target = self.editor.index_at(event.position().toPoint())
        if source < target:
            target -= 1
        self.editor.move_row(source, target)
        event.acceptProposedAction()


class ChipEditor(QWidget):
    changed = Signal()
    validityChanged = Signal(bool)

    def __init__(self, parse=None, serialise=None, validate_row=None, unique=False, adder=True,
                 add_widget=None, keycap=False, columns=3, count_text=None,
                 placeholder=None, delete_icon=None,
                 add_tooltip=None, duplicate_message=None, parts=None, parent=None):
        """parts: for keycap chords, value -> the label of each key ('ctrl+shift+space' ->
        ['Ctrl', 'Shift', 'Space']); each key is then its own keycap inside the chip."""
        super().__init__(parent)
        if placeholder is None:
            placeholder = QCoreApplication.translate('widgets', 'Add a word, press Enter')
        if add_tooltip is None:
            add_tooltip = QCoreApplication.translate('widgets', 'Add')
        if duplicate_message is None:
            duplicate_message = QCoreApplication.translate('widgets', 'Duplicate item')
        self._parts = parts
        self._parse = parse or (lambda text: [(part.strip(),) for part in (text or '').split(',') if part.strip()])
        self._serialise = serialise or (lambda rows: ', '.join(row[0] for row in rows))
        self._validate_row = validate_row or (lambda row: None)
        self.unique = unique
        self.keycap = keycap
        self.columns = max(1, int(columns))
        self.duplicate_message = duplicate_message
        self._count_text = count_text or (
            lambda n: QCoreApplication.translate('widgets', '%n item(s)', '', n))
        self._delete_icon = delete_icon if delete_icon is not None else line_icon('x', tokens.LABEL_TEXT)
        self._values = []
        self._original_value = ''
        self._original_rows = []
        self._error = ''
        self.chips = []

        base = max(1, self.fontInfo().pixelSize())
        gap = tokens.px(tokens.LABELS_GAP_EM, base)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(gap)

        self.area = _ChipArea(self)
        self.grid = QGridLayout(self.area)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(gap)
        self.grid.setVerticalSpacing(gap)
        self._gap = gap
        self._shown_columns = self.columns
        layout.addWidget(self.area)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(gap)
        self.tools = QHBoxLayout()
        self.tools.setContentsMargins(0, 0, 0, 0)
        self.tools.setSpacing(gap)
        bar.addLayout(self.tools, 1)
        self.count_label = QLabel()
        self.count_label.setProperty(ROLE, 'count')
        bar.addWidget(self.count_label, 0, Qt.AlignRight | Qt.AlignVCenter)
        layout.addLayout(bar)

        self.add_inputs = []
        self.add_button = None
        if adder:
            edit = TextInput(placeholder=placeholder)
            edit.field.setAccessibleName(placeholder)
            edit.returnPressed.connect(self.add_from_inputs)
            edit.textChanged.connect(lambda _t: self.set_add_error(''))
            self.add_inputs.append((0, edit))
            self.add_button = Button(icon='plus')
            self.add_button.setToolTip(add_tooltip)
            self.add_button.setAccessibleName(add_tooltip)
            self.add_button.clicked.connect(self.add_from_inputs)
            edit.set_action(self.add_button)        # `ui action input`: one bar, no gap (#460)
            self.tools.addWidget(edit, 1)
        if add_widget is not None:
            self.tools.addWidget(add_widget, 0)
        if not adder:
            self.tools.addStretch(1)
        self.add_prompt = PromptLabel()
        self.add_prompt.hide()
        layout.addWidget(self.add_prompt)
        # Preferred, not Fixed: a Fixed height is clamped to the size hint, which does not know
        # that a chord's keys wrap (the height depends on the width, 0.2.1 #36).
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._rebuild()
        self._update_count()

    # items ---------------------------------------------------------------------------------
    def items(self):
        return list(self._values)

    def rows(self):
        return [(v,) for v in self._values]

    def set_rows(self, rows):
        self._values = [row[0] for row in rows]
        self._changed()

    def set_value(self, value):
        """Load a stored value, whatever type the caller's `parse` reads (a delimited string,
        a list of items); `value()` returns it unchanged until the items change."""
        self._original_value = value
        rows = self._parse(value)
        self._original_rows = [tuple(r) for r in rows]
        self.set_rows(rows)

    def value(self):
        rows = self.rows()
        if rows == self._original_rows:
            value = self._original_value
            return list(value) if isinstance(value, (list, tuple)) else value
        return self._serialise(rows)

    def set_text(self, text):
        """Load a stored string; `text()` returns it unchanged until the items change."""
        self.set_value('' if text is None else str(text))

    def text(self):
        return self.value()

    def add_row(self, row):
        """Append a value if it is valid; returns the error message, or None when added."""
        row = tuple(row)
        message = self._validate_row(row)
        if message is None and self.unique and row[0] in self._values:
            message = self.duplicate_message
        if message:
            return message
        self._values.append(row[0])
        self._changed()
        return None

    def add_item(self, value):
        return self.add_row((value,))

    def remove_row(self, index):
        if 0 <= index < len(self._values):
            del self._values[index]
            self._changed()
            if self.chips:
                self.chips[min(index, len(self.chips) - 1)].setFocus()

    def remove_chip(self, chip):
        self.remove_row(self.index_of(chip))

    def move_row(self, source, target):
        """Move a value (the keyboard / test equivalent of dragging its chip)."""
        if source == target or not (0 <= source < len(self._values)):
            return
        value = self._values.pop(source)
        target = max(0, min(target, len(self._values)))
        self._values.insert(target, value)
        self._changed()
        self.chips[target].setFocus()

    def index_of(self, chip):
        return self.chips.index(chip) if chip in self.chips else -1

    # adder ---------------------------------------------------------------------------------
    def add_from_inputs(self):
        if not self.add_inputs:
            return
        edit = self.add_inputs[0][1]
        value = edit.text().strip()
        if not value:
            return       # nothing typed: Enter on an empty box adds nothing
        message = self.add_row((value,))
        if message:
            self.set_add_error(message)
            return
        edit.field.clear()
        edit.field.setFocus()

    def set_add_error(self, message):
        for _c, edit in self.add_inputs:
            set_error_state(edit, bool(message))
        self.add_prompt.setText(message or '')
        self.add_prompt.setVisible(bool(message))

    # drag and drop -------------------------------------------------------------------------
    def drag_payload(self, index):
        return QByteArray(f'{id(self)}:{index}'.encode('ascii'))

    def payload_index(self, mime):
        """The dragged chip's index if the drag is one of this editor's chips, else None."""
        if mime is None or not mime.hasFormat(CHIP_MIME):
            return None
        try:
            owner, index = bytes(mime.data(CHIP_MIME)).decode('ascii').split(':')
            owner, index = int(owner), int(index)
        except ValueError:
            return None
        if owner != id(self) or not (0 <= index < len(self._values)):
            return None
        return index

    def index_at(self, pos):
        """Where a chip dropped at pos (area coordinates) goes: before the chip under it, or
        at the end."""
        for i, chip in enumerate(self.chips):
            if chip.geometry().contains(pos):
                return i
        return len(self.chips)

    # keyboard ------------------------------------------------------------------------------
    def chip_key(self, chip, event):
        """On a chip: Delete / Backspace remove it, Alt+arrows move it. True if handled."""
        index = self.index_of(chip)
        key, mods = event.key(), event.modifiers()
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and not mods:
            if not event.isAutoRepeat():    # held down, it would remove chip after chip (#400)
                self.remove_row(index)
            return True
        if mods == Qt.AltModifier:
            step = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -self.columns,
                    Qt.Key_Down: self.columns}.get(key)
            if step is not None:
                self.move_row(index, max(0, min(len(self._values) - 1, index + step)))
                return True
        return False

    # change handling -----------------------------------------------------------------------
    def _rebuild(self):
        for chip in self.chips:
            self.grid.removeWidget(chip)
            detach(chip, delete=True)
        self.chips = []
        for i, value in enumerate(self._values):
            chip = Chip(self, value, self.keycap, self._delete_icon,
                        self._parts if self.keycap else None, self.area)
            chip.show()
            self.chips.append(chip)
        self._place_chips(self.area.width() if self.area.width() > 1 else None)
        self.area.setVisible(bool(self.chips))

    def effective_columns(self, width=None):
        """How many columns are used in an area `width` wide: `columns`, fewer when a chord's
        keys would not fit one line in a column (they would wrap, so use the width instead)."""
        wanted = max((chip.sizeHint().width() for chip in self.chips if chip.fit_content), default=0)
        if width is None or not wanted:
            return self.columns
        return max(1, min(self.columns, (width + self._gap) // (wanted + self._gap)))

    def _place_chips(self, width=None):
        columns = self.effective_columns(width)
        self._shown_columns = columns
        for chip in self.chips:
            self.grid.removeWidget(chip)
        for c in range(self.columns):
            self.grid.setColumnStretch(c, 1 if c < columns else 0)
        for i, chip in enumerate(self.chips):
            self.grid.addWidget(chip, i // columns, i % columns)

    def area_resized(self, width):
        if self.effective_columns(width) != self._shown_columns:
            self._place_chips(width)

    def _changed(self):
        self._rebuild()
        self._update_count()
        was_valid = not self._error
        self._error = self._validate_all()
        self.changed.emit()
        if was_valid != (not self._error):
            self.validityChanged.emit(not self._error)

    def _validate_all(self):
        first = ''
        seen = set()
        for i, (chip, value) in enumerate(zip(self.chips, self._values)):
            message = self._validate_row((value,))
            if message is None and self.unique:
                if value in seen:
                    message = self.duplicate_message
                seen.add(value)
            chip.set_error(message)
            if message and not first:
                first = QCoreApplication.translate('widgets', 'Item {number}: {message}').format(
                    number=i + 1, message=message)
        return first

    def _update_count(self):
        self.count_label.setText(self._count_text(len(self._values)))

    def error(self):
        """The first invalid item as 「第 N 項：message」, or ''."""
        return self._error

    def is_valid(self):
        return not self._error

    def flush(self):
        """ListEditor compatibility: changes are applied at once here, nothing is pending."""
