# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#369: a copy of a transcript that is kept because of its own text (#351) is said on the 「逐字稿」 page, with a
button that opens its folder and a red one that deletes it. Until then only the log said it, and a copy whose
transcript was gone could not be deleted in the program at all.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_kept_copies
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
from test_transcripts_view import APP, Case  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import error_log, simulate  # noqa: E402
from whisperwriter.transcripts import unsaved_copies  # noqa: E402
from whisperwriter.transcripts.store import TranscriptStore  # noqa: E402
from whisperwriter.ui import kept_copies  # noqa: E402

zh_tw_module(globals())
TEXT = 'ONLY IN THE COPY'


class KeptCase(Case):
    def setUp(self):
        super().setUp()
        self.folder = os.path.join(self.tmp, 'transcripts-unsaved')
        self.opened = []

    def copy(self, tid, text='{"id": "'):
        """A copy that cannot be read, so that the next look of a store keeps it."""
        return unsaved_copies.write(self.store.copy_places(), tid, text)

    def next_start(self):
        self.store = TranscriptStore(root=self.store.root)

    def on_disk(self):
        return sorted(os.listdir(self.folder)) if os.path.isdir(self.folder) else []

    def page(self, show=True):
        window = self.window(None, show=show)
        window.kept_message._open_folder = self.opened.append
        if show:
            self.settled(window)
        return window

    def settled(self, window):
        assert_within(self, lambda: not window.kept_message.busy(), 'the look at the folders')

    def one_kept(self):
        """A page that says that there is one, whose transcript is still there."""
        tid = self.transcript().id
        self.copy(tid)
        self.next_start()
        return tid, self.page()


class Said(KeptCase):
    def test_with_the_number_and_without_a_path_or_a_name(self):
        for name in ('a.mp4', 'b.mp4'):
            self.copy(self.transcript(name=name).id)
        self.next_start()
        window = self.page()
        message = window.kept_message
        self.assertTrue(message.isVisible())
        self.assertEqual(message.header_text(), '留下的逐字稿副本：2 份')
        words = f'{message.header_text()} {message.text()} {message.toolTip()}'
        for private in (self.tmp, 'a.mp4', 'b.mp4', TEXT):
            self.assertNotIn(private, words)

    def test_nothing_without_one(self):
        self.transcript()
        self.next_start()
        window = self.page()
        self.assertFalse(window.kept_message.isVisible())
        self.assertEqual(self.on_disk(), [], 'and no folder is made')

    def test_a_copy_that_was_put_back_is_no_kept_one(self):
        tid = self.transcript().id
        with open(os.path.join(self.store.folder(tid), 'transcript.json'), encoding='utf-8') as f:
            self.copy(tid, f.read())
        self.next_start()
        self.assertFalse(self.page().kept_message.isVisible())

    def test_the_folder_is_not_looked_at_on_the_gui_thread(self):
        looked = []
        real = unsaved_copies.kept
        with mock.patch.object(unsaved_copies, 'kept',
                               lambda where: looked.append(threading.current_thread()) or real(where)):
            _tid, window = self.one_kept()
        self.assertTrue(window.kept_message.isVisible())
        self.assertTrue(looked)
        self.assertNotIn(threading.main_thread(), looked)

    def test_no_look_while_the_page_is_hidden(self):
        self.copy(self.transcript().id)
        self.next_start()
        with mock.patch.object(unsaved_copies, 'kept', return_value=[]) as look:
            self.page(show=False)
            APP.processEvents()
        look.assert_not_called()

    def test_a_folder_that_cannot_be_read_says_nothing_and_breaks_nothing(self):
        self.copy(self.transcript().id)
        self.next_start()
        with mock.patch.object(unsaved_copies, 'kept', side_effect=PermissionError(13, 'x')):
            window = self.page()
        self.assertFalse(window.kept_message.isVisible())

    def test_it_goes_with_its_transcript(self):
        tid, window = self.one_kept()
        window.set_checked(tid)
        with mock.patch.object(kept_copies.Modal, 'confirm', return_value=True):
            self.assertTrue(window.delete_selected())
        assert_within(self, lambda: not window.kept_message.isVisible(), 'the message goes')
        self.assertEqual(self.on_disk(), [])


class TheButtons(KeptCase):
    def test_open_folder(self):
        _tid, window = self.one_kept()
        window.kept_message.folder_button.click()
        self.assertEqual([os.path.dirname(path) for path in self.opened], [self.folder])

    def test_open_folder_opens_each_folder_that_holds_copies_once(self):
        """The red button deletes what is in all of them, so all of them can be looked at."""
        paths = []
        for folder, name in (('one', '1-a'), ('one', '1-b'), ('two', '1-c'), ('gone', '1-d')):
            os.makedirs(os.path.join(self.tmp, folder), exist_ok=True)
            paths.append(os.path.join(self.tmp, folder, f'{name}.kept-1.json'))
        with mock.patch.object(unsaved_copies, 'kept', return_value=paths):
            window = self.page()
        os.rmdir(os.path.join(self.tmp, 'gone'))        # since the look
        window.kept_message.folder_button.click()
        self.assertEqual(self.opened, [paths[0], paths[2]])

    def test_delete_is_red_and_asks_once(self):
        _tid, window = self.one_kept()
        message = window.kept_message
        self.assertEqual((message.delete_button.text(), message.delete_button.variant), ('刪除', 'red'))
        before = self.on_disk()
        with mock.patch.object(kept_copies.Modal, 'confirm', return_value=False) as ask:
            message.delete_button.click()
        self.assertEqual((self.on_disk(), ask.call_count), (before, 1), 'declining deletes nothing')
        self.assertEqual((ask.call_args.kwargs['yes'], ask.call_args.kwargs['variant']), ('刪除', 'red'))
        # how many go, and that text may be lost which is nowhere else, also with the transcript there
        self.assertEqual(ask.call_args.args[2], '要刪除留下的 1 份副本嗎？有些副本可能有別處沒有的文字，'
                                                '逐字稿還在清單上的也一樣。這些文字會不見，無法復原。')
        self.assertEqual(kept_copies.DELETE_TEXT,
                         'Delete the kept copies ({count})? Some may hold text that is nowhere else, even if their '
                         'transcript is still in the list. That text is lost. This cannot be undone.')
        self.assertNotIn(self.tmp, str(ask.call_args.args[1:]))
        self.assertTrue(message.isVisible())
        with mock.patch.object(kept_copies.Modal, 'confirm', return_value=True) as ask:
            message.delete_button.click()
        ask.assert_called_once()
        self.settled(window)
        self.assertFalse(message.isVisible())
        self.assertFalse(os.path.exists(self.folder), 'an empty folder goes too')
        self.assertEqual(len(self.store.list()), 1, 'the transcript stays')

    def test_a_copy_whose_transcript_is_gone(self):
        tid = self.transcript().id
        self.copy(tid)
        shutil.rmtree(self.store.folder(tid))
        # what the last start has kept; a copy alone would be put back
        unsaved_copies.keep(os.path.join(self.folder, f'{tid}.json'))
        self.next_start()
        window = self.page()
        self.assertEqual(self.store.list(), [])
        self.assertTrue(window.kept_message.isVisible())
        with mock.patch.object(kept_copies.Modal, 'confirm', return_value=True):
            window.kept_message.delete_button.click()
        self.settled(window)
        self.assertEqual(self.on_disk(), [])

    def test_only_what_the_question_named(self):
        """Nor a copy that waits for the next start, nor one that is kept while the question is open."""
        tid, window = self.one_kept()
        waits, = [self.copy('1-a', 'waits')]
        later = os.path.join(self.folder, f'{tid}.kept-7.json')

        def meanwhile(*_args, **_words):
            with open(later, 'w', encoding='utf-8') as f:
                f.write(TEXT)
            window.kept_message.refresh()
            self.settled(window)
            return True
        with mock.patch.object(kept_copies.Modal, 'confirm', side_effect=meanwhile):
            window.kept_message.delete_button.click()
        self.settled(window)
        self.assertEqual(self.on_disk(), sorted((os.path.basename(waits), os.path.basename(later))))
        self.assertEqual(window.kept_message.header_text(), '留下的逐字稿副本：1 份')

    def test_one_that_stays_is_reported_and_still_said(self):
        _tid, window = self.one_kept()
        before = self.on_disk()
        simulate.arm('copy-delete')
        self.addCleanup(simulate.disarm)
        with mock.patch.object(kept_copies.Modal, 'confirm', return_value=True), \
                mock.patch.object(error_log, 'report') as report:
            window.kept_message.delete_button.click()
        (error,), words = report.call_args
        self.assertIsInstance(error, PermissionError)
        self.assertEqual(words, {'stage': 'copy-delete'})
        self.settled(window)
        self.assertTrue(window.kept_message.isVisible())
        self.assertEqual(self.on_disk(), before)
        self.assertEqual(error_log.classify(error, 'copy-delete'), ('export', 'copy-not-deleted'))
        self.assertEqual(error_log.code_title('copy-not-deleted'), '逐字稿的副本沒有刪除')

    def test_one_file_that_is_held_does_not_keep_the_others(self):
        for name in ('a.mp4', 'b.mp4'):
            self.copy(self.transcript(name=name).id)
        self.next_start()
        window = self.page()
        held = os.path.join(self.folder, self.on_disk()[0])
        real = os.remove

        def remove(path):
            if path == held:
                raise PermissionError(13, 'in use', path)
            real(path)
        with mock.patch.object(kept_copies.Modal, 'confirm', return_value=True), \
                mock.patch.object(error_log, 'report') as report, \
                mock.patch.object(unsaved_copies.os, 'remove', remove):
            window.kept_message.delete_button.click()
        report.assert_called_once()
        self.settled(window)
        self.assertEqual(self.on_disk(), [os.path.basename(held)])
        self.assertEqual(window.kept_message.header_text(), '留下的逐字稿副本：1 份')


class WhichFiles(unittest.TestCase):
    def test_only_kept_ones_and_only_in_a_folder_of_ours(self):
        with tempfile.TemporaryDirectory() as top:
            ours, linked = (unsaved_copies.Place(os.path.join(top, name), True) for name in ('ours', 'linked'))
            os.mkdir(ours.folder)
            for name in ('1-a.kept-5.json', '1-a.json', '1-a.kept-5.json.tmp', '1-a.kept-x.json', 'notes.kept-5.json',
                         '../1-b.kept-5.json'):
                with open(os.path.join(ours.folder, name), 'w', encoding='utf-8'):
                    pass
            os.symlink(ours.folder, linked.folder)
            missing = unsaved_copies.Place(os.path.join(top, 'missing'), True)
            self.assertEqual(unsaved_copies.kept([missing, linked, ours]),
                             [os.path.join(ours.folder, '1-a.kept-5.json')])


if __name__ == '__main__':
    unittest.main()
