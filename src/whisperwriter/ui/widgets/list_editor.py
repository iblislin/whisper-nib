# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A list editor for a list stored as one delimited string: one item per row, add (Enter),
delete (x), drag to reorder, an item count, and Semantic's error state for invalid rows.

One component, configured per list rather than copied:

- a plain ordered list (one text column),
- a set-like list (`unique=True`),
- a pair list (two text columns plus a toggle column), e.g. `wrong => right` rules,
- a read-only list filled by another widget (`adder=False`, rows added with `add_row`).

The caller supplies `parse(value) -> [row tuple]` and `serialise(rows) -> value`, and
`validate_row(row) -> message or None`; the editor never knows the storage grammar. The value
is a delimited string (`set_text` / `text`) or anything else the caller's parse reads, such as a
list of items (`set_value` / `value`). If the rows are unchanged, the original value is returned
as it was, so merely opening and saving never rewrites the stored value.
"""
from PySide6.QtCore import QCoreApplication, QModelIndex, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QSizePolicy,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from whisperwriter.ui.widgets.form_state import FocusFade, PromptLabel, set_error_state
from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ROLE
from .buttons import Button
from .colour import qcolor
from .fonts import pin_base_font
from .toggle import Toggle, paint_toggle, toggle_size

TEXT = 'text'
TOGGLE = 'toggle'
_VALUE = Qt.UserRole + 1          # a toggle cell's bool
_MISSING = Qt.UserRole + 2        # a text cell that has no value yet (shown empty)
COUNT_BESIDE_EM = 40.0            # `fill`: the least width of the editor with the count in the add row


class Column:
    """One column of a ListEditor: `kind` is 'text' or 'toggle'. `tip` says what the column means: the
    tooltip of its title and of its input in the row for a new item, which gives it to the
    keyboard and a screen reader."""

    def __init__(self, title='', kind=TEXT, editable=True, placeholder='', tip=''):
        self.tip = tip
        self.title = title
        self.kind = kind
        self.editable = editable
        self.placeholder = placeholder


class _CellDelegate(QStyledItemDelegate):
    """Paints toggle cells as Semantic toggles and the last column as the delete x."""

    def __init__(self, editor):
        super().__init__(editor.view)
        self.editor = editor

    def paint(self, painter, option, index):
        column = index.column()
        if column == self.editor.delete_column:
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ''
            style = opt.widget.style() if opt.widget else None
            if style:
                style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
            painter.save()
            painter.setPen(qcolor(tokens.RED if self.editor.deletes(option.rect, index.row())
                                  else tokens.BUTTON_TEXT))
            painter.drawText(option.rect, Qt.AlignCenter, '×')
            painter.restore()
            return
        spec = self.editor.columns[column] if column < len(self.editor.columns) else None
        if spec is not None and spec.kind == TOGGLE:
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ''
            if opt.widget:
                opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
            checked = bool(index.data(_VALUE))
            # fomantic-qt centres its lane in the cell and fades it itself when disabled;
            # `row_height` keeps every row taller than the lane.
            paint_toggle(painter, QRectF(option.rect), checked,
                         'default' if self.editor.isEnabled() else 'disabled')
            return
        super().paint(painter, option, index)

    def editorEvent(self, event, model, option, index):
        column = index.column()
        spec = self.editor.columns[column] if column < len(self.editor.columns) else None
        if event.type() == event.Type.MouseButtonRelease and event.button() == Qt.LeftButton:
            if column == self.editor.delete_column:
                self.editor.remove_row(index.row())
                return True
            if spec is not None and spec.kind == TOGGLE and spec.editable:
                self.editor.set_cell(index.row(), column, not bool(index.data(_VALUE)))
                return True
        return super().editorEvent(event, model, option, index)

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if isinstance(editor, QLineEdit):
            editor.setProperty(ROLE, 'cell-editor')
        return editor


class ListEditor(QWidget):
    changed = Signal()
    validityChanged = Signal(bool)

    def __init__(self, columns=None, parse=None, serialise=None, validate_row=None, unique=False,
                 adder=True, add_label=None, count_text=None, visible_rows=6,
                 duplicate_message=None, fill=False, parent=None):
        """`fill` (the 「詞庫」 page's 固定替換, #224): the list takes all the height it is given and
        scrolls inside it, under the row for a new item, which has the count at its end."""
        super().__init__(parent)
        self._fill = fill
        self.columns = list(columns or [Column()])
        self.text_columns = [i for i, c in enumerate(self.columns) if c.kind == TEXT]
        self.delete_column = len(self.columns)
        self._parse = parse or (lambda text: [(part.strip(),) for part in (text or '').split(',') if part.strip()])
        self._serialise = serialise or (lambda rows: ', '.join(row[0] for row in rows))
        self._validate_row = validate_row or (lambda row: None)
        self.unique = unique
        self.duplicate_message = duplicate_message if duplicate_message is not None else \
            QCoreApplication.translate('widgets', 'Duplicate item')
        self._count_text = count_text or (
            lambda n: QCoreApplication.translate('widgets', '%n item(s)', '', n))
        self._visible_rows = visible_rows
        self._original_value = ''
        self._original_rows = []
        self._filling = False
        self._error = ''
        self._notify = QTimer(self)
        self._notify.setSingleShot(True)
        self._notify.setInterval(0)
        self._notify.timeout.connect(self._after_change)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = self.base_px()
        layout.setSpacing(tokens.px(0.4, base))

        self.view = QTreeWidget()
        self.view.setProperty(ROLE, 'list-editor')
        self.view.setColumnCount(len(self.columns) + 1)
        self.view.setRootIsDecorated(False)
        self.view.setUniformRowHeights(True)
        self.view.setIndentation(0)
        self.view.setAllColumnsShowFocus(True)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setDragDropMode(QAbstractItemView.InternalMove)
        self.view.setDefaultDropAction(Qt.MoveAction)
        self.view.setDragEnabled(True)
        self.view.setAcceptDrops(True)
        self.view.setDropIndicatorShown(True)
        self.view.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                  | QAbstractItemView.SelectedClicked)
        self.view.setMouseTracking(True)
        self.view.setItemDelegate(_CellDelegate(self))
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        titles = [c.title for c in self.columns] + ['']
        self.view.setHeaderLabels(titles)
        for i, column in enumerate(self.columns):
            self.view.headerItem().setToolTip(i, column.tip)
        self.view.setHeaderHidden(len(self.columns) == 1)
        header = self.view.header()
        # A table reads at the base font whatever the platform says about item views (rc.5).
        pin_base_font(self.view, header)
        header.setStretchLastSection(False)
        header.setSectionsMovable(False)
        track_w = toggle_size().width()
        for i, column in enumerate(self.columns):
            if column.kind == TEXT:
                header.setSectionResizeMode(i, QHeaderView.Stretch)
            else:
                header.setSectionResizeMode(i, QHeaderView.Fixed)
                fm = QFontMetrics(self.font())
                header.resizeSection(i, max(track_w + tokens.px(1.0, base), fm.horizontalAdvance(column.title) + tokens.px(1.5, base)))
        header.setSectionResizeMode(self.delete_column, QHeaderView.Fixed)
        header.resizeSection(self.delete_column, tokens.px(2.2, base))
        layout.addWidget(self.view)

        model = self.view.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.rowsMoved, model.dataChanged):
            signal.connect(self._schedule)
        self.view.itemChanged.connect(self._on_item_changed)
        self.view.installEventFilter(self)
        self._mouse = None                      # where it is over the list, in its viewport
        self.view.viewport().installEventFilter(self)

        # Bottom bar: the adder inputs (or a caller's tools) in one row, the count right-aligned
        # in a row of its own below them. Beside them the count made the add row of the pair
        # list (two inputs, the loose-match toggle, the button) wider than a page at the
        # settings window's minimum width (#56).
        bar = QVBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(tokens.px(0.4, base))
        self.tools = QHBoxLayout()
        self.tools.setContentsMargins(0, 0, 0, 0)
        self.tools.setSpacing(tokens.px(0.4, base))
        bar.addLayout(self.tools)
        self.count_label = QLabel()
        self.count_label.setProperty(ROLE, 'count')
        bar.addWidget(self.count_label, 0, Qt.AlignRight | Qt.AlignVCenter)
        layout.addLayout(bar)

        self.add_inputs = []
        self.add_toggles = {}
        self.add_button = None
        if adder:
            for i, column in enumerate(self.columns):
                if column.kind == TEXT:
                    edit = QLineEdit()
                    edit.setPlaceholderText(column.placeholder or column.title)
                    edit.returnPressed.connect(self.add_from_inputs)
                    edit.textChanged.connect(lambda _t: self.set_add_error(''))
                    FocusFade.install(edit)
                    self.tools.addWidget(edit, 1)
                    self.add_inputs.append((i, edit))
                else:
                    toggle = Toggle(column.title)
                    self.tools.addWidget(toggle, 0)
                    self.add_toggles[i] = toggle
            self.add_button = Button(add_label if add_label is not None
                                     else QCoreApplication.translate('widgets', 'Add'))
            self.add_button.clicked.connect(self.add_from_inputs)
            self.tools.addWidget(self.add_button, 0)
        self.add_prompt = PromptLabel()
        self.add_prompt.hide()
        layout.addWidget(self.add_prompt)
        for i, control in [*self.add_inputs, *self.add_toggles.items()]:
            control.setToolTip(self.columns[i].tip)
            control.setAccessibleDescription(self.columns[i].tip)
        if fill:
            layout.removeWidget(self.view)
            layout.addWidget(self.view, 1)
            self.tools.addWidget(self.count_label, 0)
        self.setSizePolicy(QSizePolicy.Expanding,
                           QSizePolicy.Expanding if fill else QSizePolicy.Fixed)
        self._fit_height()
        self._update_count()

    # sizes ---------------------------------------------------------------------------------
    def base_px(self):
        return max(1, self.fontInfo().pixelSize())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fill:      # in a narrow window the inputs need the room: no count, no cut example
            wide = self.width() >= tokens.px(COUNT_BESIDE_EM, self.base_px())
            self.count_label.setVisible(wide)
            for i, edit in self.add_inputs:
                column = self.columns[i]
                edit.setPlaceholderText(wide and column.placeholder or column.title)

    def row_height(self):
        base = self.base_px()
        return max(QFontMetrics(self.font()).lineSpacing() + 2 * tokens.px(0.45, base),
                   toggle_size().height() + 6)

    def _fit_height(self):
        header = 0 if self.view.isHeaderHidden() else self.view.header().sizeHint().height()
        rows = 3 if self._fill else max(
            3, min(self._visible_rows, self.view.topLevelItemCount() + 1))
        height = header + rows * self.row_height() + 2 * self.view.frameWidth() + 2
        if self._fill:
            self.view.setMinimumHeight(height)
        else:
            self.view.setFixedHeight(height)

    # rows ----------------------------------------------------------------------------------
    def rows(self):
        out = []
        for r in range(self.view.topLevelItemCount()):
            item = self.view.topLevelItem(r)
            row = []
            for c, column in enumerate(self.columns):
                if column.kind == TOGGLE:
                    row.append(bool(item.data(c, _VALUE)))
                elif item.data(c, _MISSING):
                    row.append(None)
                else:
                    row.append(item.text(c))
            out.append(tuple(row))
        return out

    def _make_item(self, row):
        item = QTreeWidgetItem()
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        if any(c.editable and c.kind == TEXT for c in self.columns):
            flags |= Qt.ItemIsEditable
        item.setFlags(flags)       # no ItemIsDropEnabled: a drop lands between rows
        for c, column in enumerate(self.columns):
            value = row[c] if c < len(row) else None
            if column.kind == TOGGLE:
                item.setData(c, _VALUE, bool(value))
            elif value is None:
                item.setData(c, _MISSING, True)
                item.setText(c, '')
            else:
                item.setText(c, str(value))
        item.setToolTip(self.delete_column, QCoreApplication.translate('widgets', 'Delete'))
        item.setSizeHint(0, QSize(0, self.row_height()))
        return item

    def set_rows(self, rows):
        self._filling = True
        self.view.clear()
        for row in rows:
            self.view.addTopLevelItem(self._make_item(row))
        self._filling = False
        self._notify.stop()
        self._after_change()

    def set_value(self, value):
        """Load a stored value, whatever type the caller's `parse` reads (a delimited string,
        a list of items); `value()` returns it unchanged until the rows change."""
        self._original_value = value
        rows = self._parse(value)
        self._original_rows = list(rows)
        self.set_rows(rows)

    def value(self):
        rows = self.rows()
        if rows == self._original_rows:
            value = self._original_value
            return list(value) if isinstance(value, (list, tuple)) else value
        return self._serialise(rows)

    def set_text(self, text):
        """Load a stored string; `text()` returns it unchanged until the rows change."""
        self.set_value('' if text is None else str(text))

    def text(self):
        return self.value()

    def add_row(self, row):
        """Append a row if it is valid; returns the error message, or None when added."""
        row = tuple(row)
        message = self._validate_row(row)
        if message is None and self.unique and row in self.rows():
            message = self.duplicate_message
        if message:
            return message
        self.view.addTopLevelItem(self._make_item(row))
        self.view.scrollToBottom()
        return None

    def remove_row(self, index):
        if 0 <= index < self.view.topLevelItemCount():
            self.view.takeTopLevelItem(index)

    def deletes(self, rect, row):
        """Whether the x of `row`, drawn in `rect`, is red (#309: it deletes at once, and red at rest
        would be the loudest thing of the list): the mouse is on it, or the keyboard is on the list
        and Delete would remove the row. No key leads to the x itself."""
        if self._mouse is not None and rect.contains(self._mouse):
            return True
        item = self.view.topLevelItem(row)
        return self.view.hasFocus() and item is not None and item.isSelected()

    def _x_at(self, point):
        """The rectangle of the x at `point` of the viewport, or None."""
        index = QModelIndex() if point is None else self.view.indexAt(point)
        return self.view.visualRect(index) if index.column() == self.delete_column else None

    def _mouse_moved(self, point):
        """Repaint the x that the mouse left and the one that it came to, nothing else."""
        before, now = self._x_at(self._mouse), self._x_at(point)
        self._mouse = point
        if before != now:
            for rect in (before, now):
                if rect is not None:
                    self.view.viewport().update(rect)

    def set_cell(self, row, column, value):
        item = self.view.topLevelItem(row)
        if item is None:
            return
        if self.columns[column].kind == TOGGLE:
            item.setData(column, _VALUE, bool(value))
        else:
            item.setData(column, _MISSING, None)
            item.setText(column, str(value))

    def move_row(self, source, target):
        """Move a row (the keyboard / test equivalent of dragging it)."""
        if source == target or not (0 <= source < self.view.topLevelItemCount()):
            return
        item = self.view.takeTopLevelItem(source)
        self.view.insertTopLevelItem(max(0, min(target, self.view.topLevelItemCount())), item)
        self.view.setCurrentItem(item)

    # adder ---------------------------------------------------------------------------------
    def add_from_inputs(self):
        if not self.add_inputs:
            return
        row = []
        for c, column in enumerate(self.columns):
            if column.kind == TOGGLE:
                row.append(self.add_toggles[c].isChecked())
            else:
                edit = dict(self.add_inputs)[c]
                row.append(edit.text().strip())
        if all(not row[c] for c in self.text_columns[:1]):
            return     # nothing typed: Enter on an empty box adds nothing
        message = self.add_row(row)
        if message:
            self.set_add_error(message)
            return
        for _c, edit in self.add_inputs:
            edit.clear()
        self.add_inputs[0][1].setFocus()

    def set_add_error(self, message):
        for _c, edit in self.add_inputs:
            set_error_state(edit, bool(message))
        self.add_prompt.setText(message or '')
        self.add_prompt.setVisible(bool(message))

    # change handling -----------------------------------------------------------------------
    def _on_item_changed(self, item, column):
        if self._filling:
            return
        if column < len(self.columns) and self.columns[column].kind == TEXT and item.data(column, _MISSING):
            self._filling = True
            item.setData(column, _MISSING, None)
            self._filling = False

    def _schedule(self, *_):
        if not self._filling:
            self._notify.start()

    def _after_change(self):
        self._update_count()
        self._fit_height()
        was_valid = not self._error
        self._error = self._validate_all()
        self.changed.emit()
        if was_valid != (not self._error):
            self.validityChanged.emit(not self._error)

    def _validate_all(self):
        first = ''
        seen = set()
        error_brush = QBrush(qcolor(tokens.ERROR_BACKGROUND))
        error_text = QBrush(qcolor(tokens.ERROR_TEXT))
        self._filling = True
        for r, row in enumerate(self.rows()):
            message = self._validate_row(row)
            if message is None and self.unique:
                if row in seen:
                    message = self.duplicate_message
                seen.add(row)
            item = self.view.topLevelItem(r)
            item.setToolTip(0, message or '')
            for c in range(len(self.columns) + 1):
                item.setBackground(c, error_brush if message else QBrush())
                item.setForeground(c, error_text if message else QBrush())
            if message and not first:
                first = QCoreApplication.translate('widgets', 'Item {number}: {message}').format(
                    number=r + 1, message=message)
        self._filling = False
        return first

    def _update_count(self):
        self.count_label.setText(self._count_text(self.view.topLevelItemCount()))

    def error(self):
        """The first invalid row as 「第 N 項：message」, or ''."""
        return self._error

    def is_valid(self):
        return not self._error

    def flush(self):
        """Apply pending change notifications now (tests, and before reading on save)."""
        if self._notify.isActive():
            self._notify.stop()
            self._after_change()

    # keyboard ------------------------------------------------------------------------------
    def eventFilter(self, obj, event):
        """On the list: Delete removes the selected rows, Alt+Up / Alt+Down move one."""
        if obj is not self.view:                # its viewport: where the mouse is
            if event.type() == event.Type.MouseMove:
                self._mouse_moved(event.position().toPoint())
            elif event.type() == event.Type.Leave:
                self._mouse_moved(None)
            return False
        if obj is self.view and event.type() == event.Type.KeyPress \
                and self.view.state() != QAbstractItemView.EditingState:
            key, mods = event.key(), event.modifiers()
            if key in (Qt.Key_Delete, Qt.Key_Backspace) and not mods:
                if event.isAutoRepeat():    # held down, it would remove row after row (#400)
                    return True
                rows = sorted({self.view.indexOfTopLevelItem(i) for i in self.view.selectedItems()},
                              reverse=True)
                for r in rows:
                    self.remove_row(r)
                return bool(rows)
            if mods == Qt.AltModifier and key in (Qt.Key_Up, Qt.Key_Down):
                item = self.view.currentItem()
                if item is not None:
                    r = self.view.indexOfTopLevelItem(item)
                    self.move_row(r, r - 1 if key == Qt.Key_Up else r + 1)
                return True
        return super().eventFilter(obj, event)
