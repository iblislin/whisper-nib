# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#197: on Windows the typing worker never waits for the clipboard without a limit.

The paste reads the user's clipboard, sets the text, presses Ctrl+V and puts the clipboard back,
all through pyperclip's Win32 calls. EmptyClipboard and GetClipboardData send messages to the
clipboard's owner and wait for them: when the owner is this program's own GUI thread (Qt keeps
what it copies with delayed rendering) and that thread is waiting for something else, the call
never returns. In the reported hang the typing worker sat in `pyperclip.copy` of the restore.

So each clipboard call of WindowsRoute runs on a helper thread and the worker waits at most
CLIPBOARD_CALL_TIMEOUT_S for it: a read that does not answer puts nothing back, a restore that does
not answer leaves the pasted text, and setting the text that does not answer fails the paste.
On the GUI thread the call runs where it is (the GUI thread answers its own messages).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_windows_clipboard_bounded
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import input_simulation  # noqa: E402

LIMIT_S = 0.2           # the patched CLIPBOARD_CALL_TIMEOUT_S
RETURNS_WITHIN_S = 10   # a call that waits forever never gets here; a stalled one may take longer


class Case(unittest.TestCase):
    limit_s = LIMIT_S

    def setUp(self):
        patcher = mock.patch.object(input_simulation, 'CLIPBOARD_CALL_TIMEOUT_S', self.limit_s,
                                    create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.printed = []
        printer = mock.patch.object(input_simulation.ConfigManager, 'console_print',
                                    self.printed.append)
        printer.start()
        self.addCleanup(printer.stop)
        self.route = input_simulation.WindowsRoute()
        self.release = threading.Event()        # lets a hung clipboard call return
        self.addCleanup(self._release_hung_calls)
        self.copies = []                        # (text, thread name) of every copy that ran

    def _release_hung_calls(self):
        self.release.set()
        for thread in threading.enumerate():
            if thread.name.startswith('clipboard'):
                thread.join(5)

    def hang(self, *args):
        self.copies.append((args, threading.current_thread().name))
        self.release.wait(30)
        return 'late'

    def quick(self, *args):
        self.copies.append((args, threading.current_thread().name))
        return 'answer'

    def on_typing_thread(self, fn, *args):
        """Run `fn(*args)` on a worker named like the typing worker; (returned, raised, done)."""
        box = {}

        def run():
            try:
                box['value'] = fn(*args)
            except BaseException as error:      # noqa: BLE001 -- handed back to the test
                box['error'] = error

        worker = threading.Thread(target=run, name='typing', daemon=True)
        worker.start()
        worker.join(RETURNS_WITHIN_S)
        self.addCleanup(worker.join, 5)
        return box.get('value'), box.get('error'), not worker.is_alive()


class AClipboardThatDoesNotAnswer(Case):
    def test_the_restore_gives_up_and_leaves_the_pasted_text(self):
        with mock.patch.object(input_simulation.pyperclip, 'copy', self.hang):
            _value, error, done = self.on_typing_thread(self.route.restore, 'saved')
        self.assertTrue(done, 'the restore waited for the clipboard without a limit')
        self.assertIsNone(error)
        self.assertTrue(any('clipboard' in line for line in self.printed), self.printed)

    def test_the_read_gives_up_and_nothing_is_put_back(self):
        with mock.patch.object(input_simulation, 'read_clipboard_for_restore', self.hang):
            value, error, done = self.on_typing_thread(self.route.read_selections)
        self.assertTrue(done, 'the read waited for the clipboard without a limit')
        self.assertEqual((value, error), (None, None))

    def test_setting_the_text_fails_the_paste(self):
        with mock.patch.object(input_simulation.pyperclip, 'copy', self.hang):
            _value, error, done = self.on_typing_thread(self.route.set_selections, 'text')
        self.assertTrue(done, 'setting the text waited for the clipboard without a limit')
        self.assertIsInstance(error, input_simulation.ClipboardBusy)

    def test_a_call_while_one_still_hangs_gives_up_and_runs_nothing(self):
        with mock.patch.object(input_simulation.pyperclip, 'copy', self.hang):
            self.on_typing_thread(self.route.restore, 'first')
            _value, error, done = self.on_typing_thread(self.route.set_selections, 'second')
        self.assertTrue(done)
        self.assertIsInstance(error, input_simulation.ClipboardBusy)
        self.assertEqual([args for args, _thread in self.copies], [('first',)])

    def test_the_clipboard_is_usable_again_once_the_hung_call_returns(self):
        with mock.patch.object(input_simulation.pyperclip, 'copy', self.hang):
            self.on_typing_thread(self.route.restore, 'first')
        self._release_hung_calls()
        # a long limit for the call that answers: a stalled process must not make it a timeout
        with mock.patch.object(input_simulation.pyperclip, 'copy', self.quick), \
                mock.patch.object(input_simulation, 'CLIPBOARD_CALL_TIMEOUT_S', RETURNS_WITHIN_S / 2):
            _value, error, done = self.on_typing_thread(self.route.set_selections, 'second')
        self.assertEqual((error, done), (None, True))
        self.assertEqual([args for args, _thread in self.copies], [('first',), ('second',)])


class AClipboardThatAnswers(Case):
    """The positive control: the same calls with a clipboard that answers at once. The limit is
    long here: nothing hangs, and a stalled process must not turn an answer into a timeout."""
    limit_s = RETURNS_WITHIN_S / 2

    def test_off_the_gui_thread_the_call_runs_on_a_helper_and_its_answer_comes_back(self):
        with mock.patch.object(input_simulation, 'read_clipboard_for_restore', self.quick):
            value, error, done = self.on_typing_thread(self.route.read_selections)
        self.assertEqual((value, error, done), ('answer', None, True))
        (_args, thread), = self.copies
        self.assertTrue(thread.startswith('clipboard'), thread)

    def test_an_error_of_the_call_reaches_the_caller(self):
        def fails(*_args):
            raise input_simulation.pyperclip.PyperclipException('OpenClipboard failed')
        with mock.patch.object(input_simulation.pyperclip, 'copy', fails):
            _value, error, _done = self.on_typing_thread(self.route.set_selections, 'text')
        self.assertIsInstance(error, input_simulation.pyperclip.PyperclipException)
        self.assertNotIsInstance(error, input_simulation.ClipboardBusy)

    def test_on_the_gui_thread_the_call_runs_where_it_is(self):
        # this test runs on the main thread, the GUI thread of the program
        with mock.patch.object(input_simulation.pyperclip, 'copy', self.quick):
            self.route.restore('saved')
        self.assertEqual(self.copies, [(('saved',), threading.main_thread().name)])


if __name__ == '__main__':
    unittest.main()
