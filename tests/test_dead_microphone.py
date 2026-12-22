# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A microphone that opens but never delivers audio (issue #76): on Windows the PS4 controller's
headset jack became the default input, the stream opened, no callback ever came, and the
take could not be stopped -- `stop()` waited on the stuck thread in the GUI thread, so the whole
app froze until the controller was unplugged.

What is proved here:
  (a) the push-to-talk loop wakes on a timeout, so `stop_recording()` and `stop()` end a take
      whose device is silent;
  (b) the no-audio watchdog: no callback at all within NO_AUDIO_TIMEOUT_S of the stream's start
      ends the take with a microphone error that names the device (both recorders);
  (c) the `dead-mic` kind of the dev switch (`--simulate-error dead-mic`, #69) makes a stream that
      opens and never calls back, once, so the above can be shown without the controller;
  (d) the sentences of the new error code, in English and zh-TW.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_dead_microphone
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import math
import os
import sys
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import error_log  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import simulate  # noqa: E402
from whisperwriter.result_thread import ContinuousRecorder, NoAudioError, ResultThread  # noqa: E402
from rewrite_specs.test_result_thread_spec import Base as TakeBase  # noqa: E402
from rewrite_specs.test_result_thread_spec import block  # noqa: E402
from test_continuous_recording import FakeVadModule  # noqa: E402
from test_error_reporting import LogMixin  # noqa: E402

DEVICE = 'Wireless Controller'
BOUND_S = 5.0           # every real wait in this file is bounded


class DeadSd:
    """Fake `sounddevice` whose stream opens and never calls back."""

    def __init__(self):
        self.entered = 0
        self.exited = 0

    def InputStream(self, **kwargs):
        self.kwargs = kwargs
        return self

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *exc):
        self.exited += 1
        return False

    def query_devices(self, device=None, kind=None):
        return {'name': DEVICE, 'max_input_channels': 1}


class ScriptedEvent:
    """A `threading.Event` stand-in for the recording loop whose wait() times out every time
    (returns False, the device is silent), except where `actions` says what happens on the Nth
    wait: ('audio', block) delivers a callback, ('stop',) calls `stop_recording`."""

    def __init__(self, thread, sd, actions=()):
        self.thread = thread
        self.sd = sd
        self.actions = dict(actions)
        self.waits = 0
        self.timeouts = []
        self.callback = None

    def factory(self):
        scripted = self

        class Event:
            def set(self):
                pass

            def clear(self):
                pass

            def wait(self, timeout=None):
                scripted.waits += 1
                scripted.timeouts.append(timeout)
                if scripted.waits > 1000:
                    raise AssertionError('the loop did not end')
                action = scripted.actions.get(scripted.waits)
                if action is None:
                    return False
                if action[0] == 'stop':
                    scripted.thread.stop_recording()
                elif action[0] == 'cancel':
                    scripted.thread._set_flag('is_running', False)
                elif action[0] == 'audio':
                    scripted.sd.kwargs['callback'](action[1], len(action[1]), None, None)
                    return True
                return False

        return Event


class PushToTalk(LogMixin, TakeBase):
    recording = {'recording_mode': 'press_to_toggle'}

    def setUp(self):
        super().setUp()
        self.use_a_log()
        self.sd = DeadSd()

    def run_dead(self, thread, actions=()):
        self.events = ScriptedEvent(thread, self.sd, actions)
        with mock.patch.object(rt_mod, 'sd', self.sd), \
                mock.patch.object(rt_mod, 'Event', self.events.factory()), \
                mock.patch.object(rt_mod.traceback, 'print_exc'):
            thread.run()

    # -- (a) -----------------------------------------------------------------------------------
    def test_the_wait_has_a_timeout_so_stop_recording_ends_a_silent_take(self):
        t = self.make()
        self.run_dead(t, {3: ('stop',)})
        self.assertEqual(self.events.waits, 3)
        self.assertTrue(all(timeout is not None and timeout > 0 for timeout in self.events.timeouts),
                        self.events.timeouts)
        self.assertEqual(self.statuses, ['recording', 'idle'])
        self.assertEqual(self.log.entries(), [], 'ending a silent take in time is no failure')
        self.assertEqual((self.sd.entered, self.sd.exited), (1, 1))

    def test_the_timeout_is_the_continuous_recorders(self):
        self.assertEqual(ResultThread.LISTEN_TIMEOUT_S, ContinuousRecorder.LISTEN_TIMEOUT_S)
        t = self.make()
        self.run_dead(t, {1: ('stop',)})
        self.assertEqual(self.events.timeouts, [ResultThread.LISTEN_TIMEOUT_S])

    def test_a_cancel_ends_a_silent_take_without_a_word(self):
        t = self.make()
        self.run_dead(t, {2: ('cancel',)})
        self.assertEqual(self.statuses, ['recording'])      # stop() itself says 'idle'
        self.assertEqual(self.results, [])
        self.assertEqual(self.log.entries(), [])

    # -- (b) -----------------------------------------------------------------------------------
    def test_no_audio_within_the_limit_ends_the_take_with_a_microphone_error(self):
        t = self.make()
        self.run_dead(t)
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('microphone', 'no-audio'))
        self.assertEqual(entry['stage'], 'recording')
        self.assertEqual(entry['device'], DEVICE)
        self.assertEqual(self.statuses, ['recording', 'error'])
        self.assertEqual(self.results, [''])
        self.assertEqual(self.transcribe_calls, [])
        self.assertEqual((self.sd.entered, self.sd.exited), (1, 1), 'the stream is closed')
        # the limit is a time, counted in the waits that timed out
        waited_s = self.events.waits * ResultThread.LISTEN_TIMEOUT_S
        self.assertGreaterEqual(waited_s, rt_mod.NO_AUDIO_TIMEOUT_S)
        self.assertLess(waited_s, rt_mod.NO_AUDIO_TIMEOUT_S + 2 * ResultThread.LISTEN_TIMEOUT_S)

    def test_the_error_names_the_default_device_too(self):
        t = self.make()
        with mock.patch.object(rt_mod, 'resolve_input_device', lambda value: None):
            self.sd.query_devices = lambda device=None, kind=None: {'name': 'Default Mic'}
            self.run_dead(t)
        self.assertEqual(self.log.entries()[0]['device'], 'Default Mic')

    def test_a_device_whose_name_cannot_be_read_still_gets_the_error(self):
        t = self.make()

        def broken(device=None, kind=None):
            raise OSError('PortAudio is gone')
        self.sd.query_devices = broken
        self.run_dead(t)
        entry, = self.log.entries()
        self.assertEqual(entry['code'], 'no-audio')
        self.assertFalse(entry.get('device'))

    def test_a_stream_that_delivered_audio_is_not_dead(self):
        # it went quiet after one block: the user can still stop it, and nothing is reported
        t = self.make()
        self.run_dead(t, {1: ('audio', block(1000)), 30: ('stop',)})
        self.assertEqual(self.log.entries(), [])
        self.assertEqual(self.statuses, ['recording', 'idle'])    # one block: too short to keep

    def test_the_limit_counts_from_the_stream_not_from_a_previous_take(self):
        first, second = self.make(), self.make()
        self.run_dead(first)
        self.run_dead(second)
        self.assertEqual([e['code'] for e in self.log.entries()], ['no-audio', 'no-audio'])

    # -- (a) with real threads -------------------------------------------------------------------
    def test_stop_returns_on_a_silent_device(self):
        # The incident itself: stop() waits for the thread, and the thread never woke up.
        t = self.make()
        with self.silent_thread(t):
            stopper = threading.Thread(target=t.stop)
            stopper.start()
            stopper.join(BOUND_S)
            hung = stopper.is_alive()
            if hung:                    # let the thread go, whatever the verdict
                self.release(t)
                stopper.join(BOUND_S)
        self.assertFalse(hung, 'stop() is stuck on a device that delivers nothing')
        self.assertTrue(t.wait(1000))

    def test_stop_recording_ends_a_silent_take_in_time(self):
        t = self.make()
        with self.silent_thread(t):
            t.stop_recording()
            finished = t.wait(int(BOUND_S * 1000))
            if not finished:
                self.release(t)
        self.assertTrue(finished, 'the take did not end after stop_recording()')
        self.assertEqual(self.sd.exited, 1)

    @contextlib.contextmanager
    def silent_thread(self, thread):
        """`thread` running on a device that never delivers, the watchdog out of the way and the
        loop's wait short; the events it waits on are kept so a hung loop can be set free."""
        self.events_made = []
        made = self.events_made

        class TrackedEvent(threading.Event):
            def __init__(self):
                super().__init__()
                made.append(self)

        with mock.patch.object(rt_mod, 'sd', self.sd), \
                mock.patch.object(rt_mod, 'Event', TrackedEvent), \
                mock.patch.object(rt_mod, 'NO_AUDIO_TIMEOUT_S', 3600), \
                mock.patch.object(ResultThread, 'LISTEN_TIMEOUT_S', 0.02):
            thread.start()
            self.wait_for(lambda: self.sd.entered == 1)
            yield

    def release(self, thread):
        """Free a loop that waits without a timeout (what a broken fix leaves behind)."""
        thread._set_flag('is_running', False)
        for event in self.events_made:
            event.set()
        thread.wait(1000)

    def wait_for(self, condition):
        done = threading.Event()
        for _ in range(int(BOUND_S / 0.005)):
            if condition():
                return
            done.wait(0.005)
        raise AssertionError('timed out')

    # -- (c) -----------------------------------------------------------------------------------
    def test_the_dead_mic_switch_replaces_the_stream_once(self):
        class RealStream(DeadSd):
            def InputStream(self, **kwargs):
                raise AssertionError('the simulated take opened the real stream')

        self.sd = RealStream()
        simulate.arm('dead-mic')
        self.addCleanup(simulate.disarm)
        t = self.make()
        self.run_dead(t)
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('microphone', 'no-audio'))
        self.assertEqual(simulate.armed(), [], 'it fires once')

    def test_without_the_switch_the_real_stream_is_used(self):
        t = self.make()
        self.run_dead(t, {1: ('stop',)})
        self.assertEqual(self.sd.entered, 1)


class Continuous(LogMixin, unittest.TestCase):
    """The continuous recorder had no stuck stop (it already wakes on a timeout) but it showed REC
    for a stream that says nothing, for ever: the same watchdog."""

    def setUp(self):
        self.use_a_log()
        self.sd = DeadSd()
        cm = rt_mod.ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.cm = cm
        patches = [
            mock.patch.object(rt_mod.ConfigManager, '_instance', cm),
            mock.patch.object(rt_mod.ConfigManager, 'console_print', lambda m: None),
            mock.patch.object(rt_mod, 'sd', self.sd),
            mock.patch.object(rt_mod, 'webrtcvad', FakeVadModule()),
            mock.patch.object(rt_mod, 'resolve_input_device', lambda value: 7),
            mock.patch.object(rt_mod.traceback, 'print_exc'),
            mock.patch.object(rt_mod, 'NO_AUDIO_TIMEOUT_S', 0.2),
            mock.patch.object(ContinuousRecorder, 'LISTEN_TIMEOUT_S', 0.02),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def run_recorder(self):
        recorder = ContinuousRecorder('MODEL')
        statuses = []
        recorder.statusSignal.connect(statuses.append)
        recorder.start()
        self.assertTrue(recorder.wait(int(BOUND_S * 1000)), 'the session did not end by itself')
        APP.processEvents()
        return recorder, statuses

    def test_a_silent_stream_ends_the_session_with_a_microphone_error(self):
        _, statuses = self.run_recorder()
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['code']), ('microphone', 'no-audio'))
        self.assertEqual(entry['device'], DEVICE)
        self.assertEqual(statuses, ['recording', 'error'])
        self.assertEqual(self.sd.exited, 1)

    def test_a_stream_that_spoke_is_left_alone_when_it_goes_quiet(self):
        recorder = ContinuousRecorder('MODEL')
        statuses = []
        recorder.statusSignal.connect(statuses.append)
        recorder.start()
        done = threading.Event()
        for _ in range(int(BOUND_S / 0.005)):
            if self.sd.entered:
                break
            done.wait(0.005)
        self.sd.kwargs['callback'](block(0), 480, None, None)
        done.wait(0.5)                       # more than twice the limit of silence
        self.assertTrue(recorder.isRunning())
        recorder.stop_recording()
        self.assertTrue(recorder.wait(int(BOUND_S * 1000)))
        self.assertEqual(self.log.entries(), [])
        self.assertNotIn('error', statuses)

    def test_the_dead_mic_switch_works_here_too(self):
        class RealStream(DeadSd):
            def InputStream(self, **kwargs):
                raise AssertionError('the simulated session opened the real stream')

        rt_mod.sd = RealStream()            # restored by the patch in setUp
        simulate.arm('dead-mic')
        self.addCleanup(simulate.disarm)
        _, statuses = self.run_recorder()
        self.assertEqual([e['code'] for e in self.log.entries()], ['no-audio'])
        self.assertEqual(simulate.armed(), [])


class Switch(unittest.TestCase):
    def tearDown(self):
        simulate.disarm()

    def test_dead_mic_is_a_kind_the_command_line_accepts(self):
        self.assertIn('dead-mic', simulate.KINDS)
        self.assertEqual(simulate.parse(['--simulate-error', 'dead-mic'], {}), ['dead-mic'])
        self.assertEqual(simulate.parse([], {'WHISPERNIB_SIMULATE_ERROR': 'paste,dead-mic'}),
                         ['paste', 'dead-mic'])

    def test_take_spends_an_armed_kind_once(self):
        self.assertFalse(simulate.take('dead-mic'))
        simulate.arm('dead-mic')
        self.assertTrue(simulate.take('dead-mic'))
        self.assertFalse(simulate.take('dead-mic'))

    def test_take_leaves_the_other_kinds_alone(self):
        simulate.arm('paste')
        self.assertFalse(simulate.take('dead-mic'))
        self.assertEqual(simulate.armed(), ['paste'])

    def test_the_dead_stream_opens_and_never_calls_back(self):
        calls = []
        with simulate.DeadInputStream(samplerate=16000, callback=lambda *a: calls.append(a)):
            threading.Event().wait(0.05)
        self.assertEqual(calls, [])

    def test_the_error_sites_do_not_raise_for_it(self):
        # `fire()` is for the kinds that raise; dead-mic is not one of them
        simulate.arm('dead-mic')
        simulate.fire('paste', 'network')
        self.assertEqual(simulate.armed(), ['dead-mic'])


class Sentences(unittest.TestCase):
    """zh-TW is installed for this module (zh_tw_module above)."""

    ENTRY = {'category': 'microphone', 'code': 'no-audio', 'device': DEVICE}

    def test_the_error_classifies_as_no_audio(self):
        error = NoAudioError(DEVICE)
        self.assertEqual(error_log.classify(error, stage='recording'), ('microphone', 'no-audio'))
        self.assertEqual(error.device, DEVICE)

    def test_a_stream_that_cannot_be_opened_stays_the_general_microphone_error(self):
        self.assertEqual(error_log.classify(OSError('no such device'), stage='recording'),
                         ('microphone', 'microphone'))

    def test_the_entry_keeps_the_device(self):
        entry = error_log.ErrorLog(os.devnull).make_entry(NoAudioError(DEVICE), stage='recording')
        self.assertEqual(entry['device'], DEVICE)
        other = error_log.ErrorLog(os.devnull).make_entry(OSError('x'), stage='recording')
        self.assertNotIn('device', other)

    def test_the_toast_says_what_happened_and_which_device_in_zh_tw(self):
        self.assertEqual(error_log.entry_title(self.ENTRY), '麥克風沒有收到聲音')
        self.assertEqual(error_log.entry_hint(self.ENTRY),
                         f'「{DEVICE}」，請確認或在設定中選擇其他麥克風')

    def test_the_table_names_the_device(self):
        self.assertIn(DEVICE, error_log.entry_summary(self.ENTRY))
        self.assertIn(DEVICE, error_log.entry_advice(self.ENTRY))
        self.assertNotIn('{', error_log.entry_summary(self.ENTRY))

    def test_without_a_name_nothing_is_left_unfilled(self):
        entry = {'category': 'microphone', 'code': 'no-audio'}
        for say in (error_log.entry_summary, error_log.entry_advice, error_log.entry_hint):
            self.assertNotIn('{', say(entry))

    def test_the_label_says_microphone_error(self):
        self.assertEqual(error_log.category_label('microphone'), '麥克風錯誤')

    def test_the_limit_is_two_seconds(self):
        self.assertEqual(rt_mod.NO_AUDIO_TIMEOUT_S, 2.0)
        self.assertTrue(math.isclose(rt_mod.LISTEN_TIMEOUT_S, 0.25))


if __name__ == '__main__':
    unittest.main()
