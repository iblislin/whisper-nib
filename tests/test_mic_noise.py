# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
mic_noise (#150): what several takes' verdicts mean, the warning, the 「診斷」 row, and how main.py
hooks the check in (after the paste, off the GUI thread, never in the way of a dictation).

The detector itself is tests/test_mic_clicks.py; here it is replaced by a script of verdicts, except
in the hook tests that only need something that can be told apart.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_mic_noise
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import logging
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject, QThread  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from wait_support import assert_within, sleep_pump  # noqa: E402
from whisperwriter import diagnostics  # noqa: E402
from whisperwriter import i18n  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter import mic_clicks  # noqa: E402
from whisperwriter import mic_noise  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter.continuous_session import SessionBuffer  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

NOISY, CLEAN, UNCHECKED = 'noisy', 'clean', 'unchecked'
AUDIO = np.zeros(16000 * 3, dtype=np.int16)


def setUpModule():  # noqa: N802
    i18n.uninstall()        # the English source strings, whatever an earlier module installed


def report(noisy):
    return mic_clicks.ClickReport(60.0 if noisy else 1.0, 10.0, 15.0, 6.0)


class Script:
    """An `analyse` that answers the verdicts it is given, one per take, in order."""

    def __init__(self, *verdicts):
        self.verdicts = list(verdicts)
        self.threads = []

    def __call__(self, samples, sample_rate):
        self.threads.append(threading.current_thread())
        verdict = self.verdicts.pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        return None if verdict == UNCHECKED else report(verdict == NOISY)


class Watched:
    """A watch fed with a script; `warnings` collects what on_warning was called with."""

    def __init__(self, test, *verdicts):
        self.warnings = []
        self.script = Script(*verdicts)
        self.watch = mic_noise.MicNoiseWatch(on_warning=self.warnings.append, analyse=self.script)
        test.addCleanup(self.watch.close)

    def run(self):
        for _ in range(len(self.script.verdicts)):
            self.watch.submit(AUDIO, 16000)
        self.watch.wait()
        return self


class WhenTheWarningComes(unittest.TestCase):
    def test_three_noisy_takes_in_a_row_warn_once(self):
        watched = Watched(self, NOISY, NOISY, NOISY).run()
        self.assertEqual(watched.warnings, [3])

    def test_two_noisy_takes_do_not(self):
        self.assertEqual(Watched(self, NOISY, NOISY).run().warnings, [])

    def test_more_noisy_takes_in_the_same_episode_do_not_warn_again(self):
        watched = Watched(self, *[NOISY] * 7).run()
        self.assertEqual(watched.warnings, [3])
        self.assertEqual(watched.watch.snapshot(), {'checked': True, 'run': 7, 'noisy': True})

    def test_a_clean_take_resets_the_row(self):
        watched = Watched(self, NOISY, NOISY, CLEAN, NOISY, NOISY).run()
        self.assertEqual(watched.warnings, [])
        self.assertEqual(watched.watch.snapshot()['run'], 2)

    def test_a_clean_take_ends_the_episode_and_a_later_one_warns_again(self):
        watched = Watched(self, *[NOISY] * 4, CLEAN, *[NOISY] * 3).run()
        self.assertEqual(watched.warnings, [3, 3])

    def test_a_take_not_checked_changes_nothing(self):
        watched = Watched(self, NOISY, UNCHECKED, NOISY, UNCHECKED, UNCHECKED, NOISY).run()
        self.assertEqual(watched.warnings, [3], 'it neither broke the row nor counted in it')
        # ... and does not end an episode that is on
        watched = Watched(self, *[NOISY] * 3, UNCHECKED, NOISY).run()
        self.assertEqual(watched.warnings, [3])
        self.assertEqual(watched.watch.snapshot(), {'checked': True, 'run': 4, 'noisy': True})

    def test_the_warning_is_made_on_the_watch_s_thread_in_take_order(self):
        thread_of_warning = []
        script = Script(NOISY, NOISY, NOISY)
        watch = mic_noise.MicNoiseWatch(
            on_warning=lambda run: thread_of_warning.append(threading.current_thread()),
            analyse=script)
        self.addCleanup(watch.close)
        for _ in range(3):
            watch.submit(AUDIO, 16000)
        watch.wait()
        self.assertEqual(len(thread_of_warning), 1)
        self.assertIsNot(thread_of_warning[0], threading.current_thread())
        self.assertIs(thread_of_warning[0], script.threads[0])


class TheState(unittest.TestCase):
    def test_nothing_checked_yet(self):
        watch = Watched(self).watch
        self.assertEqual(watch.snapshot(), {'checked': False, 'run': 0, 'noisy': False})

    def test_takes_that_are_not_checked_leave_it_unchecked(self):
        watched = Watched(self, UNCHECKED, UNCHECKED).run()
        self.assertFalse(watched.watch.snapshot()['checked'])

    def test_a_clean_take_makes_it_checked_and_quiet(self):
        watched = Watched(self, CLEAN).run()
        self.assertEqual(watched.watch.snapshot(), {'checked': True, 'run': 0, 'noisy': False})

    def test_one_or_two_noisy_takes_are_not_yet_a_noise(self):
        watched = Watched(self, NOISY, NOISY).run()
        self.assertEqual(watched.watch.snapshot(), {'checked': True, 'run': 2, 'noisy': False})

    def test_the_program_s_snapshot_without_a_watch_says_nothing_checked(self):
        mic_noise.set_current(None)
        self.assertFalse(mic_noise.snapshot()['checked'])
        watched = Watched(self, NOISY, NOISY, NOISY).run()
        mic_noise.set_current(watched.watch)
        self.addCleanup(mic_noise.set_current, None)
        self.assertTrue(mic_noise.snapshot()['noisy'])


class TheDiagnosticsRow(unittest.TestCase):
    def test_the_three_texts(self):
        self.assertEqual(mic_noise.describe({'checked': False}), 'No recording checked yet')
        self.assertEqual(mic_noise.describe({'checked': True, 'run': 0, 'noisy': False}),
                         'No regular noise')
        noisy = mic_noise.describe({'checked': True, 'run': 5, 'noisy': True})
        self.assertIn('in a row: 5', noisy)
        self.assertIn('plug it in again', noisy)

    def test_one_or_two_noisy_takes_show_the_count_without_the_advice(self):
        for run in (1, 2):
            with self.subTest(run=run):
                shown = mic_noise.describe({'checked': True, 'run': run, 'noisy': False})
                self.assertIn(f'in a row: {run}', shown)
                self.assertNotIn('plug it in again', shown)
                self.assertNotEqual(shown, 'No regular noise')

    def test_the_page_has_the_row_and_the_copied_text_too(self):
        runtime = {'mic_noise': {'checked': True, 'run': 4, 'noisy': True}}
        rows = dict(diagnostics.environment_rows(None, runtime))
        self.assertIn('in a row: 4', rows['Microphone noise'])
        quiet = dict(diagnostics.environment_rows(None, {}))
        self.assertEqual(quiet['Microphone noise'], 'No recording checked yet')
        sections = [(diagnostics.ENVIRONMENT_SECTION, diagnostics.environment_rows(None, runtime))]
        self.assertIn('Microphone noise: Regular clicking noise, recordings in a row: 4',
                      diagnostics.as_text(sections))

    def test_collect_current_reads_the_program_s_watch(self):
        watched = Watched(self, NOISY, NOISY, NOISY).run()
        mic_noise.set_current(watched.watch)
        self.addCleanup(mic_noise.set_current, None)
        sections = diagnostics.collect_current({}, {})
        rows = dict(next(r for t, r in sections if t == diagnostics.ENVIRONMENT_SECTION))
        self.assertIn('in a row: 3', rows['Microphone noise'])


class TheTexts(unittest.TestCase):
    def test_the_notification_in_traditional_chinese(self):
        self.assertEqual(i18n.translate_in('zh_TW', 'mic_noise', mic_noise.WARNING_TITLE),
                         '麥克風有規律的雜音')
        self.assertEqual(i18n.translate_in('zh_TW', 'mic_noise', mic_noise.WARNING_TEXT),
                         '最近幾段錄音都有規律的爆音，可能會影響辨識。請把麥克風拔掉再重新插上。')

    def test_the_page_texts_are_translated_too(self):
        for text in ('Microphone noise', 'No recording checked yet', 'No regular noise'):
            with self.subTest(text=text):
                self.assertNotEqual(i18n.translate_in('zh_TW', 'diagnostics', text), text)
        for text in ('Regular clicking noise, recordings in a row: {n}',
                     'Regular clicking noise, recordings in a row: {n}. Unplug the microphone and '
                     'plug it in again.'):
            shown = i18n.translate_in('zh_TW', 'diagnostics', text)
            self.assertNotEqual(shown, text)
            self.assertIn('{n}', shown)


class AnErrorStaysInTheCheck(unittest.TestCase):
    def test_a_failing_analysis_is_logged_once_and_later_takes_still_count(self):
        script = Script(RuntimeError('boom'), ValueError('again'), NOISY, NOISY, NOISY)
        warnings = []
        watch = mic_noise.MicNoiseWatch(on_warning=warnings.append, analyse=script)
        self.addCleanup(watch.close)
        with self.assertLogs('whisperwriter.mic_noise', level='ERROR') as logged:
            for _ in range(5):
                watch.submit(AUDIO, 16000)       # none of them raises here
            watch.wait()
        self.assertEqual(len(logged.records), 1)
        self.assertEqual(warnings, [3])

    def test_a_failing_warning_callback_is_logged_once_and_goes_no_further(self):
        def explode(run):
            raise RuntimeError('the notification failed')
        watch = mic_noise.MicNoiseWatch(on_warning=explode, analyse=Script(*[NOISY] * 6))
        self.addCleanup(watch.close)
        with self.assertLogs('whisperwriter.mic_noise', level='ERROR') as logged:
            for _ in range(6):
                watch.submit(AUDIO, 16000)
            watch.wait()
        self.assertEqual(len(logged.records), 1)
        self.assertEqual(watch.snapshot()['run'], 6)

    def test_the_real_detector_is_what_the_watch_uses_by_default(self):
        watch = mic_noise.MicNoiseWatch()
        self.addCleanup(watch.close)
        watch.submit(AUDIO, 16000)             # three seconds of silence: checked, clean
        watch.wait()
        self.assertEqual(watch.snapshot(), {'checked': True, 'run': 0, 'noisy': False})
        watch.submit(AUDIO[:16000], 16000)     # one second: not checked, nothing changes
        watch.wait()
        self.assertEqual(watch.snapshot(), {'checked': True, 'run': 0, 'noisy': False})


class TheRecorderHandsOverTheTake(unittest.TestCase):
    """ResultThread.takeSignal: the take as recorded, after its text, only for a transcribed take."""

    def run_take(self, audio, transcribe):
        events = []
        thread = rt_mod.ResultThread(local_model='MODEL')
        thread.resultSignal.connect(lambda text: events.append(('text', text)))
        thread.takeSignal.connect(lambda samples: events.append(('take', samples)))
        patches = [
            mock.patch.object(rt_mod.ResultThread, '_record_take', return_value=audio),
            mock.patch.object(rt_mod, 'transcribe', transcribe),
            mock.patch.object(rt_mod.transcription_timing, 'report_async'),
            mock.patch.object(rt_mod.error_log, 'report'),
            mock.patch('sys.stderr'),          # the traceback the failing engine prints
            mock.patch.object(ConfigManager, 'console_print'),
            mock.patch.object(ConfigManager, 'get_config_section', return_value={}),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        thread.run()
        return events

    def test_the_take_follows_its_text_as_recorded(self):
        audio = np.arange(48000, dtype=np.int16)
        events = self.run_take(audio.copy(), lambda samples, model: 'hello')
        self.assertEqual([kind for kind, _ in events], ['text', 'take'])
        self.assertEqual(events[0][1], 'hello')
        np.testing.assert_array_equal(events[1][1], audio)

    def test_a_take_that_was_not_kept_or_failed_hands_over_nothing(self):
        self.assertEqual(self.run_take(None, lambda samples, model: 'x'), [])
        events = self.run_take(AUDIO, mock.Mock(side_effect=RuntimeError('engine')))
        self.assertEqual(events, [('text', '')])


class HostCase(unittest.TestCase):
    """An application object without its constructor, a real typing worker and a watch whose
    detector is a script; what happened is in `events`."""

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.events = []                 # (what, thread) in the order it happened
        self.lock = threading.Lock()
        self.paste_gate = None
        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print'),
            mock.patch.object(main.WhisperWriterApp, 'notify', self.notified),
            mock.patch('sys.stdout'),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cm = cm
        cm.config['recording_options']['recording_mode'] = 'press_to_toggle'
        cm.config['misc']['noise_on_completion'] = False
        self.pastes = []
        self.errors = []
        self.typist = OrderedWorker('test-typing', on_error=self.errors.append)
        self.addCleanup(self.typist.close)

    def note(self, what):
        with self.lock:
            self.events.append((what, threading.current_thread()))

    def notified(self, title, message, on_click=None):
        self.note(('notify', title, message))

    def typewrite(self, text):
        self.note(('paste', text))
        if self.paste_gate is not None:
            self.paste_gate.wait(20)
        self.pastes.append(text)

    def paste_into(self, target, text):
        self.note(('session paste', text))

    def host(self, watch):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        QObject.__init__(host)
        host.typist = self.typist
        host.input_simulator = mock.Mock(typewrite=self.typewrite, paste_into=self.paste_into)
        host.key_listener = mock.Mock()
        host.chime = mock.Mock()
        host.correction_popup = None
        host.daily_stats = None
        host.mic_gate = mic_noise.WarningGate(host._show_mic_warning)
        host.mic_noise = watch
        host._connect_gui_jobs()
        return host

    def watch_for(self, host, *verdicts):
        script = Script(*verdicts)

        def analyse(samples, sample_rate):
            self.note(('check', len(samples)))
            return script(samples, sample_rate)
        watch = mic_noise.MicNoiseWatch(on_warning=host.mic_gate.warn, analyse=analyse)
        self.addCleanup(watch.close)
        host.mic_noise = watch
        return watch

    def dictate(self, host, text='hello'):
        """What the recorder's two signals do, in their order, on the GUI thread."""
        host.on_transcription_complete(text)
        host.on_take_recorded(AUDIO)

    def whats(self, kind):
        return [e for e, _ in self.events if e[0] == kind]


class AfterTheText(HostCase):
    """main.py: the check runs after the paste, off the GUI thread, and never in a dictation's way."""

    def test_the_notification_comes_once_after_the_third_paste_on_the_gui_thread(self):
        host = self.host(None)
        watch = self.watch_for(host, *[NOISY] * 5)
        for number in range(5):
            self.dictate(host, f'take {number}')
        self.assertTrue(self.typist.drain(20))
        watch.wait()
        APP.processEvents()           # the queued hand-over to the GUI thread, made before wait() returned
        notices = [(e, t) for e, t in self.events if e[0] == 'notify']
        self.assertEqual(len(notices), 1)
        (_, title, message), thread = notices[0]
        self.assertEqual(title, mic_noise.WARNING_TITLE)
        self.assertEqual(message, mic_noise.WARNING_TEXT)
        self.assertIs(thread, threading.main_thread(), 'shown on the GUI thread')
        order = [e for e, _ in self.events]
        third_paste = order.index(('paste', 'take 2'))
        third_check = [i for i, e in enumerate(order) if e[0] == 'check'][2]
        self.assertLess(third_paste, third_check, 'the check of a take comes after its paste')
        self.assertLess(third_check, order.index(next(e for e in order if e[0] == 'notify')))
        self.assertEqual(self.pastes, [f'take {n}' for n in range(5)])

    def test_a_take_is_never_checked_before_its_text_was_pasted(self):
        host = self.host(None)
        self.watch_for(host, NOISY)
        self.paste_gate = threading.Event()
        self.dictate(host)
        # the paste is held at its gate; give the check every chance to run ahead of it (a fixed
        # wait for an absence; the positive control is the check running once the gate opens)
        assert_within(self, lambda: self.whats('paste'), 'the paste to have started',
                      pump=sleep_pump)
        sleep_pump(300)
        self.assertEqual(self.whats('check'), [], 'the check waits behind the paste')
        self.paste_gate.set()
        assert_within(self, lambda: self.whats('check'), 'the check to run after the paste',
                      pump=sleep_pump)

    def test_the_check_runs_neither_on_the_gui_thread_nor_on_the_typing_thread(self):
        host = self.host(None)
        watch = self.watch_for(host, CLEAN)
        self.dictate(host)
        self.assertTrue(self.typist.drain(20))
        watch.wait()
        thread_of = {e[0]: t for e, t in self.events}
        self.assertIsNot(thread_of['check'], threading.main_thread())
        self.assertIsNot(thread_of['check'], thread_of['paste'])

    def test_a_failing_detector_leaves_every_dictation_intact(self):
        host = self.host(None)
        watch = self.watch_for(host, RuntimeError('detector'), RuntimeError('again'), CLEAN)
        with self.assertLogs('whisperwriter.mic_noise', level='ERROR') as logged:
            for number in range(3):
                self.dictate(host, f'take {number}')
            self.assertTrue(self.typist.drain(20))
            watch.wait()
        self.assertEqual(self.pastes, ['take 0', 'take 1', 'take 2'])
        self.assertEqual(self.errors, [], 'the typing worker saw no failure to report')
        self.assertEqual(len(logged.records), 1)
        self.assertEqual(self.whats('notify'), [])

    def test_a_host_without_a_watch_checks_nothing(self):
        host = self.host(None)                 # a guest (--replay) has no watch
        host.on_take_recorded(AUDIO)
        self.assertTrue(self.typist.drain(20))
        self.assertEqual(self.events, [])

    def test_a_failure_to_queue_the_check_never_reaches_the_caller(self):
        host = self.host(None)
        host.typist = mock.Mock(submit=mock.Mock(side_effect=RuntimeError('closed')))
        host.mic_noise = mock.Mock()
        with mock.patch('sys.stderr'):
            host.on_take_recorded(AUDIO)       # does not raise


class WarningGateHolds(unittest.TestCase):
    def test_a_warning_waits_for_every_open_session(self):
        shown = []
        gate = mic_noise.WarningGate(lambda: shown.append(1))
        gate.session_started()
        gate.session_started()
        gate.warn()
        self.assertEqual(shown, [])
        gate.session_over()
        self.assertEqual(shown, [], 'one session is still open')
        gate.session_over()
        self.assertEqual(shown, [1])

    def test_without_a_session_it_is_shown_at_once_and_only_once(self):
        shown = []
        gate = mic_noise.WarningGate(lambda: shown.append(1))
        gate.warn()
        self.assertEqual(shown, [1])
        gate.session_started()
        gate.session_over()
        self.assertEqual(shown, [1], 'a shown warning does not come back')

    def test_a_session_ending_with_nothing_pending_shows_nothing(self):
        shown = []
        gate = mic_noise.WarningGate(lambda: shown.append(1))
        gate.session_started()
        gate.session_over()
        gate.session_over()                  # one too many changes nothing
        gate.warn()
        self.assertEqual(shown, [1])

    def test_two_warnings_in_one_session_are_one(self):
        shown = []
        gate = mic_noise.WarningGate(lambda: shown.append(1))
        gate.session_started()
        gate.warn()
        gate.warn()
        gate.session_over()
        self.assertEqual(shown, [1])


class TheContinuousRecorderHandsOverItsSegments(unittest.TestCase):
    def recorder(self):
        recorder = rt_mod.ContinuousRecorder(local_model='MODEL')
        recorder.sample_rate = 16000
        self.taken = []
        recorder.takeSignal.connect(lambda samples: self.taken.append(samples))
        for patcher in (mock.patch.object(ConfigManager, 'console_print'),
                        mock.patch.object(rt_mod, 'keep_recording', return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return recorder

    def test_each_segment_handed_to_the_workers_comes_out_in_order_as_recorded(self):
        recorder = self.recorder()
        segments = [np.full(16000 * n, n, dtype=np.int16) for n in (3, 4, 5)]
        for segment in segments:
            recorder._queue_segment(segment, 100)
        self.assertEqual(len(self.taken), 3)
        for taken, segment in zip(self.taken, segments):
            np.testing.assert_array_equal(taken, segment)
        self.assertEqual([job[0] for job in
                          [recorder._jobs.get_nowait() for _ in range(3)]], [0, 1, 2])

    def test_a_segment_too_short_to_be_speech_is_not_handed_over(self):
        recorder = self.recorder()
        recorder._queue_segment(np.zeros(160, dtype=np.int16), 100)      # 10 ms
        self.assertEqual(self.taken, [])
        recorder._queue_segment(np.zeros(16000, dtype=np.int16), 100)    # control: 1 s
        self.assertEqual(len(self.taken), 1)


class ContinuousSession(HostCase):
    """A continuous session's segments are checked as they are cut; the warning comes after the
    session's text has been pasted."""

    def setUp(self):
        super().setUp()
        self.cm.config['recording_options']['recording_mode'] = 'continuous'

    def begin(self, host):
        host._session = SessionBuffer(None)      # what start_result_thread makes
        main._mic_session(host, 'started')

    def segment(self, host, text, audio=AUDIO):
        host.on_transcription_complete(text)
        host.on_take_recorded(audio)

    def end(self, host, watch):
        watch.wait()                    # every segment checked (they are checked while it runs)
        host.on_session_ended(False)
        self.assertTrue(self.typist.drain(20))
        APP.processEvents()             # what the typing worker queued for the GUI thread

    def notices(self):
        return [(e, t) for e, t in self.events if e[0] == 'notify']

    def test_three_segments_in_one_session_warn_once_after_the_paste_not_during(self):
        host = self.host(None)
        watch = self.watch_for(host, *[NOISY] * 3)
        self.begin(host)
        for number in range(3):
            self.segment(host, f'seg {number} ')
        watch.wait()
        APP.processEvents()
        self.assertEqual(len(self.whats('check')), 3, 'the segments were checked during the session')
        self.assertEqual(self.notices(), [], 'but nothing is said while it is going')
        self.end(host, watch)
        self.assertEqual(len(self.notices()), 1)
        order = [e[0] for e, _ in self.events]
        self.assertLess(order.index('session paste'), order.index('notify'))
        self.assertEqual(self.whats('session paste'), [('session paste', 'seg 0 seg 1 seg 2 ')])
        self.assertIs(self.notices()[0][1], threading.main_thread())

    def test_the_check_does_not_hold_up_the_session_or_the_typing_worker(self):
        host = self.host(None)
        watch = self.watch_for(host, NOISY)
        self.begin(host)
        release = threading.Event()
        original = watch._analyse
        watch._analyse = lambda samples, rate: (release.wait(20), original(samples, rate))[1]
        self.segment(host, 'seg ')             # returns although the check is held
        self.assertTrue(self.typist.drain(5), 'the typing worker was not used for the check')
        self.assertEqual(self.whats('check'), [])
        release.set()
        watch.wait()
        self.assertEqual(len(self.whats('check')), 1)

    def test_two_segments_in_one_session_and_one_in_the_next_warn_after_the_second(self):
        host = self.host(None)
        watch = self.watch_for(host, *[NOISY] * 3)
        self.begin(host)
        for number in range(2):
            self.segment(host, f'a{number} ')
        self.end(host, watch)
        self.assertEqual(self.notices(), [], 'two in a row are not yet a warning')
        self.begin(host)
        self.segment(host, 'b ')
        watch.wait()
        APP.processEvents()
        self.assertEqual(self.notices(), [], 'the third came in a session that is still going')
        self.end(host, watch)
        self.assertEqual(len(self.notices()), 1)
        order = [e for e, _ in self.events]
        self.assertLess(order.index(('session paste', 'b ')),
                        order.index(next(e for e in order if e[0] == 'notify')))

    def test_a_clean_segment_in_the_next_session_starts_the_count_again(self):
        host = self.host(None)
        watch = self.watch_for(host, NOISY, NOISY, CLEAN, NOISY)
        for segments in (['a', 'b'], ['c', 'd']):
            self.begin(host)
            for text in segments:
                self.segment(host, text)
            self.end(host, watch)
        self.assertEqual(self.notices(), [])

    def test_a_cancelled_session_shows_the_pending_warning_when_it_is_over(self):
        host = self.host(None)
        watch = self.watch_for(host, *[NOISY] * 3)
        self.begin(host)
        for number in range(3):
            self.segment(host, f'seg {number} ')
        watch.wait()
        APP.processEvents()
        self.assertEqual(self.notices(), [])
        host.result_thread = mock.Mock(isRunning=mock.Mock(return_value=True))
        host.stop_result_thread()               # the user cancels; nothing is pasted
        APP.processEvents()
        self.assertEqual(len(self.notices()), 1)
        self.assertEqual(self.whats('session paste'), [])

    def test_a_session_that_ends_without_text_shows_the_pending_warning_too(self):
        host = self.host(None)
        watch = self.watch_for(host, *[NOISY] * 3)
        self.begin(host)
        for _ in range(3):
            host.on_take_recorded(AUDIO)        # three segments, none of which was recognised
        self.end(host, watch)
        self.assertEqual(self.whats('session paste'), [])
        self.assertEqual(len(self.notices()), 1)

    def test_a_session_after_a_shown_warning_does_not_repeat_it(self):
        host = self.host(None)
        watch = self.watch_for(host, *[NOISY] * 5)
        self.begin(host)
        for number in range(3):
            self.segment(host, f'a{number} ')
        self.end(host, watch)
        self.begin(host)
        for number in range(2):
            self.segment(host, f'b{number} ')
        self.end(host, watch)
        self.assertEqual(len(self.notices()), 1)

    def test_the_segments_are_checked_in_the_order_they_were_cut(self):
        host = self.host(None)
        watch = self.watch_for(host, *[CLEAN] * 4)
        self.begin(host)
        lengths = [16000 * n for n in (3, 5, 4, 6)]
        for number, length in enumerate(lengths):
            self.segment(host, f's{number} ', np.zeros(length, dtype=np.int16))
        self.end(host, watch)
        self.assertEqual(self.whats('check'), [('check', n) for n in lengths])

    def test_segments_under_the_minimum_are_not_checked_and_change_nothing(self):
        host = self.host(None)
        host.mic_noise = watch = mic_noise.MicNoiseWatch(on_warning=host.mic_gate.warn)
        self.addCleanup(watch.close)
        self.begin(host)
        for number in range(4):
            self.segment(host, f's{number} ', np.zeros(16000, dtype=np.int16))     # 1 s each
        self.end(host, watch)
        self.assertFalse(watch.snapshot()['checked'])
        self.assertEqual(self.notices(), [])


class EveryRecordingModeHasTheHook(unittest.TestCase):
    """A new recording mode, or a new recorder behind one, must be checked for the noise too: a
    mode whose recorder is not hooked to on_take_recorded fails here (#150)."""

    def modes(self):
        cm = ConfigManager()
        modes = cm.load_config_schema()['recording_options']['recording_mode']['options']
        self.assertGreaterEqual(len(modes), 4)           # the control: the schema was read
        return modes

    def start_in(self, mode, mic_gate=None):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        QObject.__init__(host)
        host.result_thread = None
        host.local_model = 'MODEL'
        host.rec_indicator = None
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['recording_options']['recording_mode'] = mode
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(QThread, 'start')):
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ('update_tray_status', 'note_status', 'on_transcription_complete',
                     'note_transcription_timing', 'reload_backend_if_pending',
                     'on_session_ended', 'on_recognising', 'on_take_recorded'):
            setattr(host, name, mock.Mock(name=name))
        if mic_gate is not None:
            host.mic_gate = mic_gate
        host.start_result_thread()
        return host

    def test_every_mode_of_the_schema_hands_its_takes_to_on_take_recorded(self):
        for mode in self.modes():
            with self.subTest(mode=mode):
                host = self.start_in(mode)
                host.result_thread.takeSignal.emit(AUDIO)
                host.on_take_recorded.assert_called_once()
                np.testing.assert_array_equal(host.on_take_recorded.call_args.args[0], AUDIO)

    def test_only_a_continuous_session_holds_the_warning_back(self):
        for mode in self.modes():
            with self.subTest(mode=mode):
                shown = []
                host = self.start_in(mode, mic_gate=mic_noise.WarningGate(lambda: shown.append(1)))
                host.mic_gate.warn()
                self.assertEqual(shown, [] if mode == 'continuous' else [1])

    def test_the_two_recorders_are_both_among_the_modes(self):
        kinds = {type(self.start_in(mode).result_thread).__name__ for mode in self.modes()}
        self.assertEqual(kinds, {'ResultThread', 'ContinuousRecorder'})


class HookedToTheOneTakeRecorder(unittest.TestCase):
    """start_result_thread connects takeSignal where the recorder has one (not the continuous one)."""

    def make(self, thread):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        QObject.__init__(host)
        host.result_thread = None
        host.local_model = 'MODEL'
        host.rec_indicator = None
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['recording_options']['recording_mode'] = 'press_to_toggle'
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(main, 'ResultThread', lambda model: thread),
                        mock.patch.object(main, '_adopt_on_gui_thread')):
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ('update_tray_status', 'note_status', 'on_transcription_complete',
                     'note_transcription_timing', 'reload_backend_if_pending', 'on_take_recorded'):
            setattr(host, name, mock.Mock(name=name))
        return host

    def thread(self, *signals):
        thread = mock.Mock(spec_set=[*signals, 'finished', 'start', 'isRunning'])
        for name in signals:
            setattr(thread, name, mock.MagicMock())
        thread.isRunning.return_value = False
        return thread

    def test_the_one_take_recorder_s_take_goes_to_on_take_recorded(self):
        signals = ('statusSignal', 'resultSignal', 'timingSignal', 'takeSignal')
        thread = self.thread(*signals)
        host = self.make(thread)
        host.start_result_thread()
        thread.takeSignal.connect.assert_called_once_with(host.on_take_recorded)

    def test_a_recorder_without_the_signal_is_started_all_the_same(self):
        thread = self.thread('statusSignal', 'resultSignal', 'timingSignal')
        host = self.make(thread)
        host.start_result_thread()
        thread.start.assert_called_once_with()


if __name__ == '__main__':
    logging.disable(logging.NOTSET)
    unittest.main()
