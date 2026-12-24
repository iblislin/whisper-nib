# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: x11_clipboard.py, and x11_loan.py for what is more than text, against a real X server of its own
(Xvfb), never the user's display. xclip plays the program that pastes, and its INCR is the check on ours.
A whole paste is in tests/test_x11_loan.py.

Run:  python -m unittest tests.test_x11_clipboard -v      (needs Xvfb and xclip)
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import subprocess
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

import x11_user  # noqa: E402
from whisperwriter import x11_clipboard, x11_loan  # noqa: E402
from whisperwriter.clipboard_types import LOST, worth_keeping  # noqa: E402

LONG_S = 20
PICTURE = os.urandom(1 << 20) * 3       # goes in pieces
COPY = {'text/html': ('text/html', 8, b'<b>x</b>'), 'image/png': ('image/png', 8, PICTURE),
        'UTF8_STRING': ('UTF8_STRING', 8, '字'.encode()),
        'x-numbers': ('INTEGER', 32, b'\x01\0\0\0\xff\xff\xff\x7f')}


def offer(content):
    """Have it on the clipboard as after a paste."""
    return x11_loan.Clipboard().lend('dictated', content).give_back()


class WhichTypes(unittest.TestCase):
    def test_one_picture_is_enough_and_a_drawing_is_another_thing(self):
        self.assertEqual(worth_keeping(['TARGETS', 'image/bmp', 'image/png', 'image/svg+xml', 'text/html']),
                         ['image/png', 'image/svg+xml', 'text/html'])
        self.assertEqual(worth_keeping(['image/tiff', 'image/bmp']), ['image/tiff'])

    def test_what_xsel_lists_is_a_plain_text(self):
        # it holds the old text after a paste of the AppImage
        self.assertEqual(worth_keeping(['TIMESTAMP', 'MULTIPLE', 'TARGETS', 'DELETE', 'INCR', 'TEXT',
                                        'UTF8_STRING', 'STRING']), ['TEXT', 'UTF8_STRING', 'STRING'])

    def test_no_questions_and_no_live_links(self):
        self.assertEqual(worth_keeping(['TIMESTAMP', 'MULTIPLE', 'SAVE_TARGETS', 'text/uri-list',
                                        'application/x-openoffice-link;windows_formatname="Link"']),
                         ['text/uri-list'])


@unittest.skipUnless(sys.platform.startswith('linux'), 'X11 only')
class OnAnXServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for tool in ('Xvfb', 'xclip'):      # a missing one is a failure: skipped, nobody would notice
            assert shutil.which(tool), f'{tool} is not installed'
        read_end, write_end = os.pipe()
        cls.server = subprocess.Popen(['Xvfb', '-displayfd', str(write_end), '-screen', '0', '64x64x24',
                                       '-nolisten', 'tcp', '-noreset'], pass_fds=[write_end], stderr=subprocess.DEVNULL)
        os.close(write_end)
        with open(read_end) as pipe:
            number = pipe.readline().strip()
        cls.addClassCleanup(cls.server.wait)
        cls.addClassCleanup(cls.server.kill)
        assert number, 'Xvfb did not start'
        patch = mock.patch.dict(os.environ, {'DISPLAY': f':{number}', 'XAUTHORITY': os.devnull})
        patch.start()
        cls.addClassCleanup(patch.stop)

    def xclip(self, *arguments, data=None):
        """xclip as the program that pastes (or, with `data`, copies one type)."""
        if data is not None:
            return x11_user.copy(self, data, *arguments[1:])
        return subprocess.run(['xclip', '-selection', 'clipboard', *arguments], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=LONG_S)

    def test_every_type_comes_back_a_large_one_too(self):
        self.assertTrue(offer(COPY))
        listed = self.xclip('-o', '-t', 'TARGETS').stdout.decode().split()
        self.assertEqual(listed, ['TARGETS', 'TIMESTAMP', *COPY])
        self.assertTrue(self.xclip('-o', '-t', 'image/png').stdout == PICTURE, 'sent in pieces')
        self.assertEqual(self.xclip('-o', '-t', 'text/html').stdout, b'<b>x</b>')
        self.assertEqual(self.xclip('-o').stdout.decode(), '字')
        self.assertNotEqual(self.xclip('-o', '-t', 'image/bmp').returncode, 0, 'not offered')
        self.assertTrue(x11_clipboard.read(LONG_S) == COPY, 'and what we read is what was there')

    def test_a_large_one_of_another_program_is_read_whole(self):
        self.xclip('-i', '-t', 'image/png', data=PICTURE)
        content = x11_clipboard.read(LONG_S)
        self.assertEqual(list(content), ['image/png'])
        self.assertTrue(content['image/png'][2] == PICTURE)

    def test_a_plain_text_is_a_str_and_an_empty_clipboard_nothing(self):
        for text in ('text 字', ''):
            self.xclip('-i', data=text.encode())
            self.assertEqual(x11_clipboard.read(LONG_S), text)
        self.assertTrue(offer(None), 'the clipboard is let go')
        self.assertIsNone(x11_clipboard.read(LONG_S))

    def test_the_text_alone(self):
        text = {'UTF8_STRING': ('UTF8_STRING', 8, b'x'), 'x-hint': ('STRING', 8, b'1')}
        for content, found in ((text, 'x'), (COPY, None), (None, None)):
            self.assertTrue(offer(content))
            self.assertEqual(x11_clipboard.read_text(LONG_S), found)

    def test_bytes_that_are_no_text_are_lost(self):
        self.xclip('-i', data=b'\xff\xfe\x00')
        self.assertEqual(x11_clipboard.read(LONG_S), LOST)
        self.assertEqual(x11_clipboard.lost_because, 'it was no readable text')

    def test_an_owner_that_refuses_everything_has_an_empty_content(self):
        for listed in ('UTF8_STRING,STRING', 'image/png,text/html,UTF8_STRING'):
            with self.subTest(listed=listed):
                x11_user.own(self, listed)
                self.assertEqual(x11_clipboard.read(LONG_S), {})
                self.assertIsNone(x11_clipboard.read_text(LONG_S))
        x11_user.own(self, 'image/png,UTF8_STRING', {'UTF8_STRING': b'x'})
        self.assertEqual(x11_clipboard.read(LONG_S), {'UTF8_STRING': ('UTF8_STRING', 8, b'x')})

    def test_one_that_lists_nothing_is_not_known_to_give_nothing(self):
        for listed in ('', '-'):
            with self.subTest(listed=listed):
                x11_user.own(self, listed)
                self.assertIsNone(x11_clipboard.read(LONG_S))

    def test_too_large_is_lost(self):
        for most, lost in ((len(PICTURE), False), (len(PICTURE) - 1, True), (1000, True)):
            # each time anew: xclip ends when a receiver goes away in the middle
            self.xclip('-i', '-t', 'image/png', data=PICTURE)
            with self.subTest(most=most), mock.patch.object(x11_clipboard, 'MAX_BYTES', most):
                self.assertEqual(x11_clipboard.read(LONG_S) == LOST, lost)

    def test_an_owner_that_does_not_answer_costs_only_the_time_given(self):
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        real = x11_loan.X11.answer

        def silent(owner, request):
            if request.target != owner._targets:
                go_on.wait(LONG_S)
            real(owner, request)
        with mock.patch.object(x11_loan.X11, 'answer', silent):
            offer(COPY)
            began = time.monotonic()
            self.assertEqual(x11_clipboard.read(0.2), LOST)
            self.assertGreaterEqual(time.monotonic() - began, 0.2)


class WithoutADisplay(unittest.TestCase):
    def test_it_is_nothing(self):
        with mock.patch.dict(os.environ, {'DISPLAY': ':94321'}):
            self.assertIsNone(x11_clipboard.read(1))
            with self.assertRaises(x11_loan.Busy):
                offer(COPY)


if __name__ == '__main__':
    unittest.main()
