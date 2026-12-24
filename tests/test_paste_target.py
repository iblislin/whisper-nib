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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from wait_support import assert_within  # noqa: E402
from whisperwriter import input_simulation, main, result_thread  # noqa: E402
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
