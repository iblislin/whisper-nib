# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#52: Qt objects (the tray icon, the REC label, a QThread's affinity) are only ever touched on
the GUI thread. The key listener's callbacks run on pynput's or evdev's own thread, so they are
driven here from a real threading.Thread, in every state an activation can meet, and every Qt
entry point on the way must run on the GUI thread, once the event queue is processed.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_gui_thread_routing
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject, QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import gui_thread  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter import tray as tray_module  # noqa: E402
from app_timer_support import stop_timers  # noqa: E402
from idle_queue_support import no_waiting  # noqa: E402
from gui_thread_support import GuiThreadGuard  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402

GUI = threading.main_thread().name


def pump(until, limit=300):
    """Process events until `until()` is true (a queued job from another thread)."""
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


def on_thread(fn, *args):
    """Run `fn` on a thread of its own, as a key listener's callback is, and wait for it."""
    errors = []

    def runner():
        try:
            fn(*args)
        except BaseException as error:      # noqa: BLE001 -- handed back to the test
            errors.append(error)

    worker = threading.Thread(target=runner, name='fake-key-listener')
    worker.start()
    worker.join(10)
    assert not worker.is_alive()
    return errors


class FakeTray:
    """What WhisperWriterApp needs of tray.Tray, with the Qt calls left out."""

    def __init__(self):
        self.messages = []
        self.statuses = []
        self.tooltips = []

    def show_message(self, title, message):
        gui_thread.assert_gui_thread('Tray.show_message')
        self.messages.append((title, message))

    def set_status(self, status):
        gui_thread.assert_gui_thread('Tray.set_status')
        self.statuses.append(status)

    def set_tooltip(self, text):
        gui_thread.assert_gui_thread('Tray.set_tooltip')
        self.tooltips.append(text)


class FakeIndicator(QObject):
    """The REC label's entry points that an activation reaches (a QObject, like the widget:
    a signal connected to its bound method is delivered on its own thread)."""

    def __init__(self):
        super().__init__()
        self.notices = []
        self.statuses = []

    def show_notice(self, text, color, hide_ms=None, icon=None, waits=True):
        gui_thread.assert_gui_thread('RecIndicator.show_notice')
        self.notices.append(text)

    def updateStatus(self, status):
        gui_thread.assert_gui_thread('RecIndicator.updateStatus')
        self.statuses.append(status)

    def push_level(self, level):
        pass

    def push_bands(self, heights):     # #255
        pass

    def set_partial(self, take, text):     # #66 (M0)
        pass

    def set_preview(self, take, final, provisional):     # #71
        pass

    # A continuous session's transcript box (#75, #89, #108): the real methods reach
    # TranscriptBox.place, which shows or hides a window (#197).
    def set_session_text(self, text):
        gui_thread.assert_gui_thread('RecIndicator.set_session_text')
        self.statuses.append(('session_text', text))

    def end_session_text(self):
        gui_thread.assert_gui_thread('RecIndicator.end_session_text')

    def set_recognising(self, recognising):
        gui_thread.assert_gui_thread('RecIndicator.set_recognising')


class FakeResultThread(QThread):
    """Stands for ResultThread: a real QThread with its three signals, which says 'recording'
    from its own thread and then waits for stop_recording(). Remembers where it was made, which
    thread it lived in when started and which thread called what."""
    instances = []
    statusSignal = Signal(str)
    resultSignal = Signal(str)
    levelSignal = Signal(float)
    bandsSignal = Signal(object)       # #255
    partialSignal = Signal(int, str)   # #66 (M0)
    previewSignal = Signal(int, str, str)   # #71
    timingSignal = Signal(object)      # #26

    def __init__(self, local_model=None):
        super().__init__()
        self.made_on = threading.current_thread().name
        self.started_on = None
        self.home_when_started = None
        self.calls = []                  # (what, thread name)
        self._stop = threading.Event()
        FakeResultThread.instances.append(self)

    def start(self):
        self.started_on = threading.current_thread().name
        self.home_when_started = self.thread()
        super().start()

    def run(self):
        self.statusSignal.emit('recording')
        self._stop.wait(10)

    def stop_recording(self):
        self.calls.append(('stop_recording', threading.current_thread().name))
        self._stop.set()

    def end(self):
        self._stop.set()
        self.wait(5000)


class FakeContinuousRecorder(FakeResultThread):
    """Stands for ContinuousRecorder: FakeResultThread's signals and the session's own."""
    sessionEndedSignal = Signal(bool)
    recognisingSignal = Signal(int)
    takeSignal = Signal(object)


class Base(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        no_waiting(self)
        self.guard = GuiThreadGuard(self)
        FakeResultThread.instances = []
        patches = [mock.patch.object(main, name) for name in (
            'InputSimulator', 'KeyListener', 'RecIndicator', 'CorrectionPopup')]
        patches += [mock.patch.object(main, 'create_local_model'),
                    mock.patch.object(main.WhisperWriterApp, 'start_ipc_server'),
                    mock.patch.object(main.WhisperWriterApp, 'create_tray_icon'),
                    mock.patch.object(main.WhisperWriterApp, 'exit_app'),
                    mock.patch.object(main.daily_stats, 'default'),
                    mock.patch.object(main.token_rate, 'default'),
                    mock.patch.object(main, 'ResultThread', FakeResultThread),
                    mock.patch.object(main.ConfigManager, 'console_print', lambda m: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = mock.MagicMock()
        host.app = APP
        host.initialize_components()
        self.assertTrue(pump(lambda: not host._engine_loading), 'the engine was never handed over')
        # #69, #409: the popup is built once the engine has arrived, in a quiet moment; drain it while CorrectionPopup is
        # still patched, and let nothing queued outlive the test
        self.assertTrue(pump(lambda: getattr(host, 'correction_popup', None) is not None))
        self.addCleanup(setattr, host, '_shutting_down', True)
        self.addCleanup(stop_timers, host)
        # a failure's toast is a window: left open, it is counted by the next module (test_event_counter)
        self.addCleanup(lambda: close_and_delete(*filter(None, [getattr(host, 'error_toaster', None)])))
        # Everything the guard watches is on the host from here on; the host has its own
        # tray and REC label, which are the entry points that must be reached on the GUI thread.
        host.tray = FakeTray()
        host.tray_icon = mock.Mock()
        host.rec_indicator = FakeIndicator()
        self.host = host
        self.out = []
        self.set_mode('press_to_toggle')
        host.local_model = mock.Mock(name='engine')
        host._last_activation = float('-inf')
        self.remembered_on = []
        host.input_simulator = mock.Mock()
        host.input_simulator.remember_target_window.side_effect = (
            lambda: self.remembered_on.append(threading.current_thread().name))
        self.addCleanup(lambda: [t.end() for t in FakeResultThread.instances])
        # start_result_thread is deliberately not watched: it runs on the listener's thread
        for name in ('notify', 'update_tray_status', 'announce_engine_loading'):
            self.guard.watch(main.WhisperWriterApp, name)
        for name in ('show_message', 'set_status'):
            self.guard.watch(host.tray, name, f'tray.{name}')
        for name in ('show_notice', 'updateStatus'):
            self.guard.watch(host.rec_indicator, name, f'indicator.{name}')

    def set_mode(self, mode):
        self.cm.config['recording_options']['recording_mode'] = mode

    def press_on_listener_thread(self, name='on_activation'):
        self.assertEqual(on_thread(getattr(self.host, name)), [])

    def settle(self, until=None):
        if until is None:
            APP.processEvents()
            return True
        return pump(until)


class TheHostHasNoRealStore(Base):
    def test_the_token_rate_ring_is_not_the_users(self):
        from whisperwriter import token_rate
        self.assertNotIsInstance(self.host.token_rates, token_rate.TokenRateStore)


class ActivationFromTheListenerThread(Base):
    """The states of 0.2.1 where the activation refuses to record and says why."""

    def test_while_the_first_engine_loads(self):
        self.host._engine_loading = True
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: self.host.tray.messages))
        self.assertEqual([title for title, _ in self.host.tray.messages], [main.TRAY_HINT_TITLE])
        self.assertTrue(self.host.rec_indicator.notices)
        self.assertEqual(FakeResultThread.instances, [])
        self.guard.assert_clean(self)

    def test_during_an_engine_rebuild(self):
        self.host._backend_reloading = True
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: self.host.tray.messages))
        self.assertEqual(FakeResultThread.instances, [])
        self.assertEqual({c[2] for c in self.guard.called('tray.show_message')}, {True})
        self.guard.assert_clean(self)

    def test_without_a_model(self):
        self.host.local_model = None
        with mock.patch.object(main.models, 'model_missing', return_value=True):
            self.press_on_listener_thread()
            self.assertTrue(self.settle(lambda: self.host.tray.messages))
        self.assertEqual(FakeResultThread.instances, [])
        self.guard.assert_clean(self)

    def test_after_a_failed_engine_build(self):
        self.host.local_model = None
        self.host._engine_error = RuntimeError('no GPU')
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: self.host.tray.messages))
        self.assertIn('no GPU', self.host.tray.messages[0][1])
        self.guard.assert_clean(self)

    def test_a_refused_press_is_not_handled_before_the_event_loop_runs(self):
        # The press from another thread is only queued: nothing Qt has happened yet.
        self.host._backend_reloading = True
        self.press_on_listener_thread()
        self.assertEqual(self.host.tray.messages, [])
        self.assertEqual(self.guard.calls, [])
        APP.processEvents()
        self.assertEqual(len(self.host.tray.messages), 1)


class RecordingFromTheListenerThread(Base):
    """The recording itself stays on the key listener's thread: it must not wait for the GUI
    thread (a stalled one would cost the first syllable) nor run xdotool on it. None of these
    tests processes events before asserting: the GUI thread is, in effect, blocked."""
    LISTENER = 'fake-key-listener'

    def test_a_recording_starts_while_the_gui_thread_is_blocked(self):
        started = threading.Event()
        real_start = FakeResultThread.start
        FakeResultThread.start = lambda t: (real_start(t), started.set())
        self.addCleanup(setattr, FakeResultThread, 'start', real_start)
        worker = threading.Thread(target=self.host.on_activation, name=self.LISTENER)
        worker.start()
        # this thread is the GUI thread and does not process events while it waits
        self.assertTrue(started.wait(5), 'the recorder did not start without the GUI thread')
        worker.join(5)
        recorder, = FakeResultThread.instances
        self.assertEqual((recorder.made_on, recorder.started_on), (self.LISTENER, self.LISTENER))
        self.assertEqual(self.remembered_on, [self.LISTENER])    # xdotool never on the GUI thread
        self.assertEqual(self.guard.calls, [])                    # no Qt entry point ran yet

    def test_the_recorder_lives_in_the_gui_thread_once_started(self):
        self.press_on_listener_thread()
        recorder, = FakeResultThread.instances
        self.assertEqual(recorder.home_when_started, APP.thread())

    def test_the_recorders_status_reaches_the_tray_and_the_label_on_the_gui_thread(self):
        self.press_on_listener_thread()
        self.assertEqual((self.host.tray.statuses, self.host.rec_indicator.statuses), ([], []))
        self.assertTrue(self.settle(lambda: self.host.tray.statuses
                                    and self.host.rec_indicator.statuses))
        self.assertEqual((self.host.tray.statuses, self.host.rec_indicator.statuses),
                         (['recording'], ['recording']))
        self.assertEqual({c[2] for c in self.guard.called('tray.set_status')}, {True})
        self.guard.assert_clean(self)

    def test_a_release_ends_a_hold_take_while_the_gui_thread_is_blocked(self):
        self.set_mode('hold_to_record')
        self.press_on_listener_thread('on_activation')
        self.press_on_listener_thread('on_deactivation')
        self.assertEqual(FakeResultThread.instances[0].calls,
                         [('stop_recording', self.LISTENER)])

    def test_a_second_press_ends_a_toggle_take_while_the_gui_thread_is_blocked(self):
        self.press_on_listener_thread()
        self.host._last_activation = float('-inf')       # past the grace window
        self.press_on_listener_thread()
        self.assertEqual(len(FakeResultThread.instances), 1)
        self.assertEqual(FakeResultThread.instances[0].calls,
                         [('stop_recording', self.LISTENER)])

    def test_a_refusal_still_waits_for_the_gui_thread_but_a_recording_does_not(self):
        self.host._backend_reloading = True
        self.press_on_listener_thread()
        self.assertEqual(self.host.tray.messages, [])    # queued, not shown
        self.host._backend_reloading = False
        self.host._last_activation = float('-inf')
        self.press_on_listener_thread()
        self.assertEqual(len(FakeResultThread.instances), 1)    # started at once
        self.assertEqual(self.host.tray.messages, [])
        APP.processEvents()
        self.assertEqual(len(self.host.tray.messages), 1)
        self.guard.assert_clean(self)

    def test_the_grace_window_is_judged_on_the_listener_thread(self):
        self.press_on_listener_thread()
        self.press_on_listener_thread()                  # a bounce: inside the grace window
        self.assertEqual(len(FakeResultThread.instances), 1)
        self.assertEqual(FakeResultThread.instances[0].calls, [])


class ContinuousSessionFromTheListenerThread(Base):
    """#197: in continuous mode the press that starts a session cleared the transcript box from
    the key listener's thread (RecIndicator.set_session_text -> TranscriptBox.place -> hide()).
    On Windows that thread is the low-level keyboard hook, and hiding a window from it waits for
    the GUI thread: with the previous session's paste in progress the program deadlocked. The
    press must start the session without touching the label, and the label hears of it on the
    GUI thread."""
    LISTENER = 'fake-key-listener'

    def setUp(self):
        super().setUp()
        self.set_mode('continuous')
        patcher = mock.patch.object(main, 'ContinuousRecorder', FakeContinuousRecorder)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('set_session_text', 'end_session_text', 'set_recognising'):
            self.guard.watch(self.host.rec_indicator, name, f'indicator.{name}')

    def test_a_session_starts_without_touching_the_label_on_the_listener_thread(self):
        self.press_on_listener_thread()
        recorder, = FakeResultThread.instances
        self.assertIsInstance(recorder, FakeContinuousRecorder)
        self.assertEqual(recorder.started_on, self.LISTENER)
        self.assertEqual(self.guard.calls, [])           # nothing Qt ran yet, on any thread
        self.guard.assert_clean(self)

    def test_the_box_is_cleared_on_the_gui_thread_before_the_session_says_recording(self):
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: 'recording' in self.host.rec_indicator.statuses))
        self.assertEqual(self.host.rec_indicator.statuses, [('session_text', ''), 'recording'])
        self.assertEqual({c[2] for c in self.guard.called('indicator.set_session_text')}, {True})
        self.guard.assert_clean(self)

    def test_a_new_session_while_the_last_one_is_still_being_pasted(self):
        # The reported case: the previous session is over (its recorder returned) and its paste
        # is still on the typing worker when the hotkey goes down again.
        self.press_on_listener_thread()
        FakeResultThread.instances[0].end()
        self.host._last_activation = float('-inf')       # past the grace window
        self.press_on_listener_thread()
        self.assertEqual(len(FakeResultThread.instances), 2)
        self.assertEqual(self.guard.calls, [])
        self.assertTrue(self.settle(lambda: self.host.rec_indicator.statuses.count('recording') == 2))
        self.guard.assert_clean(self)


class WorkersReachTheGuiThroughTheSameMechanism(Base):
    def test_an_engine_rebuild_finishes_on_the_gui_thread(self):
        self.host.local_model = None
        self.host.reload_backend()
        self.assertTrue(self.settle(lambda: not self.host._backend_reloading))
        self.assertEqual(self.guard.called('tray.set_status')[-1][2], True)
        self.assertEqual(self.host.tray.statuses[-1], 'idle')
        self.guard.assert_clean(self)

    def test_a_failed_rebuild_notice_is_shown_on_the_gui_thread(self):
        self.host.local_model = None
        # (whisper-server is there, wherever this runs)
        with mock.patch.object(main, 'create_local_model', side_effect=RuntimeError('boom')), \
                mock.patch.object(main.shipped_files, 'missing', return_value=[]):
            self.host.reload_backend()
            self.assertTrue(self.settle(lambda: not self.host._backend_reloading))
        self.assertIn('boom', self.host.tray.messages[-1][1])
        self.guard.assert_clean(self)

    def test_a_backend_notice_raised_on_an_engine_thread_is_queued(self):
        self.host.attach_backend_notices()
        engine = self.host.local_model
        notifier = engine.set_notifier.call_args.args[0]
        self.assertEqual(on_thread(notifier, 'T', 'from the transcription thread'), [])
        self.assertEqual(self.host.tray.messages, [])
        self.assertTrue(self.settle(lambda: self.host.tray.messages))
        self.assertEqual(self.host.tray.messages[-1], ('T', 'from the transcription thread'))
        self.guard.assert_clean(self)

    def test_the_updater_worker_signals_are_queued_to_the_gui_thread(self):
        from whisperwriter import update_ui
        seen = []
        controller = update_ui.UpdateController(
            lambda title, message: seen.append((threading.current_thread().name, title)),
            lambda: None, auto_check=False, upd=None, reason='test')
        self.addCleanup(controller.deleteLater)
        # the worker's done() is an emit; the slot is the controller's own
        from whisperwriter import updater
        done = threading.Event()
        worker = updater.Worker(lambda: (_ for _ in ()).throw(updater.UpdateError('offline')),
                                lambda result, error: (
                                    controller.checkFinished.emit(result, error, True),
                                    done.set()))
        controller.updater = mock.Mock(installed='1.0')
        worker.start()
        self.assertTrue(done.wait(10))
        self.assertTrue(pump(lambda: seen))
        self.assertEqual({thread for thread, _ in seen}, {GUI})


class TheGuardItself(Base):
    """The negative control: the helper must see a call that is NOT on the GUI thread."""

    def test_a_direct_call_from_another_thread_is_a_violation(self):
        errors = on_thread(self.host.notify, 'T', 'direct')
        self.assertEqual([type(e) for e in errors], [AssertionError])
        self.assertEqual(self.guard.violations[0][0], 'WhisperWriterApp.notify')
        self.assertEqual(gui_thread.violations[0][0], 'WhisperWriterApp.notify')
        self.assertEqual(self.host.tray.messages, [])      # and it never reached the tray
        del self.guard.violations[:]
        del gui_thread.violations[:]

    def test_the_check_passes_on_the_gui_thread_and_is_off_unless_strict(self):
        gui_thread.assert_gui_thread('here')
        self.assertTrue(gui_thread.is_gui_thread())
        gui_thread.strict = False
        self.assertEqual(on_thread(gui_thread.assert_gui_thread, 'quiet'), [])
        self.assertEqual(gui_thread.violations, [])

    def test_the_gui_thread_is_the_applications_thread(self):
        # the assumption _run_on_gui makes: the QApplication lives on Python's main thread
        from PySide6.QtCore import QThread
        self.assertIs(threading.current_thread(), threading.main_thread())
        self.assertEqual(QThread.currentThread(), APP.thread())

    def test_the_real_tray_entry_points_carry_the_check(self):
        real = tray_module.Tray.__new__(tray_module.Tray)
        real.icon = mock.Mock()
        real.icons = {'idle': mock.Mock()}
        for call in (lambda: real.show_message('T', 'M'), lambda: real.set_status('idle'),
                     lambda: real.set_tooltip('x')):
            errors = on_thread(call)
            self.assertEqual([type(e) for e in errors], [AssertionError])
        real.icon.showMessage.assert_not_called()
        del gui_thread.violations[:]


if __name__ == '__main__':
    unittest.main()
