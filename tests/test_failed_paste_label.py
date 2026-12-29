# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A failed paste is one message on the label, or beside it during a take: red, and it says what to do (#434,
decided by the maintainer 2026-12-27). The simulator, the worker, the error log, main.py's part and the label
are the real ones; the desktop is test_safe_paste.PasteCase's.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_failed_paste_label -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import itertools
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import i18n_support  # noqa: E402
import test_safe_paste as safe  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from test_transcript_box import FakeScreen  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import correction_paste, error_log, main, update_blockers  # noqa: E402
from whispernib import input_simulation as sim_mod  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402
from whispernib.ui import rec_indicator, tokens  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402

CTRL_V = {'zh_TW': '貼上失敗，請按 Ctrl+V', 'en': 'the paste failed; press Ctrl+V'}
IN_THE_WINDOW = {'zh_TW': '貼上失敗，文字在「修正」視窗裡',
                 'en': 'the paste failed; the text is in the correction window'}
PART_TYPED = {'zh_TW': '只打了一部分，請刪掉後按 Ctrl+V',
              'en': 'only a part was typed; delete it, then press Ctrl+V'}
DELETED = {'zh_TW': '已刪除 3 個字元，但貼上失敗；修正後的文字在剪貼簿裡，請按 Ctrl+V',
           'en': 'deleted 3 chars but the paste failed; the corrected text is on the clipboard, press Ctrl+V'}


class Case(safe.PasteCase):
    language = 'zh_TW'

    def setUp(self):
        super().setUp()
        i18n_support.use_language(self.language)
        self.addCleanup(i18n_support.back_to_source)
        self.log = error_log.ErrorLog(os.path.join(os.environ['HOME'], 'failed-paste-errors.json'))
        patcher = mock.patch.object(error_log, 'default', lambda: self.log)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.log.clear)
        self.log.clear()
        self.app = None
        self.app = self.make_app()

    def make_app(self, style='bar'):
        if self.app is not None:
            self.log.remove_listener(self.app._error_reported)
        app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(app)
        app._connect_gui_jobs()
        self.label = rec_indicator.RecIndicator(
            style_source=lambda: STYLES[style], playful_source=lambda: False, position_source=lambda: 'top',
            opacity_source=lambda: 80, transcript_typing_source=lambda: 0, box_width_source=lambda: 100)
        self.addCleanup(self.away, self.label)
        label, screen = self.label, FakeScreen(QRect(0, 0, 1920, 1080))

        def choose():
            label._screen = screen
            return screen
        self.label._screen_for_label = choose
        self.shown = []
        present = self.label._present

        def presented(text, icon, *look, **how):
            self.shown.append((str(text), icon, look[2]))
            present(text, icon, *look, **how)
        self.label._present = presented
        app.rec_indicator, app.error_toaster, app.tray_icon = self.label, mock.Mock(), mock.Mock()
        app.input_simulator, app.result_thread, app._session = self.sim, None, None
        app.chime, app.key_listener = mock.Mock(), mock.Mock()
        app.correction_popup = SimpleNamespace(submission=None, refresh=lambda: None)
        app.typist = OrderedWorker('test', on_error=lambda e: error_log.report(e, stage='paste'))
        self.addCleanup(app.typist.close)
        self.log.add_listener(app._error_reported)
        self.addCleanup(self.log.remove_listener, app._error_reported)
        return app

    @staticmethod
    def away(label):
        if label.message_label() is not None:
            label.message_label().hide()
        label.hide()
        label.deleteLater()

    def take(self):
        """Somebody is speaking."""
        self.app.result_thread = SimpleNamespace(isRunning=lambda: True)
        self.label.updateStatus('recording')
        self.shown.clear()
        say = self.label._messages().say

        def said(text, color, icon, ms, **how):
            say(text, color, icon, ms, **how)
            self.shown.append((self.label.message_label().text(), icon, color))
        self.label._messages().say = said

    def dictate(self, text='你好'):
        with mock.patch('whispernib.typing_worker.traceback.print_exc'):
            self.app.on_transcription_complete(sim_mod.TakeText(text, '111'))
            self.assertTrue(self.app.typist.drain(20))
        assert_within(self, lambda: self.app.error_toaster.notify.called, 'the toast')

    def told(self):
        """The code of the one failure: one toast, one entry, each as it always was."""
        entry, = self.log.entries()
        toast, = [call.args[0] for call in self.app.error_toaster.notify.call_args_list]
        self.assertEqual({key: toast[key] for key in entry}, entry)
        self.assertEqual(set(entry), {'time', 'category', 'code', 'stage', 'error_type', 'message', 'traceback',
                                      'fallback'})
        return entry['code']


class ADictation(Case):
    wayland = True

    def test_while_a_window_of_ours_is_in_front(self):
        """The simplest way to a failed paste: the main window is in front, and no input box has the focus."""
        for take in (False, True):
            with self.subTest(take=take):
                self.log.clear()
                self.app = self.make_app()
                self.own = [True]
                if take:
                    self.take()
                self.dictate()
                self.assertEqual(self.shown, [(CTRL_V[self.language], 'warning-circle', tokens.RED)])
                self.assertEqual(self.told(), 'own-window')
                self.assertEqual(self.copies()[-1], '你好', 'and it is there')
                self.assertEqual(self.label.text(), 'REC' if take else CTRL_V[self.language])

    def test_what_each_failure_says(self):
        """Ctrl+V only where the text is on the clipboard and no part of it can stand there yet."""
        look = error_log.code_hint(error_log.PROGRAM_BUSY)
        others = {error_log.PASTE_KEY_LATE: error_log.code_hint(error_log.PASTE_KEY_LATE),
                  error_log.PROGRAM_BUSY: look, error_log.NOT_TYPED: look,
                  error_log.TYPING_STOPPED: PART_TYPED[self.language],
                  error_log.PASTE_OVERTAKEN: IN_THE_WINDOW[self.language], 'paste': IN_THE_WINDOW[self.language]}
        for code in error_log._PASTE_LABELS:
            with self.subTest(code):
                text = error_log.entry_label({'category': error_log.PASTE, 'code': code})
                self.assertEqual(text, others.get(code, CTRL_V[self.language]))
                there = code in update_blockers.LEFT_ON_THE_CLIPBOARD or code == error_log.PASTE_NOT_READ
                self.assertEqual(text == IN_THE_WINDOW[self.language], not there)
        self.assertNotIn('Ctrl+V', look + others[error_log.PASTE_KEY_LATE])

    def test_somebody_has_decided_what_each_code_says(self):
        """A new code of a failed paste gets no sentence by itself: "press Ctrl+V" can be wrong for it (#448)."""
        decided = set(error_log._PASTE_LABELS)
        by_code = {code for code in error_log.CODES
                   if error_log.classify(sim_mod.PasteNotSent(code), 'paste') == (error_log.PASTE, code)}
        # the reasons that the simulator raises, also one that error_log does not know yet
        with open(sim_mod.__file__, encoding='utf-8') as source:
            raised = {getattr(sim_mod, name.id) for call in ast.walk(ast.parse(source.read()))
                      if isinstance(call, ast.Call) and getattr(call.func, 'id', '') == 'PasteNotSent'
                      for argument in call.args for name in ast.walk(argument)
                      if isinstance(name, ast.Name) and name.id.isupper()}
        self.assertGreater(len(by_code), 12, 'control')
        self.assertIn(error_log.TYPING_STOPPED, raised, 'control')
        self.assertEqual((by_code - decided, raised - decided), (set(), set()))
        # the category of every code, however it is raised: the ones that never reach the label are named
        others = {error_log.classify(error, 'paste')[1] for error in (
            sim_mod.TargetWindowGone('1'), sim_mod.PasteNotRead(), sim_mod.PasteOvertaken(), OSError('x'))}
        self.assertEqual(others - decided, set())
        self.assertEqual({error_log.REPLACE_REFUSED, error_log.CLIPBOARD_NOT_KEPT} & decided, set())
        self.assertEqual(decided, by_code | others)

    def test_typing_that_was_stopped(self):
        """`input_method: pynput`: the user went to another window, and a part is there (#448)."""
        error = sim_mod.PasteNotSent(sim_mod.TYPING_STOPPED)
        for take in (False, True):
            with self.subTest(take=take):
                self.log.clear()
                self.app = self.make_app()
                if take:
                    self.take()
                with mock.patch.object(self.sim, 'typewrite', side_effect=error):
                    self.dictate()
                self.assertEqual(self.shown, [(PART_TYPED[self.language], 'warning-circle', tokens.RED)])
                self.assertEqual(self.told(), 'typing-stopped')

    def test_other_failures_say_what_they_said(self):
        for category in error_log.CATEGORIES:
            if category != error_log.PASTE:
                self.assertEqual(error_log.entry_label({'category': category, 'code': 'x'}),
                                 error_log.category_label(category))

    def test_the_newer_one_of_two(self):
        self.own = [True]
        self.take()
        self.dictate()
        self.app.announce_paste('plain', correction_paste.notice(correction_paste.UNSUPPORTED))
        self.app.show_error({'code': 'paste', 'category': 'paste', 'stage': 'paste'})
        self.assertEqual([color for _text, _icon, color in self.shown], [tokens.RED, tokens.ORANGE, tokens.RED])
        self.assertEqual(self.label.message_label().text(), IN_THE_WINDOW[self.language])


class ADictationInEnglish(ADictation):
    language = 'en'


class ACorrection(Case):
    """Shift+Enter had deleted the old text when the paste failed."""

    def correct(self):
        self.sim.typewrite('舊的字')
        self.locked = [False, False, True]      # locked after the BackSpaces
        self.app.correction_popup.submission = cp.Submission(True, 0, '舊的字')
        self.paste_correction()

    def paste_correction(self):
        """Until the typing worker is done with it (#528) and the window has heard of it."""
        with mock.patch('whispernib.typing_worker.traceback.print_exc'):
            self.app.paste_correction('新的字', '111')
            self.assertTrue(self.app.typist.drain(20))
        QApplication.processEvents()

    def test_one_message_with_both(self):
        for style, take in itertools.product(('bar', 'ring'), (False, True)):
            with self.subTest(style=style, take=take):
                self.log.clear()
                self.app = self.make_app(style)
                if take:
                    self.take()
                self.correct()
                text = CTRL_V[self.language] if take else DELETED[self.language]
                self.assertEqual(self.shown, [(text, 'warning-circle', tokens.RED)])
                self.assertEqual(self.told(), 'screen-locked')
                self.assertIn(DELETED[self.language], self.app.tray_icon.setToolTip.call_args.args[0])
                self.locked = [False]

    def test_nothing_was_deleted(self):
        """Then only the caller knows of it, and says it as for a dictation."""
        self.sim.typewrite('舊的字')
        self.locked = [True]
        self.app.correction_popup.submission = cp.Submission(True, 0, '舊的字')
        self.paste_correction()
        self.assertEqual(self.shown, [(CTRL_V[self.language], 'warning-circle', tokens.RED)])
        self.assertEqual(self.told(), 'screen-locked')

    def ends(self, error, reported):
        """The keys went out; how it ended is known only later."""
        ending = sim_mod.Ending()
        self.sim.typewrite('舊的字')
        self.app.correction_popup.submission = cp.Submission(True, 0, '舊的字')
        with mock.patch.object(self.sim, 'typewrite', return_value=sim_mod.PasteResult(True, 3, None, ending=ending)):
            self.paste_correction()
        self.assertEqual(self.shown, [])
        ending.settle(error)
        if reported:
            self.sim._report_paste(error)

    def test_known_only_later(self):
        self.ends(sim_mod.PasteNotRead(), reported=True)
        self.assertEqual(self.shown, [(DELETED[self.language], 'warning-circle', tokens.RED)])
        self.assertEqual(self.told(), 'paste-not-read')

    def test_known_only_later_and_reported_by_nobody(self):
        self.ends(sim_mod.PasteOvertaken(), reported=False)
        text = correction_paste.notice(correction_paste.OVERTAKEN, count=3)
        self.assertEqual(self.shown, [(text, 'warning-circle', tokens.RED)])
        self.assertEqual(self.log.entries(), [])

    def test_what_is_no_failed_paste_stays_orange(self):
        for source in (correction_paste.UNSUPPORTED, correction_paste.OTHER_RECORDING, correction_paste.UNCERTAIN,
                       correction_paste.PART_MISSING, correction_paste.PLAIN):
            self.app.announce_paste('plain', correction_paste.notice(source, reason='x'))
            self.assertEqual(self.shown[-1][1:], ('copy', tokens.ORANGE))


class ACorrectionInEnglish(ACorrection):
    language = 'en'


if __name__ == '__main__':
    unittest.main()
