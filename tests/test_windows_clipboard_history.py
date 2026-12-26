# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#420: a dictation is neither in Windows' clipboard history (Win+V) nor in its cloud clipboard, whether it was
pasted or stayed there after a paste that failed; and the user's own content, put back, is no second entry.
What the user copies themselves, also with a button of ours, is kept as ever.

The fake Windows here keeps the history by the rules of Microsoft's page "Clipboard Formats". What the real one
does is not shown by these tests.

Run:  python -m unittest tests.test_windows_clipboard_history -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402
from fake_windows_clipboard import MANAGER, WORD, FakeWindows  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import input_simulation, win_clipboard  # noqa: E402
from whisperwriter.ui.widgets import clipboard_calls  # noqa: E402
from whisperwriter.win_clipboard import CF_UNICODETEXT, Clipboard, encode  # noqa: E402
from whisperwriter.win_clipboard_formats import Content  # noqa: E402

APP = QApplication.instance() or QApplication([])
RTF, EXCLUDE, PRIVATE = 0xC101, 0xC109, 0x201
NAMES = {RTF: 'Rich Text Format', EXCLUDE: 'ExcludeClipboardContentFromMonitorProcessing'}


class History(FakeWindows):
    """`history`: the text of each content that everybody could see and that did not say no; '(offered)' for one
    that is only promised, because the history asks for it later."""

    def __init__(self, text='OLD'):
        super().__init__(text)
        self.marked, self.history = False, []

    def mark(self):
        self.marked = super().mark()
        return self.marked

    def empty(self):
        super().empty()
        self.marked = False

    def close(self):
        if self.changed:
            self._seen()
        super().close()

    def copy_all(self, formats, names=None):
        self.marked = False
        super().copy_all(formats, names)
        self._seen()

    def _seen(self):
        if self.formats and not self.marked and EXCLUDE not in self.formats:
            self.history.append(self.text() or '(offered)')


class Case(unittest.TestCase):
    def setUp(self):
        self.windows = History()
        self.clipboard = Clipboard(self.windows)
        self.addCleanup(self.windows.end, self.clipboard)
        self.windows.copy('OLD')
        self.assertEqual(self.windows.history, ['OLD'], 'control: what the user copies is in the history')

    def paste(self):
        loan = self.clipboard.lend('NEW')
        loan.key_is_next(WORD)
        self.assertEqual(self.windows.paste(WORD), 'NEW')
        return loan


class NeitherInTheHistoryNorTwice(Case):
    def test_a_paste(self):
        self.assertTrue(self.paste().give_back())
        self.assertEqual((self.windows.text(), self.windows.history), ('OLD', ['OLD']))

    def test_one_dictation_after_the_other(self):
        for _ in range(3):
            self.assertTrue(self.paste().give_back())
        self.assertEqual((self.windows.text(), self.windows.history), ('OLD', ['OLD']))

    def test_a_text_that_stays_after_a_paste_that_failed(self):
        self.clipboard.lend('NEW').keep()
        self.assertEqual((self.windows.text(), self.windows.history), ('NEW', ['OLD']))

    def test_a_text_for_which_no_key_was_sent(self):
        self.clipboard.put('NEW')
        self.assertEqual((self.windows.text(), self.windows.history), ('NEW', ['OLD']))

    def test_a_remote_viewer(self):
        loan = self.clipboard.lend('NEW')
        self.assertTrue(loan.hand_to_viewer())
        self.assertEqual((self.windows.text(), self.windows.history), ('NEW', ['OLD']))
        self.assertTrue(loan.give_back())
        self.assertEqual((self.windows.text(), self.windows.history), ('OLD', ['OLD']))

    def test_content_that_could_not_be_kept(self):
        self.windows.copy_all({CF_UNICODETEXT: encode('OLD'), PRIVATE: b'private'})
        self.windows.history.clear()
        self.assertFalse(self.paste().give_back())
        self.assertEqual((self.windows.text(), self.windows.history), ('NEW', []))

    def test_content_that_windows_does_not_take_back(self):
        self.windows.copy_all({CF_UNICODETEXT: encode('OLD'), RTF: b'rtf'}, NAMES)
        self.windows.history.clear()
        loan = self.paste()
        self.windows.refused = {RTF}
        self.assertFalse(loan.give_back())
        self.assertEqual((self.windows.text(), self.windows.history), ('NEW', []))

    def test_an_owner_that_answers_after_the_caller_has_gone(self):
        for name, there, stays in (('all was read', {CF_UNICODETEXT: encode('OLD')}, 'OLD'),
                                   ('it could not be kept', {CF_UNICODETEXT: encode('OLD'), PRIVATE: b'x'}, 'NEW')):
            with self.subTest(name):
                self.windows.copy_all(there)
                self.windows.history.clear()
                self.windows.closed_with.clear()
                self.windows.hang = threading.Event()
                with mock.patch.object(win_clipboard, 'ANSWER_S', 0.05), \
                        self.assertRaises(win_clipboard.Busy):
                    self.clipboard.lend('NEW')
                self.windows.hang.set()
                assert_within(self, lambda: self.windows.closed_with, 'the late call to put something there')
                self.assertEqual((self.windows.text(), self.windows.history), (stays, []))
                self.windows.hang = None

    def test_a_clipboard_manager_still_gets_the_text(self):
        """The user has it to collect texts; only Windows' own history is meant."""
        loan = self.clipboard.lend('NEW')
        self.assertEqual(self.windows.paste(MANAGER), '')
        loan.key_is_next(WORD)
        self.assertEqual(self.windows.paste(WORD), 'NEW')
        self.assertTrue(loan.give_back())
        self.assertIn('NEW', self.windows.closed_with)
        self.assertNotIn(EXCLUDE, self.windows.formats)
        self.assertEqual(self.windows.history, ['OLD'])


class WhatTheUserHad(Case):
    def test_the_mark_of_a_password_manager_comes_back(self):
        there = {CF_UNICODETEXT: encode('secret'), EXCLUDE: b''}
        self.windows.copy_all(there, NAMES)
        self.assertTrue(self.paste().give_back())
        self.assertEqual((self.windows.formats, self.windows.history), (there, ['OLD']))

    def test_an_empty_clipboard_stays_empty(self):
        self.windows.copy_all({})
        self.assertTrue(self.paste().give_back())
        self.assertEqual((self.windows.formats, self.windows.marked), ({}, False))

    def test_windows_refusing_our_marks_costs_nobody_the_content(self):
        with mock.patch.object(self.windows, 'mark', return_value=False) as mark:
            self.assertTrue(self.paste().give_back())
            self.assertTrue(mark.called)
        self.assertEqual(self.windows.text(), 'OLD')

    def test_the_two_marks_are_not_part_of_it(self):
        """They are written anew with each content of ours. One that says yes would ask for a second entry."""
        content = Content(1, [(CF_UNICODETEXT, ''), (0xC201, 'CanIncludeInClipboardHistory'),
                              (0xC202, 'canuploadtocloudclipboard'), (RTF, NAMES[RTF])])
        self.assertEqual((content.todo, content.lost), ([CF_UNICODETEXT, RTF], False))


class WhatTheUserCopies(Case):
    def test_after_a_dictation_it_is_in_the_history(self):
        self.assertTrue(self.paste().give_back())
        self.windows.copy('mine')
        self.assertEqual(self.windows.history, ['OLD', 'mine'])

    def test_a_copy_button_of_ours_marks_nothing(self):
        """The user's own click is their wish. It goes through Qt, not through win_clipboard."""
        with mock.patch.object(input_simulation, '_windows_clipboard', self.clipboard), \
                mock.patch.object(self.windows, 'mark') as mark:
            clipboard_calls.copy_text('mine')
        self.assertEqual(APP.clipboard().text(), 'mine')
        self.assertFalse(mark.called)


class TheMarksThemselves(unittest.TestCase):
    """The real Win32.mark(), with the calls into Windows played."""

    def setUp(self):
        self.api = win_clipboard.Win32.__new__(win_clipboard.Win32)
        self.api._user, self.api._kernel, self.api._gdi = mock.Mock(), mock.Mock(), mock.Mock()
        self.memory, self.names, self.there = {}, {}, {}
        self.api._kernel.GlobalAlloc.side_effect = self.allocate
        self.api._kernel.GlobalLock.side_effect = lambda handle: ctypes.addressof(self.memory[handle])
        self.api._user.RegisterClipboardFormatW.side_effect = self.register
        self.api._user.SetClipboardData.side_effect = self.set

    def allocate(self, _flags, size):
        handle = len(self.memory) + 1
        self.memory[handle] = ctypes.create_string_buffer(b'\xff' * size, size)
        return handle

    def register(self, name):
        number = 0xC200 + len(self.names)
        self.names[number] = name
        return number

    def set(self, number, handle):
        self.there[self.names[number]] = self.memory[handle].raw
        return handle

    def test_no_history_and_no_cloud_each_as_a_dword_of_zero(self):
        self.assertTrue(self.api.mark())
        self.assertEqual(self.there, {'CanIncludeInClipboardHistory': bytes(4),
                                      'CanUploadToCloudClipboard': bytes(4)})

    def test_a_name_that_windows_does_not_register_is_left_out(self):
        self.api._user.RegisterClipboardFormatW.side_effect = lambda _name: 0
        self.assertFalse(self.api.mark())
        self.assertEqual(self.there, {})


if __name__ == '__main__':
    unittest.main()
