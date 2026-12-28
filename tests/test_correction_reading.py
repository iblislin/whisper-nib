# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#373: the list of the page 「修正」 is read beside the page (.claude/rules/ui-design.md, "A list of the user's own
data"). With a reader that is slow, or that fails, the page is there, says so, and the rest of it can be used.

The reader is held by an Event, so nothing here depends on the speed of the machine. Every text is made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_reading
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from label_writes import PROGRAMS_WAIT_S  # noqa: E402
from test_correction_history import Env  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import lock_rests  # noqa: E402
from whispernib.ui import app_window  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402

REAL = cpn._read_history


class Case(Env):
    def setUp(self):
        super().setUp()
        self.write_index(20)
        self.free = threading.Event()       # the reader goes on
        self.fault = None
        self.readers = []                   # the thread of each reading
        self.addCleanup(self.join)
        self.addCleanup(self.free.set)
        for name, value in (('_read_history', self.read),('READ_WAIT_S', PROGRAMS_WAIT_S)):
            patch = mock.patch.object(cpn, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def join(self):
        for thread in self.readers:
            if thread is not threading.current_thread():
                thread.join(20)
        APP.processEvents()

    def read(self, *args, **options):
        self.readers.append(threading.current_thread())
        self.assertTrue(self.free.wait(60))
        if self.fault is not None:
            raise self.fault
        return REAL(*args, **options)

    def open(self, state=None):
        self.state = state or cpn.CorrectionState()
        self.page = app_window.CorrectionPage(self.state)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.hide)
        self.panel = self.page.panel
        self.page.resize(900, 900)
        self.page.show()
        return self.page

    def rows(self):
        return self.panel.list.count()

    def arrived(self, rows=20):
        assert_within(self, lambda: self.rows() == rows, f'{rows} rows')

    def loader_shows(self):
        return self.panel.loader is not None and self.panel.loader.isVisible()

    def note_shows(self):
        return self.panel.reading_note is not None and self.panel.reading_note.isVisible()


class ASlowReader(Case):
    def test_the_page_is_there_and_takes_clicks_while_the_list_is_read(self):
        page = self.open()
        self.assertTrue(page.isVisible())
        self.assertNotIn(threading.main_thread(), self.readers)
        self.assertEqual(self.rows(), 0)
        clicked = []
        page.openPopupRequested.connect(lambda: clicked.append(1))
        QTest.mouseClick(page.popup_button, Qt.LeftButton)
        self.assertEqual(clicked, [1])
        self.assertFalse(page.grab().isNull())
        self.assertFalse(self.free.is_set(), 'the control: it is still being read')
        self.free.set()
        self.arrived()

    def test_what_needs_the_list_is_greyed_until_it_is_there(self):
        page = self.open()
        needs = (self.panel.list, self.panel.edit, self.panel.committed, self.panel.timeline,
                 self.panel.verify_button, page.unlabelled_toggle)
        self.assertEqual([w.isEnabled() for w in needs], [False] * len(needs))
        self.assertEqual(page.unlabelled_count.text(), '', 'not "0 left"')
        self.free.set()
        self.arrived()
        self.assertEqual([w.isEnabled() for w in needs], [True] * len(needs))
        self.assertIn('20', page.unlabelled_count.text())
        self.assertEqual(self.panel.edit.toPlainText(), '句子19')

    def test_the_loader_comes_after_a_while_and_goes_with_the_rows(self):
        self.open()
        self.assertFalse(self.loader_shows(), 'not at once: one that flashes is worse than none')
        assert_within(self, self.loader_shows, 'the loader')
        self.assertEqual(self.panel.loader.text(), '載入中')
        self.assertTrue(self.panel.list.isAncestorOf(self.panel.loader), 'in the place of the list')
        self.free.set()
        self.arrived()
        self.assertFalse(self.loader_shows())
        self.assertFalse(self.panel.loader.is_running())

    def test_a_refresh_keeps_the_old_rows_and_shows_no_loader(self):
        self.free.set()
        page = self.open()
        self.arrived()
        page.hide()
        self.write_index(25)
        self.free.clear()
        page.show()
        self.assertEqual(self.rows(), 20)
        self.assertTrue(self.panel.edit.isEnabled())
        QTest.keyClicks(self.panel.edit, 'x')
        self.assertIsNone(self.panel.loader)
        self.assertFalse(self.panel.reading_timer.isActive(), 'and none is on its way')
        self.free.set()
        self.arrived(25)
        self.assertIn('x', self.panel.edit.toPlainText())

    def test_a_dictation_during_a_reading_is_read_too(self):
        self.free.set()
        self.open()
        self.arrived()
        self.free.clear()
        self.state.dictated()
        self.write_index(21)
        self.state.dictated()
        self.write_index(22)
        self.state.dictated()
        before = len(self.readers)
        self.free.set()
        self.arrived(22)
        self.assertLessEqual(len(self.readers) - before, 1, 'one more reading for all of them')

    def test_a_label_written_during_a_reading_is_not_taken_back(self):
        self.free.set()
        self.open()
        self.arrived()
        read, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def old_labels(also):
            history = REAL(also)
            read.set()
            go.wait(60)
            return history
        with mock.patch.object(cpn, '_read_history', old_labels):
            self.state.dictated()
            self.assertTrue(read.wait(20))
            wav = self.panel._shown_wav
            self.state.record(wav, '句子19 ', '句子十九', True, True)
            self.assertTrue(self.state.settle())
            go.set()
            assert_within(self, lambda: not self.state.is_reading(), 'the end of the reading')
        self.assertEqual((self.state.statuses.get(wav), self.state.committed.get(wav)), ('edit', '句子十九'))

    def test_the_popup_reads_for_itself_and_the_late_answer_goes_nowhere(self):
        self.open()
        self.assertTrue(self.state.is_first_reading())
        with mock.patch.object(cpn, '_read_history', REAL):
            self.state.reload()                 # what the popup does when it opens
        self.assertEqual(self.rows(), 20)
        self.assertTrue(self.panel.edit.isEnabled())
        changed = []
        self.state.historyChanged.connect(lambda: changed.append(1))
        self.free.set()
        self.join()
        self.assertEqual(changed, [])


class AFastReader(Case):
    def test_the_rows_are_there_with_the_page_and_nothing_flashes(self):
        self.free.set()
        with mock.patch.object(cpn, 'READ_WAIT_S', 20):      # a busy machine is no slow reader
            self.open()
        self.assertEqual(self.rows(), 20)
        self.assertIsNone(self.panel.loader)
        self.assertFalse(self.panel.reading_timer.isActive())
        self.assertTrue(self.panel.edit.isEnabled())

    def test_the_worker_rests_only_when_the_window_does_not_wait_for_it(self):
        seen = []
        real = lock_rests._Rests.look
        with mock.patch.object(lock_rests._Rests, 'look',
                               lambda rests: seen.append(rests._window_goes_on()) or real(rests)):
            self.free.set()
            with mock.patch.object(cpn, 'READ_WAIT_S', 20):
                self.open()
            self.assertEqual(set(seen), {False})
            seen.clear()
            self.free.clear()
            self.page.hide()
            self.write_index(20, text=lambda i: f'另外{i} ')     # else there is nothing to read (#516)
            self.page.show()
            self.free.set()
            self.join()
            self.assertEqual(set(seen), {True})


class AReaderThatFails(Case):
    def test_the_place_says_so_and_try_again_reads_it(self):
        self.fault = PermissionError(13, 'no', '/a/private/path')
        self.free.set()
        page = self.open()
        assert_within(self, self.note_shows, 'the message')
        note = self.panel.reading_note
        self.assertEqual(note.text(), '讀不到清單。')
        self.assertFalse(self.panel.list.isVisible())
        self.assertFalse(self.panel.edit.isVisible())
        self.assertFalse(self.panel.empty_label.isVisible(), 'not "nothing dictated yet": that is not known')
        self.assertFalse(self.loader_shows())
        self.assertFalse(page.unlabelled_toggle.isEnabled())
        button = self.panel.read_again
        self.assertEqual(button.text(), '重試')
        self.fault = None
        QTest.mouseClick(button, Qt.LeftButton)
        self.arrived()
        self.assertFalse(self.note_shows())
        self.assertTrue(self.panel.list.isVisible() and self.panel.edit.isVisible())
        self.assertTrue(page.unlabelled_toggle.isEnabled())

    def test_a_refresh_that_fails_keeps_the_rows(self):
        self.free.set()
        page = self.open()
        self.arrived()
        page.hide()
        self.fault = OSError(5, 'no')
        page.show()
        assert_within(self, self.note_shows, 'the message')
        self.assertEqual(self.rows(), 20)
        self.assertTrue(self.panel.list.isVisible() and self.panel.edit.isEnabled())

    def test_a_dictation_during_a_reading_that_fails_is_read_all_the_same(self):
        """The wish to read again came later than the fault, and nobody else would ask."""
        self.fault = OSError(5, 'no')
        self.open()
        self.assertTrue(self.state.is_first_reading(), 'control: the first reading is under way')
        with mock.patch.object(self.state, '_not_read', wraps=self.state._not_read) as told:
            self.state.refresh()
            first = self.readers[0]
            self.free.set()
            first.join(20)
            self.fault = None           # the drive is back, and the answer is still on its way
            self.arrived()
            told.assert_not_called()
        self.assertFalse(self.note_shows())
        self.assertEqual(len(self.readers), 2)

    def test_and_one_that_fails_again_is_said(self):
        self.fault = OSError(5, 'no')
        self.open()
        self.state.refresh()
        self.free.set()
        assert_within(self, self.note_shows, 'the message')
        self.assertEqual(len(self.readers), 2, 'no reading after reading')

    def test_no_file_yet_is_no_fault(self):
        os.unlink(os.path.join(self.tmp, 'index.tsv'))
        self.free.set()
        self.open()
        assert_within(self, lambda: self.panel.empty_label.isVisible(), 'nothing dictated yet')
        self.assertFalse(self.note_shows())

    def test_a_file_that_cannot_be_read_is_one(self):
        path = os.path.join(self.tmp, 'index.tsv')
        os.unlink(path)
        os.mkdir(path)              # opening it fails on every system, also for root
        self.free.set()
        self.open()
        assert_within(self, self.note_shows, 'the message')


if __name__ == '__main__':
    unittest.main()
