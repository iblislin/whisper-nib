# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#357: a slow server that is alive is not cut off, and that wait still has an end.

The server promises a quick /health and answers each one. The recording is sent once, however long
the text takes; the wait ends at the far limit, when the user ends it, or when a proxy cuts it off.
The stand-ins are those of tests/test_api_watch.py; the seconds are patched short.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_slow_but_alive -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import numpy as np
import openai
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from test_api_watch import HEALTH, OLD_GATEWAY, OURS, SILENCE, WAIT, Server, WatchCase, reply
from whisperwriter import api_watch, error_log, main, result_thread, server_version
from whisperwriter import transcription as tr
from whisperwriter.utils import ConfigManager

APP = QApplication.instance() or QApplication(sys.argv)
LIMIT = 1.0                 # the app's own limit for an answer in these tests
SOUND = np.zeros(16000, dtype=np.int16)


class SlowCase(WatchCase):
    def setUp(self):
        super().setUp()
        self.seconds(PING_EVERY_S=0.1, PING_S=10.0, SLICE_S=0.05)
        for name, value in (('API_TIMEOUT_SECONDS', LIMIT), ('API_TIMEOUT_WAITS_S', (0.1, 0.1))):
            patch = mock.patch.object(tr, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def known(self, *health, server=None):
        """A server whose /health the program has seen at its start."""
        server = server or self.server(*(health or (OURS,)))
        server_version.record(server.url, HEALTH)
        self.api.update(model='whisper-1', base_url=server.url)
        return server

    def text_after(self, server, seconds):
        timer = threading.Timer(seconds, server.text_ready.set)
        timer.start()
        self.addCleanup(timer.cancel)

    def outcome(self, server):
        thread, outcome = self.start(server.url)
        thread.join(WAIT)
        return outcome


class SentOnceTest(SlowCase):
    def test_a_server_that_answers_every_check_is_waited_for(self):
        for after in (0.5 * LIMIT, 1.5 * LIMIT, 3 * LIMIT):
            with self.subTest(after=after):
                server = self.known()
                self.text_after(server, after)
                self.assertEqual((self.outcome(server), server.posts), ({'text': 'the text'}, 1))

    def test_control_a_server_without_the_promise_gets_it_again_after_the_limit(self):
        # An older gateway of ours, and another service: as before this change.
        for name, health in (('older', OLD_GATEWAY), ('another', {'status': 'ok'})):
            for after, posts in ((0.1 * LIMIT, 1), (1.5 * LIMIT, 2)):
                with self.subTest(name, after=after):
                    server = self.server(OURS)
                    server_version.record(server.url, health)
                    self.text_after(server, after)
                    self.assertEqual((self.outcome(server), server.posts), ({'text': 'the text'}, posts))

    def test_checks_that_stop_half_way_end_the_wait_as_ever(self):
        self.seconds(PING_S=0.3)
        server = self.known(*[OURS] * 12, SILENCE)      # past the limit, then nobody
        outcome = self.outcome(server)
        self.assert_does_not_answer(outcome.get('error'), 'health checks')
        self.assertEqual((server.posts, len(server.pings)), (1, 14))

    def test_another_server_in_its_place_is_treated_as_one_without_the_promise(self):
        server = self.known(*[OURS] * 12, reply(404, {}))
        thread, outcome = self.start(server.url)
        self.until(lambda: server.posts == 2, 'the recording to be sent again')
        server.text_ready.set()
        thread.join(WAIT)
        self.assertEqual(outcome, {'text': 'the text'})


class FarEndTest(SlowCase):
    """/health is answered and the engine behind it stands still: that ends too."""

    def test_it_ends_with_words_of_its_own_and_the_server_learns_it(self):
        self.seconds(FAR_S=2 * LIMIT)
        server = self.known()
        started = time.monotonic()
        error = self.outcome(server).get('error')
        self.assertGreaterEqual(time.monotonic() - started, 2 * LIMIT)
        self.assertIsInstance(error, openai.APIConnectionError)
        self.assertEqual(error_log.classify(error), ('transcribe', 'server-too-slow'))
        self.until(server.hung_up.is_set, 'the server to learn that nobody listens')
        self.assertEqual(server.posts, 1)
        self.assertGreaterEqual(len(server.pings), 3, 'control: it was seen alive')

    def test_a_kept_recording_is_kept(self):
        self.seconds(FAR_S=1.2 * LIMIT)
        self.known()
        ConfigManager._instance.config['model_options']['use_api'] = True
        ConfigManager._instance.config['misc']['save_recordings'] = -1
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {tr.RECORDINGS_DIR_ENV: folder}):
            with self.assertRaises(openai.APIConnectionError):
                tr.transcribe(SOUND)
            tr.finish_recordings(WAIT)
            self.assertEqual(len([name for name in os.listdir(folder) if name.endswith('.wav')]), 1)

    def test_five_minutes_or_the_length_of_the_recording(self):
        for seconds, far in ((4, 300), (300, 300), (900, 900)):
            self.assertEqual(api_watch.Watch('http://10.0.0.5/v1', seconds)._far_s, far)


class CutOffServer(Server):
    """A proxy in front with a limit of its own (nginx: 60 s without a byte), while /health goes
    on answering: after `cut_after` seconds each request gets `answer`, None a closed connection."""

    def __init__(self, answer, cut_after):
        self.answer, self.cut_after = answer, cut_after
        super().__init__(OURS)

    def _hold(self, sock, until):
        if until is not self.text_ready:
            return super()._hold(sock, until)
        if not self._closing.wait(self.cut_after) and self.answer is not None:
            sock.sendall(self.answer)
        return False


class ProxyTest(SlowCase):
    def cut_off(self, answer, late=True, after=0.5):
        self.seconds(LATE_S=0.3 if late else WAIT)
        server = CutOffServer(answer, after)
        self.addCleanup(server.close)
        with mock.patch('openai._base_client.time.sleep'):      # the library's pauses
            error = self.outcome(self.known(server=server)).get('error')
        return error, server.posts

    def test_a_504_after_a_long_wait_is_final_and_says_what_it_is(self):
        error, posts = self.cut_off(reply(504, {}))
        self.assertEqual((error_log.classify(error), posts), (('transcribe', 'server-cut-off'), 1))
        self.assertIn('HTTP 504', str(error))

    def test_a_connection_that_is_lost_so_late_is_made_once_more(self):
        for name, answer in (('502', reply(502, {})), ('closed', None)):
            with self.subTest(name):
                error, posts = self.cut_off(answer)
                self.assertEqual((error_log.classify(error), posts), (('transcribe', 'server-cut-off'), 2))

    def test_nor_a_third_time_when_the_second_waited_in_the_queue_behind_the_first(self):
        class Second(CutOffServer):
            def _hold(self, sock, until):
                if until is self.text_ready and self.posts == 2:
                    self.answer = reply(503, {})
                return super()._hold(sock, until)
        self.seconds(LATE_S=0.3)
        server = Second(None, 0.5)
        self.addCleanup(server.close)
        with mock.patch('openai._base_client.time.sleep'):
            error = self.outcome(self.known(server=server)).get('error')
        self.assertEqual((error_log.classify(error), server.posts), (('transcribe', 'server-cut-off'), 2))

    def test_control_early_ones_stay_with_the_library(self):
        for name, answer in (('504', reply(504, {})), ('closed', None)):
            with self.subTest(name):
                error, posts = self.cut_off(answer, late=False)
                self.assertNotEqual(error_log.classify(error)[1], 'server-cut-off')
                self.assertEqual(posts, 4)

    def test_control_a_late_503_is_still_an_invitation_to_come_back(self):
        error, posts = self.cut_off(reply(503, {}))
        self.assertIsInstance(error, openai.InternalServerError)
        self.assertEqual(posts, 4)

    def test_a_queue_that_is_too_long_each_time_is_told_as_a_slow_server(self):
        error, posts = self.cut_off(reply(503, {}), after=1.3 * LIMIT)
        self.assertEqual((error_log.classify(error), posts), (('transcribe', 'server-too-slow'), 4))


class UserEndsItTest(SlowCase):
    """A recorder of the program that waits for a slow server."""

    def setUp(self):
        super().setUp()
        ConfigManager._instance.config['model_options']['use_api'] = True
        report = mock.patch.object(error_log, 'report')
        self.report = report.start()
        self.addCleanup(report.stop)
        self.said = []

    def listen(self, recorder):
        for name in ('statusSignal', 'resultSignal'):
            getattr(recorder, name).connect(self.said.append, Qt.DirectConnection)
        recorder.longWaitSignal.connect(lambda: self.said.append('long'), Qt.DirectConnection)
        self.addCleanup(recorder.wait)
        self.addCleanup(recorder.cancel)
        recorder.start()

    def recorder(self):
        recorder = result_thread.ResultThread()
        patch = mock.patch.object(recorder, '_record_take', return_value=SOUND)
        patch.start()
        self.addCleanup(patch.stop)
        self.listen(recorder)
        return recorder

    def press(self, recorder, at):
        """A press at `at` seconds of a clock that only this test moves."""
        recorder._waits.clock = lambda: at
        return recorder.press_in_long_wait()

    def test_not_before_the_usual_limit_then_told_once_then_two_presses_end_it(self):
        server = self.known()
        recorder = self.recorder()
        self.until(lambda: server.posts == 1, 'the recording to arrive')
        for _ in range(3):
            self.assertIsNone(self.press(recorder, 0), 'a press too many must not drop a dictation')
        self.until(lambda: 'long' in self.said, 'the notice')
        pings = len(server.pings)
        self.until(lambda: len(server.pings) > pings + 3, 'more checks')
        self.assertEqual(self.press(recorder, 0), api_watch.ASKED)
        self.assertEqual(self.press(recorder, api_watch.PRESS_AGAIN_S), api_watch.GIVEN_UP)
        self.assertTrue(recorder.wait(WAIT * 1000))
        self.assertEqual(self.said, ['recording', 'transcribing', 'long', 'idle'])
        self.report.assert_not_called()
        self.until(server.hung_up.is_set, 'the server to learn that nobody listens')
        self.assertIsNone(self.press(recorder, 6))

    def test_presses_far_apart_throw_no_text_away(self):
        server = self.known()
        recorder = self.recorder()
        self.until(lambda: 'long' in self.said, 'the notice')
        for number in range(4):         # each one is a first one again
            self.assertEqual(self.press(recorder, number * (api_watch.PRESS_AGAIN_S + 0.1)),
                             api_watch.ASKED)
        server.text_ready.set()
        self.assertTrue(recorder.wait(WAIT * 1000))
        self.assertEqual((self.said[-2:], server.posts), (['idle', 'the text '], 1))

    def test_a_cancel_ends_the_wait_before_the_usual_limit_too(self):
        # Exit, restart and the update of the AppImage end a dictation this way.
        server = self.known()
        with mock.patch.object(tr, 'API_TIMEOUT_SECONDS', float(WAIT)):
            recorder = self.recorder()
            self.until(lambda: server.posts == 1, 'the recording to arrive')
            self.assertTrue(main._end_dictation(recorder), 'it waited for the server')
        self.assertEqual(self.said, ['recording', 'transcribing'])
        self.report.assert_not_called()
        self.until(server.hung_up.is_set, 'the server to learn that nobody listens')

    def test_a_text_that_comes_after_the_notice_is_delivered(self):
        server = self.known()
        recorder = self.recorder()
        self.until(lambda: 'long' in self.said, 'the notice')
        server.text_ready.set()
        self.assertTrue(recorder.wait(WAIT * 1000))
        self.assertEqual(self.said[-2:], ['idle', 'the text '])      # with the trailing space

    def test_a_session_keeps_what_it_has_and_drops_what_is_still_waited_for(self):
        server = self.session([(0, 'asked'), (5.1, 'asked'), (6, 'given up')])
        self.assertIn('the first', self.said)
        self.assertEqual((self.said[-1], server.posts), ('idle', 1))

    def test_one_press_in_a_session_drops_nothing(self):
        server = self.session([(0, 'asked'), (5.1, 'asked')])
        self.assertEqual([said for said in self.said if 'the ' in said],
                         ['the first', 'the text ', 'the text '])
        self.assertEqual(server.posts, 2)

    def session(self, presses):
        """A session of three segments, one with its text, and these presses after its recording:
        (the test's clock, what the press must do)."""
        server = self.known()
        recorder = result_thread.ContinuousRecorder()
        recorder.sample_rate = 16000
        ended = []
        recorder.sessionEndedSignal.connect(ended.append, Qt.DirectConnection)
        go_on = threading.Event()
        self.addCleanup(go_on.set)

        def listen(_options):
            with recorder._order:
                recorder._queued = recorder._outstanding = 3
            recorder._finished[0] = None
            recorder._deliver(0, 'the first')           # a segment that had its text
            for number in (1, 2):
                recorder._jobs.put((number, SOUND))
            go_on.wait(WAIT)
        with mock.patch.object(recorder, '_listen', listen):
            self.listen(recorder)
            self.until(lambda: 'long' in self.said, 'the notice')
            self.assertIsNone(self.press(recorder, 0), 'the hotkey ends the recording first')
            go_on.set()
            self.until(lambda: not recorder._listening, 'the recording to be over')
            for at, does in presses:
                self.assertEqual(self.press(recorder, at), does)
            server.text_ready.set()
            self.assertTrue(recorder.wait(WAIT * 1000))
        self.assertEqual(ended, [False])
        self.report.assert_not_called()
        return server


class TheHotkeyTest(unittest.TestCase):
    """What presses do while a recorder of either kind runs, in each mode and by each way they
    arrive. The recorder is a real one whose request is made to look long; the clock is the test's."""

    WAYS = ('hotkey', 'desktop', 'command', 'command stop')
    MODES = ('press_to_toggle', 'continuous', 'hold_to_record', 'voice_activity_detection')

    def run_presses(self, way, mode, at, long=True, keep=0):
        """Presses, each with its release, at these seconds: (what the notices say, how often the
        recording was stopped by a press, whether the wait was ended)."""
        now = [0.0]
        recorder = (result_thread.ContinuousRecorder if mode == 'continuous'
                    else result_thread.ResultThread)()
        watch = mock.Mock(is_long=lambda: long)
        recorder._waits.add(watch)
        recorder._waits.clock = lambda: now[0]
        recorder.isRunning = lambda: True
        recorder.stop_recording = mock.Mock()
        app = main.WhisperWriterApp
        host = types.SimpleNamespace(
            result_thread=recorder, local_model=object(), _last_activation=float('-inf'),
            key_listener=mock.Mock(capture_hook=None), notify=mock.Mock())
        host.on_activation = lambda: app.on_activation(host)
        stops = 0
        with mock.patch.object(main, '_recording_mode', return_value=mode), \
                mock.patch.object(main, '_current_grace_s', return_value=0.5), \
                mock.patch.object(main.time, 'monotonic', lambda: now[0]), \
                mock.patch.object(ConfigManager, 'get_config_value', return_value=keep):
            for now[0] in at:
                {'hotkey': host.on_activation,
                 'desktop': lambda: app.on_shortcut_pressed(host, 'F9'),
                 'command': lambda: app.carry_out_recording(host, main.RECORD_TOGGLE),
                 'command stop': lambda: app.carry_out_recording(host, main.RECORD_STOP)}[way]()
                stops += recorder.stop_recording.call_count
                if not way.startswith('command'):
                    app.on_deactivation(host)
                recorder.stop_recording.reset_mock()
        self.assertEqual({call.args[0] for call in host.notify.call_args_list} - {main.TRAY_HINT_TITLE},
                         set())
        return [call.args[1] for call in host.notify.call_args_list], stops, watch.end.called

    def everywhere(self, at, says, ended):
        """These presses, in every mode and by every way: the notices, and whether the wait is ended."""
        for way in self.WAYS:
            for mode in self.MODES:
                with self.subTest(way=way, mode=mode):
                    notices, stops, gave_up = self.run_presses(way, mode, at)
                    self.assertEqual((notices, stops, gave_up), (says, 0, ended))

    def setUp(self):
        self.asked = (main.tr(main.LONG_WAIT_PRESSED).format(seconds=5) + '\n'
                      + main.tr(main.LONG_WAIT_NOT_KEPT))

    def test_one_press_ends_nothing_and_says_how_to_give_up(self):
        self.everywhere([10], [self.asked], False)

    def test_two_quick_ones_give_the_text_up_and_say_so(self):
        self.everywhere([10, 12], [self.asked, main.tr(main.LONG_WAIT_GIVEN_UP)], True)

    def test_two_far_apart_do_not(self):
        self.everywhere([10, 15.1], [self.asked, self.asked], False)

    def test_a_held_key_that_repeats_its_stop_is_one_press(self):
        held = [10 + step / 10 for step in range(30)]
        self.assertFalse(self.run_presses('command stop', 'press_to_toggle', held)[2])

    def test_the_notices_say_what_becomes_of_the_recording(self):
        """It is lost only when nothing keeps it; else the list has it, with its button (#296)."""
        for keep, then, given_up in ((0, main.LONG_WAIT_NOT_KEPT, main.LONG_WAIT_GIVEN_UP),
                                     (20, main.LONG_WAIT_KEPT, main.LONG_WAIT_GIVEN_UP_KEPT),
                                     (-1, main.LONG_WAIT_KEPT, main.LONG_WAIT_GIVEN_UP_KEPT)):
            with self.subTest(keep=keep):
                first, second = self.run_presses('hotkey', 'press_to_toggle', [10, 12], keep=keep)[0]
                self.assertEqual((first.split('\n')[1], second), (main.tr(then), main.tr(given_up)))
                host = mock.Mock()
                with mock.patch.object(ConfigManager, 'get_config_value', return_value=keep):
                    main.WhisperWriterApp.tell_long_wait(host)
                self.assertEqual(host.notify.call_args.args[1].split('\n')[1], main.tr(then))

    def test_the_notices_name_the_page_and_the_button_as_the_windows_do(self):
        from i18n_support import use_language
        from whisperwriter.i18n import translate
        from whisperwriter.ui import app_window, waiting_note
        self.addCleanup(use_language, 'en')
        for language in ('zh_TW', 'en'):
            use_language(language)
            page = translate('app_window', app_window.CORRECTION_TAB)
            button = translate('correction_popup', waiting_note.TRANSCRIBE_TEXT)
            self.assertEqual((page, button), ('修正', '轉寫') if language == 'zh_TW' else ('Correction', 'Transcribe'))
            for text in (main.LONG_WAIT_KEPT, main.LONG_WAIT_GIVEN_UP_KEPT):
                with self.subTest(language=language, text=text):
                    for name in (page, button):
                        self.assertIn(f'「{name}」' if language == 'zh_TW' else f'"{name}"', main.tr(text))

    def test_control_without_a_long_wait_a_press_ends_the_recording_as_ever(self):
        for way, mode, stops in (('hotkey', 'press_to_toggle', 1), ('hotkey', 'continuous', 1),
                                 ('hotkey', 'hold_to_record', 0), ('desktop', 'hold_to_record', 1),
                                 ('command', 'press_to_toggle', 1), ('command stop', 'continuous', 1)):
            with self.subTest(way=way, mode=mode):
                self.assertEqual(self.run_presses(way, mode, [10], long=False), ([], stops, False))


if __name__ == '__main__':
    unittest.main()
