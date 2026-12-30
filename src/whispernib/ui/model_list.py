# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「可用的模型」 (0.2.1 #65): the catalogue models under the whisper.cpp model path, in the Model
tab, where the download used to be the 狀態 page's button and dialog.

    模型路徑  [E:/models/…r3.2-q8_0.bin   ][瀏覽]
    可用的模型
     r3.2 q8_0   874.2 MB  使用中
     r3.2 f16   1.6 GB  已下載        [使用]
     r3.2 q5_0     ...  ██░ 42%       [取消]
    下載位置：%LOCALAPPDATA%\\WhisperWriter\\models  [開啟資料夾]

One row per models.MODEL_ASSETS entry (the app's fomantic-qt Table, ui/widgets/table.py, #16 F8):
its name, size and state, and one action. Every column gives way in a narrow window (#251): a name
and a size break at a space, and the action's two buttons go on two lines; nothing is cut and the
page never scrolls sideways. The states, strongest first:

    downloading  fomantic-qt's compact DownloadRow: a bar and 「N%」, the megabytes in its
                 tooltip; 「檢查中…」 while its checksum is verified   「取消」
    failed       「下載失敗」, the reason in its tooltip       「下載」
    mismatch     「檢查碼不符」 (the file is not the release's) 「下載」 (replaces it in place)
    verifying    「檢查中… 42%」 while the file is hashed (「檢查中…」 while it waits for the
                 release's checksums)                         「使用」, disabled
    queued       「等待檢查」 while another file is hashed first (#233)   「使用」, disabled
    in_use       「使用中」: the model the field's path resolves to (models.resolve_model, so
                 with no path set the newest model of the models folder); no button
                 for a preview file: the live preview uses it (#427, the trash button's reason)
    downloaded   「已下載」                                    「使用」
    absent       「未下載」                                    「下載」

Being in use is a fact of its own beside the state (`_used`, #542): while such a file is checked
the state says so, and the row still has no 「使用」 and a greyed trash button.

After the models of a round comes the live preview's file of that round (#235, models.ADAPTER_ASSETS):
「r7.1 即時預覽」. It belongs to the round, not to one precision, so it is a row of its own and not a
part of a model's row. It has the same states and the same 「下載」 / 「取消」, but no 「使用」: the
program takes it by itself together with its model.

A row with a file in a models directory also has a red trash button (#232, model_delete): it asks in
a modal (「取消」 has the keyboard) and removes that row's files, after which the row says what was
freed. It is greyed, with the reason as its tooltip, for the model in use, the preview file the
live preview uses, a model a profile selects, and while the file is being checked. A copy that
came with the install folder has no such button. Deleting the last model of a round offers to
delete that round's preview file with it.

A file that did not change since it was last checked shows its verdict at once (#233: the digests
and the checksums are kept between runs); 「重新檢查」 under the list checks every file anew.

「使用」 puts the file's path into the model path field, as 「瀏覽」 would: it is an edit like
any other, stored by 套用 (which rebuilds the engine, the setting's reload_backend level) and
undone by 還原. The list follows the field, not the stored value.

The whisper.cpp list folds its 「舊版」 group (#188): the recommended round's rows come first under the
「建議」 group row, and the older rounds are under 「舊版」, a collapsible group row of the same table
(fomantic-qt's: the accordion's chevron, the summary 「N 個模型，M 個已下載」, its slide). Its rows
stay in the same table, so they line up with the columns above, and a closed row still counts for
the column widths:

     建議
     r7.1 q8_0 ...
     > 舊版  6 個模型，1 個已下載
     r6 q8_0 ...          (while open)

It opens by itself, with no slide while the list is built and with one after that, when a row the
user works with comes into it (the model in use, which is also what a row picked with 「使用」 or a
path typed into the field becomes, or a download in progress); nothing closes it but the user, a
row that stays under work does not reopen what the user closed, and its row takes the keyboard
focus (Tab; Enter or Space toggles it). The page takes its new height
at once and what the user sees slide are pictures of it (`Table.grow_with_page`, #328), so nothing
above the group moves; a refresh ends the slide, a report of progress does not.

The rows read update_ui.ModelController, which does every slow thing on a worker thread (the
listing, hashing, the download); the list only looks at the disk with cheap stat calls.

A setting gets this block by declaring `ui(panel='model_list')` (PANELS below); the settings
window never names the setting.
"""
import os

from fomantic_qt.contrib.download import DownloadRow, format_size
from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from shiboken6 import isValid

from whispernib import app_paths
from whispernib import error_log
from whispernib import model_delete
from whispernib import models
from whispernib import whispercpp_preview
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.utils import ConfigManager
from whispernib.ui.block_glide import ClickGuard
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.modal import ACCEPT, REJECT, Modal
from whispernib.ui.widgets.toggle import InkRoom, Toggle
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.flow_layout import FlowLayout
from whispernib.ui.widgets.table import Block, Table, group
from whispernib.ui.unused_line import UnusedLine
from whispernib.ui import theme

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
    'queued': QT_TRANSLATE_NOOP('model_list', 'Waiting to be checked'),
    'failed': QT_TRANSLATE_NOOP('model_list', 'Download failed'),
    'waiting': QT_TRANSLATE_NOOP('model_list', 'In the download queue'),     # #246
    'outdated': QT_TRANSLATE_NOOP('model_list', 'Older file'),               # #308
}
OUTDATED_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'This file was made before the q6_k model, so the live preview cannot run q6_k '
                  'with it. Download the new one. The old file stays good for q8_0 and f16.')
# the row whose file is being hashed (#233)
CHECKING_PERCENT = QT_TRANSLATE_NOOP('model_list', 'Checking… {percent}%')
# #274: in place of the bar while a broken connection is taken up again
RETRYING = QT_TRANSLATE_NOOP('model_list', 'Connection lost, trying again…')
# #274: why the bar begins again at zero
FELL_BACK = QT_TRANSLATE_NOOP('model_list', 'Packed file unusable, downloading the original…')
RECHECK = QT_TRANSLATE_NOOP('model_list', 'Check again')
RECHECK_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'Read every model file again and compare it with the release\'s checksums')
# #432: its tooltip while it is disabled for this reason
RECHECK_BUSY_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'The models are being checked. Wait until this is done.')
# the download row's: the word in front of 「49.5 / 109.8 MB」
DOWNLOADED = QT_TRANSLATE_NOOP('model_list', 'Downloaded')
MISMATCH_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'The file does not match the release; downloading it again is recommended')
DOWNLOAD = QT_TRANSLATE_NOOP('model_list', 'Download')
CANCEL = QT_TRANSLATE_NOOP('model_list', 'Cancel')
# 「使用」 and 「取消」 of a row are icons alone, like the download and the trash button beside them
# (#450, the maintainer 2026-12-27): the words are the tooltip and the accessible name
USE_TIP = QT_TRANSLATE_NOOP('model_list', 'Use this model')
USE_NAME = QT_TRANSLATE_NOOP('model_list', 'Use the model {name}')
APPLY_FIRST = QT_TRANSLATE_NOOP('model_list', 'It is used once you apply the settings.')
WHY_CHECK_FIRST = QT_TRANSLATE_NOOP('model_list', 'The file has to be checked first.')
CANCEL_TIP = QT_TRANSLATE_NOOP('model_list', 'Cancel the download')
CANCEL_NAME = QT_TRANSLATE_NOOP('model_list', 'Cancel the download of {name}')
FOLDER = QT_TRANSLATE_NOOP('model_list', 'Download location: {folder}')
OPEN_FOLDER = QT_TRANSLATE_NOOP('model_list', 'Open folder')
NO_CONTROLLER = QT_TRANSLATE_NOOP('model_list', 'Models cannot be downloaded from here')
DASH = '—'
# #563: what the path field above the list says. Its value is only the choice; which file that leads to is
# `models.resolve_model`'s answer, the same one as 「使用中」 and the engine's
FIELD_AUTOMATIC = QT_TRANSLATE_NOOP('model_list', 'Automatic: {file}')
FIELD_NO_MODEL = QT_TRANSLATE_NOOP('model_list', 'No model. Download one below.')
FIELD_GONE = QT_TRANSLATE_NOOP('model_list', 'File not found. {file} is used instead.')
FIELD_GONE_NONE = QT_TRANSLATE_NOOP(
    'model_list', 'File not found, and there is no other model. Download one from the list below.')
FIELD_EMPTY = QT_TRANSLATE_NOOP('model_list', 'The file is empty. {file} is used instead.')
FIELD_EMPTY_NONE = QT_TRANSLATE_NOOP(
    'model_list', 'The file is empty, and there is no other model. Download one from the list below.')
FIELD_CLEAR_TIP = QT_TRANSLATE_NOOP('model_list', 'Choose the model automatically again')
# a group's title is one bold cell across the whole row (Span): it takes no width of its columns
GROUP_RECOMMENDED = QT_TRANSLATE_NOOP('model_list', 'Recommended')
GROUP_BESIDE = QT_TRANSLATE_NOOP('model_list', 'Another choice')     # models.BESIDE (#293)
# when to take such a round, in grey after that title
BESIDE_NOTES = {'r8.1': QT_TRANSLATE_NOOP(
    'model_list', 'Better with the words of your dictionary, more often wrong with words that sound alike; '
                  'no live preview')}
GROUP_OLDER = QT_TRANSLATE_NOOP('model_list', 'Older')
# #235: the live preview's file of a round, a row after the round's models
PREVIEW_ROW = QT_TRANSLATE_NOOP('model_list', '{round} live preview')
PREVIEW_TIP = QT_TRANSLATE_NOOP(
    'model_list', 'An extra file that lets the program show text while you are still speaking. It '
                  'is not a model: it works only together with {round}.')
# #272: under the table where q6_k is the recommended file and another one is in use
NO_CARD_HINT = QT_TRANSLATE_NOOP(
    'model_list', 'This computer transcribes on the processor or an integrated graphics chip, so '
                  '{name} is recommended. It is faster, and as far as we could measure just as '
                  'accurate.')
# #545: under the table after the recommended file arrived while the automatic choice is another one
NEW_HINT = QT_TRANSLATE_NOOP(
    'model_list', '{new} is downloaded. {current} is still in use. To switch, press the check mark '
                  'beside {new}.')
# #232: deleting
DELETE = QT_TRANSLATE_NOOP('model_list', 'Delete')
DELETE_NAME = QT_TRANSLATE_NOOP('model_list', 'Delete {name}')
DELETE_TITLE = QT_TRANSLATE_NOOP('model_list', 'Delete {name}?')
DELETE_TEXT = QT_TRANSLATE_NOOP(
    'model_list', 'It will be deleted from this computer, which frees {size}.')
DELETE_AGAIN = QT_TRANSLATE_NOOP('model_list', 'You can download it again.')
DELETE_NOT_AGAIN = QT_TRANSLATE_NOOP(
    'model_list', 'This build cannot download it again.')
DELETE_ALSO = QT_TRANSLATE_NOOP('model_list', 'Also delete the {round} live preview file ({size})')
DELETED = QT_TRANSLATE_NOOP('model_list', 'Deleted {name}. {size} freed.')
FREED_SHOWN_MS = 6000       # how long 「已刪除」 stays under the list
WHY_IN_USE = QT_TRANSLATE_NOOP(
    'model_list', 'The program is using this model. Switch to another one first.')
WHY_PREVIEW = QT_TRANSLATE_NOOP(
    'model_list', 'The live preview is using this file. Turn the live preview off and apply first.')
WHY_STANDBY = QT_TRANSLATE_NOOP(
    'model_list', 'The live preview switches to this file when it cannot start. To delete it, '
    'turn the live preview off and apply first.')
WHY_PROFILE = QT_TRANSLATE_NOOP('model_list', 'The profile {name} uses this model.')
WHY_PROFILE_PREVIEW = QT_TRANSLATE_NOOP('model_list', 'The live preview of the profile {name} uses this file.')
WHY_BELOW_PROFILE = QT_TRANSLATE_NOOP('model_list', 'Without a profile, your settings use this file.')
WHY_CHECKING = QT_TRANSLATE_NOOP('model_list', 'The file is being checked.')
# states whose file is on this computer: what 「N 個已下載」 counts on the folded group's title
HAVE_FILE = ('downloaded', 'in_use', 'verifying', 'queued', 'mismatch', 'outdated')


def tr(text):
    return translate(CONTEXT, text)


def _base(widget):
    return max(1, widget.fontInfo().pixelSize())


def field_reading(configured, choice):
    """The arguments of `PathField.set_reading` after the value, for the model path `configured` that
    `models.resolve_model` answered with `choice`."""
    name = os.path.basename(choice.path) if choice.path else None
    if not configured or models.is_default_path(configured):
        # the shipped default is "not set" (#158)
        text = tr(FIELD_AUTOMATIC).format(file=name) if name else tr(FIELD_NO_MODEL)
        return {'text': text, 'problem': '', 'tip': f'{text}\n\n{choice.path}' if name else None,
                'as_unset': True}
    if choice.source == 'configured':
        return {}
    # a path that leads nowhere: the program goes on as if none were set
    empty = os.path.isfile(app_paths.resolve_install_path(configured))
    if name:
        return {'problem': tr(FIELD_EMPTY if empty else FIELD_GONE).format(file=name)}
    return {'problem': tr(FIELD_EMPTY_NONE if empty else FIELD_GONE_NONE)}


def _automatic(path):
    """Whether this model path value means that the program chooses."""
    return not path or models.is_default_path(path)


def _goes_back(path):
    """Whether the field stands on 「自動」 while a chosen file is still saved: the list and the line
    then show what 「套用」 will take, which is chosen anew (#545)."""
    if not _automatic(path):
        return False
    try:
        saved = ConfigManager.get_config_value('model_options', 'whispercpp', 'model_path')
    except RuntimeError:            # no configuration (a list built on its own)
        return False
    return not _automatic(saved)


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
            # #251: the row keeps room for its widest word, which the narrowest window does not
            # have beside 「取消」: percentages only. 「檢查中…」 is the cell's own text, which wraps,
            # and the last three are never shown here
            {'waiting': '0%', 'downloaded': tr(DOWNLOADED), 'checking': '100%',
             'done': '', 'failed': '', 'cancelled': ''}, compact=True, color='primary')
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
        """`done` of `total` bytes (total 0: the size is not known yet). After the last byte the
        file is checked, and the cell says so in words."""
        row = self.download
        if total and done >= total:
            self.show_text(tr(STATE_TEXT['verifying']))
            return
        if row.isHidden():
            self.label.hide()
            row.set_waiting()               # a new download
            row.show()
        if total:
            row.set_bytes(done, total)


def delete_dialog(parent, name, size, again, also=None):
    """(modal, toggle) asking whether to delete `name` (#232). `again`: it can be downloaded
    again; `also`: (round, bytes) of the preview file offered with it, else None and no toggle.
    「取消」 has the keyboard, the red 「刪除」 is the only one that accepts."""
    text = '\n\n'.join((tr(DELETE_TEXT).format(size=format_size(size)),
                        tr(DELETE_AGAIN if again else DELETE_NOT_AGAIN)))
    content = toggle = None
    if also is not None:
        content = InkRoom()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        toggle = Toggle(tr(DELETE_ALSO).format(round=also[0], size=format_size(also[1])), True)
        toggle.setObjectName('model_delete_also')
        column.addWidget(toggle)
    box = Modal(tr(DELETE_TITLE).format(name=name), text, parent, content=content)
    box.setObjectName('model_delete_modal')
    box.add_action(tr(CANCEL), REJECT, default=True)
    box.add_action(tr(DELETE), ACCEPT, variant='red')
    return box, toggle


class ModelList(QWidget):
    """The block itself. `path_value()` is the model path field's current value (None when
    unset); `useRequested(path)` asks the owner to put `path` into that field."""

    useRequested = Signal(str)
    resolved = Signal(object, object)   # the path value and its models.ModelChoice, at each refresh (#563)

    def __init__(self, path_value=None, parent=None, at_once=True):
        """at_once False: whoever makes the list runs `building` to its end before anything else asks the
        list something (#409: a row at a time, so that the start of the program stands still nowhere)."""
        super().__init__(parent)
        self.path_value = path_value or (lambda: None)
        self.building = self._build()
        if at_once:
            for _ in self.building:
                pass

    def _build(self):
        self._seen = None           # what one refresh has found on the disk (_once)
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
        # #251: no `collapsing` column: fomantic-qt's minimum width of a table leaves those out,
        # so a page believed it fitted while its last button was cut (fomantic-qt #65)
        headers = [tr(HEADER_MODEL), tr(HEADER_SIZE), tr(HEADER_STATE), tr(HEADER_ACTION)]
        self.table = Table(headers)
        self.table.setObjectName('model_list_table')
        self._cells = {}            # key -> StateCell
        self._buttons = {}          # key -> its Button
        self._deletes = {}          # key -> its trash Button (#232)
        self._profiles = None       # what the profiles select, read once per showing
        self._hinted = ''           # the line of `hint` as last set
        self._states = {}           # key -> the state shown
        self._used = set()          # keys whose file is in use, checked at the moment or not (#542)
        rows = []
        self.row_of = {}            # key -> its row of the table (a group's title takes a row)
        self.group_rows = []        # the rows that only name a group (the folded one's apart)
        self.group_members = {}     # a group's title row (the folded one's too) -> its keys
        self.fold_keys = []         # the keys under the collapsible title row
        self.fold_row = None        # the collapsible title row (#188), None when nothing folds
        folded_titles = {tr(g) for g in self.folded_groups}
        groups = self.groups()
        self.fold_title = next((t for t, _ in groups if t and t in folded_titles), None)
        for title, members in groups:
            folded = title is not None and title == self.fold_title
            if folded:
                self.fold_row = len(rows)
                self.fold_keys = [s.key for s in members]
            elif title:
                self.group_rows.append(len(rows))
            if title:
                self.group_members[len(rows)] = [s.key for s in members]
                rounds = {s.round for s in members}
                note = BESIDE_NOTES.get(rounds.pop()) if len(rounds) == 1 else None
                rows.append(group(title, collapsible=folded, note=tr(note) if note else ''))
            for spec in members:
                cell = StateCell(wrap=self.compact)
                button = self._make_button(spec.key)
                self._cells[spec.key] = cell
                self._buttons[spec.key] = button
                self.row_of[spec.key] = len(rows)
                # the state fills its cell and wraps at a space in a narrow window (a block)
                rows.append([self.name_cell(spec), DASH, Block(cell),
                             Block(self._make_actions(spec, button))])
                yield
        self.table.set_rows(rows)
        yield
        for column in self.narrow_columns():
            # a width of 1 px: the column is its longest word wide, and gets none of the rest
            self.table.set_column_width(column, 1)
        layout.addWidget(self.table)
        # the folded group (#188): closed until something the user works with is inside
        # (_show_fold); the page gets its new height at once, and pictures of it slide
        self._working = set()       # the folded keys the user was working with at the last refresh
        self._settled = False       # False until the first refresh has run (it opens with no slide)
        if self.fold_row is not None:
            self.table.grow_with_page()
        # #272: which file to take on a computer without a graphics card; under the table, so that
        # its coming and going never moves a row
        self.hint = Message(None, '', variant='info')
        self.hint.setObjectName('model_list_hint')
        self.hint.hide()
        layout.addWidget(self.hint)
        # why nothing can be listed or downloaded (no token, no network): one warning line
        self.message = Message(None, '', variant='warning')
        self.message.setObjectName('model_list_message')
        self.message.hide()
        layout.addWidget(self.message)
        # #232: 「已刪除 …」, shown for a while after a deletion
        self.freed = Message(None, '', variant='positive')
        self.freed.setObjectName('model_list_freed')
        self.freed.hide()
        layout.addWidget(self.freed)
        self.freed_timer = QTimer(self)
        self.freed_timer.setSingleShot(True)
        self.freed_timer.setInterval(FREED_SHOWN_MS)
        self.freed_timer.timeout.connect(self.freed.hide)
        # #309: files that nobody has used for a long time, in either list
        self.unused_line = UnusedLine()
        layout.addWidget(self.unused_line)
        folder_row = QHBoxLayout()
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(theme.px(theme.LABELS_GAP_EM * 2, base))
        self.folder_label = MiddleElidedLabel()
        self.folder_label.setObjectName('model_list_folder')
        self.folder_label.setProperty(ROLE, 'field-hint')
        self.open_button = Button(tr(OPEN_FOLDER))
        self.open_button.setObjectName('model_list_open_folder')
        self.open_button.setAutoDefault(False)
        self.open_button.clicked.connect(self.open_folder)
        # #233: check every file anew (shown only for a controller that can)
        self.recheck_button = Button(tr(RECHECK))
        self.recheck_button.setObjectName('model_list_recheck')
        self.recheck_button.setAutoDefault(False)
        self.recheck_button.setToolTip(tr(RECHECK_TIP))
        self.recheck_button.clicked.connect(self.recheck)
        folder_row.addWidget(self.folder_label, 1, Qt.AlignVCenter)
        folder_row.addWidget(self.recheck_button, 0, Qt.AlignVCenter)
        folder_row.addWidget(self.open_button, 0, Qt.AlignVCenter)
        layout.addLayout(folder_row)
        yield
        self.refresh()
        self._settled = True

    # -- what a list of another catalogue would change -----------------------------------------
    # The list must fit the narrowest settings window with a long English state (#54, #56), so it
    # is `compact`: a state wraps at a space, a name wraps at a space, and 「下載」 is the icon
    # alone (its text is the tooltip and the accessible name).
    compact = True
    # the groups (their untranslated titles) that sit under an accordion title, closed at first
    # (#188)
    folded_groups = (GROUP_OLDER,)

    def catalogue(self):
        """The rows, in order: each round's models, then the live preview's file for them (#235)."""
        return models.downloadable_assets()

    def narrow_columns(self):
        """The columns as narrow as their longest word (a name breaks at a space): the name. The
        state takes all the width left (#53's rule: a short name like 「r3.2 q8_0」 is never cut
        inside a word)."""
        return (0,)

    def groups(self):
        """[(a title row's text or None, the specs under it)]; the whisper.cpp list has the recommended
        round under 「建議」, one offered beside it under 「另一種選擇」 (#293) and every older one under
        「舊版」 (#78; the first group only when the catalogue has another round at all, so a one-round
        catalogue stays untitled)."""
        newest = [s for s in self.specs if models.is_newest(s)]
        beside = [s for s in self.specs if models.is_beside(s)]
        older = [s for s in self.specs if s not in newest and s not in beside]
        if not older and not beside:
            return [(None, self.specs)]
        groups = [(GROUP_RECOMMENDED, newest), (GROUP_BESIDE, beside), (GROUP_OLDER, older)]
        return [(tr(title), specs) for title, specs in groups if specs]

    def name_cell(self, spec):
        """The first cell of the row: its name (the table breaks it at a space)."""
        return self.row_name(spec)

    def name_text(self, key):
        """The name a row shows."""
        cell = self.cell(key, 0)
        if isinstance(cell, str):
            return cell
        return getattr(cell, 'widget', cell).text()

    def row_name(self, spec):
        if models.is_adapter(spec):
            return tr(PREVIEW_ROW).format(round=spec.round)
        return models.short_name(spec)

    def row_tip(self, spec):
        if models.is_adapter(spec):
            return f'{spec.file}\n\n' + tr(PREVIEW_TIP).format(round=spec.round)
        listing = getattr(self.controller, 'listing', None)
        return f'{spec.file}\n\n' + _catalogue_remote(spec).describe(self._options, listing)

    def _once(self, what, look):
        """`look()`, the first time in one `refresh`; then what it said. Outside of one always `look()`."""
        if self._seen is None:
            return look()
        if what not in self._seen:
            self._seen[what] = look()
        return self._seen[what]

    def local_files(self, spec):
        """The files or folders on this computer that may be the row's model."""
        return self._once(('files', spec.key), lambda: self.look_for_files(spec))

    def look_for_files(self, spec):
        return models.local_candidates(_catalogue_remote(spec),
                                       bundled=self._once('bundled', models.bundled_here))

    def _choice(self, path):
        return self._once(('chosen', path), lambda: models.resolve_model(path, anew=True)
                          if _goes_back(path) else models.resolve_model(path))

    def _chosen_file(self):
        """The model file that the path in the field stands for, or None."""
        return self._choice(self.path_value()).path

    def can_download_row(self, spec):
        controller = self.controller
        return controller is not None and controller.can_download()

    def row_hidden(self, spec):
        """Whether the row is left out for now; a group whose rows are all hidden hides its title
        too. Here: a model that its round's release, which was read, does not carry (r7.1 q6_k
        before it is published, #272), and of which there is no copy on this computer: its
        「下載」 could do nothing. A round offered beside the recommended one (#293) is shown only once
        its release was read, or for a copy that is here."""
        controller = self.controller
        if models.is_beside(spec) and not models.is_adapter(spec):
            listed = controller is not None and (controller.remote(spec.key) is not None
                                                 or self._busy_with(spec.key))
            return not listed and not self.local_files(spec)
        if controller is None or controller.listing is None or models.is_adapter(spec):
            return False
        return (spec.round in {m.spec.round for m in controller.listing.models}
                and controller.remote(spec.key) is None
                and not self.local_files(spec) and not self._busy_with(spec.key))

    def row_size(self, path):
        """The size of a local file (a folder: its weights) in bytes."""
        return os.path.getsize(path)

    def look_for_key_in_use(self):
        return models.catalogue_key(self._chosen_file())

    # -- wiring ------------------------------------------------------------------------------
    def set_controller(self, controller):
        """The update_ui.ModelController the rows read and drive (None: nothing downloads)."""
        old, self.controller = self.controller, controller
        if old is not None:
            for signal, slot in ((old.listingChanged, self._changed),
                                 (old.rowChanged, self._row_changed),
                                 (old.stateChanged, self._changed),
                                 # #432: the CT2 controller has no checks, so no such signal
                                 (getattr(old, 'checkingChanged', None), self._show_recheck)):
                try:
                    signal.disconnect(slot)
                except (AttributeError, RuntimeError, TypeError):
                    pass
        if controller is not None:
            controller.listingChanged.connect(self._changed)
            controller.rowChanged.connect(self._row_changed)
            controller.stateChanged.connect(self._changed)
            if hasattr(controller, 'checkingChanged'):
                controller.checkingChanged.connect(self._show_recheck)
            if self.isVisible():
                controller.ensure_listing()
        self.refresh()

    def _changed(self, *_):
        self.refresh()

    def _show_recheck(self):
        """「重新檢查」 waits for a download and, saying so, for a check that runs (#432: a second
        press would throw it away and begin again)."""
        controller = self.controller
        checking = getattr(controller, 'checking', None)
        busy = checking is not None and checking()
        self.recheck_button.setEnabled(
            controller is not None and not controller.downloading and not busy)
        self.recheck_button.setToolTip(tr(RECHECK_BUSY_TIP if busy else RECHECK_TIP))

    def engine_changed(self):
        """What the program holds is another thing now, which a preview file's row says (#427)."""
        self.refresh()

    def _settings_applied(self, *_):
        # after every listener: the one that rebuilds the engine was connected after this one
        QTimer.singleShot(0, self, self.refresh)

    def _row_changed(self, key):
        """The controller has news of one row. A report of progress (ten a second while a model
        downloads, one per percent while a file is hashed) changes that row's state cell and
        nothing else: no other row, no look at the disk, no button. Anything else is a change of
        state, which can touch every row (a download disables the other rows' buttons)."""
        if self._only_progress(key):
            self._show_state(self._spec(key), self._states[key])
        else:
            self.refresh()

    def _only_progress(self, key):
        """Whether `key`'s row is still in the state it shows (as `state_of` would decide), so that
        only its bytes or its percentage can have changed. Answered from memory."""
        controller, shown = self.controller, self._states.get(key)
        if controller is None:
            return False
        if controller.download_key == key:
            return shown == 'downloading'
        return shown == 'verifying' and controller.check(key) == 'verifying' and not controller.error(key)

    def _spec(self, key):
        return next(s for s in self.specs if s.key == key)

    def showEvent(self, event):
        super().showEvent(event)
        controller = self.controller
        self._profiles = None
        if controller is not None:
            if controller.listing is None:
                controller.ensure_listing()     # which starts the checks too
            else:
                # a file may have changed: a stat per file; with the whisper.cpp controller no
                # network and no hashing when none did (#233)
                controller.start_checks()
        self.refresh()
        self.unused_line.shown()

    def hideEvent(self, event):
        self.unused_line.left()
        super().hideEvent(event)

    def set_unused_models(self, unused):
        """The unused_models.UnusedModels behind the line under the table (#309)."""
        self.unused_line.set_source(unused)
        self._tell_unused(self.in_use_key())

    def _tell_unused(self, in_use):
        """The model in the path field is about to be used, applied or not: not one to delete."""
        if self.unused_line.source is not None:
            self.unused_line.source.pick(type(self).__name__, in_use)
            self.unused_line.refresh_buttons()

    # -- reading -----------------------------------------------------------------------------
    def keys(self):
        return [spec.key for spec in self.specs]

    def cell(self, key, column):
        """The cell of `key`'s row in `column`: its text, or its widget."""
        return self.table.cell(self.row_of[key], column)

    def cell_tooltip(self, key, column):
        return self.table.tooltip(self.row_of[key], column)

    def set_cell_text(self, key, column, text):
        self.table.set_text(self.row_of[key], column, text)

    def summary_text(self):
        """「N 個模型，M 個已下載」 for the folded group, from the states last shown. A row counts
        only with a copy on this computer (#205)."""
        specs = {s.key: s for s in self.specs}
        # a preview file (#235) is not a model
        keys = [key for key in self.fold_keys if not models.is_adapter(specs[key])]
        have = sum(1 for key in keys if self._states.get(key) in HAVE_FILE
                   and (key not in self._used or self.local_files(specs[key])))
        # a literal context and text, with a count: that is what lupdate reads as a plural text
        return translate('model_list', '%n model(s), {downloaded} downloaded', '',
                         len(keys)).format(downloaded=have)

    @property
    def title_rows(self):
        """Every group's title row, the collapsible one included, top to bottom."""
        return sorted(self.group_members)

    def fold_phase(self):
        """'closed', 'opening', 'open' or 'closing' (None when no group is folded)."""
        return None if self.fold_row is None else self.table.group_phase(self.fold_row)

    def fold_summary(self):
        return '' if self.fold_row is None else self.table.summary(self.fold_row)

    def folded_open(self):
        """Whether the folded group's rows are open (False when no group is folded)."""
        return self.fold_row is not None and self.table.group_open(self.fold_row)

    def working_keys(self):
        """The folded rows the user is working with: the model in use (the list follows the
        model path field, so a row picked with 「使用」 or a path typed there is the same), and
        the one being downloaded."""
        controller = self.controller
        keys = {self.in_use_key()}
        if controller is not None:
            keys.add(controller.download_key)
            keys.update(key for key in self.fold_keys if self._in_queue(key))
        return keys & set(self.fold_keys)

    def _in_queue(self, key):
        """Whether `key` waits for the downloads before it (#246)."""
        queued = getattr(self.controller, 'queued', None)
        return queued is not None and queued(key)

    def _busy_with(self, key):
        """Whether `key` is being downloaded or waits for it."""
        return self.controller.download_key == key or self._in_queue(key)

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

    def _make_button(self, key):
        button = Button()
        button.setObjectName(f'model_list_{key}_button')
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: self.act(key))
        return button

    def button(self, key):
        return self._buttons[key]

    def delete_button(self, key):
        return self._deletes[key]

    def _make_actions(self, spec, button):
        """The action cell: the row's button, and the trash button beside it (#232)."""
        key = spec.key
        trash = Button('', 'red', icon='trash')
        trash.setObjectName(f'model_list_{key}_delete')
        trash.setAutoDefault(False)
        trash.setAccessibleName(tr(DELETE_NAME).format(name=self.row_name(spec)))
        trash.clicked.connect(lambda _checked=False: self.delete_row(key))
        trash.hide()
        self._deletes[key] = trash
        cell = QWidget()
        # #251: side by side while the column has the room, else one under the other
        row = FlowLayout(cell, spacing=theme.px(theme.LABELS_GAP_EM, _base(self)))
        row.addWidget(button)
        row.addWidget(trash)
        return cell

    # -- deleting (#232) ----------------------------------------------------------------------
    def can_delete(self):
        return hasattr(self.controller, 'delete')

    def held_files(self):
        """What may not be deleted now: the profiles' selections and what the program uses."""
        if self._profiles is None:
            self._profiles = model_delete.profile_selections()
        held = getattr(self.controller, 'held', None)
        return {**self._profiles, **(held() if held else {})}

    def why_not(self, spec, held=None):
        """Why the row's files may not be deleted now (model_delete's reasons), or None."""
        return model_delete.why_not(spec, self.held_files() if held is None else held)

    def _show_deletes(self):
        for spec in self.specs:
            trash, state = self._deletes[spec.key], self._states[spec.key]
            if (not self.can_delete() or state in ('downloading', 'waiting')
                    or not model_delete.files_of(spec)):
                trash.hide()
                continue
            reason = self.why_not(spec, self._held())
            if spec.key in self._used:
                reason = reason or model_delete.IN_USE
            if reason == model_delete.IN_USE:
                tip = tr(WHY_IN_USE)
            elif reason == model_delete.PREVIEW:
                tip = tr(WHY_PREVIEW)
            elif reason == model_delete.STANDBY:
                tip = tr(WHY_STANDBY)
            elif reason == model_delete.BELOW_PROFILE:
                tip = tr(WHY_BELOW_PROFILE)
            elif reason:
                why = WHY_PROFILE if reason[0] == model_delete.PROFILE else WHY_PROFILE_PREVIEW
                tip = tr(why).format(name=reason[1])
            elif self.controller.check(spec.key) in ('verifying', 'queued'):
                tip = tr(WHY_CHECKING)      # the hashing thread has the file open
            else:
                tip = ''
            trash.setEnabled(not tip)
            trash.setToolTip(tip or tr(DELETE))
            trash.show()

    def _held(self):
        """`held_files`, asked once in a `refresh`, and only when some row has a file."""
        return self._once('held', self.held_files)

    def _companion(self, spec):
        """The preview file that has no use left once the model `spec` is gone, or None."""
        if not isinstance(spec, models.ModelAsset):
            return None
        adapter = models.adapter_asset(spec.round)
        if (adapter is None or not model_delete.files_of(adapter) or self.why_not(adapter)
                or self._busy_with(adapter.key)):
            return None
        # a model of the round stays: another precision, or a copy that came with the program
        gone = {os.path.normcase(os.path.abspath(p)) for p in model_delete.files_of(spec)}
        left = [p for other in models.assets_of(spec.round) for p in self.local_files(other)
                if os.path.normcase(os.path.abspath(p)) not in gone]
        return None if left else adapter

    def ask_delete(self, spec, size, companion):
        """The confirmation: (whether to delete, whether the preview file goes too). 「取消」 has
        the keyboard, so Enter deletes nothing."""
        also = None if companion is None else (
            companion.round, model_delete.size_of(model_delete.files_of(companion)))
        box, toggle = delete_dialog(self, self.row_name(spec), size,
                                    self.can_download_row(spec), also)
        try:
            confirmed = box.exec() == Modal.Accepted
            return confirmed, bool(confirmed and toggle is not None and toggle.isChecked())
        finally:
            box.dispose()

    def delete_row(self, key):
        """The trash button: ask, look again (much may have happened while the question was
        open), delete, and say what was freed."""
        spec = self._spec(key)
        paths = model_delete.files_of(spec)
        if not paths or not self.can_delete():
            self.refresh()
            return
        name = self.row_name(spec)
        companion = self._companion(spec)
        confirmed, also = self.ask_delete(spec, model_delete.size_of(paths), companion)
        if not confirmed or not isValid(self):
            return
        self._profiles = None
        chosen = [spec] + ([companion] if also else [])
        chosen = [s for s in chosen
                  if not self._busy_with(s.key) and not self.why_not(s)]
        freed = 0
        try:
            for one in chosen:
                freed += self.controller.delete(one.key)
        except OSError as error:
            error_log.report(error, stage=error_log.MODEL_DELETE)
        else:
            if chosen:
                self.freed.setText(tr(DELETED).format(name=name, size=format_size(freed)))
                self.freed.show()
                self.freed_timer.start()
        self.refresh()

    def in_use_key(self):
        """The catalogue key of the model the field's path resolves to, or None."""
        return self._once('key in use', self.look_for_key_in_use)

    def state_of(self, spec, in_use):
        controller, key = self.controller, spec.key
        check = controller.check(key) if controller is not None else None
        if controller is not None and controller.download_key == key:
            return 'downloading'
        if self._in_queue(key):
            return 'waiting'
        if controller is not None and controller.error(key):
            return 'failed'
        if isinstance(check, models.LocalCheck) and check.state == 'mismatch':
            return 'mismatch'
        # #542: what the check does is said before 「使用中」, for a model and a preview file alike
        if check in ('verifying', 'queued'):
            return check
        if key == in_use:
            return 'in_use'
        if models.is_adapter(spec) and self._outdated(spec):
            return 'outdated'
        if not self.local_files(spec):
            return 'absent'
        return 'in_use' if self.is_used(spec, in_use) else 'downloaded'

    def is_used(self, spec, in_use):
        """Whether the row's file is in use, whatever its state says."""
        if spec.key == in_use:
            return True
        if not models.is_adapter(spec) or not self.can_delete():
            return False
        # #427: a preview file is used when the trash button would say so (one question for
        # both); asked about every copy, as the package's own has no trash button
        found = self.local_files(spec)
        return bool(found) and model_delete.why_not(spec, self._held(), paths=found) == model_delete.PREVIEW

    def _outdated(self, spec):
        """Whether the preview file row `spec` has only an older file, and the model in the field
        needs the new one (#308, whispercpp_preview.wants_newer_adapter)."""
        section = (self._options or {}).get('whispercpp') or {}
        try:
            preview_on = ConfigManager.get_config_value('misc', 'whisper_stream_preview') is True
        except RuntimeError:            # no configuration (a list built on its own)
            return False
        return whispercpp_preview.wants_newer_adapter(
            spec, self._chosen_file(), section.get('stream_precision'), preview_on)

    def local_path(self, spec):
        """The file 「使用」 puts into the field: the verified one, else the first found."""
        check = self.controller.check(spec.key) if self.controller is not None else None
        if isinstance(check, models.LocalCheck) and check.state == 'verified' and check.path:
            return check.path
        found = self.local_files(spec)
        return found[0] if found else None

    def is_recommended(self, spec):
        """Whether the row's 「下載」 is the primary button."""
        return spec.key == self._recommended

    def _recommended_key(self):
        """The key of the recommended file on this computer (models.recommended_asset, #272)."""
        try:
            self._options = ConfigManager.get_config_section('model_options')
        except RuntimeError:                # no configuration (a list built on its own)
            self._options = None
        listing = getattr(self.controller, 'listing', None)
        return models.recommended_asset(self._options, listing).key

    def hint_text(self, in_use):
        """The line under the table: only where the recommended file is the one for computers
        without a graphics card and another model is in use (#272); else ''."""
        spec = models.asset_by_key(self._recommended)
        if spec.variant != models.NO_CARD_VARIANT or in_use == spec.key:
            return ''
        return tr(NO_CARD_HINT).format(name=self.row_name(spec))

    def _show_tips(self):
        """Each row's tooltip, set when it says something else than before."""
        for spec in self.specs:
            row, tip = self.row_of[spec.key], self.row_tip(spec)
            if self.table.tooltip(row, 0) != tip:
                self.table.set_tooltip(row, 0, tip)

    def _offered(self, in_use):
        """The key whose 「使用」 is offered (#545): the recommended file, downloaded in this run, while
        the program's own choice is another file. A download alone changes nothing."""
        key, path = self._recommended, self.path_value()
        if (key not in getattr(self.controller, 'arrived', ()) or key == in_use
                or not _automatic(path) or not self._chosen_file()
                or self.state_of(self._spec(key), in_use) != 'downloaded'):
            return None
        return key

    def _offer_text(self, in_use):
        current = (self.row_name(models.asset_by_key(in_use)) if in_use
                   else os.path.basename(self._chosen_file()))
        return tr(NEW_HINT).format(new=self.row_name(self._spec(self._offer)), current=current)

    def _show_hint(self, in_use):
        text = self._offer_text(in_use) if self._offer else self.hint_text(in_use)
        if text != self._hinted:            # a message restyles for every setText (repaint cost)
            self._hinted = text
            self.hint.setText(text)
        self.hint.setVisible(bool(text))

    # -- showing -----------------------------------------------------------------------------
    def refresh(self):
        """Every row, from one look at the disk: several parts of a row ask for the same files."""
        before, self._seen = self._seen, {}
        try:
            self._refresh()
        finally:
            self._seen = before

    def _refresh(self):
        self.table.end_slide()          # its pictures show the rows as they were
        controller = self.controller
        in_use = self.in_use_key()
        self._recommended = self._recommended_key()
        # the reason first: a disabled download button carries it as its tooltip (#154)
        reason = None
        if controller is None:
            reason = tr(NO_CONTROLLER)
        elif controller.list_error:
            reason = controller.list_error
        # #233: no network, so the listing and the checksums are the stored copies
        notice = reason or getattr(controller, 'list_notice', None)
        self.message.setText(notice or '')
        self.message.setVisible(bool(notice))
        self.recheck_button.setVisible(hasattr(controller, 'recheck'))
        self._show_recheck()
        self._offer = self._offered(in_use)
        for spec in self.specs:
            state = self._states[spec.key] = self.state_of(spec, in_use)
            # a failed, mismatching or outdated file offers its download as if it were not in use
            if state in ('in_use', 'verifying', 'queued') and self.is_used(spec, in_use):
                self._used.add(spec.key)
            else:
                self._used.discard(spec.key)
            self.set_cell_text(spec.key, 1, self.size_text(spec))
            self._show_state(spec, state)
            self._show_button(spec, state, self.can_download_row(spec))
        self._show_deletes()
        self._show_tips()
        self._show_hint(in_use)
        self._tell_unused(in_use)
        self._show_rows()
        self._show_fold()
        folder = self.folder()
        self.folder_label.set_full_text(tr(FOLDER).format(folder=folder))
        self.folder_label.setToolTip(folder)
        path = self.path_value()
        self.resolved.emit(path, self._choice(path))

    def _show_rows(self):
        """Leave out the rows `row_hidden` names, and a group none of whose rows is shown."""
        hidden = {spec.key: self.row_hidden(spec) for spec in self.specs}
        self.hidden_keys = {key for key, gone in hidden.items() if gone}
        for key, gone in hidden.items():
            self.table.set_row_hidden(self.row_of[key], gone)
        for row, keys in self.group_members.items():
            self.table.set_row_hidden(row, all(hidden[key] for key in keys))

    def _show_fold(self):
        """The folded group's summary, and it opens when a row the user works with has come into
        it (#188): no slide while the list is being built, a slide after. Nothing here ever
        closes it, and a row that stays under work does not reopen what the user closed."""
        if self.fold_row is None:
            return
        self.table.set_summary(self.fold_row, self.summary_text())
        working = self.working_keys()
        arrived = working - self._working
        self._working = working
        if arrived and not self.folded_open():
            self.table.open_group(self.fold_row, animate=self._settled)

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
            if getattr(self.controller, 'retrying', lambda _key: False)(spec.key):
                cell.show_text(tr(RETRYING))        # the bar comes back with the next byte
                return
            if getattr(self.controller, 'fell_back', lambda _key: False)(spec.key):
                cell.show_text(tr(FELL_BACK))       # for some seconds, then the bar
                return
            cell.show_download(*(self.controller.progress(spec.key) or (0, 0)))
            return
        if state == 'failed':
            tip = self.controller.error(spec.key)
        elif state == 'mismatch':
            tip = tr(MISMATCH_TIP)
        elif state == 'outdated':
            tip = tr(OUTDATED_TIP)
        elif state == 'verifying':
            percent = getattr(self.controller, 'check_percent', lambda _key: None)(spec.key)
            if percent is not None:
                cell.show_text(tr(CHECKING_PERCENT).format(percent=percent))
                return
        cell.show_text(tr(STATE_TEXT[state]), tip)

    def _show_button(self, spec, state, can_download):
        button = self._buttons[spec.key]
        # a preview file (#235) is used with its model by itself: nothing to choose once it is here
        if (state == 'in_use' or (spec.key in self._used and state in ('verifying', 'queued'))
                or (models.is_adapter(spec) and state in ('downloaded', 'verifying', 'queued'))):
            button.hide()
            return
        did = None if button.isHidden() else button.icon_name()
        button.show()
        if state not in ('downloaded', 'verifying', 'queued'):
            button.setAccessibleDescription('')
        if state in ('downloading', 'waiting'):
            button.set_icon('x')
            button.setText('')
            # #158: not the 「下載」 it had before
            button.setAccessibleName(tr(CANCEL_NAME).format(name=self.row_name(spec)))
            button.setEnabled(True)
            button.setToolTip(tr(CANCEL_TIP))
            self._style(button, primary=False)
        elif state in ('downloaded', 'verifying', 'queued'):
            button.set_icon('check')
            button.setText('')
            button.setAccessibleName(tr(USE_NAME).format(name=self.row_name(spec)))
            ready = state == 'downloaded'
            button.setEnabled(ready)
            more = tr(APPLY_FIRST if ready else WHY_CHECK_FIRST)
            button.setToolTip(f'{tr(USE_TIP)}\n\n{more}')
            button.setAccessibleDescription(more)
            self._style(button, primary=spec.key == self._offer)
        else:                                   # absent, mismatch, failed, outdated
            button.set_icon('download-simple')
            button.setText('' if self.compact else tr(DOWNLOAD))
            button.setAccessibleName(tr(DOWNLOAD))
            # #246: enabled while another file downloads: a click joins the queue
            button.setEnabled(can_download)
            button.setToolTip((tr(DOWNLOAD) if self.compact else '') if can_download
                              else self.message.text())
            self._style(button, primary=self.is_recommended(spec) and state == 'absent')
        if did not in (None, button.icon_name()) and button.isVisible():
            # #473: it does another thing now, in the same place: the second click of a double click, and
            # one that was on its way when a download ended, are not meant for that
            button.setDown(False)       # a press that has begun: its release does nothing
            ClickGuard(button)

    @staticmethod
    def _style(button, primary):
        button.set_variant('primary' if primary else 'default')

    # -- actions -----------------------------------------------------------------------------
    def act(self, key):
        state = self._states.get(key)
        spec = next(s for s in self.specs if s.key == key)
        if state == 'downloading':
            self.controller.cancel()
        elif state == 'waiting':
            self.controller.cancel(key)
        elif state in ('absent', 'mismatch', 'failed', 'outdated'):
            if self.controller is not None:
                self.controller.download(key)
        elif state == 'downloaded' and not models.is_adapter(spec):
            path = self.local_path(spec)
            if path:
                self.useRequested.emit(path)
        self.refresh()

    def recheck(self):
        """「重新檢查」 (#233): every local file is read again and compared anew."""
        if self.controller is not None and hasattr(self.controller, 'recheck'):
            self.controller.recheck()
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


# -- the panels a setting may declare (`ui(panel=...)`) ------------------------------------------

def attach_model_list(setting):
    """The model list for `setting` (a path setting): 「使用」 sets the field's value as a user
    edit, and the list follows every change of the field. The settings window places it right
    after the field, as a block of its own (it is not part of the field, so the field's hover
    and focus highlight stays on the path input), and shows or hides it with the field."""
    panel = ModelList(path_value=setting.peek, at_once=False)
    panel.setObjectName(f'{setting.prefix}_model_list')

    def rest():
        yield from panel.building
        margins = setting.field.layout().contentsMargins()
        panel.layout().setContentsMargins(margins.left(), 0, margins.right(), 0)
        panel.useRequested.connect(lambda path: setting.widget.set_value(path, user=True))
        field = setting.widget
        field.clear_button.setToolTip(tr(FIELD_CLEAR_TIP))
        field.elide_middle()
        panel.resolved.connect(lambda path, choice: field.set_reading(path, **field_reading(path, choice)))
        for signal in setting.changed_signals():
            signal.connect(panel.refresh)
        applied = getattr(setting.window, 'settings_applied', None)
        if applied is not None:
            applied.connect(panel._settings_applied)    # #427: the live preview on or off
        yield
        panel.set_controller(getattr(setting.window, 'model_controller', None))
    setting.window.unfinished.append(rest())
    return panel


def attach_api_account(setting):
    """The account block under the API key (#48): sign in / out, where the key is stored."""
    from whispernib.ui import api_account
    return api_account.attach(setting)


def attach_preview_needs(setting):
    """What the live preview still needs, under its switch (#235)."""
    from whispernib.ui import preview_needs
    return preview_needs.attach(setting)


def attach_style_parts(setting):
    """What the parts of the status window's style start from, and the way back (#255)."""
    from whispernib.ui import style_parts
    return style_parts.attach(setting)


PANELS = {'model_list': attach_model_list, 'api_account': attach_api_account,
          'preview_needs': attach_preview_needs, 'style_parts': attach_style_parts}


def attach(name, setting):
    """The panel `name` under `setting`, or None for a name nobody defined."""
    build = PANELS.get(name)
    return build(setting) if build is not None else None
