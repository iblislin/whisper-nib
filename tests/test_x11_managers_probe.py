# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The verdicts of tools/clipboard-probe/x11_managers.py, which screens other programs on X11 (no X server
here): a wrong one would call a program that loses the user's copy a good one. And what came of the
screening: the names in x11_loan.MANAGERS (docs/clipboard-programs.md).

Run:  python -m unittest tests.test_x11_managers_probe -v
"""
import importlib.util
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))

from whisperwriter import x11_loan  # noqa: E402
from whisperwriter.clipboard_types import LOST  # noqa: E402

PATH = os.path.join(ROOT, 'tools', 'clipboard-probe', 'x11_managers.py')
WORDS = {word: f'{word}-text1.' for word in ('old', 'dictated', 'second', 'newer')}
OLD, PICTURE = 'old-text1. x', {'image/png': ('image/png', 8, b'1')}


@unittest.skipIf(sys.platform == 'win32', 'the probe is for X11')
class TheVerdicts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('x11_managers', PATH)
        cls.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.probe)

    def test_what_is_there_at_the_end(self):
        for offer, before, after, expected in (
                (OLD, OLD, OLD, 'right'),
                (PICTURE, PICTURE, dict(PICTURE), 'right'),
                (None, None, None, 'right'),
                (OLD, 'BAD', 'BAD', 'changed before the dictation'),
                (PICTURE, None, None, 'changed before the dictation'),
                (OLD, OLD, None, 'nothing'),
                (OLD, OLD, 'BAD', 'something else'),
                (PICTURE, PICTURE, {'image/png': ('image/png', 8, b'2')}, 'something else'),
                ({'text/html': 1}, {'text/html': 1}, OLD, 'only its text'),
                (OLD, OLD, 'dictated-text1. y', 'THE DICTATION'),
                (LOST, LOST, 'dictated-text1. y', 'THE DICTATION'),
                (None, None, 'dictated-text1. y', 'THE DICTATION'),
                (None, 'dictated-text0. y', 'dictated-text0. y', 'AN OLDER DICTATION'),
                (None, 'old-text0. x', 'old-text0. x', 'an older text'),
                # Klipper marks what it puts into an empty clipboard, so it is more than a text
                (None, None, {'UTF8_STRING': ('UTF8_STRING', 8, b'dictated-text1. y'), 'mark': 1}, 'THE DICTATION'),
                (None, None, {'UTF8_STRING': ('UTF8_STRING', 8, b'old-text0. x'), 'mark': 1}, 'an older text'),
                (OLD, OLD, 'newer-text1. z', 'newer')):
            with self.subTest(offer=offer, before=before, after=after):
                self.assertEqual(self.probe.judge_back(offer, before, after, WORDS), expected)

    def test_was_the_user_told(self):
        for cell, pasted, back, notices, expected in (
                ('text', 'right', 'right', [], 'right'),
                ('text', 'right', 'right', ['PasteNotRead'], 'FALSE NOTICE'),
                ('text', 'right', 'newer', ['PasteOvertaken'], 'FALSE NOTICE'),
                ('newer', 'newer', 'newer', ['PasteOvertaken'], 'right'),
                ('text', 'right', 'right', ['ClipboardNotKept'], 'FALSE NOTICE'),
                ('text', 'right', 'THE DICTATION', ['ClipboardNotKept'], 'right'),
                ('text', 'nothing', 'THE DICTATION', ['PasteNotRead'], 'right'),
                ('text', 'nothing', 'right', [], 'SILENT LOSS'),
                ('deaf', 'nothing', 'THE DICTATION', ['PasteNotRead'], 'right'),
                ('deaf', 'nothing', 'right', [], 'SILENT LOSS'),
                ('text', 'other characters', 'right', [], 'right'),
                ('text', 'other: BAD', 'right', [], 'SILENT LOSS'),
                ('text', 'right', 'nothing', [], 'SILENT LOSS'),
                ('text', 'right', 'changed before the dictation', [], 'right'),
                ('empty', 'right', 'an older text', [], 'right'),
                ('empty', 'right', 'THE DICTATION', [], 'SILENT LOSS'),
                ('newer', 'newer', 'newer', [], 'right'),
                ('text', 'newer', 'newer', [], 'SILENT LOSS')):
            with self.subTest(cell=cell, pasted=pasted, back=back, notices=notices):
                self.assertEqual(self.probe.judge_notice(cell, pasted, back, notices), expected)

    def test_what_a_copy_has_to_come_back_as(self):
        self.assertEqual(self.probe.offer_of('text', 'old-text1.'), 'old-text1. 使用者的內容')
        self.assertIsNone(self.probe.offer_of('refuses', 'old'), 'nobody gets anything from such an owner')
        self.assertIs(self.probe.offer_of('too-large', 'old'), LOST)
        self.assertIn('x-kde-passwordManagerHint', self.probe.offer_of('secret', 'old'))
        self.assertEqual(list(self.probe.offer_of('picture', 'old')), ['image/png'])


class TheNamesOfTheManagers(unittest.TestCase):
    def verdict(self, name):
        """The program in front (process 1) does not read; `name` (process 2) does, after the key."""
        api = mock.Mock()
        api.name_of = lambda process: {1: 'front', 2: name}[process]
        api.processes_of = lambda _window: {1}
        api.program_of = api.parent_of = lambda _process: None
        clipboard = x11_loan.Clipboard()
        clipboard._x = api
        loan = clipboard._loan = x11_loan.Loan(clipboard, 'dictated', None, '')
        clipboard._key_is_next(None, loan, 77)
        loan.asked(2, True)
        return loan.verdict()

    def test_one_that_asks_now_and_then_is_not_the_paste(self):
        # autocutsel: 5 of 10 pastes that nobody took were called read, and the user heard nothing
        for name in ('autocutsel', 'x11vnc', 'clipit.real', 'xfreerdp3'):
            with self.subTest(name):
                self.assertEqual(self.verdict(name), x11_loan.UNREAD)

    def test_a_stranger_may_be_the_paste(self):         # the control
        self.assertEqual(self.verdict('some-program'), x11_loan.UNSURE)

    def test_no_name_is_that_of_a_program_people_paste_into(self):
        for name in ('gnome-shell', 'cinnamon', 'Xwayland', 'kwin_wayland', 'wrapper-2.0', 'xclip', 'xsel', 'wl-paste',
                     'python3', 'java', 'electron'):
            self.assertNotIn(name, x11_loan.MANAGERS)

    def test_the_new_names_stand_in_the_matrix(self):
        with open(os.path.join(ROOT, 'docs', 'clipboard-programs.md'), encoding='utf-8') as file:
            matrix = file.read().lower()
        for name in ('autocutsel', 'x11vnc', 'krfb', 'kde connect', 'qlipper', 'clipcat', 'krdc', 'gnome connections',
                     'clipit', 'xfreerdp', 'tigervnc'):
            self.assertIn(name, matrix)


if __name__ == '__main__':
    unittest.main()
