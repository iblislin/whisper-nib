# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#52: Qt objects (the tray icon, the REC label, a QThread's affinity) are only ever touched on
the GUI thread. The key listener's callbacks run on pynput's or evdev's own thread, so they are
driven here from a real threading.Thread, in every state an activation can meet, and every Qt
entry point on the way must run on the GUI thread, once the event queue is processed.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_gui_thread_routing
"""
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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import gui_thread  # noqa: E402
import main  # noqa: E402
import tray as tray_module  # noqa: E402
from gui_thread_support import GuiThreadGuard  # noqa: E402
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


class FakeIndicator:
    """The REC label's entry points that an activation reaches."""

    def __init__(self):
        self.notices = []
        self.statuses = []

    def show_notice(self, text, color, hide_ms=None, icon=None):
        gui_thread.assert_gui_thread('RecIndicator.show_notice')
        self.notices.append(text)

    def updateStatus(self, status):
        gui_thread.assert_gui_thread('RecIndicator.updateStatus')
        self.statuses.append(status)

    def push_level(self, level):
        pass


class FakeResultThread:
    """Stands for ResultThread: remembers the thread it was made and started on."""
    instances = []

    def __init__(self, local_model=None):
        self.made_on = threading.current_thread().name
        self.made_on_gui = gui_thread.is_gui_thread()
        self.started_on_gui = None
        self.calls = []
        self.running = False
        FakeResultThread.instances.append(self)

    def start(self):
        self.started_on_gui = gui_thread.is_gui_thread()
        self.running = True

    def isRunning(self):
        return self.running

    def stop_recording(self):
        self.calls.append('stop_recording')

    def __getattr__(self, name):
        # statusSignal.connect(...) and friends
        if name.endswith('Signal') or name == 'finished':
            return mock.Mock()
        raise AttributeError(name)


class Base(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        self.guard = GuiThreadGuard(self)
        FakeResultThread.instances = []
        patches = [mock.patch.object(main, name) for name in (
            'InputSimulator', 'KeyListener', 'RecIndicator', 'CorrectionPopup')]
        patches += [mock.patch.object(main, 'create_local_model'),
                    mock.patch.object(main.WhisperWriterApp, 'start_ipc_server'),
                    mock.patch.object(main.WhisperWriterApp, 'create_tray_icon'),
                    mock.patch.object(main.WhisperWriterApp, 'exit_app'),
                    mock.patch.object(main.daily_stats, 'default'),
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
        for name in ('notify', 'update_tray_status', 'start_result_thread', 'announce_engine_loading'):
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
    def test_the_recorder_thread_is_made_and_started_on_the_gui_thread(self):
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: FakeResultThread.instances))
        recorder, = FakeResultThread.instances
        self.assertEqual((recorder.made_on, recorder.made_on_gui, recorder.started_on_gui),
                         (GUI, True, True))
        self.guard.assert_clean(self)

    def test_a_release_after_a_press_is_handled_after_it(self):
        # hold_to_record: if the release were handled on the listener thread at once, it would
        # find no recorder yet (the press is still queued) and the take would never end.
        self.set_mode('hold_to_record')
        self.press_on_listener_thread('on_activation')
        self.press_on_listener_thread('on_deactivation')
        self.assertTrue(self.settle(lambda: FakeResultThread.instances
                                    and FakeResultThread.instances[0].calls))
        self.assertEqual(FakeResultThread.instances[0].calls, ['stop_recording'])
        self.guard.assert_clean(self)

    def test_a_second_press_ends_a_toggle_take(self):
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: FakeResultThread.instances))
        self.host._last_activation = float('-inf')       # past the grace window
        self.press_on_listener_thread()
        self.assertTrue(self.settle(lambda: FakeResultThread.instances[0].calls))
        self.assertEqual(len(FakeResultThread.instances), 1)
        self.guard.assert_clean(self)

    def test_the_grace_window_still_judges_on_the_listener_thread(self):
        self.press_on_listener_thread()
        self.press_on_listener_thread()                  # a bounce: inside the grace window
        self.settle()
        self.assertEqual(len(FakeResultThread.instances), 1)
        self.assertEqual(FakeResultThread.instances[0].calls, [])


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
        with mock.patch.object(main, 'create_local_model', side_effect=RuntimeError('boom')):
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
        import update_ui
        seen = []
        controller = update_ui.UpdateController(
            lambda title, message: seen.append((threading.current_thread().name, title)),
            lambda: None, auto_check=False, upd=None, reason='test')
        self.addCleanup(controller.deleteLater)
        # the worker's done() is an emit; the slot is the controller's own
        import updater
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
