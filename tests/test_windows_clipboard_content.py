# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#257: what the user had on the Windows clipboard comes back whole after a paste, or not at all and with a
word about it. A fake Windows (fake_windows_clipboard.py) holds the formats real programs offer.

Run:  python -m unittest tests.test_windows_clipboard_content -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import ERROR_CLIPBOARD_NOT_OPEN, WORD, FakeWindows  # noqa: E402
from test_windows_clipboard_bounded import RETURNS_WITHIN_S  # noqa: E402
from test_windows_clipboard_bounded import Case as RouteCase  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import error_log, simulate, win_clipboard, win_clipboard_formats  # noqa: E402
from whispernib.input_simulation import ClipboardBusy, ClipboardNotKept  # noqa: E402
from whispernib.win_clipboard import Clipboard, encode  # noqa: E402
from whispernib.win_clipboard_formats import Content, TooLarge  # noqa: E402

TEXT, BITMAP, METAFILEPICT, OEMTEXT, DIB, PALETTE, UNICODE, ENHMETAFILE, HDROP, LOCALE, DIBV5 = (
    1, 2, 3, 7, 8, 9, 13, 14, 15, 16, 17)
HTML, RTF, PNG, SHELL_IDS, EFFECT, LINK, EMBED, CONTENTS, DESCRIPTOR, EXCLUDE = range(0xC100, 0xC10A)
NAMES = {HTML: 'HTML Format', RTF: 'Rich Text Format', PNG: 'PNG', SHELL_IDS: 'Shell IDList Array',
         EFFECT: 'Preferred DropEffect', LINK: 'Link Source Descriptor', EMBED: 'Embed Source',
         CONTENTS: 'FileContents', DESCRIPTOR: 'FileGroupDescriptorW',
         EXCLUDE: 'ExcludeClipboardContentFromMonitorProcessing'}
# What programs put there, in their order, with what Windows adds; and what must come back.
COPIES = {
    'formatted text (Word)': (
        [EMBED, RTF, HTML, UNICODE, ENHMETAFILE, METAFILEPICT, LINK, LOCALE, TEXT, OEMTEXT],
        [RTF, HTML, UNICODE, ENHMETAFILE, LOCALE]),
    'cells (a spreadsheet)': (
        [ENHMETAFILE, METAFILEPICT, BITMAP, RTF, HTML, UNICODE, TEXT, DIB, DIBV5],
        [ENHMETAFILE, RTF, HTML, UNICODE, DIB]),
    'a picture (a browser)': ([HTML, PNG, DIBV5, BITMAP, DIB, PALETTE], [HTML, PNG, DIBV5]),
    'a screenshot': ([DIB, BITMAP, DIBV5], [DIB, DIBV5]),
    'files (Explorer)': ([SHELL_IDS, HDROP, EFFECT, CONTENTS, DESCRIPTOR],
                         [SHELL_IDS, HDROP, EFFECT, DESCRIPTOR]),
    'plain text': ([UNICODE, LOCALE, TEXT, OEMTEXT], [UNICODE, LOCALE]),
    'nothing': ([], []),
}


def data(number):
    return encode(f'data {number}')


class Case(unittest.TestCase):
    def setUp(self):
        self.windows = FakeWindows()
        self.clipboard = Clipboard(self.windows)
        self.addCleanup(self.windows.end, self.clipboard)

    def copy(self, numbers, **other):
        self.windows.copy_all({number: other.get('make', data)(number) for number in numbers},
                              {number: NAMES[number] for number in numbers if number in NAMES})
        self.windows.reads.clear()

    def pasted(self):
        """The Loan of a paste that Word has read."""
        loan = self.clipboard.lend('NEW')
        loan.key_is_next(WORD)
        self.assertEqual(self.windows.paste(WORD), 'NEW')
        return loan


class EverythingComesBack(Case):
    def test_each_kind_of_copy_in_its_order(self):
        for name, (there, back) in COPIES.items():
            with self.subTest(name):
                self.copy(there)
                self.assertTrue(self.pasted().give_back())
                self.assertEqual(list(self.windows.formats.items()), [(n, data(n)) for n in back])
                self.assertEqual(self.windows.reads, back, 'nothing else was asked of its owner')

    def test_a_format_its_owner_does_not_give_is_no_loss(self):
        self.copy([RTF, UNICODE], make=lambda n: None if n == RTF else data(n))
        self.assertTrue(self.pasted().give_back())
        self.assertEqual(self.windows.formats, {UNICODE: data(UNICODE)})

    def test_a_password_stays_out_of_the_clipboard_history(self):
        # the mark has no data; without it Windows would put the password into its history
        self.copy([UNICODE, EXCLUDE], make=lambda n: None if n == EXCLUDE else data(n))
        self.pasted().give_back()
        self.assertEqual(self.windows.formats, {UNICODE: data(UNICODE), EXCLUDE: b''})


class AllOrNothing(Case):
    def gone(self, loan):
        self.assertTrue(loan.lost)
        self.assertFalse(loan.give_back())
        self.assertEqual(self.windows.formats, {UNICODE: encode('NEW')}, 'the dictated text stays')

    def test_too_large(self):
        with mock.patch.object(win_clipboard_formats, 'MAX_BYTES', 32):
            self.copy([UNICODE, DIB], make=lambda n: b'.' * 16)
            self.assertTrue(self.pasted().give_back(), 'control: both fit exactly')
            self.copy([UNICODE, DIB], make=lambda n: b'.' * 18)
            self.gone(self.pasted())

    def test_what_only_its_own_program_can_use(self):
        for name, there in (('a private format', [UNICODE, 0x201]), ('a GDI object', [UNICODE, 0x300]),
                            ('an attachment, no file', [DESCRIPTOR, CONTENTS])):
            with self.subTest(name):
                self.copy(there)
                self.gone(self.pasted())
                self.assertEqual(self.windows.reads, [])

    def test_too_slow(self):
        def slow():
            time.sleep(0.02)
            return b'xx'
        with mock.patch.object(win_clipboard, 'READ_S', 0.01):
            self.windows.copy_all({RTF: slow, HTML: slow, UNICODE: slow}, NAMES)
            self.gone(self.pasted())

    def test_windows_does_not_take_one_of_them_back(self):
        self.copy([RTF, UNICODE])
        loan = self.pasted()
        self.windows.refused = {RTF}
        self.assertFalse(loan.give_back())
        self.assertTrue(loan.lost)
        self.assertEqual(self.windows.formats, {UNICODE: encode('NEW')})

    def test_the_next_paste_has_nothing_to_miss(self):
        self.copy([UNICODE, 0x201])
        self.pasted().give_back()
        loan = self.pasted()
        self.assertFalse(loan.lost)
        self.assertTrue(loan.give_back())
        self.assertEqual(self.windows.text(), 'NEW')


class WhileTheUserSpeaks(Case):
    def test_the_paste_has_nothing_left_to_read(self):
        self.copy([RTF, HTML, UNICODE])
        self.clipboard.read_ahead()
        assert_within(self, lambda: len(self.windows.reads) == 3, 'all formats to be read ahead')
        self.windows.reads.clear()
        loan = self.pasted()
        self.assertEqual(self.windows.reads, [])
        self.assertTrue(loan.give_back())
        self.assertEqual(list(self.windows.formats), [RTF, HTML, UNICODE])

    def test_the_paste_goes_on_where_it_stopped(self):
        entered, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def slow():
            entered.set()
            go_on.wait(RETURNS_WITHIN_S)
            return b'rtf'
        self.windows.copy_all({RTF: slow, UNICODE: data(UNICODE)}, NAMES)
        self.clipboard.read_ahead()
        self.assertTrue(entered.wait(RETURNS_WITHIN_S))
        threading.Timer(0.05, go_on.set).start()
        self.assertTrue(self.pasted().give_back())
        self.assertEqual(self.windows.formats, {RTF: b'rtf', UNICODE: data(UNICODE)})
        self.assertEqual(self.windows.reads, [RTF, UNICODE], 'each once')

    def test_what_is_copied_after_that_is_what_comes_back(self):
        self.copy([RTF, UNICODE])
        self.clipboard.read_ahead()
        assert_within(self, lambda: len(self.windows.reads) == 2, 'both formats to be read ahead')
        self.windows.copy('newer')
        self.assertTrue(self.pasted().give_back())
        self.assertEqual(self.windows.text(), 'newer')
        self.assertEqual(list(self.windows.formats), [UNICODE])

    def test_others_can_use_the_clipboard_between_two_formats(self):
        opened = []
        real = self.windows.open

        def open_(window):
            opened.append(len(self.windows.reads))
            return real(window)
        self.copy([RTF, HTML, UNICODE])
        with mock.patch.object(self.windows, 'open', open_):
            self.clipboard.read_ahead()
            assert_within(self, lambda: len(self.windows.reads) == 3, 'all formats to be read ahead')
        self.assertEqual(opened, [0, 1, 2])

    def test_nothing_stays_in_memory_without_a_paste(self):
        for name, end in (('the take is over', self.clipboard.forget),
                          ('something else was copied', lambda: self.windows.copy('newer'))):
            with self.subTest(name):
                self.copy([RTF, UNICODE])
                self.clipboard.read_ahead()
                assert_within(self, lambda: len(self.windows.reads) == 2, 'both formats to be read')
                self.assertIsNotNone(self.clipboard._ahead)
                end()
                assert_within(self, lambda: self.clipboard._ahead is None, 'it to be forgotten')

    def test_a_clipboard_in_use_is_left_alone(self):
        self.copy([UNICODE])
        self.windows.opened = WORD
        self.clipboard.read_ahead()
        self.clipboard.forget()             # (a second job: the first is over when it has run)
        done = threading.Event()
        self.clipboard._tell(lambda given_up: done.set())
        self.assertTrue(done.wait(RETURNS_WITHIN_S))
        self.assertEqual((self.windows.reads, self.windows.opened), ([], WORD))


class AnOwnerThatHangs(RouteCase):
    """It never hands over its picture: that costs the picture, not the dictation."""

    def setUp(self):
        super().setUp()
        self.reported, self.go_on = [], threading.Event()
        self.addCleanup(self.go_on.set)
        patch = mock.patch.object(error_log, 'report', lambda error, stage: self.reported.append(type(error)))
        patch.start()
        self.addCleanup(patch.stop)

    def picture(self, **how):
        self.windows.copy_all({DIB: self.windows.slow(b'picture', self.go_on, **how), UNICODE: encode('OLD')})

    def pasted_all_the_same(self):
        result, error = self.type()
        self.assertIsNone(error)
        self.assertTrue(result.pasted)
        self.assertEqual((self.pasted, self.reported), (['NEW'], [ClipboardNotKept]))
        self.assertFalse(self.go_on.is_set(), 'it still hangs')

    def test_the_paste_goes_out(self):
        self.picture()
        self.pasted_all_the_same()
        self.assertEqual(self.windows.text(), 'NEW')
        self.assertIsNone(self.clipboard._late, 'its value may hold what the user had')

    def test_also_when_it_hangs_since_the_recording_began(self):
        self.picture()
        self.sim._route.recording_started()
        assert_within(self, lambda: self.clipboard._waits, 'the reading to wait for the owner')
        self.pasted_all_the_same()

    def test_what_comes_late_changes_nothing(self):
        self.picture()
        self.pasted_all_the_same()
        self.windows.copy('newer')
        self.go_on.set()
        self.assertEqual(self.clipboard._ask(lambda given_up: 'answers'), 'answers')
        self.assertEqual(self.windows.text(), 'newer')
        self.assertIsNone(self.windows.opened)
        self.pasted.clear()
        self.assertIsNone(self.type('the next')[1])
        self.assertEqual((self.pasted, self.windows.text()), (['the next'], 'newer'))

    def test_a_slow_owner_is_given_the_time(self):
        with mock.patch.object(win_clipboard, 'READ_S', RETURNS_WITHIN_S), \
                mock.patch.object(win_clipboard, 'ANSWER_S', RETURNS_WITHIN_S):
            self.picture()
            threading.Timer(0.2, self.go_on.set).start()
            self.assertIsNone(self.type()[1])
        self.assertEqual(self.windows.formats, {DIB: b'picture', UNICODE: encode('OLD')})
        self.assertEqual(self.reported, [])

    def test_one_that_answers_nothing_at_all_costs_the_paste(self):
        # impossible: Windows asks the owner before anybody else can have the clipboard (#197)
        self.picture(busy=True)
        with mock.patch.object(win_clipboard, 'LEND_S', 1.0):
            _result, error = self.type()
        self.assertIsInstance(error, ClipboardBusy)
        self.sim.keyboard.press.assert_not_called()
        self.go_on.set()
        assert_within(self, lambda: self.windows.text() == 'NEW', 'the text to be left there at least')
        assert_within(self, lambda: self.windows.opened is None, 'the clipboard to be closed')


class AnOwnerThatIsSlowWhileTheUserSpeaks(RouteCase):
    """Reading ahead has the clipboard open while the owner makes a format, and then nobody else can paste.
    `make`: the owner of the picture; it is done when `go_on` is set."""

    def setUp(self):
        super().setUp()
        self.go_on, self.asked = threading.Event(), []
        self.addCleanup(self.go_on.set)
        self.reported = []
        patch = mock.patch.object(error_log, 'report', lambda error, stage: self.reported.append(type(error)))
        patch.start()
        self.addCleanup(patch.stop)

    def limit(self, seconds):
        """How long a paste may wait for a format."""
        patch = mock.patch.object(win_clipboard, 'READ_S', seconds)
        patch.start()
        self.addCleanup(patch.stop)

    def recording(self):
        """The user has copied something slow, and a recording has begun."""
        make = self.windows.slow(b'picture', self.go_on)

        def asked():
            self.asked.append(DIB)
            return make()
        self.windows.copy_all({RTF: b'rtf', DIB: asked, UNICODE: encode('OLD')}, NAMES)
        self.sim.remember_target_window()
        assert_within(self, lambda: self.asked, 'the owner to be asked for the picture')

    def others_can_paste(self):
        assert_within(self, lambda: self.windows.opened is None, 'the clipboard to be closed')
        self.assertFalse(self.go_on.is_set(), 'the owner still works')

    def test_a_cancelled_take_lets_go_of_the_clipboard_at_once(self):
        self.limit(RETURNS_WITHIN_S * 100)
        self.recording()
        self.assertIsNotNone(self.windows.opened, 'control: it is open for the reading')
        self.sim.take_over(self.sim.takes)
        self.others_can_paste()
        assert_within(self, lambda: self.clipboard._ahead is None, 'what was read to be forgotten')

    def test_and_is_not_read_to_the_end_afterwards(self):
        self.limit(RETURNS_WITHIN_S * 100)
        self.recording()
        self.sim.take_over(self.sim.takes)
        self.others_can_paste()
        self.go_on.set()
        self.assertEqual(self.clipboard._ask(lambda given_up: 'answers'), 'answers')
        self.clipboard._ask(lambda given_up: None)      # (behind anything the late answer has asked for)
        self.assertEqual((self.asked, self.clipboard._ahead, self.windows.text()), ([DIB], None, 'OLD'))

    def test_nor_begun_when_the_thread_comes_to_it_only_then(self):
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        self.clipboard._tell(lambda given_up: go_on.wait(RETURNS_WITHIN_S))
        self.sim.remember_target_window()
        self.sim.take_over(self.sim.takes)
        go_on.set()
        self.clipboard._ask(lambda given_up: None)
        self.assertEqual(self.windows.reads, [])

    def test_the_next_one_who_pastes_gets_what_the_cancelled_take_was_waiting_for(self):
        # Windows refuses the answer that comes after we have let go, and the owner is asked again
        answers = []

        def text():
            answers.append(1)
            return make()
        make = self.windows.slow(encode('OLD'), self.go_on)
        self.windows.copy_all({UNICODE: text})
        self.sim.remember_target_window()
        assert_within(self, lambda: answers, 'the owner to be asked')
        self.sim.take_over(self.sim.takes)
        self.others_can_paste()
        self.go_on.set()
        assert_within(self, lambda: self.windows.errors, 'the late answer')
        self.assertEqual((self.windows.errors, self.windows.formats),
                         ([ERROR_CLIPBOARD_NOT_OPEN], {UNICODE: text}), 'refused, and still promised')
        self.assertEqual((self.windows.paste(WORD), len(answers)), ('OLD', 2))

    def test_a_take_that_goes_on_waits_as_long_as_the_owner_needs(self):
        # to give up the wait is to give up the content; a limit of READ_S here lost the user's picture
        self.limit(0.05)
        self.recording()
        time.sleep(0.3)         # (control: test_also_when_it_hangs..., where a paste ends this wait)
        self.assertIsNotNone(self.windows.opened)
        self.go_on.set()
        assert_within(self, lambda: UNICODE in self.windows.reads, 'the reading to go on')
        self.comes_back(asked=1)
        self.assertEqual(self.windows.errors, [])

    def comes_back(self, asked):
        self.assertIsNone(self.type()[1])
        self.assertEqual(list(self.windows.formats.items()),
                         [(RTF, b'rtf'), (DIB, b'picture'), (UNICODE, encode('OLD'))])
        self.assertEqual((self.pasted, self.reported, len(self.asked)), (['NEW'], [], asked))

    def test_a_new_take_right_after_a_cancelled_one_asks_again(self):
        # while the owner still works for the first one, whose answer is refused
        self.recording()
        self.sim.take_over(self.sim.takes)
        self.others_can_paste()
        self.sim.remember_target_window()
        self.go_on.set()
        assert_within(self, lambda: UNICODE in self.windows.reads, 'the new take to read it all')
        self.comes_back(asked=2)
        self.assertEqual(self.windows.errors, [ERROR_CLIPBOARD_NOT_OPEN])

    def test_the_end_of_one_take_does_not_stop_what_a_paste_reads(self):
        self.limit(RETURNS_WITHIN_S)
        with mock.patch.object(win_clipboard, 'ANSWER_S', RETURNS_WITHIN_S):
            self.windows.copy_all({DIB: self.windows.slow(b'picture', self.go_on), UNICODE: encode('OLD')})
            worker = threading.Thread(target=self.type)
            worker.start()
            assert_within(self, lambda: self.clipboard._waits, 'the paste to wait for the owner')
            answered = win_clipboard._Answer()          # nor does a caller who has just got its answer
            answered.finish()
            self.clipboard._late = answered
            self.clipboard.forget()
            handled = threading.Event()
            self.windows.send(handled.set)
            self.assertTrue(handled.wait(RETURNS_WITHIN_S))
            self.assertTrue(self.clipboard._waits, 'it goes on waiting')
            self.go_on.set()
            worker.join()
        self.assertEqual((list(self.windows.formats), self.reported), ([DIB, UNICODE], []))

    def test_two_owners_that_hang_one_inside_the_other(self):
        # the jobs of the first one's wait go on when the second one's is over, and are not interrupted
        self.limit(0.05)
        self.recording()
        self.sim.take_over(self.sim.takes)
        self.others_can_paste()
        second, seen = threading.Event(), []
        self.addCleanup(second.set)
        self.windows.copy_all({DIB: self.windows.slow(b'another', second)})
        self.assertIsNone(self.type()[1])
        self.assertEqual((self.pasted, self.reported, self.clipboard._stuck), (['NEW'], [ClipboardNotKept], 2))
        # The paste interrupts again and again. One that is still on its way would do the job below at once, while the
        # second owner hangs: right for the program, and not what is asked here (red on GitHub, 2026-12-30).
        assert_within(self, lambda: not self.windows.sent, 'the last interrupt to arrive')
        over = threading.Event()
        self.windows.send(over.set)
        assert_within(self, over.is_set, 'the last interrupt to be over')
        self.clipboard._tell(lambda given_up: seen.append((self.clipboard._stuck, self.clipboard._inside)))
        second.set()
        assert_within(self, lambda: seen, 'the job behind the second owner')
        self.assertEqual(seen, [(1, True)])
        self.go_on.set()
        self.clipboard._ask(lambda given_up: None)
        assert_within(self, lambda: (self.clipboard._stuck, self.clipboard._inside) == (0, False), 'both to be over')

    def test_only_the_input_method_that_lends_the_clipboard_reads_ahead(self):
        for method, reads in (('pynput', []), ('clipboard', [UNICODE])):
            with self.subTest(method):
                self.sim.input_method = method
                self.windows.copy('OLD')
                self.windows.reads.clear()
                self.sim.remember_target_window()
                self.clipboard._ask(lambda given_up: None)      # behind the reading
                self.assertEqual(self.windows.reads, reads)


class TheWholePaste(RouteCase):
    def setUp(self):
        super().setUp()
        self.reported = []
        patch = mock.patch.object(error_log, 'report', lambda error, stage: self.reported.append((error, stage)))
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_says_nothing_when_all_is_back(self):
        self.windows.copy_all({HDROP: b'files', EFFECT: b'copy'}, NAMES)
        self.assertIsNone(self.type()[1])
        self.assertEqual(self.windows.formats, {HDROP: b'files', EFFECT: b'copy'})
        self.assertEqual(self.reported, [])

    def test_it_says_so_when_something_was_lost(self):
        self.windows.copy_all({UNICODE: encode('secret'), 0x201: b'secret'})
        result, error = self.type()
        self.assertEqual((result.pasted, error), (True, None), 'the paste itself is good')
        self.assertTrue(self.sim.last_paste.armed)
        self.assertEqual([(type(e), stage) for e, stage in self.reported], [(ClipboardNotKept, 'paste')])
        self.assertNotIn('secret', repr(self.reported))
        self.assertEqual(error_log.classify(self.reported[0][0], 'paste'), ('paste', 'clipboard-not-kept'))
        self.assertEqual((self.pasted, self.windows.text()), (['NEW'], 'NEW'))

    def test_the_recording_reads_ahead_and_the_end_of_the_take_forgets(self):
        self.windows.copy_all({HDROP: b'files'})
        self.sim._route.recording_started()
        assert_within(self, lambda: self.windows.reads == [HDROP], 'the files to be read')
        self.sim._route.paste_over()        # cancelled
        assert_within(self, lambda: self.clipboard._ahead is None, 'them to be forgotten')

    def test_the_dev_switch_shows_the_message(self):
        simulate.arm('clipboard-not-kept')
        self.addCleanup(simulate.disarm)
        self.assertIsNone(self.type()[1])
        self.assertEqual([type(e) for e, _stage in self.reported], [ClipboardNotKept])
        self.assertEqual(self.windows.text(), 'OLD')


class TheRecordingLabel(unittest.TestCase):
    def test_it_does_not_say_that_the_paste_failed(self):
        from whispernib import main
        for code, says in (('paste', True), ('clipboard-not-kept', False)):
            with self.subTest(code):
                app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
                main.QObject.__init__(app)
                app.error_toaster, app.rec_indicator = mock.Mock(), mock.Mock()
                app.show_error({'code': code, 'category': 'paste', 'stage': 'paste'})
                app.error_toaster.notify.assert_called_once()
                self.assertEqual(app.rec_indicator.updateStatus.called, says)


class NothingLeaksOut(unittest.TestCase):
    def test_the_content_does_not_show_itself(self):
        content = Content(1, [(UNICODE, '')])
        content.read_next(lambda number, most: b'secret')
        self.assertEqual(content.formats, {UNICODE: b'secret'}, 'control')
        self.assertNotIn('secret', repr(content) + str(content))

    def test_too_large_forgets_what_was_read(self):
        def read(number, most):
            if number == DIB:
                raise TooLarge
            return b'secret'
        content = Content(1, [(UNICODE, ''), (DIB, ''), (HDROP, '')])
        content.read_next(read)
        content.read_next(read)
        self.assertEqual((content.lost, content.formats, content.todo), (True, {}, []))


if __name__ == '__main__':
    unittest.main()
