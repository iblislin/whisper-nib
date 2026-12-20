# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「可用的模型」 (0.2.1 #65): the catalogue models under the whisper.cpp model path, in the Model
tab, where the download used to be the 狀態 page's button and dialog.

    模型路徑  [E:/models/…r3.2-q8_0.bin   ][瀏覽…]
    可用的模型
     r3.2 q8_0   874.2 MB  使用中
     r3.2 f16   1.6 GB  已下載        [使用]
     r3.2 q5_0     ...  ██░ 42%       [取消]
    下載位置：%LOCALAPPDATA%\\WhisperWriter\\models  [開啟資料夾]

One row per models.MODEL_ASSETS entry (a semantic_qt Table): its name, size and state, and one
action. The states, strongest first:

    downloading  fomantic-qt's compact DownloadRow: a bar and 「N%」, the megabytes in its
                 tooltip; 「檢查中…」 while its checksum is verified   「取消」
    failed       「下載失敗」, the reason in its tooltip       「下載」
    mismatch     「檢查碼不符」 (the file is not the release's) 「下載」 (replaces it in place)
    in_use       「使用中」: the model the field's path resolves to (models.resolve_model, so
                 with no path set the newest model of the models folder)   no button
    verifying    「檢查中…」 while the file is hashed            「使用」, disabled
    downloaded   「已下載」                                    「使用」
    absent       「未下載」                                    「下載」

「使用」 puts the file's path into the model path field, as 「瀏覽…」 would: it is an edit like
any other, stored by 套用 (which rebuilds the engine, the setting's reload_backend level) and
undone by 還原. The list follows the field, not the stored value.

The whisper.cpp list folds its 「舊版」 group (#188): the newest round's rows come first, and the older
rounds are one fomantic-qt Accordion item (FoldRow) that is itself the table's last row, inside its
frame, right under the newest rows and looking like the 「最新」 group row (bold, the cells' padding
and top border, the stripe and the hover), with the accordion's chevron and the summary
「N 個模型，M 個已下載」. Its content is a second table with the same columns and no frame of its
own (the header above serves both, the widths are shared, the striping continues), so the rows it
opens and closes line up with the columns above, in the same frame:

     最新
     r6 q8_0 ...
     > 舊版  4 個模型，1 個已下載
       r4 q8_0 ...        (while open)

It opens by itself, with no slide while the list is built and with one after that, when a row the
user works with comes into it (the model in use, which is also what a row picked with 「使用」 or a
path typed into the field becomes, or a download in progress); nothing closes it but the user, a
row that stays under work does not reopen what the user closed, and its title takes the keyboard
focus (Tab; Enter or Space toggles it). While it slides, the page around the table grows or shrinks
with it in the same pass (grow_at_once), so the rows above it never change size.

The rows read update_ui.ModelController, which does every slow thing on a worker thread (the
listing, hashing, the download); the list only looks at the disk with cheap stat calls.

A setting gets this block by declaring `ui(panel='model_list')` (PANELS below); the settings
window never names the setting.
"""
import dataclasses
import os
import re

from fomantic_qt.accordion import Accordion, content_padding
from fomantic_qt.contrib.download import DownloadRow, format_size
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from whisperwriter import ct2_models
from whisperwriter import icons
from whisperwriter import models
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Message, Span, Table
from whisperwriter.ui.stylesheet import PRIMARY_VARIANT, ROLE
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui import theme

CONTEXT = 'model_list'
TITLE = QT_TRANSLATE_NOOP('model_list', 'Available models')
HEADER_MODEL = QT_TRANSLATE_NOOP('model_list', 'Model')
HEADER_SIZE = QT_TRANSLATE_NOOP('model_list', 'Size')
HEADER_STATE = QT_TRANSLATE_NOOP('model_list', 'State')
HEADER_ACTION = QT_TRANSLATE_NOOP('model_list', 'Action')
STATE_TEXT = {
    'absent': QT_TRANSLATE_NOOP('model_list', 'Not downloaded'),
    'downloaded': QT_TRANSLATE_NOOP('model_list', 'Downloaded'),
    'in_use': QT_TRANSLATE_NOOP('model_list', 'In use'),
    'mismatch': QT_TRANSLATE_NOOP('model_list', 'Checksum mismatch'),
    'verifying': QT_TRANSLATE_NOOP('model_list', 'Checking…'),
    'failed': QT_TRANSLATE_NOOP('model_list', 'Download failed'),
}
# the download row's: before the first byte, and the word in front of 「49.5 / 109.8 MB」
WAITING = QT_TRANSLATE_NOOP('model_list', 'Downloading…')
DOWNLOADED = QT_TRANSLATE_NOOP('model_list', 'Downloaded')
MISMATCH_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'The file does not match the release; downloading it again is recommended')
DOWNLOAD = QT_TRANSLATE_NOOP('model_list', 'Download')
CANCEL = QT_TRANSLATE_NOOP('model_list', 'Cancel')
USE = QT_TRANSLATE_NOOP('model_list', 'Use')
USE_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'Put this model into Model path; it is used once you apply the settings')
FOLDER = QT_TRANSLATE_NOOP('model_list', 'Download location: {folder}')
OPEN_FOLDER = QT_TRANSLATE_NOOP('model_list', 'Open folder')
NO_CONTROLLER = QT_TRANSLATE_NOOP('model_list', 'Models cannot be downloaded from here')
DASH = '—'
# a group's title is one bold cell across the whole row (Span): it takes no width of its columns
GROUP_NEWEST = QT_TRANSLATE_NOOP('model_list', 'Newest')
GROUP_OLDER = QT_TRANSLATE_NOOP('model_list', 'Older')
# states whose file is on this computer: what 「N 個已下載」 counts on the folded group's title
HAVE_FILE = ('downloaded', 'in_use', 'verifying', 'mismatch')


def tr(text):
    return translate(CONTEXT, text)


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def _catalogue_remote(spec):
    """A RemoteModel of `spec` with no asset, for the local look-ups (models.local_candidates)."""
    return models.RemoteModel(spec, None, 0)


class MiddleElidedLabel(QLabel):
    """One line that shows as much of its text as fits, eliding the MIDDLE (a folder keeps its
    start and its last part: 「下載位置：C:\\Users\\…\\WhisperWriter\\models」); never wraps.
    The caller puts the full value in the tooltip."""

    def __init__(self, text='', parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(False)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._full = ''
        self.set_full_text(text)

    def full_text(self):
        return self._full

    def set_full_text(self, text):
        self._full = text or ''
        self._elide()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full), super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideMiddle, max(0, self.width())))


class StateCell(QWidget):
    """The state column: the state's text or, in its place while downloading, the compact download
    row (fomantic-qt's, #143: the same counting as the Updates page), with the megabytes in its
    tooltip and its accessible name."""

    def __init__(self, parent=None, wrap=False):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel()
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(wrap)        # a long state breaks at a space when the row is narrow
        self.download = DownloadRow(
            {'waiting': tr(WAITING), 'downloaded': tr(DOWNLOADED),
             'checking': tr(STATE_TEXT['verifying'])}, compact=True, color='primary')
        row.addWidget(self.label, 0, Qt.AlignVCenter)
        row.addWidget(self.download, 1, Qt.AlignVCenter)
        self.download.hide()

    def sizeHint(self):
        """The table gives a cell the width it asks for, and the download row asks for the shortest
        bar there is: ask for a readable one, which still gives way in a narrow window."""
        hint = super().sizeHint()
        if not self.download.isHidden():
            hint.setWidth(hint.width() + theme.px(theme.PROGRESS_TINY_WIDTH_EM, _base(self)))
        return hint

    def show_text(self, text, tip=''):
        self.download.hide()
        self.label.setText(text)
        self.label.setToolTip(tip)
        self.label.show()

    def show_download(self, done, total):
        """`done` of `total` bytes (total 0: the size is not known yet)."""
        row = self.download
        if row.isHidden():
            self.label.hide()
            row.set_waiting()               # a new download
            row.show()
        if total and done >= total:
            if row.state != 'checking':
                row.set_bytes(done, total)
                row.set_checking()
        elif total:
            row.set_bytes(done, total)


class FlushLayout(QLayout):
    """One fomantic-qt widget laid out flush with its neighbours.

    A `BoxWidget` (the Accordion) keeps `margins` free on every side of its box for the shadow of
    a variant that has one; this one does not, so its fold row would sit 4 px inside the table's
    frame and the rows in it 4 px off their columns. Qt's own layouts take no negative margins
    (measured: ignored), so this layout gives the widget a rectangle larger than its own by
    `margins` on each side, and reports the sizes less them."""

    def __init__(self, widget, parent=None):
        super().__init__(parent)
        self._items = []
        self._widget = widget
        self.setContentsMargins(0, 0, 0, 0)
        self.addWidget(widget)

    def _grow(self):
        top, right, bottom, left = (round(m) for m in self._widget.margins)
        return top, right, bottom, left

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def setGeometry(self, rect):
        super().setGeometry(rect)
        top, right, bottom, left = self._grow()
        grown = rect.adjusted(-left, -top, right, bottom)
        item = self._items[0]
        # as tall as its content needs at that width, never as tall as the room (a layout item
        # would do this itself)
        grown.setHeight(min(grown.height(), item.heightForWidth(grown.width())
                            if item.hasHeightForWidth() else item.sizeHint().height()))
        # the widget itself, not its layout item: the item keeps a widget inside the rectangle
        # its size policy allows and would pull the grown one back in by 4 px
        self._widget.setGeometry(grown)

    def _less(self, size):
        top, right, bottom, left = self._grow()
        return QSize(max(0, size.width() - left - right), max(0, size.height() - top - bottom))

    def sizeHint(self):
        return self._less(self._items[0].sizeHint())

    def minimumSize(self):
        return self._less(self._items[0].minimumSize())

    def hasHeightForWidth(self):
        return self._items[0].hasHeightForWidth()

    def heightForWidth(self, width):
        top, right, bottom, left = self._grow()
        return max(0, self._items[0].heightForWidth(width + left + right) - top - bottom)


class FoldRow(Accordion):
    """The folded group (#188) as a row of the table above it: fomantic-qt's Accordion (its
    behaviour, chevron, slide, fade, summary and focusable title unchanged) whose title is laid out
    and painted as that table's group title row, and whose content has no padding, so the rows it
    opens follow the title row with no gap.

    The title row is `row_height()` tall (the 「最新」 row's height), its text bold and its chevron
    and text `CELL_PADDING_EM` in from the frame, as a cell's; the row has the cells' top border
    and the stripe (`stripe`) or the hover tint of the table. The title box the Accordion paints
    its text, summary and focus ring in is the row less that padding, so the ring stays inside the
    table's border and the summary elides before the right padding; a click anywhere on the row
    toggles it.

    The look is set by overriding the Accordion's `_layout_at` and `_title_style`: fomantic-qt has
    no option for a title's padding and weight or a content with no padding (see the report on
    #188 for the option proposed upstream)."""

    _row_height = None              # set before the first layout that needs it (see __init__)
    hint_changed = None             # called after every updateGeometry (the slide's steps)

    def __init__(self, title, content, row_height, stripe, base):
        self._pad = theme.px(theme.CELL_PADDING_EM[1], base)
        self._stripe = stripe
        super().__init__([(title, content, '')], width=None, exclusive=False,
                         focusable_titles=True)
        self._row_height = row_height
        self._relayout()

    def updateGeometry(self):
        # the Accordion calls this on every step of its slide, from the animation's tick: the
        # owner brings the page to the new height before Qt's posted LayoutRequests run, the
        # first of which would fit the taller fold into the table's old height. A LayoutRequest
        # cannot be caught first: QApplication hands it to the widget's layout before any event
        # filter of the widget sees it.
        super().updateGeometry()
        if self.hint_changed is not None:
            self.hint_changed()

    def _title_style(self, i):
        # the group title row's text is bold (Span(bold=True)); the plain accordion's is not
        return dataclasses.replace(super()._title_style(i), weight=700)

    def _layout_at(self, width):
        g = super()._layout_at(width)
        if self._row_height is None:
            return g
        row, pad = float(self._row_height()), self._pad
        last = len(g.items) - 1
        grow = 0.0                  # how much lower everything under the last rect is now
        for i, it in enumerate(g.items):
            for rect in (it.title, it.icon):
                rect.translate(0, grow)
            it.text_baseline += grow
            extra = row - it.title.height()
            it.title.setHeight(row)
            it.title.adjust(pad, 0, -pad, 0)
            it.icon.translate(pad, extra / 2)       # centred in the taller row, as a cell's text
            it.text_x += pad
            it.text_baseline += extra / 2
            grow += extra
            if it.content is not None:
                # no content padding: the rows open right under the title row; the slide's share
                # of the height (the content box over its natural height) is kept
                top_pad, _, bottom_pad, _ = content_padding(self.variant, i == last)
                line = it.paragraph.height()
                natural = top_pad + line + bottom_pad
                shown = it.content.height() / natural * line if natural else 0.0
                top = it.content.y() + grow
                grow += shown - it.content.height()
                it.content = QRectF(it.content.x(), top, it.content.width(), shown)
                it.paragraph = QRectF(it.content.x(), top, it.content.width(), line)
        g.box.setHeight(g.box.height() + grow)
        return g

    def row_rect(self, i=0):
        """The whole row of title `i` (the title box plus the cell padding on both sides)."""
        return self.layout().items[i].title.adjusted(-self._pad, 0, self._pad, 0)

    def title_at(self, pos):
        for i in range(self.count()):
            if self.row_rect(i).contains(QPointF(pos)):
                return i
        return -1

    def paintEvent(self, event):
        p = QPainter(self)
        for i in range(self.count()):
            rect = self.row_rect(i)
            if self.hover_index() == i:
                p.fillRect(rect, qcolor(theme.ROW_HOVER))
            elif self._stripe:
                p.fillRect(rect, qcolor(theme.TABLE_STRIPE))
            p.fillRect(QRectF(rect.x(), rect.y(), rect.width(), 1), qcolor(theme.TABLE_ROW_BORDER))
        p.end()
        super().paintEvent(event)


def grow_at_once(widget):
    """Size every widget from `widget` up to the scroll area's content to what `widget` asks for
    now, from the top down, before any layout on the way runs (#188: called by the fold row on
    every step of its slide, `ModelList._fold_hint_changed`).

    Qt itself climbs one level per pass of the event loop: each layout fits its content into the
    size it still has, then asks its parent. The settings page is six widgets deep, so for several
    frames of the fold's 350 ms slide the table fitted the taller fold into its old height by
    squeezing every row above it, which then sprang back. Without a scroll area above (a window
    of its own) nothing is done and Qt's own passes stand."""
    chain, w = [], widget
    while True:
        parent = w.parentWidget()
        if parent is None or w.isWindow():
            return
        chain.append(w)
        area = parent.parentWidget()
        if isinstance(area, QScrollArea) and area.widget() is w:
            break
        w = parent
    for w in chain:             # every layout on the way forgets the size it had cached
        w.updateGeometry()
    # the scroll area sizes its content from its height for width ...
    QCoreApplication.sendEvent(area, QEvent(QEvent.LayoutRequest))
    # ... and each layout, from the top down, lays its children out at their new size (an
    # invalidated layout ignores its widget's resize and waits for its own LayoutRequest; the one
    # of `widget` would fit the taller content into the old height first)
    for w in reversed(chain):
        layout = w.layout()
        if isinstance(layout, QLayout):
            layout.activate()


class ModelList(QWidget):
    """The block itself. `path_value()` is the model path field's current value (None when
    unset); `useRequested(path)` asks the owner to put `path` into that field."""

    useRequested = Signal(str)

    def __init__(self, path_value=None, parent=None):
        super().__init__(parent)
        self.path_value = path_value or (lambda: None)
        self.controller = None
        self.specs = self.catalogue()
        base = _base(self)
        layout = QVBoxLayout(self)
        # its own block under the field, not inside it (the field's hover and focus highlight
        # is the path input's only); attach_model_list indents it by the field's own padding
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.LABELS_GAP_EM, base))
        self.title = QLabel(tr(TITLE))
        self.title.setObjectName('model_list_title')
        self.title.setProperty(ROLE, 'field-label')
        layout.addWidget(self.title)
        # the name and the size never wrap (_fit_columns); the state takes the rest
        headers = [tr(HEADER_MODEL), tr(HEADER_SIZE), tr(HEADER_STATE), tr(HEADER_ACTION)]
        self.table = Table(headers, stretch=(0, 0, 1, 0))
        self.table.setObjectName('model_list_table')
        self._cells = {}            # key -> StateCell
        self._buttons = {}          # key -> QPushButton
        self._states = {}           # key -> the state shown
        rows = []
        fold_rows = []              # the rows of the folded group (#188), a table of their own
        self.row_of = {}            # key -> its row of ITS table (a group's title takes a row)
        self.table_of = {}          # key -> the table the row is in
        self.group_rows = []        # the rows of `table` that only name a group
        self.group_members = {}     # a group's title row -> the keys under it
        self.fold_keys = []         # the keys under the accordion's title
        folded_titles = {tr(g) for g in self.folded_groups}
        groups = self.groups()
        self.fold_title = next((t for t, _ in groups if t and t in folded_titles), None)
        # the folded group's rows are a table of their own (same columns, no header) in the
        # accordion's content; the other groups stay in `table`
        self.fold_table = None
        if self.fold_title is not None:
            # part of `table`: inside its frame, with no border of its own
            self.fold_table = Table(headers, stretch=(0, 0, 1, 0), framed=False)
            self.fold_table.setObjectName('model_list_fold_table')
            for column in range(self.fold_table.column_count()):
                self.fold_table.header_cell(column).hide()
        for title, group in groups:
            folded = title is not None and title == self.fold_title
            if folded:
                self.fold_keys = [s.key for s in group]     # its title is the accordion's
            elif title:
                self.group_rows.append(len(rows))
                self.group_members[len(rows)] = [s.key for s in group]
                rows.append(Span(title, bold=True))
            target = fold_rows if folded else rows
            for spec in group:
                cell = StateCell(wrap=self.compact)
                button = QPushButton()
                button.setObjectName(f'model_list_{spec.key}_button')
                button.setAutoDefault(False)
                button.clicked.connect(lambda _checked=False, key=spec.key: self.act(key))
                self._cells[spec.key] = cell
                self._buttons[spec.key] = button
                self.row_of[spec.key] = len(target)
                self.table_of[spec.key] = self.fold_table if folded else self.table
                target.append([self.row_name(spec), DASH, cell, button])
        self.table.set_rows(rows)
        if self.fold_table is not None:
            # the fold row is row len(rows) of the table, its rows the ones after it
            self.fold_table.set_rows(fold_rows, stripe_from=len(rows) + 1)
        for table in self.tables():
            if self.compact:            # a header never wraps (it keeps its left padding, see
                for column in range(table.column_count()):          # _fit_columns)
                    table.header_cell(column).setWordWrap(False)
        for spec in self.specs:
            self.cell(spec.key, 0).setToolTip(self.row_tip(spec))
        layout.addWidget(self.table)
        # the folded group (#188): one accordion item, a row of the table under its other rows,
        # closed until something the user works with is inside (_show_fold). The accordion owns
        # the folded table from here on.
        self.accordion = self.fold_layout = None
        self._working = set()       # the folded keys the user was working with at the last refresh
        self._settled = False       # False until the first refresh has run (it opens with no slide)
        if self.fold_table is not None:
            reference = self.table.cell(self.group_rows[0], 0) if self.group_rows else None
            self.accordion = FoldRow(
                self.fold_title, self.fold_table,
                row_height=(lambda: reference.sizeHint().height()) if reference is not None
                else None,
                stripe=self.table.striped(len(rows)), base=base)
            self.accordion.setObjectName('model_list_fold')
            self.fold_layout = FlushLayout(self.accordion)
            self.table.add_block(self.fold_layout)
            # the slide grows the table: the page grows with it in the same pass, so the rows
            # above the fold never give up height for a frame (#188)
            self.accordion.hint_changed = self._fold_hint_changed
        # why nothing can be listed or downloaded (no token, no network): one warning line
        self.message = Message(None, '', variant='warning')
        self.message.setObjectName('model_list_message')
        self.message.content.setTextFormat(Qt.PlainText)
        self.message.hide()
        layout.addWidget(self.message)
        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(theme.px(theme.LABELS_GAP_EM * 2, base))
        self.folder_label = MiddleElidedLabel()
        self.folder_label.setObjectName('model_list_folder')
        self.folder_label.setProperty(ROLE, 'field-hint')
        self.open_button = QPushButton(tr(OPEN_FOLDER))
        self.open_button.setObjectName('model_list_open_folder')
        self.open_button.setAutoDefault(False)
        self.open_button.clicked.connect(self.open_folder)
        folder_row.addWidget(self.folder_label, 1, Qt.AlignVCenter)
        folder_row.addWidget(self.open_button, 0, Qt.AlignVCenter)
        layout.addLayout(folder_row)
        self.refresh()
        self._settled = True

    # -- what a list of another catalogue changes (Ct2ModelList) -------------------------------
    # Both lists must fit the narrowest settings window with a long English state (#54, #56's
    # test now covers both local backends: the whisper.cpp list asked 86 px too much in
    # English), so a list is `compact`: a state wraps at a space, a name wraps at a space or a
    # hyphen, and 「下載」 is the icon alone (its text is the tooltip and the accessible name).
    compact = True
    # the groups (their untranslated titles) that sit under an accordion title, closed at first
    # (#188); the CT2 list has none
    folded_groups = (GROUP_OLDER,)

    def catalogue(self):
        """The rows, in order."""
        return list(models.MODEL_ASSETS)

    def no_wrap_columns(self):
        """The columns whose cells never wrap (their width is the widest cell unwrapped)."""
        return (1,)             # the size; the others give way in the narrowest window

    def breaking_columns(self):
        """The columns that may break at a space or a hyphen when the window is narrow (their
        minimum is the longest piece); the others keep `no_wrap_columns`."""
        return (0,)

    def groups(self):
        """[(a title row's text or None, the specs under it)]; the whisper.cpp list has the newest
        round under 「最新」 and every older one under 「舊版」 (#78; the first group only when
        the catalogue has an older round at all, so a one-round catalogue stays untitled)."""
        newest = [s for s in self.specs if models.is_newest(s)]
        older = [s for s in self.specs if not models.is_newest(s)]
        if not older:
            return [(None, self.specs)]
        return [(tr(GROUP_NEWEST), newest), (tr(GROUP_OLDER), older)]

    def row_name(self, spec):
        return models.short_name(spec)

    def row_tip(self, spec):
        return spec.file

    def local_files(self, spec):
        """The files or folders on this computer that may be the row's model."""
        return models.local_candidates(_catalogue_remote(spec))

    def can_download_row(self, spec):
        controller = self.controller
        return controller is not None and controller.can_download()

    def row_hidden(self, spec):
        """Whether the row is left out for now (our own CT2 model while its release does not
        carry it); a group whose rows are all hidden hides its title too."""
        return False

    def row_size(self, path):
        """The size of a local file (a folder: its weights) in bytes."""
        return os.path.getsize(path)

    def in_use_key_for(self, path):
        choice = models.resolve_model(path)
        return models.catalogue_key(choice.path) if choice.path else None

    # -- wiring ------------------------------------------------------------------------------
    def set_controller(self, controller):
        """The update_ui.ModelController the rows read and drive (None: nothing downloads)."""
        old, self.controller = self.controller, controller
        if old is not None:
            for signal in (old.listingChanged, old.rowChanged, old.stateChanged):
                try:
                    signal.disconnect(self._changed)
                except (RuntimeError, TypeError):
                    pass
        if controller is not None:
            controller.listingChanged.connect(self._changed)
            controller.rowChanged.connect(self._changed)
            controller.stateChanged.connect(self._changed)
            if self.isVisible():
                controller.ensure_listing()
        self.refresh()

    def _changed(self, *_):
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        controller = self.controller
        if controller is not None:
            if controller.listing is None:
                controller.ensure_listing()
            else:
                controller.start_checks()       # a file may have changed; cached when not
        self.refresh()

    # -- reading -----------------------------------------------------------------------------
    def keys(self):
        return [spec.key for spec in self.specs]

    def tables(self):
        """The tables of rows: `table`, then the accordion's content when a group is folded."""
        return [self.table] if self.fold_table is None else [self.table, self.fold_table]

    def cell(self, key, column):
        """The cell of `key`'s row in `column` (a QLabel, or the frame around a widget)."""
        return self.table_of[key].cell(self.row_of[key], column)

    def set_cell_text(self, key, column, text):
        self.table_of[key].set_text(self.row_of[key], column, text)

    def summary_text(self):
        """「N 個模型，M 個已下載」 for the folded group, from the states last shown."""
        have = sum(1 for key in self.fold_keys if self._states.get(key) in HAVE_FILE)
        # a literal context and text, with a count: that is what lupdate reads as a plural text
        return translate('model_list', '%n model(s), {downloaded} downloaded', '',
                         len(self.fold_keys)).format(downloaded=have)

    def folded_open(self):
        """Whether the folded group's rows are open (False when no group is folded)."""
        return self.accordion is not None and self.accordion.phase(0) in ('open', 'opening')

    def working_keys(self):
        """The folded rows the user is working with: the model in use (the list follows the
        model path field, so a row picked with 「使用」 or a path typed there is the same), and
        the one being downloaded."""
        controller = self.controller
        keys = {self.in_use_key()}
        if controller is not None:
            keys.add(controller.download_key)
        return keys & set(self.fold_keys)

    def row_state(self, key):
        return self._states[key]

    def status_label(self, key):
        return self._cells[key].label

    def status_text(self, key):
        """What the state column shows: the state's word, or the download's percentage."""
        cell = self._cells[key]
        return cell.label.text() if cell.download.isHidden() else cell.download.text()

    def download_row(self, key):
        """The row's fomantic-qt DownloadRow: hidden unless it downloads."""
        return self._cells[key].download

    def button(self, key):
        return self._buttons[key]

    def in_use_key(self):
        """The catalogue key of the model the field's path resolves to, or None."""
        return self.in_use_key_for(self.path_value())

    def state_of(self, spec, in_use):
        controller, key = self.controller, spec.key
        check = controller.check(key) if controller is not None else None
        if controller is not None and controller.download_key == key:
            return 'downloading'
        if controller is not None and controller.error(key):
            return 'failed'
        if isinstance(check, models.LocalCheck) and check.state == 'mismatch':
            return 'mismatch'
        if key == in_use:
            return 'in_use'
        if check == 'verifying':
            return 'verifying'
        if self.local_files(spec):
            return 'downloaded'
        return 'absent'

    def local_path(self, spec):
        """The file 「使用」 puts into the field: the verified one, else the first found."""
        check = self.controller.check(spec.key) if self.controller is not None else None
        if isinstance(check, models.LocalCheck) and check.state == 'verified' and check.path:
            return check.path
        found = self.local_files(spec)
        return found[0] if found else None

    # -- showing -----------------------------------------------------------------------------
    def refresh(self):
        controller = self.controller
        in_use = self.in_use_key()
        # the reason first: a disabled download button carries it as its tooltip (#154)
        reason = None
        if controller is None:
            reason = tr(NO_CONTROLLER)
        elif controller.list_error:
            reason = controller.list_error
        self.message.setText(reason or '')
        self.message.setVisible(bool(reason))
        for spec in self.specs:
            state = self._states[spec.key] = self.state_of(spec, in_use)
            self.set_cell_text(spec.key, 1, self.size_text(spec))
            self._show_state(spec, state)
            self._show_button(spec, state, self.can_download_row(spec))
        self._show_rows()
        self._show_fold()
        folder = self.folder()
        self.folder_label.set_full_text(tr(FOLDER).format(folder=folder))
        self.folder_label.setToolTip(folder)
        self._fit_columns()

    def _show_rows(self):
        """Leave out the rows `row_hidden` names, and a group none of whose rows is shown."""
        hidden = {spec.key: self.row_hidden(spec) for spec in self.specs}
        self.hidden_keys = {key for key, gone in hidden.items() if gone}
        for key, gone in hidden.items():
            for column in range(self.table.column_count()):
                self.cell(key, column).setVisible(not gone)
        for row, keys in self.group_members.items():
            shown = any(not hidden[key] for key in keys)
            for column in range(self.table.column_count()):
                self.table.cell(row, column).setVisible(shown)

    def _show_fold(self):
        """The accordion's summary, and it opens when a row the user works with has come into the
        folded group (#188): no slide while the list is being built, a slide after. Nothing here
        ever closes it, and a row that stays under work does not reopen what the user closed."""
        accordion = self.accordion
        if accordion is None:
            return
        accordion.set_summary(0, self.summary_text())
        working = self.working_keys()
        arrived = working - self._working
        self._working = working
        if arrived and not self.folded_open():
            accordion.open(0, animate=self._settled)

    def _fold_hint_changed(self):
        """The fold row asks for another height (a step of its slide): the table, and the page
        around it, take it at once (grow_at_once)."""
        table = self.table
        if table.isVisible() and table.hasHeightForWidth() \
                and table.heightForWidth(table.width()) != table.height():
            grow_at_once(table)

    def _fit_columns(self):
        """The name and size columns as wide as their widest cell unwrapped (as the 狀態 page's
        item column, #53): a column of Ignored-policy cells otherwise shrinks until a short
        name like 「r3.2 q8_0」 breaks in two. Follows the font, the scale and the language."""
        grids = [table.grid_layout() for table in self.tables()]
        # the folded rows are a second table: its columns get the same widths, so the rows under
        # the accordion line up with the ones above it (only `table` has a title row or a header)
        body = [(self.table, r) for r in range(self.table.row_count())
                if r not in self.group_rows]      # a group's title row is no name: it spans the
        if self.fold_table is not None:           # row and takes no width
            body += [(self.fold_table, r) for r in range(self.fold_table.row_count())]
        for column in self.no_wrap_columns():
            width = 0
            for cell in [self.table.header_cell(column)] + [t.cell(r, column) for t, r in body]:
                wrapped = cell.wordWrap()
                cell.setWordWrap(False)
                need = cell.sizeHint().width()
                cell.setWordWrap(wrapped)
                if self.compact and cell is self.table.header_cell(column):
                    # a compact list's header may lose half of its right padding (table.css:
                    # .7em, so .35em) rather than widen the column: the narrowest window must
                    # still fit, and the text itself is never cut
                    need -= theme.px(theme.TABLE_HEADER_PADDING_EM[1] / 2, _base(cell))
                width = max(width, need)
            for grid in grids:
                grid.setColumnMinimumWidth(column, width)
        for column in self.breaking_columns():
            # as wide as its longest piece between break points (a space or a hyphen) plus the
            # cell's padding: a name only breaks in the narrowest window, where the page must fit
            width = 0
            for t, r in body:
                cell = t.cell(r, column)
                wrapped = cell.wordWrap()
                cell.setWordWrap(False)
                text = cell.text().replace(chr(0x200b), '')
                padding = cell.sizeHint().width() - cell.fontMetrics().horizontalAdvance(text)
                cell.setWordWrap(wrapped)
                piece = max((cell.fontMetrics().horizontalAdvance(p)
                             for p in re.split(r'(?<=[- ])', text)), default=0)
                width = max(width, padding + piece)
            header = self.table.header_cell(column)      # the header text is never cut either
            width = max(width, header.sizeHint().width()
                        - theme.px(theme.TABLE_HEADER_PADDING_EM[1] / 2, _base(header)))
            for grid in grids:
                grid.setColumnMinimumWidth(column, width)
        if self.fold_table is not None:
            # the action column is as wide as its widest button, which differs between the two
            # tables (「使用」 against the download icon): make it the same in both
            last = self.table.column_count() - 1
            width = max(t.cell(r, last).sizeHint().width() for t, r in body)
            for grid in grids:
                grid.setColumnMinimumWidth(last, width)

    def size_text(self, spec):
        remote = self.controller.remote(spec.key) if self.controller is not None else None
        if remote is not None and remote.size:
            return format_size(remote.size)
        found = self.local_files(spec)
        if found:
            try:
                return format_size(self.row_size(found[0]))
            except OSError:
                pass
        return DASH

    def _show_state(self, spec, state):
        cell = self._cells[spec.key]
        tip = ''
        if state == 'downloading':
            cell.show_download(*(self.controller.progress(spec.key) or (0, 0)))
            return
        if state == 'failed':
            tip = self.controller.error(spec.key)
        elif state == 'mismatch':
            tip = tr(MISMATCH_TIP)
        cell.show_text(tr(STATE_TEXT[state]), tip)

    def _show_button(self, spec, state, can_download):
        button = self._buttons[spec.key]
        if state == 'in_use':
            button.hide()
            return
        button.show()
        if state == 'downloading':
            button.setText(tr(CANCEL))
            button.setAccessibleName(tr(CANCEL))   # #158: not the 「下載」 it had before
            button.setEnabled(True)
            button.setToolTip('')
            self._style(button, primary=False, download=False)
        elif state in ('downloaded', 'verifying'):
            button.setText(tr(USE))
            button.setAccessibleName(tr(USE))
            button.setEnabled(state == 'downloaded')
            button.setToolTip(tr(USE_TIP))
            self._style(button, primary=False, download=False)
        else:                                   # absent, mismatch, failed
            button.setText('' if self.compact else tr(DOWNLOAD))
            button.setAccessibleName(tr(DOWNLOAD))
            busy = self.controller is not None and self.controller.downloading
            button.setEnabled(can_download and not busy)
            button.setToolTip((tr(DOWNLOAD) if self.compact else '') if can_download
                              else self.message.text())
            self._style(button, primary=spec.recommended and state == 'absent', download=True)

    @staticmethod
    def _style(button, primary, download):
        theme.mark(button, PRIMARY_VARIANT if primary else None)
        if download:
            side = max(1, button.fontInfo().pixelSize())
            colour = theme.BUTTON_TEXT_INVERTED if primary else theme.BUTTON_TEXT
            button.setIcon(icons.icon('download-simple', side, qcolor(colour),
                                      button.devicePixelRatioF()))
            button.setIconSize(QSize(side, side))
        else:
            button.setIcon(QIcon())

    # -- actions -----------------------------------------------------------------------------
    def act(self, key):
        state = self._states.get(key)
        spec = next(s for s in self.specs if s.key == key)
        if state == 'downloading':
            self.controller.cancel()
        elif state in ('absent', 'mismatch', 'failed'):
            if self.controller is not None:
                self.controller.download(key)
        elif state == 'downloaded':
            path = self.local_path(spec)
            if path:
                self.useRequested.emit(path)
        self.refresh()

    def folder(self):
        controller = self.controller
        return controller.models_dir() if controller is not None else models.models_dir()

    def open_folder(self):
        folder = self.folder()
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            print(f'Cannot create the models folder {folder}: {e}')
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))


# short on purpose: a group's title sits in the name column, which must not widen the page
GROUP_OWN = QT_TRANSLATE_NOOP('model_list', 'WhisperNib')
GROUP_OWN_OLDER = QT_TRANSLATE_NOOP('model_list', 'WhisperNib, older')
GROUP_OPENAI = QT_TRANSLATE_NOOP('model_list', 'OpenAI original')
OWN_TIP = QT_TRANSLATE_NOOP('model_list', 'From the WhisperNib models release')
STOCK_TIP = QT_TRANSLATE_NOOP('model_list', 'faster-whisper conversion of the OpenAI model: {repo}')


class Ct2ModelList(ModelList):
    """The same list for the CT2 (faster-whisper) backend (#54, ct2_models): one row per
    catalogue model, in two groups, our own model and the original OpenAI sizes, each with its
    name, size, state and action; the model path is a FOLDER, so 「使用」 puts the downloaded
    folder into it. With no path the row 「使用中」 is the stock size the settings file names
    (`local.model`, whose `large` and `turbo` are aliases); the old dropdown is gone, the file
    still loads. `name_value()` is that stored name."""

    folded_groups = ()          # every group is in view (its own 「WhisperNib, older」 included)

    def __init__(self, path_value=None, name_value=None, parent=None):
        self.name_value = name_value or (lambda: None)
        super().__init__(path_value, parent)

    def catalogue(self):
        return ct2_models.catalogue()

    def groups(self):
        """Our recommended (newest) round, our older rounds (#154; only when there are any), then
        the original sizes."""
        own = [s for s in self.specs if s.origin == ct2_models.WHISPERNIB]
        stock = [s for s in self.specs if s.origin == ct2_models.OPENAI]
        groups = [(tr(GROUP_OWN), [s for s in own if s.recommended])]
        older = [s for s in own if not s.recommended]
        if older:
            groups.append((tr(GROUP_OWN_OLDER), older))
        return groups + [(tr(GROUP_OPENAI), stock)]

    def row_name(self, spec):
        # a size such as medium.en may break after its dot in the narrowest window (a zero-width
        # space; the text a person reads is spec.name)
        return re.sub(r'\.(?=[a-z])', lambda m: '.' + chr(0x200b), spec.name)

    def row_tip(self, spec):
        return tr(STOCK_TIP).format(repo=spec.repo) if spec.repo else tr(OWN_TIP)

    def local_files(self, spec):
        return ct2_models.local_folders(spec)

    def row_size(self, path):
        return os.path.getsize(os.path.join(path, ct2_models.WEIGHTS))

    def in_use_key_for(self, path):
        return ct2_models.in_use_key(path, self.name_value())

    def can_download_row(self, spec):
        controller = self.controller
        return controller is not None and controller.can_download_key(spec.key)

    def row_hidden(self, spec):
        """One of our rounds is shown once its release carries it, or while a copy is on this
        computer or a download of it runs, or when its release could not be asked (the row stays
        and the message under the list says why it cannot be downloaded); a stock row always is."""
        controller = self.controller
        if spec.source != 'release':
            return False
        if self.local_files(spec):
            return False
        return controller is None or not (controller.published(spec.key)
                                          or controller.unreadable(spec.key)
                                          or controller.download_key == spec.key)

    def folder(self):
        controller = self.controller
        root = controller.models_dir() if controller is not None else models.models_dir()
        return os.path.join(root, ct2_models.SUBDIR)


# -- the panels a setting may declare (`ui(panel=...)`) ------------------------------------------

def attach_ct2_model_list(setting):
    """`attach_model_list` for the CT2 model folder: the list reads the stored size name through
    the window (`shown_value`), and the controller is the window's `ct2_model_controller`."""
    window = setting.window
    panel = Ct2ModelList(path_value=setting.peek,
                         name_value=lambda: window.shown_value('model_options.local.model'))
    panel.setObjectName(f'{setting.prefix}_model_list')
    margins = setting.field.layout().contentsMargins()
    panel.layout().setContentsMargins(margins.left(), 0, margins.right(), 0)
    panel.useRequested.connect(lambda path: setting.widget.set_value(path, user=True))
    for signal in setting.changed_signals():
        signal.connect(panel.refresh)
    panel.set_controller(getattr(window, 'ct2_model_controller', None))
    return panel


def attach_model_list(setting):
    """The model list for `setting` (a path setting): 「使用」 sets the field's value as a user
    edit, and the list follows every change of the field. The settings window places it right
    after the field, as a block of its own (it is not part of the field, so the field's hover
    and focus highlight stays on the path input), and shows or hides it with the field."""
    panel = ModelList(path_value=setting.peek)
    panel.setObjectName(f'{setting.prefix}_model_list')
    margins = setting.field.layout().contentsMargins()
    panel.layout().setContentsMargins(margins.left(), 0, margins.right(), 0)
    panel.useRequested.connect(lambda path: setting.widget.set_value(path, user=True))
    for signal in setting.changed_signals():
        signal.connect(panel.refresh)
    panel.set_controller(getattr(setting.window, 'model_controller', None))
    return panel


def attach_api_account(setting):
    """The account block under the API key (#48): sign in / out, where the key is stored."""
    from whisperwriter.ui import api_account
    return api_account.attach(setting)


PANELS = {'model_list': attach_model_list, 'ct2_model_list': attach_ct2_model_list,
          'api_account': attach_api_account}


def attach(name, setting):
    """The panel `name` under `setting`, or None for a name nobody defined."""
    build = PANELS.get(name)
    return build(setting) if build is not None else None
