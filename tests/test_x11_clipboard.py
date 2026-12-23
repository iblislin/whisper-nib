# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: x11_clipboard.py against a real X server of its own (Xvfb), never the user's display. xclip plays
the program that pastes, and its INCR is the check on ours.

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

from wait_support import assert_within  # noqa: E402
from whisperwriter import clipboard_types, input_simulation, x11_clipboard  # noqa: E402
from whisperwriter.clipboard_types import LOST, worth_keeping  # noqa: E402

LONG_S = 20
PICTURE = os.urandom(1 << 20) * 3       # goes in pieces
COPY = {'text/html': ('text/html', 8, b'<b>x</b>'), 'image/png': ('image/png', 8, PICTURE),
        'UTF8_STRING': ('UTF8_STRING', 8, '字'.encode()),
        'x-numbers': ('INTEGER', 32, b'\x01\0\0\0\xff\xff\xff\x7f')}


class WhichTypes(unittest.TestCase):
    def test_one_picture_is_enough_and_a_drawing_is_another_thing(self):
        self.assertEqual(worth_keeping(['TARGETS', 'image/bmp', 'image/png', 'image/svg+xml', 'text/html']),
                         ['image/png', 'image/svg+xml', 'text/html'])
        self.assertEqual(worth_keeping(['image/tiff', 'image/bmp']), ['image/tiff'])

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
        out = {'stdout': subprocess.PIPE} if data is None else {'stdout': subprocess.DEVNULL}
        return subprocess.run(['xclip', '-selection', 'clipboard', *arguments], input=data,
                              stderr=subprocess.DEVNULL, timeout=LONG_S, **out)

    def test_every_type_comes_back_a_large_one_too(self):
        self.assertTrue(x11_clipboard.offer(COPY))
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

    def test_a_plain_text_and_an_empty_clipboard_are_for_xclip(self):
        self.xclip('-i', data=b'text')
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
        real = x11_clipboard._Owner.answer

        def silent(owner, request):
            if request.target != owner.targets:
                go_on.wait(LONG_S)
            real(owner, request)
        with mock.patch.object(x11_clipboard._Owner, 'answer', silent):
            x11_clipboard.offer(COPY)
            began = time.monotonic()
            self.assertEqual(x11_clipboard.read(0.2), LOST)
            self.assertGreaterEqual(time.monotonic() - began, 0.2)

    def test_the_thread_ends_when_somebody_copies(self):
        def threads():
            return [t for t in threading.enumerate() if t.name == 'x11-clipboard']
        x11_clipboard.offer(COPY)
        self.assertTrue(threads(), 'control')
        self.xclip('-i', data=b'newer')
        assert_within(self, lambda: not threads(), 'the owner thread to end')
        self.assertEqual(self.xclip('-o').stdout, b'newer')

    def test_a_whole_restore(self):
        x11_clipboard.offer(COPY)
        saved = input_simulation.read_clipboard_for_restore()
        self.xclip('-i', data=b'dictated')
        route, reported = input_simulation.X11Route(), []
        route.report = reported.append
        route.restore(saved)
        self.assertTrue(x11_clipboard.read(LONG_S) == COPY)
        self.assertEqual(reported, [])

    def test_what_is_lost_is_said_and_the_text_stays(self):
        self.xclip('-i', '-t', 'image/png', data=PICTURE)
        with mock.patch.object(x11_clipboard, 'MAX_BYTES', 10):
            saved = input_simulation.read_clipboard_for_restore()
        self.xclip('-i', data=b'dictated')
        route, reported = input_simulation.X11Route(), []
        route.report = reported.append
        route.restore(saved)
        self.assertEqual([type(error) for error in reported], [input_simulation.ClipboardNotKept])
        self.assertEqual(self.xclip('-o').stdout, b'dictated')


class WithoutADisplay(unittest.TestCase):
    def test_it_is_nothing(self):
        with mock.patch.dict(os.environ, {'DISPLAY': ':94321'}):
            self.assertIsNone(x11_clipboard.read(1))
            self.assertFalse(x11_clipboard.offer(COPY))


if __name__ == '__main__':
    unittest.main()
