# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A dictation is pasted into the window that was in front when ITS recording started, also when the next
recording has begun, in another window, before the text is pasted.

`InputSimulator.target_window_id` is the window of the NEWEST recording, and a paste read it only on its way.
Here the real recorder thread, main's slots, the typing worker and InputSimulator run together; what is faked
is the microphone, the engine, the desktop and the keys. The routes keep their own way to name the window.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_paste_target
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from wait_support import assert_within  # noqa: E402
from whisperwriter import engine_gate, input_simulation, main, result_thread  # noqa: E402
from whisperwriter.input_simulation import WaylandRoute, WindowsRoute, X11Route  # noqa: E402
from whisperwriter.last_paste import LastPaste  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402

A, B, C = '0xA', '0xB', '0xC'       # windows
WITHIN_S = 20


class Recorder(result_thread.ResultThread):
    """The real one; `take()` stands for the microphone."""

    def _record_take(self):
        self.audio_seconds = 1.0
        return self.take()


class Case(unittest.TestCase):
    route = X11Route

    def setUp(self):
        self.front, self.pasted, self.texts = A, [], []
        self.before_the_paste = lambda: None        # what happens while a paste is on its way
        self.settings = {'recording_mode': 'press_to_toggle', 'input_method': 'clipboard'}
        for target, name, value in (
                # a test can end before the GUI thread has heard of the recorder's end: the shared gate would
                # stay paused, and a later module wait for it without an end
                (engine_gate, 'GATE', engine_gate.EngineGate()),
                (main, 'ResultThread', self.new_recorder),
                (main, '_current_grace_s', lambda: 0),
                (main.models, 'model_missing', lambda options: False),
                (main.ConfigManager, 'get_config_value', lambda *keys: self.settings.get(keys[-1])),
                (main.ConfigManager, 'get_config_section', lambda name: {}),
                (main.ConfigManager, 'console_print', lambda message: None),
                (result_thread, 'transcribe', lambda audio, model, **kept: self.texts.pop(0)()),
                (result_thread.transcription_timing, 'report_async', lambda *arguments, **more: None),
                (input_simulation, 'active_window_id', lambda: self.front),
                (input_simulation, '_x11_window_class', lambda window: 'a-class' if window != C else ''),
                (input_simulation, '_xdotool', lambda *arguments: ''),
                (input_simulation, 'window_class', lambda window: ''),
                (input_simulation, 'window_exists', lambda window: True),
                (input_simulation, 'window_identity', lambda window: ('made of', window) if window else None),
                (input_simulation, 'blocked_reason', lambda: None),
                (input_simulation, 'wait_for_modifiers_released', lambda: self.before_the_paste() or True),
                (input_simulation.wayland_session, 'is_wayland', lambda: self.route is WaylandRoute),
                (input_simulation, 'CLIPBOARD_RESTORE_DELAY', 0)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.sim = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
        self.sim.input_method, self.sim._route = 'clipboard', self.a_route()
        self.sim.target_window_id, self.sim.last_paste = None, LastPaste(monitor_ok=lambda: True)
        self.app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(self.app)
        self.app._connect_gui_jobs()
        for name, value in dict(
                input_simulator=self.sim, typist=OrderedWorker('typing'), result_thread=None, rec_indicator=None,
                local_model='engine', key_listener=mock.Mock(), _last_activation=float('-inf'),
                tray_icon=mock.Mock(), tray=mock.Mock(),correction_popup=None, daily_stats=None).items():
            setattr(self.app, name, value)
        self.recorders = []
        self.addCleanup(self.end)

    def end(self):
        for recorder in self.recorders:
            recorder.wait()
        self.app.typist.drain(WITHIN_S)
        self.app.typist.close()
        APP.processEvents()

    def a_route(self):
        """The real route, but for what touches the desktop. A paste is (the window in front, the text)."""
        case = self

        class Route(self.route):
            __init__ = recording_started = prepare = paste_over = restore = lambda *arguments: None

            def read_selections(self):
                return True

            def set_selections(self, text):
                pass

            settle = __init__

            def activate(self, target):
                case.front = target

            def press_paste(self, typist, text, target, paste_key, erase, replace, note):
                case.pasted.append((case.front, text))
                return True, 0, note
        return Route()

    def new_recorder(self, model):
        recorder = Recorder(model)
        recorder.take = self.take
        self.recorders.append(recorder)
        return recorder

    @staticmethod
    def take():
        return 'sound'

    def press(self):
        """The hotkey, on the key listener's thread."""
        listener = threading.Thread(target=self.app.on_activation)
        listener.start()
        listener.join()

    def dictate(self, text, window):
        """A whole take, until the recorder has emitted its text and ended. The GUI thread, which is this one,
        does not run meanwhile: the text waits for it."""
        self.front = window
        self.texts.append(lambda: text)
        count = len(self.recorders)
        self.press()
        self.assertEqual(len(self.recorders), count + 1, 'a recording began')
        self.assertTrue(self.recorders[-1].wait(WITHIN_S * 1000))

    def until_pasted(self, count):
        assert_within(self, lambda: len(self.pasted) == count, f'{count} pastes')
        self.assertTrue(self.app.typist.drain(WITHIN_S))


class TwoDictations(Case):
    def test_the_gui_thread_is_held_up_between_the_recorder_and_the_paste(self):
        self.dictate('one', A)
        self.dictate('two', B)
        self.assertEqual(self.pasted, [], 'control: the GUI thread has not run')
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'one'), (B, 'two')])

    def test_the_next_recording_begins_while_the_paste_is_on_its_way(self):
        began, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def held_up():              # a modifier key that is still down, or the paste before
            self.before_the_paste = lambda: None
            began.set()
            go_on.wait(WITHIN_S)
        self.before_the_paste = held_up
        self.dictate('one', A)
        assert_within(self, began.is_set, 'the paste to begin')
        self.dictate('two', B)
        go_on.set()
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'one'), (B, 'two')])

    def test_three_in_a_row_with_a_busy_worker(self):
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        self.app.typist.submit(go_on.wait, WITHIN_S)
        for text, window in (('one', A), ('two', B), ('three', A)):
            self.dictate(text, window)
            APP.processEvents()
        go_on.set()
        self.until_pasted(3)
        self.assertEqual(self.pasted, [(A, 'one'), (B, 'two'), (A, 'three')])


class TwoDictationsOnWindows(TwoDictations):
    route = WindowsRoute


class TwoDictationsOnWayland(TwoDictations):
    """Windows that go through XWayland; a native one has no name, see AWindowWithoutAName."""
    route = WaylandRoute


class AWindowWithoutAName(Case):
    route = WaylandRoute

    def test_it_is_not_the_window_of_the_next_recording(self):
        # KDE and GNOME: some Wayland window is in front. The text goes to what is in front at the paste
        self.dictate('one', C)
        self.dictate('two', B)
        self.front = C
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(C, 'one'), (B, 'two')])


class OneDictation(Case):
    def test_the_window_is_asked_for_once_and_the_text_is_a_plain_one(self):
        looks = []
        with mock.patch.object(input_simulation, 'active_window_id', lambda: looks.append(1) or self.front):
            self.dictate('one', A)
            self.until_pasted(1)
        self.assertEqual((self.pasted, len(looks)), ([(A, 'one')], 1))
        self.assertIs(type(self.pasted[0][1]), str)

    def test_one_that_is_cancelled_or_fails_gives_its_window_to_nobody(self):
        def cancelled():
            self.recorders[-1]._set_flag('is_running', False)
            return 'nothing of this'

        def fails():
            raise OSError('the engine')
        for kind in (cancelled, fails):
            with self.subTest(kind.__name__):
                self.pasted.clear()
                self.front = B
                self.texts.append(kind)
                self.press()
                with mock.patch.object(result_thread.traceback, 'print_exc'), \
                        mock.patch.object(result_thread.error_log, 'report'):
                    self.assertTrue(self.recorders[-1].wait(WITHIN_S * 1000))
                self.dictate('one', A)
                self.until_pasted(1)
                self.assertEqual(self.pasted, [(A, 'one')])

    def test_a_recording_that_nobody_started_with_the_hotkey(self):
        # --replay: there is no remembered window of its own
        self.sim.target_window_id = B
        self.texts.append(lambda: 'one')
        self.app.start_result_thread()
        self.assertTrue(self.recorders[-1].wait(WITHIN_S * 1000))
        self.until_pasted(1)
        self.assertEqual(self.pasted, [(B, 'one')])


class Session(result_thread.ContinuousRecorder):
    """The real one; `segments` stands for the microphone, and the user ends the session when they are said."""

    def _listen(self, options):
        self.sample_rate = result_thread.SAMPLE_RATE
        for number in range(self.segments):
            self._queue_segment(np.zeros(self.sample_rate, dtype=np.int16), 100)


class Label:
    """The REC label: what the box beside it says, and every change of it."""

    def __init__(self):
        self.text, self.said = '', []

    def set_session_text(self, text):
        self.text = text
        self.said.append(text)

    def end_session_text(self):
        self.set_session_text('')

    def ignore(self, *arguments):
        pass

    updateStatus = push_level = push_bands = set_partial = set_preview = set_recognising = ignore
    set_progress = take_result = ignore


class TwoSessions(Case):
    """#287: the next session begins before the GUI thread has handled the end of the one before."""

    def setUp(self):
        super().setUp()
        self.settings['recording_mode'] = 'continuous'
        self.label = self.app.rec_indicator = Label()
        for target, name, value in (
                (main, 'ContinuousRecorder', self.new_session),
                (main.label_style, 'configured_style', lambda: SimpleNamespace(spectrum=False))):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def new_session(self, model):
        recorder = Session(model)
        recorder.segments = len(self.texts)
        self.recorders.append(recorder)
        return recorder

    def speak(self, window, *texts):
        """A whole session, until its recorder has ended; the GUI thread has not run meanwhile."""
        self.front = window
        self.texts += [(lambda text=text: text) for text in texts]
        self.press()
        self.assertTrue(self.recorders[-1].wait(WITHIN_S * 1000))

    def test_the_gui_thread_is_held_up_between_them(self):
        self.speak(A, 'one ', 'two ')
        self.speak(B, 'three ', 'four ')
        self.assertEqual(self.pasted, [], 'control: the GUI thread has not run')
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'one two '), (B, 'three four ')])

    def test_what_the_first_has_said_already_is_not_lost(self):
        self.speak(A, 'one ')
        first = self.app._session
        first.add('said before ')               # its slot had run already
        self.speak(B, 'two ')
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'said before one '), (B, 'two ')])

    def test_the_first_said_nothing(self):
        self.speak(A)
        self.speak(B, 'two ')
        self.until_pasted(1)
        self.assertEqual(self.pasted, [(B, 'two ')])

    def test_a_single_dictation_after_a_session(self):
        self.speak(A, 'one ')
        self.settings['recording_mode'] = 'press_to_toggle'
        self.dictate('two', B)
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'one '), (B, 'two')])

    def test_the_label_shows_only_the_session_under_way(self):
        go_on, shown = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        self.addCleanup(shown.set)
        self.before_the_paste = lambda: shown.wait(WITHIN_S)        # the paste of the first is slow
        self.speak(A, 'one ')
        self.front = B
        self.texts += [lambda: 'two ', lambda: go_on.wait(WITHIN_S) and 'three ']
        self.press()
        assert_within(self, lambda: self.label.text == 'two ', 'the second to say something')
        self.assertEqual(self.pasted, [])
        shown.set()
        assert_within(self, lambda: self.pasted == [(A, 'one ')], 'the first to be pasted')
        self.assertTrue(self.app.typist.drain(WITHIN_S))
        APP.processEvents()                     # what the paste of the first had for the label
        self.assertEqual(self.label.text, 'two ', 'the end of the first does not close the box of the second')
        self.assertNotIn('one ', self.label.said)
        go_on.set()
        self.until_pasted(2)
        assert_within(self, lambda: self.label.text == '', 'the box to close behind the second')
        self.assertEqual(self.pasted[1], (B, 'two three '))

    def test_the_end_of_one_that_said_nothing_leaves_the_box_of_the_next(self):
        self.speak(A)
        first = self.recorders[-1]
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        self.front = B
        self.texts += [lambda: 'two ', lambda: go_on.wait(WITHIN_S) and 'three ']
        self.press()
        assert_within(self, lambda: self.label.text == 'two ', 'the second to say something')
        first.sessionEndedSignal.emit(first.mark(False))
        self.assertEqual(self.label.text, 'two ')
        go_on.set()
        self.until_pasted(1)
        assert_within(self, lambda: self.label.text == '', 'the box to close behind the second')
        self.assertEqual(self.pasted, [(B, 'two three ')])

    def test_a_cancelled_one_pastes_nothing_and_leaves_the_label_empty(self):
        go_on, second = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        self.front = A
        self.texts += [lambda: 'one ', lambda: second.set() or go_on.wait(WITHIN_S) and 'two ']
        self.press()
        assert_within(self, lambda: self.label.text == 'one ' and second.is_set(), 'the first segment')
        recorder = self.recorders[-1]
        late = threading.Thread(target=lambda: recorder.resultSignal.emit(recorder.mark('still on its way ')))
        late.start()                    # as the recorder's worker does: it is queued, and runs after the end
        late.join()
        threading.Timer(0.05, go_on.set).start()
        self.app.stop_result_thread()
        APP.processEvents()
        self.assertEqual(self.label.text, '')
        self.speak(B, 'three ')
        self.until_pasted(1)
        self.assertEqual(self.pasted, [(B, 'three ')])


class TwoSessionsOnWindows(TwoSessions):
    route = WindowsRoute


class TwoSessionsOnWayland(TwoSessions):
    route = WaylandRoute


class TheCorrectionWindowFromTheTray(Case):
    """It shows the newest text, so it pastes into the window which that one was spoken for."""

    def setUp(self):
        super().setUp()
        self.opened = []
        self.app.open_correction_popup = lambda window, from_tray: self.opened.append(window)

    def from_the_tray(self):
        self.app.open_correction_popup_from_tray()
        return self.opened[-1]

    def test_while_the_next_recording_is_going_on(self):
        self.assertIsNone(self.from_the_tray(), 'nothing was said yet')
        self.dictate('one', A)
        self.until_pasted(1)
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        self.front = B
        self.texts.append(lambda: go_on.wait(WITHIN_S) and 'two')
        self.press()
        self.assertEqual(self.sim.target_window_id, B, 'control')
        self.assertEqual(self.from_the_tray(), A)
        go_on.set()
        self.until_pasted(2)
        self.assertEqual(self.from_the_tray(), B)

    def test_a_take_without_words_has_no_entry(self):
        self.dictate('one', A)
        self.dictate(' ', B)
        self.until_pasted(1)
        self.assertEqual(self.from_the_tray(), A)

    def test_a_session_under_way(self):
        from whisperwriter.continuous_session import OfSession, SessionBuffer
        self.sim.target_window_id = B
        self.app.on_transcription_complete(OfSession(SessionBuffer(A), 'a segment'))
        self.assertEqual(self.from_the_tray(), A)


class ATextWithoutWordsAndTheClipboard(Case):                                      # #424
    """Nothing to insert: what the user had copied stays there, whatever is known about the window."""

    HELD = 'what the user had copied'
    WITHOUT_WORDS = ('', ' ', '\n')

    def setUp(self):
        super().setUp()
        self.clipboard = self.HELD
        self.sim.route.set_selections = lambda text: setattr(self, 'clipboard', text)

    def test_typewrite_with_every_kind_of_target(self):
        targets = {'no window is known': {'target': input_simulation.NO_WINDOW}, 'a window': {'target': A},
                   'the window in front': {'target': None}, 'the remembered window': {}}
        for text in self.WITHOUT_WORDS:
            for name, target in targets.items():
                with self.subTest(text=text, target=name):
                    self.clipboard = self.HELD
                    self.assertFalse(self.sim.typewrite(text, **target).pasted)
                    self.assertEqual(self.clipboard, self.HELD)
        self.assertEqual(self.pasted, [])

    def test_a_session_whose_window_is_gone(self):
        for text in self.WITHOUT_WORDS:
            with self.subTest(text=text), mock.patch.object(input_simulation, 'window_exists', lambda w: False):
                self.clipboard = self.HELD
                self.assertFalse(self.sim.paste_into(A, text).pasted)
                self.assertEqual(self.clipboard, self.HELD)

    def test_words_still_reach_the_clipboard_when_no_window_is_known(self):
        """The control: the stand-in clipboard does see what is set."""
        with self.assertRaises(input_simulation.PasteNotSent):
            self.sim.typewrite('words', target=input_simulation.NO_WINDOW)
        self.assertEqual(self.clipboard, 'words')


class OtherPastesMeanwhile(Case):
    """A correction and a session's text name their own window; the recording under way keeps its."""

    def recording_in(self, window):
        """Begins there, and is transcribed only when the returned event is set."""
        go_on, self.front = threading.Event(), window
        self.addCleanup(go_on.set)
        self.texts.append(lambda: go_on.wait(WITHIN_S) and 'the dictation')
        self.press()
        return go_on

    def test_a_correction(self):
        go_on = self.recording_in(B)
        from whisperwriter.correction_paste import paste_correction
        paste_correction(self.sim, 'corrected', A, None, False, lambda *said: None)
        self.assertEqual(self.sim.target_window_id, B, 'the window of the newest recording')
        go_on.set()
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'corrected'), (B, 'the dictation')])

    def test_a_correction_without_a_known_window(self):
        self.dictate('one', A)
        self.until_pasted(1)
        self.front = B
        from whisperwriter.correction_paste import paste_correction
        paste_correction(self.sim, 'corrected', None, None, False, lambda *said: None)
        self.assertEqual(self.pasted[-1], (B, 'corrected'))

    def test_a_session(self):
        go_on = self.recording_in(B)
        self.sim.paste_into(A, 'the session')
        self.assertEqual(self.sim.target_window_id, B)
        go_on.set()
        self.until_pasted(2)
        self.assertEqual(self.pasted, [(A, 'the session'), (B, 'the dictation')])

    def test_a_session_pastes_into_the_window_it_began_in(self):
        self.settings['recording_mode'] = 'continuous'
        recorder = SimpleNamespace(isRunning=lambda: False, start=lambda: None, moveToThread=lambda thread: None)
        for name in ('statusSignal', 'resultSignal', 'timingSignal', 'finished', 'sessionEndedSignal'):
            setattr(recorder, name, mock.Mock())
        self.front = A
        with mock.patch.object(main, 'ContinuousRecorder', lambda model: recorder), \
                mock.patch.object(main, '_mic_session'):
            self.press()
            self.front = B
            self.sim.remember_target_window()
            self.app.on_transcription_complete('a segment')
            self.app.on_session_ended(False)
            self.until_pasted(1)
        self.assertEqual(self.pasted, [(A, 'a segment')])


if __name__ == '__main__':
    unittest.main()
