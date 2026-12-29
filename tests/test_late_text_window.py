# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#296: a text that came late, by the button 「轉寫」, is pasted into the window that ITS recording was dictated
in, when the correction window was opened from the tray. When nobody knows that window, no key is sent: the
text is on the clipboard, and the user is told.

The real recorder, the real files, main's slots and the real correction window run together; what is faked is
the microphone, the engine, the desktop and the keys (test_paste_target.Case).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_late_text_window
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import test_paste_target as paste_target  # noqa: E402
from test_paste_target import A, APP, B, C, WITHIN_S, np  # noqa: E402
from wait_support import assert_within  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from whispernib import error_log, main, result_thread, unfinished  # noqa: E402
from whispernib import transcription as tr  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402


def fails():
    raise OSError('no answer')


class Case(paste_target.Case):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        self.settings.update(save_recordings=50)
        self.reported, self.clipboard = [], []
        for patch in (
                mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.dir,
                                             'APPDATA': os.path.join(self.dir, 'appdata')}),
                mock.patch.object(result_thread, 'transcribe', tr.transcribe),
                mock.patch.object(tr, '_engine_text', lambda audio, model, **more: self.texts.pop(0)()),
                mock.patch.object(tr, '_finished_text', lambda raw: raw),
                mock.patch.object(result_thread.traceback, 'print_exc'),
                mock.patch.object(main.error_log, 'report', lambda error, **more: self.reported.append(error)),
                mock.patch.object(cp, 'active_window_id', lambda: self.front),
                mock.patch.object(main, 'ContinuousRecorder', self.new_session),
                mock.patch.object(main.label_style, 'configured_style', lambda: SimpleNamespace(spectrum=False)),
                mock.patch.object(unfinished, 'program_ends', False),
                mock.patch.object(unfinished, 'listener', lambda _folder, wav, place: main._run_on_gui(
                    self.app, lambda: main._waiting_changed(self.app, {wav: place})))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(tr.finish_recordings, WITHIN_S)
        self.sim._route.set_selections = self.clipboard.append
        self.state = cp.CorrectionState()
        self.popup = cp.CorrectionPopup(state=self.state)
        self.addCleanup(close_and_delete, self.popup)
        self.popup.paste_requested.connect(self.app.paste_correction)
        self.app.correction_popup = self.popup
        self.app.settings_window = SimpleNamespace(correction_state=self.state)
        main._attach_late_transcriber(self.app)
        self.addCleanup(lambda: main._end_late_transcription(self.app, WITHIN_S))

    @staticmethod
    def take():
        return np.zeros(result_thread.SAMPLE_RATE, dtype=np.int16)

    def new_session(self, model):
        recorder = paste_target.Session(model)
        recorder.segments = len(self.texts)
        self.recorders.append(recorder)
        return recorder

    def dictated(self, text, window):
        """A dictation that is over and pasted."""
        count = len(self.pasted)
        self.dictate(text, window)
        self.until_pasted(count + 1)

    def fail_in(self, window):
        """A dictation there whose recognition fails; its recording."""
        known = set(self.state.waiting)
        self.front = window
        self.texts.append(fails)
        self.press()
        self.assertTrue(self.recorders[-1].wait(WITHIN_S * 1000))
        return self.new_waiting(known)

    def new_waiting(self, known=()):
        assert_within(self, lambda: APP.processEvents() or set(self.state.waiting) - set(known), 'a recording waits')
        [wav] = set(self.state.waiting) - set(known)
        return wav

    def select(self, wav):
        panel = self.popup.panel
        panel.list.setCurrentRow(next(row for row in range(panel.list.count()) if panel._entries_wav(row) == wav))

    def transcribe(self, wav, says):
        self.texts.append(says)
        self.state.ask_transcribe(wav)
        self.assertIn(wav, self.state.waiting_states, 'it began')
        assert_within(self, lambda: APP.processEvents() or not self.app.late_transcriber.running()
                      and 'running' not in self.state.waiting_states.values(), 'the answer')

    def late_text(self, wav, text):
        """The button, for the row that is selected."""
        self.select(wav)
        self.transcribe(wav, lambda: text)
        self.assertEqual((self.popup.panel._shown_wav, self.popup.edit.toPlainText()), (wav, text.strip()))

    def enter(self):
        """Enter in the correction window; what was pasted by it."""
        count = len(self.pasted)
        self.popup.panel._last_submit = 0
        self.popup.submit()
        self.assertEqual(self.popup.pastes_pending, 1)
        assert_within(self, lambda: APP.processEvents() or not self.popup.pastes_pending, 'the paste')
        self.assertTrue(self.app.typist.drain(WITHIN_S))      # the typing worker pastes it (#528)
        APP.processEvents()
        return self.pasted[count:]

    def from_the_tray(self):
        self.front = 'the panel'
        self.app.open_correction_popup_from_tray()

    def assert_only_on_the_clipboard(self, text):
        self.reported.clear(), self.clipboard.clear()
        self.assertEqual(self.enter(), [])
        self.assertEqual(self.clipboard, [text])
        [error] = self.reported
        self.assertIsInstance(error, main.PasteNotSent)
        # #399: no other window came to the front, so the notice does not say that
        self.assertEqual(error_log.classify(error), ('paste', 'window-unknown'))
        for english in (error_log.code_title('window-unknown'), error_log.code_summary('window-unknown')):
            self.assertNotIn('nother window', english)


class FromTheTray(Case):
    def test_it_goes_where_it_was_dictated(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.from_the_tray()
        self.assertEqual(self.popup.panel._shown_wav, wav, 'control: it is on top')
        self.late_text(wav, 'two')
        self.assertEqual(self.enter(), [(B, 'two')])

    def test_one_that_is_not_the_newest(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.dictated('three', C)
        self.from_the_tray()
        self.late_text(wav, 'two')
        self.assertEqual(self.enter(), [(B, 'two')])

    def test_an_ordinary_entry_after_it_and_back(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.from_the_tray()
        self.late_text(wav, 'two')
        one = next(key for key, text in self.state.entries if text == 'one')
        self.select(one)
        self.assertEqual(self.enter(), [(A, 'one')])
        self.select(wav)
        self.assertEqual(self.enter(), [(B, 'two')])

    def test_the_window_is_not_forgotten_when_it_fails_again(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.from_the_tray()
        self.transcribe(wav, fails)
        self.late_text(wav, 'two')
        self.assertEqual(self.enter(), [(B, 'two')])

    def test_one_of_an_earlier_run_goes_nowhere(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.sim._entry_windows = None      # as after a new start: only the file is left
        self.state.waiting.clear()
        self.state.update_waiting({wav: unfinished.read(self.dir, wav)})
        self.from_the_tray()
        self.late_text(wav, 'two')
        self.assert_only_on_the_clipboard('two')

    def test_nothing_was_ever_pasted(self):
        wav = self.fail_in(B)
        self.sim.target_window_id = self.sim._entry_windows = None      # a new start: nothing was dictated yet
        self.state.waiting.clear()
        self.state.update_waiting({wav: {}})
        self.from_the_tray()
        self.late_text(wav, 'two')
        self.assert_only_on_the_clipboard('two')

    def test_the_desktop_did_not_name_the_window(self):
        self.dictated('one', A)
        wav = self.fail_in(None)
        self.from_the_tray()
        self.late_text(wav, 'two')
        self.assert_only_on_the_clipboard('two')

    def test_a_segment_of_a_continuous_recording(self):
        self.settings['recording_mode'] = 'continuous'
        self.front = B
        self.texts += [lambda: 'one ', fails]
        self.press()
        self.assertTrue(self.recorders[-1].wait(WITHIN_S * 1000))
        wav = self.new_waiting()
        self.until_pasted(1)
        self.assertEqual(self.pasted, [(B, 'one ')])
        self.settings['recording_mode'] = 'press_to_toggle'
        self.dictated('three', A)
        self.from_the_tray()
        self.late_text(wav, 'two ')
        self.assertEqual(self.enter(), [(B, 'one two ')])
        # the same text goes out from its other segment
        self.select(next(key for key, text in self.state.entries if text == 'one '))
        self.assertEqual(self.enter(), [(B, 'one two ')])


class ByTheHotkey(Case):
    def test_the_window_in_front_is_meant(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.front = C
        self.app.toggle_correction_popup()
        self.late_text(wav, 'two')
        self.assertEqual(self.enter(), [(C, 'two')])

    def test_one_that_is_not_the_newest_goes_where_it_was_dictated(self):
        # #289: the window in front is meant for the entry on top
        wav = self.fail_in(B)
        self.dictated('three', A)
        self.front = C
        self.app.toggle_correction_popup()
        self.late_text(wav, 'two')
        self.assertEqual(self.enter(), [(B, 'two')])

    def test_pressed_while_the_one_from_the_tray_is_open(self):
        self.dictated('one', A)
        wav = self.fail_in(B)
        self.from_the_tray()
        self.late_text(wav, 'two')
        self.front = C
        with mock.patch.object(self.popup, 'isActiveWindow', lambda: False):
            self.app.toggle_correction_popup()
        self.assertEqual(self.enter(), [(C, 'two')])


if __name__ == '__main__':
    unittest.main()
