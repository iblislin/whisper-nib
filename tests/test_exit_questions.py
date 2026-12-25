# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#389: Exit and a restart ask every question before anything of the program ends. The question about settings
that are not applied came from the window's own close, so after the clean-up: "Keep editing" left a program
whose hotkey and typing were gone, and a restart started a second one beside it.

The real settings window and the real exit_app() / restart_app(); quit() closes the window, as Qt's does.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_exit_questions
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import main  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402
from test_window_lifecycle import dispose, patched_config  # noqa: E402

WAYS = ('exit_app', 'restart_app')


class SettingsThatAreNotApplied(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        self.done = []
        self.answers = {'transcripts': True, 'unsaved': True, 'settings': 'keep'}

    def leave(self, way, edited=True):
        """What was asked and done, in order, when the user chooses `way`."""
        self.done = done = []
        window = self.window = sw.SettingsWindow()
        self.addCleanup(dispose, window)
        if edited:
            box = window.findChild(Toggle, 'model_options_local_vad_filter_input')
            box.setChecked(not box.isChecked())
            self.assertTrue(window.has_unsaved_changes(), 'control')
        window.show()
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = window

        def asks(name):
            def ask(*_args):
                done.append(f'asks: {name}')
                return self.answers[name]
            return ask
        host._confirm_transcripts_exit, host._confirm_unsaved_exit = asks('transcripts'), asks('unsaved')
        host.cleanup = lambda: done.append('clean-up')
        with mock.patch.object(sw, 'ask_unapplied', asks('settings')), \
                mock.patch.object(main.QApplication, 'quit',
                                  lambda: done.append('quits' if window.close() else 'quit is refused')), \
                mock.patch.object(main.QProcess, 'startDetached', lambda *_args: done.append('starts')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            getattr(host, way)()
        self.log = out.getvalue()
        return done

    def ended(self, way):
        return ['clean-up', 'quits'] + ['starts'] * (way == 'restart_app')

    QUESTIONS = ['asks: transcripts', 'asks: unsaved', 'asks: settings']

    def test_keep_editing_leaves_the_program_whole(self):
        for way in WAYS:
            with self.subTest(way):
                self.assertEqual(self.leave(way), self.QUESTIONS)
                self.assertTrue(self.window.isVisible())
                self.assertTrue(self.window.has_unsaved_changes(), 'the edits are there')
                self.assertNotIn('Ending at', self.log)

    def test_discard_and_apply_are_asked_once_and_go_on(self):
        for answer in ('discard', 'apply'):
            for way in WAYS:
                with self.subTest(way, answer=answer), \
                        mock.patch.object(main.ConfigManager, 'save_config') as save:
                    self.answers['settings'] = answer
                    self.assertEqual(self.leave(way), self.QUESTIONS + self.ended(way))
                    self.assertEqual(save.called, answer == 'apply')

    def test_settings_that_need_a_restart_are_applied_and_do_not_stop_it(self):
        # the window stays open for the message "restart needed" when it is closed; here the program ends
        self.answers['settings'] = 'apply'
        for way in WAYS:
            with self.subTest(way), mock.patch.object(main.ConfigManager, 'save_config'), \
                    mock.patch.object(sw.SettingsWindow, 'level_of', lambda *_args: 'restart'):
                self.assertEqual(self.leave(way), self.QUESTIONS + self.ended(way))

    def test_settings_that_cannot_be_applied_keep_the_program(self):
        self.answers['settings'] = 'apply'
        for way in WAYS:
            with self.subTest(way), mock.patch.object(sw.SettingsWindow, 'apply_settings', lambda _self: None):
                self.assertEqual(self.leave(way), self.QUESTIONS)
                self.assertTrue(self.window.has_unsaved_changes())

    def test_a_no_before_it_asks_nothing_more(self):
        for name, asked in (('transcripts', 1), ('unsaved', 2)):
            for way in WAYS:
                with self.subTest(way, no=name), mock.patch.dict(self.answers, {name: False}):
                    self.assertEqual(self.leave(way), self.QUESTIONS[:asked])

    def test_without_edits_there_is_no_question(self):
        for way in WAYS:
            with self.subTest(way):
                self.assertEqual(self.leave(way, edited=False), self.QUESTIONS[:2] + self.ended(way))

    def test_without_a_window_there_is_no_question(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = None
        self.assertTrue(host._confirm_settings_exit())


if __name__ == '__main__':
    unittest.main()
