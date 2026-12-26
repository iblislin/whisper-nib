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
import re
import shutil
import signal
import subprocess
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

import x11_user  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402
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


class TheMarkIsNoText(unittest.TestCase):
    """LOST was the string 'lost', so a clipboard that held that word was taken for "could not be kept"."""

    # the shortcut portal has its own LOST, a reason in words; it is no clipboard mark
    OWN_LOST = (os.path.join('wayland', 'shortcut.py'), os.path.join('ui', 'wayland_block.py'))

    def test_the_mark_is_no_string(self):
        self.assertNotIsInstance(LOST, str)
        self.assertIsNot(LOST, 'lost')
        self.assertNotEqual(LOST, 'lost')
        self.assertEqual(repr(LOST), 'LOST')

    def test_the_source_tells_it_by_identity_only(self):
        comparison = re.compile(r'(?:==|!=)\s*LOST\b|\bLOST\s*(?:==|!=)|\bin\s*\([^()]*\bLOST\b')
        top = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src', 'whisperwriter')
        found, identities = [], 0
        for folder, _, files in os.walk(top):
            for name in files:
                path = os.path.join(folder, name)
                if not name.endswith('.py') or path.endswith(self.OWN_LOST):
                    continue
                with open(path, encoding='utf-8') as file:
                    text = file.read()
                found += [f'{os.path.relpath(path, top)}: {hit.group(0)}' for hit in comparison.finditer(text)]
                identities += len(re.findall(r'\bis (?:not )?LOST\b', text))
        self.assertEqual(found, [], 'use `is` / `is not` with LOST, never a comparison by value')
        self.assertGreater(identities, 0, 'the scan reads the source (the control)')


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

    def test_a_refusal_may_mean_not_yet(self):
        for busy in (1, 3, 7):      # requests; a round asks each of the two types
            with self.subTest(busy=busy):
                x11_user.own(self, 'UTF8_STRING,STRING', {'UTF8_STRING': b'x'}, busy=busy)
                self.assertEqual(x11_clipboard.read(LONG_S), 'x')
        x11_user.own(self, 'image/png,UTF8_STRING', {'UTF8_STRING': b'x'}, busy=2)
        self.assertEqual(x11_clipboard.read(LONG_S), {'UTF8_STRING': ('UTF8_STRING', 8, b'x')})

    def read_and_note(self):
        """(what read() says, the types it asked for, how long it slept)"""
        asked, slept, real, sleep = [], [], x11_clipboard._Reader.ask, time.sleep

        def ask(reader, target, *most):
            asked.append(target)
            return real(reader, target, *most)

        def pause(seconds):
            slept.append(seconds)
            sleep(seconds)
        with mock.patch.object(x11_clipboard._Reader, 'ask', ask), \
                mock.patch.object(x11_clipboard, 'time', mock.Mock(monotonic=time.monotonic, sleep=pause)):
            return x11_clipboard.read(LONG_S), asked, slept

    def test_one_that_gives_at_once_is_not_waited_for(self):
        for given in ('UTF8_STRING', 'STRING'):     # the first type, or only the second
            with self.subTest(given=given):
                x11_user.own(self, 'UTF8_STRING,STRING', {given: b'x'})
                found, asked, slept = self.read_and_note()
                self.assertEqual((found, slept, x11_clipboard.asked_again), ('x', [], ''))
                self.assertEqual(asked, ['TARGETS', 'UTF8_STRING', 'STRING'][:2 if given == 'UTF8_STRING' else 3])

    def test_a_text_and_a_picture_that_are_there_a_moment_later(self):
        x11_user.own(self, 'UTF8_STRING', {'UTF8_STRING': b'x'}, away=0.15)
        self.assertEqual(x11_clipboard.read(LONG_S), 'x')
        self.assertRegex(x11_clipboard.asked_again, r'came at asking [2-5], after 0\.\d s')
        rich = {'image/png': PICTURE[:5000], 'text/html': b'<b>x</b>'}
        x11_user.own(self, 'image/png,text/html', rich, away=0.15)
        self.assertEqual({name: each[2] for name, each in x11_clipboard.read(LONG_S).items()}, rich)

    def test_what_was_refused_in_the_asking_in_which_it_became_free_is_asked_again(self):
        rich = {'image/png': b'png', 'text/html': b'html'}
        x11_user.own(self, 'image/png,text/html', rich, busy=3)     # the second asking: only the HTML
        found = x11_clipboard.read(LONG_S)
        self.assertEqual(list(found), ['image/png', 'text/html'])
        x11_user.own(self, 'UTF8_STRING,STRING', {'UTF8_STRING': '字'.encode(), 'STRING': b'?'}, busy=3)
        self.assertEqual(x11_clipboard.read(LONG_S), '字')

    def test_one_that_is_away_too_long_is_taken_for_empty_and_the_log_can_say_so(self):
        x11_user.own(self, 'UTF8_STRING', {'UTF8_STRING': b'x'}, away=2)
        began = time.monotonic()
        self.assertEqual(x11_clipboard.read(LONG_S), {})
        self.assertGreaterEqual(time.monotonic() - began, 0.5)
        self.assertRegex(x11_clipboard.asked_again,
                         r'refused for \d\.\d s in 5 askings, taken for empty')

    def test_another_owner_meanwhile_is_read(self):
        x11_user.own(self, 'UTF8_STRING')

        def copy_first(seconds):
            if x11_clipboard_time.sleep.call_count == 1:
                x11_user.copy(self, 'newer')
        with mock.patch.object(x11_clipboard, 'time',
                               mock.Mock(monotonic=time.monotonic,
                                         sleep=mock.Mock(side_effect=copy_first))) as x11_clipboard_time:
            self.assertEqual(x11_clipboard.read(LONG_S), 'newer')

    def test_an_owner_that_ends_meanwhile_is_not_one_that_gave_nothing(self):
        owner = x11_user.own(self, 'UTF8_STRING')

        def end(seconds):
            owner.kill()
            owner.wait()
        with mock.patch.object(x11_clipboard, 'time', mock.Mock(monotonic=time.monotonic, sleep=end)):
            self.assertIsNone(x11_clipboard.read(LONG_S))
        self.assertEqual(x11_clipboard.asked_again, '')

    def test_one_that_refuses_all_along_is_asked_a_few_times_over_the_pauses(self):
        x11_user.own(self, 'UTF8_STRING')
        asked, real = [], x11_clipboard._Reader.ask

        def ask(reader, target, *most):
            asked.append(target)
            return real(reader, target, *most)
        with mock.patch.object(x11_clipboard._Reader, 'ask', ask):
            began = time.monotonic()
            self.assertEqual(x11_clipboard.read(LONG_S), {})
            took = time.monotonic() - began
        self.assertEqual(asked, ['TARGETS', 'UTF8_STRING'] * (len(x11_clipboard.ASK_AGAIN_AFTER_S) + 1))
        self.assertGreaterEqual(took, sum(x11_clipboard.ASK_AGAIN_AFTER_S))
        self.assertLessEqual(sum(x11_clipboard.ASK_AGAIN_AFTER_S), 0.5)     # what a paste may wait for it

    def test_the_asking_again_stays_within_the_time_of_the_reading(self):
        x11_user.own(self, 'UTF8_STRING')
        with mock.patch.object(x11_clipboard, 'ASK_AGAIN_AFTER_S', (30, 30)):
            began = time.monotonic()
            self.assertEqual(x11_clipboard.read(5), {})      # not LOST: it was refused, not silent
            self.assertLess(time.monotonic() - began, 25)

    def test_one_that_lists_nothing_is_not_known_to_give_nothing(self):
        for listed in ('', '-'):
            with self.subTest(listed=listed):
                x11_user.own(self, listed)
                self.assertIsNone(x11_clipboard.read(LONG_S))

    def test_too_large_is_lost(self):
        for most, lost in ((len(PICTURE), False), (len(PICTURE) - 1, True), (1000, True)):
            self.xclip('-i', '-t', 'image/png', data=PICTURE)
            with self.subTest(most=most):
                with mock.patch.object(x11_clipboard, 'MAX_BYTES', most):
                    self.assertEqual(x11_clipboard.read(LONG_S) == LOST, lost)
                # #386: xclip ended when we went away in the middle, and the copy with it
                self.none_waits()
                self.assertTrue(self.xclip('-o', '-t', 'image/png').stdout == PICTURE, 'it still has it')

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


    def stopped(self, *arguments, data):
        """xclip with `data` on the clipboard; it stands still, as on a busy computer."""
        self.xclip('-i', *arguments, data=data)
        owner = x11_user.owner_of()
        os.kill(owner, signal.SIGSTOP)      # (the cleanup of the copy ends it, stopped or not)
        return owner

    def another_client(self):
        """It gets the numbers of a connection that was closed before."""
        from Xlib import display
        other = display.Display()
        self.addCleanup(other.close)

    def none_waits(self):
        """Every late answer has come. (Before that xclip, which gives a large content in pieces, drops what others ask.)"""
        assert_within(self, lambda: not any(thread.name == 'clipboard-late' for thread in threading.enumerate()),
                      'the windows to be closed', pump=sleep_pump)

    def test_a_late_answer_in_pieces_does_not_end_its_owner(self):
        # #386: a reading that gave up, and one that comes after it
        owner = self.stopped('-t', 'image/png', data=PICTURE)
        with mock.patch.object(x11_clipboard, '_names', lambda _reader: ['image/png']):
            self.assertIs(x11_clipboard.read(0.2), LOST)
        self.another_client()
        os.kill(owner, signal.SIGCONT)
        self.none_waits()
        self.assertTrue(self.xclip('-o', '-t', 'image/png').stdout == PICTURE)
        self.assertEqual(x11_user.owner_of(), owner)

    def test_the_end_of_our_program_does_not_end_the_owner_either(self):
        owner = self.stopped(data=b'x')
        subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); '
                        'from whisperwriter import x11_clipboard; x11_clipboard.read(0.2)',
                        os.path.dirname(os.path.dirname(x11_clipboard.__file__))], check=True, timeout=LONG_S)
        self.another_client()
        os.kill(owner, signal.SIGCONT)
        self.assertEqual((self.xclip('-o').stdout, x11_user.owner_of()), (b'x', owner))

    def test_how_many_windows_wait_for_a_late_answer(self):
        self.none_waits()                   # (of the tests before)
        owner = self.stopped(data=b'x')
        with mock.patch.object(x11_clipboard, 'LATE_S', LONG_S):
            for _ in range(x11_clipboard.MOST_LATE):
                self.assertIs(x11_clipboard.read(0.01), LOST)
            self.assertEqual(len(x11_clipboard._late), x11_clipboard.MOST_LATE)
            began = time.monotonic()
            self.assertIs(x11_clipboard.read(LONG_S), LOST)
            self.assertLess(time.monotonic() - began, LONG_S / 2, 'it is not asked any more')
            self.assertEqual(len(x11_clipboard._late), x11_clipboard.MOST_LATE)
            os.kill(owner, signal.SIGCONT)
            self.none_waits()
        self.assertEqual((x11_clipboard.read(LONG_S), x11_user.owner_of()), ('x', owner))

    def test_an_owner_that_never_answers_is_waited_for_only_so_long(self):
        self.none_waits()
        self.stopped(data=b'x')
        with mock.patch.object(x11_clipboard, 'LATE_S', 1):
            self.assertIs(x11_clipboard.read(0.01), LOST)
            began = time.monotonic()
            self.none_waits()
        self.assertGreater(time.monotonic() - began, 0.5, 'control: it did wait')
        self.assertLess(time.monotonic() - began, x11_clipboard.LATE_S)

    def test_no_window_gets_the_number_of_one_before(self):
        # an answer that comes later still would pass for one to the next question
        numbers = set()
        for _ in range(5):
            reader = x11_clipboard._Reader(1, 'CLIPBOARD')
            numbers.add(reader.window.id)
            reader.close()
        self.assertEqual(len(numbers), 5)


class WithoutADisplay(unittest.TestCase):
    def test_it_is_nothing(self):
        with mock.patch.dict(os.environ, {'DISPLAY': ':94321'}):
            self.assertIsNone(x11_clipboard.read(1))
            with self.assertRaises(x11_loan.Busy):
                offer(COPY)


if __name__ == '__main__':
    unittest.main()
