# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#75: continuous mode keeps the text of a whole session and pastes it ONCE, when the session ends,
into the window that had the focus when it started. Nothing is typed, and no window is raised,
while the user is still talking.

Four layers, each faked below it (no real window, clipboard or input device is touched):
  - `continuous_session.SessionBuffer`: the finished segments, stitched in order;
  - `input_simulation.window_exists` / `InputSimulator.paste_into`: is the start window still
    there, and the one paste into it (the platform calls sit behind `_xdotool` / `_user32`);
  - `error_log`: the fallback's sentences (a toast, the diagnostics page);
  - `main.WhisperWriterApp`: segments accumulate, the session's end pastes, the window that
    vanished is the fallback (clipboard + toast + the correction window).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_session_paste
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fake_x11_clipboard import NoX11Clipboard  # noqa: E402
from whisperwriter import continuous_session  # noqa: E402
from whisperwriter import error_log  # noqa: E402
from whisperwriter import input_simulation as sim_mod  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter.continuous_session import SessionBuffer  # noqa: E402
from whisperwriter.input_simulation import InputSimulator, TargetWindowGone  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

WAIT = 5.0


# -- the buffer -------------------------------------------------------------------------------

class A_The_buffer(unittest.TestCase):
    def test_a_new_buffer_holds_nothing_and_remembers_its_window(self):
        buffer = SessionBuffer('0x4200007')
        self.assertEqual(buffer.text(), '')
        self.assertFalse(buffer)
        self.assertEqual(buffer.target, '0x4200007')

    def test_segments_are_stitched_in_the_order_they_were_added(self):
        buffer = SessionBuffer(None)
        for text in ('今天天氣很好', '我們去公園', '散步。'):
            buffer.add(text)
        self.assertEqual(buffer.text(), '今天天氣很好我們去公園散步。')
        self.assertTrue(buffer)

    def test_each_segments_own_spacing_is_kept_as_it_always_was(self):
        # add_trailing_space puts one space after each segment; pasting them one by one glued the
        # segments exactly like this, so one paste of the whole is the same text
        buffer = SessionBuffer(None)
        buffer.add('Hello there. ')
        buffer.add('How are you. ')
        self.assertEqual(buffer.text(), 'Hello there. How are you. ')

    def test_a_blank_segment_adds_nothing(self):
        buffer = SessionBuffer(None)
        for text in (None, '', '   ', '\n'):
            buffer.add(text)
        self.assertEqual(buffer.text(), '')
        self.assertFalse(buffer)
        buffer.add('好')
        buffer.add(' ')
        self.assertEqual(buffer.text(), '好')

    def test_it_counts_the_segments_it_kept_not_the_blank_ones(self):
        buffer = SessionBuffer(None)
        self.assertEqual(buffer.segment_count, 0)
        for text in ('一', '', '  ', '二'):
            buffer.add(text)
        self.assertEqual(buffer.segment_count, 2)

    def test_a_pair_of_quotation_marks_split_between_two_segments_stays_whole(self):
        buffer = SessionBuffer(None)
        buffer.add('他說「你好')
        buffer.add('世界」')
        self.assertEqual(buffer.text(), '他說「你好世界」')


# -- is the window still there, and the one paste into it ----------------------------------------

class B_The_start_window(unittest.TestCase):
    def test_x11_asks_xdotool_and_an_answer_means_the_window_exists(self):
        with mock.patch.object(sim_mod, 'sys', SimpleNamespace(platform='linux')), \
                mock.patch.object(sim_mod, '_xdotool', return_value='Terminal') as xdotool:
            self.assertTrue(sim_mod.window_exists('77594631'))
        xdotool.assert_called_once_with('getwindowname', '77594631')

    def test_x11_a_window_with_an_empty_name_still_exists(self):
        with mock.patch.object(sim_mod, 'sys', SimpleNamespace(platform='linux')), \
                mock.patch.object(sim_mod, '_xdotool', return_value=''):
            self.assertTrue(sim_mod.window_exists('77594631'))

    def test_x11_xdotool_failing_means_the_window_is_gone(self):
        with mock.patch.object(sim_mod, 'sys', SimpleNamespace(platform='linux')), \
                mock.patch.object(sim_mod, '_xdotool', return_value=None):
            self.assertFalse(sim_mod.window_exists('77594631'))

    def test_windows_asks_iswindow_with_the_handle(self):
        user32 = mock.Mock()
        user32.IsWindow.return_value = 1
        with mock.patch.object(sim_mod, 'sys', SimpleNamespace(platform='win32')), \
                mock.patch.object(sim_mod, '_user32', user32, create=True):
            self.assertTrue(sim_mod.window_exists('1969156'))
            user32.IsWindow.assert_called_once_with(1969156)
            user32.IsWindow.return_value = 0
            self.assertFalse(sim_mod.window_exists('1969156'))

    def test_no_window_id_is_not_a_window(self):
        for nothing in (None, ''):
            self.assertFalse(sim_mod.window_exists(nothing))


class C_The_one_paste(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(sim_mod, '_x11_clipboard', NoX11Clipboard())
        patch.start()
        self.addCleanup(patch.stop)
        self.simulator = InputSimulator.__new__(InputSimulator)
        self.simulator.target_window_id = 'WINDOW-THE-USER-MOVED-TO'
        self.typed = []
        # the paste goes through _typewrite, which is what puts the text in the window
        self.simulator._typewrite = lambda text, replace, target: (
            self.typed.append((target, text, replace)) or 'RESULT')

    def test_the_text_goes_into_the_window_the_session_started_in(self):
        with mock.patch.object(sim_mod, 'window_exists', return_value=True):
            result = self.simulator.paste_into('WINDOW-AT-START', '一整段話')
        self.assertEqual(result, 'RESULT')
        self.assertEqual(self.typed, [('WINDOW-AT-START', '一整段話', None)])

    def test_a_window_that_is_gone_gets_nothing_and_the_text_is_put_on_the_clipboard(self):
        with mock.patch.object(sim_mod, 'window_exists', return_value=False), \
                mock.patch.object(sim_mod.pyperclip, 'copy') as copy:
            with self.assertRaises(TargetWindowGone) as caught:
                self.simulator.paste_into('WINDOW-AT-START', '一整段話')
        self.assertEqual(self.typed, [])
        copy.assert_called_once_with('一整段話')
        self.assertEqual(caught.exception.target, 'WINDOW-AT-START')

    def test_the_dev_switch_makes_a_live_window_count_as_gone_once(self):
        # --simulate-error target-gone: the fallback can be shown without closing a real window
        from whisperwriter import simulate
        self.addCleanup(simulate.disarm)
        simulate.arm('target-gone')
        with mock.patch.object(sim_mod, 'window_exists', return_value=True), \
                mock.patch.object(sim_mod.pyperclip, 'copy') as copy:
            with self.assertRaises(TargetWindowGone):
                self.simulator.paste_into('WINDOW-AT-START', '話')
            copy.assert_called_once_with('話')
            self.simulator.paste_into('WINDOW-AT-START', '話')          # spent: the next one pastes
        self.assertEqual(self.typed, [('WINDOW-AT-START', '話', None)])
        self.assertEqual(simulate.parse(['--simulate-error', 'target-gone'], {}), ['target-gone'])

    def test_an_unknown_start_window_cannot_be_checked_and_is_pasted_to_the_focus(self):
        # Wayland, or xdotool missing: remember_target_window() had nothing. That is today's
        # behaviour (the paste goes to whatever has the focus) and there is no window to say gone.
        with mock.patch.object(sim_mod, 'window_exists') as exists:
            self.simulator.paste_into(None, 'text')
        exists.assert_not_called()
        self.assertEqual(self.typed, [(None, 'text', None)])


class D_The_fallbacks_sentences(unittest.TestCase):
    def test_a_vanished_window_is_a_paste_failure_with_its_own_code(self):
        error = TargetWindowGone('77594631')
        self.assertEqual(error_log.classify(error, stage='paste'), ('paste', 'target-gone'))
        # whatever the stage: the exception says what it is
        self.assertEqual(error_log.classify(error), ('paste', 'target-gone'))

    def test_the_code_has_every_sentence_and_the_hint_names_the_clipboard(self):
        self.assertIn('target-gone', error_log.CODES)
        for sentence in (error_log.code_title, error_log.code_summary, error_log.code_advice,
                         error_log.code_hint):
            self.assertTrue(sentence('target-gone'))
        self.assertIn('clipboard', error_log.code_hint('target-gone').lower())


# -- main.py: accumulate, paste once, fall back --------------------------------------------------

class FakeRecIndicator(mock.Mock):
    """Every call a Mock; `set_session_text` is also kept as a list of what the label was told."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.session_texts = []
        self.set_session_text = self.session_texts.append


class FakeRecorder:
    """What start_result_thread() connects to: signals that record their slots."""

    def __init__(self, *args, **kwargs):
        self.running = False
        for name in ('statusSignal', 'resultSignal', 'levelSignal', 'partialSignal', 'timingSignal',
                     'sessionEndedSignal', 'finished', 'previewSignal', 'bandsSignal'):
            setattr(self, name, mock.MagicMock())

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def stop(self):
        self.running = False


class Host:
    """Just the state main.py's recording flow touches."""
    on_activation = main.WhisperWriterApp.on_activation
    start_result_thread = main.WhisperWriterApp.start_result_thread
    stop_result_thread = main.WhisperWriterApp.stop_result_thread
    on_transcription_complete = main.WhisperWriterApp.on_transcription_complete
    on_session_ended = main.WhisperWriterApp.on_session_ended
    _deliver_session = main.WhisperWriterApp._deliver_session
    record_daily_stats = main.WhisperWriterApp.record_daily_stats
    end_take = main.WhisperWriterApp.end_take

    def __init__(self):
        self._last_activation = float('-inf')
        self.result_thread = None
        self.input_simulator = mock.Mock()
        self.input_simulator.target_window_id = None
        self.typist = OrderedWorker('test-typing')
        self.local_model = 'MODEL'
        self.rec_indicator = FakeRecIndicator()
        self.correction_popup = mock.Mock()
        self.key_listener = mock.Mock()
        self.chime = mock.Mock()
        self.update_tray_status = mock.Mock()
        self.note_status = mock.Mock()
        self.note_transcription_timing = mock.Mock()
        self.reload_backend_if_pending = mock.Mock()
        self.open_correction_popup = mock.Mock()
        self.guiJob = SimpleNamespace(emit=lambda job: job())
        self.daily_stats = None


class E_Main(unittest.TestCase):
    def setUp(self):
        self.mode = 'continuous'
        self.chime_on = False
        self.now = 100.0
        FakeRecorder.created = []
        patches = [
            mock.patch.object(main, 'ContinuousRecorder', FakeRecorder),
            mock.patch.object(main, 'ResultThread', FakeRecorder),
            mock.patch.object(main.time, 'monotonic', lambda: self.now),
            mock.patch.object(main.gui_thread, 'is_gui_thread', lambda: True),
            mock.patch.object(ConfigManager, 'console_print', lambda m: None),
            mock.patch.object(ConfigManager, 'get_config_value', self.config_value),
            # the typing worker prints the traceback of the paste that raised (the fallback tests)
            mock.patch('whisperwriter.typing_worker.traceback.print_exc'),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.host = Host()
        self.addCleanup(self.host.typist.close)
        self.host.input_simulator.target_window_id = 'WINDOW-AT-START'
        self.host.input_simulator.paste_into.side_effect = self.paste_into
        self.pasted = []
        self.window_exists = True

    def config_value(self, *keys):
        return {'recording_mode': self.mode, 'noise_on_completion': self.chime_on,
                'add_trailing_space': False}.get(keys[-1])

    def paste_into(self, target, text):
        if not self.window_exists:
            raise TargetWindowGone(target)
        self.pasted.append((target, text))

    def start_session(self):
        self.host.on_activation()
        return self.host.result_thread

    def drain(self):
        self.assertTrue(self.host.typist.drain(WAIT))

    # -- nothing happens while the user is talking

    def test_a_segment_during_the_session_is_not_typed_pasted_or_chimed(self):
        self.chime_on = True
        self.start_session()
        self.host.on_transcription_complete('第一段')
        self.drain()
        self.host.input_simulator.typewrite.assert_not_called()
        self.host.input_simulator.paste_into.assert_not_called()
        self.host.input_simulator.remember_target_window.assert_called_once_with()   # only the start's
        self.host.chime.play.assert_not_called()
        self.host.key_listener.start.assert_not_called()

    def test_segments_pile_up_on_the_label_in_order(self):
        self.start_session()
        self.host.on_transcription_complete('第一段')
        self.host.on_transcription_complete('第二段')
        self.assertEqual(self.host.rec_indicator.session_texts[-2:], ['第一段', '第一段第二段'])

    def test_the_popup_and_the_counts_still_follow_each_segment(self):
        self.host.daily_stats = mock.Mock()
        self.start_session()
        with mock.patch.object(main, '_model_options', lambda: {}):
            self.host.on_transcription_complete('第一段')
        self.host.correction_popup.refresh.assert_called_once_with()
        self.assertEqual(self.host.daily_stats.record_async.call_args.args[0], '第一段')

    def test_without_a_label_segments_still_accumulate(self):
        self.host.rec_indicator = None
        self.start_session()
        self.host.on_transcription_complete('一')
        self.host.on_session_ended(False)
        self.drain()
        self.assertEqual(self.pasted, [('WINDOW-AT-START', '一')])

    # -- the end of the session pastes once

    def test_the_end_pastes_everything_once_into_the_window_the_session_started_in(self):
        self.start_session()
        for text in ('他說「你好', '世界」', '再見。'):
            self.host.on_transcription_complete(text)
        self.host.on_session_ended(False)
        self.drain()
        self.assertEqual(self.pasted, [('WINDOW-AT-START', '他說「你好世界」再見。')])

    def test_the_paste_of_a_session_says_how_many_segments_it_was(self):
        # #84: Shift+Enter can replace the paste only when it was one segment
        note = self.host.input_simulator.last_paste.note_session_paste
        for texts in (('單段',), ('一', '二', '三')):
            self.host.result_thread = None
            note.reset_mock()
            self.start_session().note_session_id('SID')     # as the recorder does (#321)
            for text in texts:
                self.host.on_transcription_complete(text)
            self.host.on_session_ended(False)
            self.drain()
            note.assert_called_once_with(len(texts), 'SID')
            self.now += 10

    def test_a_session_that_pasted_nothing_notes_nothing(self):
        self.window_exists = False
        self.start_session()
        self.host.on_transcription_complete('沒人收的話')
        self.host.on_session_ended(False)
        self.drain()
        self.host.input_simulator.last_paste.note_session_paste.assert_not_called()

    def test_the_target_is_the_window_at_the_start_not_the_one_the_user_has_moved_to(self):
        self.start_session()
        # the user reads a PDF, and the correction popup, which sets the simulator's target to
        # ITS window, is used in between
        self.host.input_simulator.target_window_id = 'THE-PDF'
        self.host.on_transcription_complete('話')
        self.host.on_session_ended(False)
        self.drain()
        self.assertEqual(self.pasted, [('WINDOW-AT-START', '話')])

    def test_the_label_is_cleared_when_the_session_starts(self):
        self.start_session()
        self.assertEqual(self.host.rec_indicator.session_texts, [''])

    def test_the_chime_plays_once_for_the_paste_not_for_each_segment(self):
        self.chime_on = True
        self.start_session()
        self.host.on_transcription_complete('一')
        self.host.on_transcription_complete('二')
        self.host.chime.play.assert_not_called()
        self.host.on_session_ended(False)
        self.drain()
        self.host.chime.play.assert_called_once_with()

    def test_a_session_that_heard_nothing_pastes_nothing(self):
        self.chime_on = True
        self.start_session()
        self.host.on_session_ended(False)
        self.drain()
        self.host.input_simulator.paste_into.assert_not_called()
        self.host.chime.play.assert_not_called()

    def test_a_session_that_ended_in_a_microphone_error_still_pastes_what_was_heard(self):
        self.start_session()
        self.host.on_transcription_complete('已經說的')
        self.host.on_session_ended(True)
        self.drain()
        self.assertEqual(self.pasted, [('WINDOW-AT-START', '已經說的')])

    def test_a_second_end_pastes_nothing_more(self):
        self.start_session()
        self.host.on_transcription_complete('話')
        self.host.on_session_ended(False)
        self.host.on_session_ended(False)
        self.drain()
        self.assertEqual(len(self.pasted), 1)

    def test_the_next_session_starts_from_nothing_and_its_own_window(self):
        self.start_session()
        self.host.on_transcription_complete('舊的')
        self.host.on_session_ended(False)
        self.drain()
        self.host.result_thread.running = False
        self.now += 10
        self.host.input_simulator.target_window_id = 'SECOND-WINDOW'
        self.start_session()
        self.host.on_transcription_complete('新的')
        self.host.on_session_ended(False)
        self.drain()
        self.assertEqual(self.pasted, [('WINDOW-AT-START', '舊的'), ('SECOND-WINDOW', '新的')])

    def test_the_session_end_signal_is_wired_to_the_end_handler(self):
        recorder = self.start_session()
        recorder.sessionEndedSignal.connect.assert_called_once_with(self.host.on_session_ended)

    # -- the window is gone

    def test_a_closed_start_window_means_no_paste_a_toast_and_the_correction_window(self):
        reported = []
        self.window_exists = False
        self.start_session()
        self.host.on_transcription_complete('沒人收的話')
        with mock.patch.object(error_log, 'report', lambda error, stage=None, fallback=None:
                               reported.append((error, stage))):
            typist = OrderedWorker('test-typing-reporting',
                                   on_error=lambda error: error_log.report(error, stage='paste'))
            self.addCleanup(typist.close)
            self.host.typist = typist
            self.host.on_session_ended(False)
            self.assertTrue(typist.drain(WAIT))
        self.assertEqual(self.pasted, [])
        self.assertEqual(len(reported), 1)
        self.assertIsInstance(reported[0][0], TargetWindowGone)
        self.assertEqual(reported[0][1], 'paste')
        self.host.open_correction_popup.assert_called_once_with()

    def test_the_vanished_window_does_not_chime_as_if_it_had_pasted(self):
        self.chime_on = True
        self.window_exists = False
        self.start_session()
        self.host.on_transcription_complete('話')
        self.host.on_session_ended(False)
        self.drain()
        self.host.chime.play.assert_not_called()

    # -- the transcript box closes after the one paste (#89)

    def test_the_box_stays_through_the_paste_and_closes_after_it(self):
        self.start_session()
        self.host.on_transcription_complete('話')
        order = []
        self.host.input_simulator.paste_into.side_effect = lambda target, text: order.append('paste')
        self.host.rec_indicator.end_session_text.side_effect = lambda: order.append('close')
        self.host.on_session_ended(False)
        self.drain()
        self.assertEqual(order, ['paste', 'close'])

    def test_a_segment_does_not_close_it(self):
        self.start_session()
        self.host.on_transcription_complete('話')
        self.host.rec_indicator.end_session_text.assert_not_called()

    def test_a_session_that_heard_nothing_closes_it_at_once(self):
        self.start_session()
        self.host.on_session_ended(False)
        self.host.rec_indicator.end_session_text.assert_called_once_with()

    def test_a_failed_paste_closes_it_too(self):
        self.window_exists = False
        self.start_session()
        self.host.on_transcription_complete('話')
        typist = OrderedWorker('test-typing-quiet', on_error=lambda error: None)
        self.addCleanup(typist.close)
        self.host.typist = typist
        self.host.on_session_ended(False)
        self.assertTrue(typist.drain(WAIT))
        self.host.rec_indicator.end_session_text.assert_called_once_with()

    def test_a_cancelled_session_closes_it_too(self):
        self.start_session()
        self.host.on_transcription_complete('話')
        self.host.stop_result_thread()
        self.host.rec_indicator.end_session_text.assert_called_once_with()

    def test_without_a_label_the_end_needs_none(self):
        self.host.rec_indicator = None
        self.start_session()
        self.host.on_session_ended(False)
        self.drain()

    # -- every other mode is what it was

    def test_one_take_modes_still_type_each_result_at_once(self):
        for mode in ('voice_activity_detection', 'press_to_toggle', 'hold_to_record'):
            self.mode = mode
            self.host.result_thread = None
            self.host.input_simulator.typewrite.reset_mock()
            self.start_session()
            self.host.on_transcription_complete('一次')
            self.drain()
            self.host.input_simulator.typewrite.assert_called_once_with('一次')
            self.host.key_listener.start.assert_called()
            self.now += 10

    def test_a_one_take_recorder_has_no_session_end_to_wire(self):
        self.mode = 'press_to_toggle'
        recorder = self.start_session()
        recorder.sessionEndedSignal.connect.assert_not_called()

    # -- #180: the end of every take reaches the paste route, behind its paste

    def finish(self, recorder):
        for call in recorder.finished.connect.call_args_list:
            call.args[0]()

    def test_a_take_that_ends_with_no_result_is_over_for_the_simulator(self):
        # cancelled, too short, or a session that heard nothing: no paste is submitted
        for mode in ('press_to_toggle', 'continuous'):
            self.mode = mode
            self.host.result_thread = None
            self.host.input_simulator.reset_mock()
            self.host.input_simulator.remember_target_window.return_value = 7
            recorder = self.start_session()
            self.host.stop_result_thread()
            self.finish(recorder)
            self.drain()
            self.host.input_simulator.take_over.assert_called_once_with(7)
            self.now += 10

    def test_the_end_of_a_take_comes_after_its_paste(self):
        order = []
        self.mode = 'press_to_toggle'
        self.host.input_simulator.remember_target_window.return_value = 3
        self.host.input_simulator.typewrite.side_effect = lambda text: order.append(('typed', text))
        self.host.input_simulator.take_over.side_effect = lambda take: order.append(('over', take))
        recorder = self.start_session()
        self.host.on_transcription_complete('一次')
        self.finish(recorder)
        self.drain()
        self.assertEqual(order, [('typed', '一次'), ('over', 3)])


if __name__ == '__main__':
    unittest.main(verbosity=2)
