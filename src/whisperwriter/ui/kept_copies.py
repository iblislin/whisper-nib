# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The message on the 「逐字稿」 page about copies of transcripts that were kept (#369).

    留下的逐字稿副本：2 份
    程式上次結束時存不了檔，所以另外存了副本。裡面可能有逐字稿沒有的文字。
    [開啟資料夾] [刪除]

transcripts/unsaved_copies.py says which copies are kept and why. The message says how many there are, and
no name and no path: the folder shows them. 「刪除」 deletes all that the question counted, also those whose
transcript is still in the list.

The folders are looked at on a worker thread: when the page comes into view, and after a deletion. Nothing is
shown before the answer is in, and nothing when there is no such copy.
"""
import os
import threading

from whisperwriter import error_log
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.transcripts import unsaved_copies
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.message import Message
from whisperwriter.ui.widgets.modal import Modal
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

CONTEXT = 'transcripts'

HEADER = QT_TRANSLATE_NOOP('transcripts', 'Copies of transcripts that were kept: {count}')
TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'They were saved when WhisperNib ended and could not save the transcripts themselves. They '
                   'may hold text that is not in your transcripts.')
OPEN_FOLDER = QT_TRANSLATE_NOOP('transcripts', 'Open folder')
OPEN_FOLDERS = QT_TRANSLATE_NOOP('transcripts', 'Open the folders')
DELETE = QT_TRANSLATE_NOOP('transcripts', 'Delete')
CANCEL = QT_TRANSLATE_NOOP('transcripts', 'Cancel')
DELETE_TITLE = QT_TRANSLATE_NOOP('transcripts', 'Delete the copies')
DELETE_TEXT = QT_TRANSLATE_NOOP(
    'transcripts', 'Delete the kept copies ({count})? Some may hold text that is nowhere else, even if their '
                   'transcript is still in the list. That text is lost. This cannot be undone.')


class KeptCopies(Message):
    """`where`: the places of the copies (TranscriptStore.copy_places); `delete(paths)` returns the OSError of the
    first one that stayed (TranscriptStore.delete_copies); `open_folder(path)` shows a file in its folder."""

    def __init__(self, where, delete, open_folder, parent=None):
        super().__init__(variant='warning', parent=parent)
        self.setObjectName('transcripts_kept_copies')
        self._where, self._delete, self._open_folder = where, delete, open_folder
        self._paths = []
        self._busy = self._again = False
        self._relay = WorkerRelay()         # no parent; the worker holds it too
        self._relay.ready.connect(self._answered)
        self.folder_button = Button(translate(CONTEXT, OPEN_FOLDER), 'basic')
        self.folder_button.clicked.connect(self._show_folder)
        self.delete_button = Button(translate(CONTEXT, DELETE), 'red')
        self.delete_button.clicked.connect(self._ask_and_delete)
        self.add_action(self.folder_button)
        self.add_action(self.delete_button)
        self.setText(translate(CONTEXT, TEXT))
        self.hide()

    def refresh(self):
        """Look at the folders again. A look that is running is repeated once when it ends."""
        if self._busy:
            self._again = True
            return
        self._busy = True
        threading.Thread(target=self._work, args=(self._relay, self._where),
                         name='kept-copies', daemon=True).start()

    def busy(self):
        return self._busy

    @staticmethod
    def _work(relay, where):                # worker thread: touches no Qt object but the relay
        try:
            paths = unsaved_copies.kept(where)
        except Exception as error:  # noqa: BLE001 -- a look that fails must not end the thread silently
            print(f'transcripts: the kept copies cannot be looked at: {type(error).__name__}')
            paths = []
        relay.deliver(paths)

    def _answered(self, paths):
        self._busy = False
        self._paths = paths
        if paths:
            self.set_header(translate(CONTEXT, HEADER).format(count=len(paths)))
            words = OPEN_FOLDERS if len(self._one_in_each_folder()) > 1 else OPEN_FOLDER
            self.folder_button.setText(translate(CONTEXT, words))
        self.setVisible(bool(paths))
        if self._again:
            self._again = False
            self.refresh()

    def _one_in_each_folder(self):
        """A path for each folder that holds copies: there is one folder for each place at most."""
        found = {}
        for path in self._paths:
            found.setdefault(os.path.dirname(path), path)
        return list(found.values())

    def _show_folder(self):
        """Every folder, because "Delete" removes what is in all of them."""
        for path in self._one_in_each_folder():
            if os.path.isdir(os.path.dirname(path)):
                self._open_folder(path)

    def _ask_and_delete(self):
        paths = list(self._paths)       # the question may be open for long: what it counted, and no more
        if not paths or not Modal.confirm(
                self, translate(CONTEXT, DELETE_TITLE), translate(CONTEXT, DELETE_TEXT).format(count=len(paths)),
                yes=translate(CONTEXT, DELETE), no=translate(CONTEXT, CANCEL), variant='red'):
            return
        error = self._delete(paths)
        if error is not None:
            error_log.report(error, stage=error_log.COPY_DELETE)
        self.refresh()
