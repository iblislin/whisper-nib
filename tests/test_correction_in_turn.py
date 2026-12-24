# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows, `input_method: clipboard`: a correction is pasted by the typing worker, in its turn behind the
dictations. Pasted on the GUI thread it waited there for a dictation that was still being pasted, for the
clipboard's owner and for the program that reads the text, and our windows stood still for seconds.

The real main.paste_correction, correction_paste, OrderedWorker and InputSimulator on a fake Windows.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_in_turn
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import MANAGER, WORD  # noqa: E402
from test_windows_clipboard_bounded import RETURNS_WITHIN_S, HeldChord  # noqa: E402
from whisperwriter import error_log, gui_thread, input_simulation, main, win_clipboard  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402
from whisperwriter.ui.correction_panel import Submission  # noqa: E402

Key = input_simulation.Key


class Case(HeldChord):
    """The program with a fake Windows. This thread is the GUI's. `busy`: an owner that keeps the first
    paste waiting until it is set."""

    read_timeout_s = 1.0

    def setUp(self):
        super().setUp()
        self.on_ctrl = lambda: None
        self.front, self.settings = str(WORD), {'add_trailing_space': False, 'exact_replace': False}
        self.gui_jobs, self.reported = [], []
        self.busy = threading.Event()
        self.addCleanup(self.busy.set)
        self.on_v = lambda: self.pasted.append((self.front, self.windows.paste(int(self.front))))
        for target, name, value in (
                (win_clipboard, 'ANSWER_S', RETURNS_WITHIN_S),
                (input_simulation, 'active_window_id', lambda: self.front),
                (input_simulation, 'activate_window', lambda window: setattr(self, 'front', window)),
                (input_simulation, 'window_exists', lambda window: True),
                (input_simulation.InputSimulator, 'waits_for_the_clipboard', lambda sim: True),
                (input_simulation.ConfigManager, 'get_config_value', lambda *keys: self.settings.get(keys[-1], 0)),
                (error_log, 'report', lambda error, stage: self.reported.append((type(error), stage)))):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.typist = OrderedWorker('typing', on_error=lambda error: error_log.report(error, stage='paste'))
        self.addCleanup(self.typist.close)
        self.addCleanup(self.busy.set)
        self.app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(self.app)
        self.app.input_simulator, self.app.typist = self.sim, self.typist
        self.app.correction_popup = types.SimpleNamespace(submission=None)
        self.app._on_gui = self.gui_jobs.append
        self.announced = []
        self.app.announce_paste = lambda kind, message: self.announced.append((kind, message))

    def correct(self, text, target=WORD, original=None):
        """The user presses Enter, or Shift+Enter over the newest entry `original`."""
        self.app.correction_popup.submission = original and Submission(True, 0, original)
        try:
            self.app.paste_correction(text, str(target) if target else None)
        finally:
            self.app.correction_popup.submission = None         # as the popup does

    def dictate(self, text, window=WORD):
        self.front = str(window)
        self.sim.remember_target_window()
        self.typist.submit(self.sim.typewrite, text)

    def a_dictation_that_waits(self, text='dictated'):
        entered, busy = threading.Event(), self.busy

        class Owner:                    # its thread is busy; EmptyClipboard waits for it
            @staticmethod
            def wait(_most):
                entered.set()
                busy.wait(RETURNS_WITHIN_S * 3)

            set = busy.set
        self.windows.hang = Owner
        self.dictate(text)
        self.assertTrue(entered.wait(RETURNS_WITHIN_S))

    def done(self):
        self.busy.set()
        self.assertTrue(self.typist.drain(RETURNS_WITHIN_S * 3))


class BehindADictation(Case):
    def test_the_gui_thread_does_not_wait_and_each_text_reaches_its_window(self):
        self.a_dictation_that_waits()
        self.correct('corrected', MANAGER)
        self.assertFalse(self.busy.is_set(), 'the call has returned while the dictation still waits')
        self.assertEqual(self.pasted, [])
        self.done()
        self.assertEqual(self.pasted, [(str(WORD), 'dictated'), (str(MANAGER), 'corrected')])
        self.assertEqual(self.windows.text(), 'OLD')

    def test_the_focus_goes_from_the_popup_to_the_target_before_the_key(self):
        # the popup stays on the screen and has the keyboard until then, as before
        popup = 9
        self.front = str(popup)
        with mock.patch.object(input_simulation, 'activate_window', lambda window: (
                self.keys.append('activate'), setattr(self, 'front', window))):
            self.correct('corrected')
            self.done()
        self.assertEqual((self.keys[:2], self.pasted),
                         (['activate', ('down', Key.ctrl)], [(str(WORD), 'corrected')]))

    def test_two_in_a_row_keep_their_order(self):
        self.a_dictation_that_waits()
        self.correct('one')
        self.correct('two', MANAGER)
        self.dictate('three', WORD)
        self.done()
        self.assertEqual([text for _window, text in self.pasted], ['dictated', 'one', 'two', 'three'])

    def test_a_dictation_that_begins_meanwhile_keeps_its_window(self):
        self.a_dictation_that_waits()
        self.correct('corrected', WORD)
        self.front = str(MANAGER)
        self.sim.remember_target_window()               # the next recording starts there
        self.done()
        self.typist.submit(self.sim.typewrite, 'the next')
        self.done()
        self.assertEqual(self.pasted[-2:], [(str(WORD), 'corrected'), (str(MANAGER), 'the next')])

    def test_without_a_known_window_it_goes_to_the_one_in_front(self):
        self.dictate('dictated')
        self.done()
        self.front = str(MANAGER)
        self.correct('corrected', None)
        self.done()
        self.assertEqual(self.pasted[-1], (str(MANAGER), 'corrected'))

    def test_what_the_user_asked_for_is_read_at_once(self):
        self.a_dictation_that_waits()
        self.settings['add_trailing_space'] = True
        self.correct('corrected')
        self.settings['add_trailing_space'] = False
        self.done()
        self.assertEqual(self.pasted[-1], (str(WORD), 'corrected '))

    def test_shift_enter_replaces_a_dictation_that_was_still_being_pasted(self):
        # on the GUI thread it was compared with the paste before, and the text stood there twice
        self.a_dictation_that_waits('said')
        self.correct('meant', original='said')
        self.done()
        self.assertEqual(self.keys.count(('down', Key.backspace)), len('said'))
        self.assertEqual(self.sim.last_paste.text, 'meant')
        self.assertEqual(self.sim.last_paste.expected_for('said', 'said'), 'meant', 'and can be corrected again')
        self.assertEqual([keys for keys in self.keys if keys[0] == 'down'][:2], [('down', Key.ctrl), ('down', 'v')])

    def test_but_not_when_another_dictation_came_between(self):
        self.a_dictation_that_waits('said')
        self.dictate('and more')
        self.correct('meant', original='said')
        self.done()
        self.assertNotIn(('down', Key.backspace), self.keys)
        self.assertEqual([text for _window, text in self.pasted], ['said', 'and more', 'meant'])
        self.assertEqual([stage for _error, stage in self.reported], ['replace'])


class TheUserIsTold(Case):
    def test_every_word_goes_through_the_gui_thread(self):
        self.dictate('said')
        self.done()
        self.correct('meant', original='said')
        self.done()
        self.assertEqual(self.announced, [])
        for job in self.gui_jobs:
            job()
        self.assertEqual([kind for kind, _message in self.announced], ['replaced'])

    def test_nothing_runs_on_the_gui_thread(self):
        seen = []
        real = self.sim.typewrite
        self.sim.typewrite = lambda *a, **k: (seen.append(gui_thread.is_gui_thread()), real(*a, **k))[1]
        self.correct('corrected')
        self.done()
        self.assertEqual(seen, [False])

    def test_one_that_cannot_be_pasted_is_reported_and_its_text_is_there(self):
        self.front = str(MANAGER)
        with mock.patch.object(input_simulation, 'activate_window', lambda window: None), \
                mock.patch.object(input_simulation, 'WINDOWS_LOOK_AGAIN_S', -1):
            self.correct('corrected')
            self.done()
        self.assertEqual((self.reported, self.pasted), ([(input_simulation.PasteNotSent, 'paste')], []))
        self.assertEqual(self.windows.text(), 'corrected')

    def test_nor_is_one_that_nobody_reads_or_for_which_the_clipboard_is_busy_lost_in_silence(self):
        self.on_v = lambda: None
        self.correct('corrected')
        self.done()
        self.assertEqual(self.reported, [(input_simulation.PasteNotRead, 'paste')])
        self.assertEqual(self.windows.text(), 'corrected')
        self.reported.clear()
        self.windows.opened = MANAGER
        with mock.patch.object(win_clipboard, 'OPEN_S', 0.05), \
                mock.patch('whisperwriter.typing_worker.traceback.print_exc'):
            self.correct('again')
            self.done()
        self.windows.opened = None
        self.assertEqual(self.reported, [(input_simulation.ClipboardBusy, 'paste')])


class TheProgramEnds(Case):
    def test_a_correction_in_the_queue_is_dropped_as_a_dictation_is(self):
        self.a_dictation_that_waits()
        self.correct('corrected')
        self.dictate('another')
        self.typist.close()
        self.done()
        self.assertEqual([text for _window, text in self.pasted], ['dictated'])
        self.assertEqual(self.reported, [])


class WhoPastesWhere(unittest.TestCase):
    def test_only_windows_with_the_clipboard(self):
        for platform, method, worker in (('win32', 'clipboard', True), ('win32', 'pynput', False),
                                         ('linux', 'clipboard', False), ('linux', 'ydotool', False)):
            with self.subTest(platform=platform, method=method):
                sim = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
                sim.input_method = method
                with mock.patch.object(input_simulation.sys, 'platform', platform):
                    self.assertIs(sim.waits_for_the_clipboard(), worker)


if __name__ == '__main__':
    unittest.main()
