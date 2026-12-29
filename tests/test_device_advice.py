# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#307: on a computer with integrated graphics the program measures whether the processor is faster, and
asks (device_check.py, device_advice.py, the question on the 「狀態」 page).

- The rule: which dictations count, when it is worth it, when the computer is quiet, how long a result
  is good for.
- The measurement: two servers of its own, one after the other, the same request to both; `stop()` ends
  it at once, and a dictation in the middle is not slower for it.
- What is said: one notice for each measurement, none after 「維持 GPU」 for nearly the same result; the
  row, the question, the way back when the processor turns out slower.
- A computer without integrated graphics pays nothing.

Stand-in servers and invented device names; no real graphics device was measured.
Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_device_advice
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import datetime
import json
import statistics
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

import numpy as np  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import patched_config  # noqa: E402
from test_whispercpp_backend import FakeServerCase  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402
from whispernib import app_paths, device_advice, device_check, engine_gate, main  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402
from whispernib.ui import settings_window as sw, status_page  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

CHIP = 'Some Chip'
INTEGRATED = {'device_lines': [f'ggml_vulkan: 0 = {CHIP} (driver) | uma: 1 | fp16: 1'], 'using': 'Vulkan0'}
CARD = {'device_lines': ['ggml_vulkan: 0 = Some Card (driver) | uma: 0 | fp16: 1'], 'using': 'Vulkan0'}
TODAY = datetime.date(2026, 12, 26)
SECOND = np.ones(16000, dtype=np.int16)


class Rule(unittest.TestCase):
    def test_five_dictations_of_three_seconds_are_worth_it(self):
        self.assertFalse(device_check.worth_it([9.0] * 4))
        self.assertTrue(device_check.worth_it([1.0, 1.0, 3.0, 9.0, 9.0]))
        self.assertFalse(device_check.worth_it([1.0, 1.0, 2.9, 9.0, 9.0]))

    def test_a_result_is_about_one_model_and_one_device_and_ages(self):
        wanted = {'model': ['a.bin', 5], 'gpu': CHIP}
        record = device_check.new_record(1.83, wanted, TODAY, None)
        self.assertEqual((record['speed'], record['answer'], record['told']), (1.83, None, False))
        self.assertTrue(device_check.about(record, wanted))
        self.assertTrue(device_check.about(record, dict(wanted, gpu=None)))     # (on the processor now)
        self.assertFalse(device_check.about(record, dict(wanted, model=['a.bin', 6])))
        self.assertFalse(device_check.about(record, dict(wanted, gpu='Another')))
        for broken in (None, [], {}, {'speed': 'x', 'subject': wanted}, {'speed': 2.0}):
            self.assertFalse(device_check.about(broken, wanted))
        self.assertFalse(device_check.too_old(record, TODAY + datetime.timedelta(days=179)))
        self.assertTrue(device_check.too_old(record, TODAY + datetime.timedelta(days=180)))
        self.assertTrue(device_check.too_old({'day': 'x'}, TODAY))

    def test_who_kept_the_gpu_is_asked_again_only_for_another_result(self):
        kept = {'speed': 2.0, 'answer': device_check.KEPT}
        for speed, answer in ((2.39, device_check.KEPT), (1.61, device_check.KEPT), (2.5, None), (1.5, None)):
            record = device_check.new_record(speed, {}, TODAY, kept)
            self.assertEqual((record['answer'], record['told']), (answer, answer is not None), speed)
        self.assertIsNone(device_check.new_record(2.0, {}, TODAY, dict(kept, answer=None))['answer'])

    def test_quiet(self):
        def look(plugged=True, free=10e9, busy=5.0, stopped=False):
            stop = threading.Event()
            if stopped:
                stop.set()
            fake = types.SimpleNamespace(
                Error=RuntimeError, cpu_percent=lambda interval: busy,
                virtual_memory=lambda: types.SimpleNamespace(available=free),
                sensors_battery=lambda: plugged if plugged is None else
                types.SimpleNamespace(power_plugged=plugged))
            with mock.patch.object(device_check, 'IDLE_LOOK_S', 0):
                return device_check.quiet(1e9, stop, fake)
        self.assertTrue(look())
        self.assertTrue(look(plugged=None))             # no battery at all
        self.assertFalse(look(plugged=False))
        self.assertFalse(look(busy=40.0))
        self.assertFalse(look(free=2.4e9))
        self.assertFalse(look(stopped=True))


class Measure(FakeServerCase):
    def engine(self, **control):
        opts = self.opts(**{**INTEGRATED, **control})
        return device_check.Engine(opts, opts['model_path'], 'off')

    def measured(self, **control):
        return device_check.Measurement(self.engine(**control), log=lambda _m: None).run()

    def test_both_devices_get_the_same_request_one_server_at_a_time(self):
        speed = self.measured(take_s={'gpu': 0.6, 'cpu': 0.2})
        self.assertGreater(speed, 1.8)
        self.assertLess(speed, 3.2)
        gpu, cpu = [e for e in self.events() if 'argv' in e]
        self.assertNotIn('-ng', gpu['argv'])
        self.assertIn('-ng', cpu['argv'])
        self.assertEqual(cpu['alive'], [])
        requests = self.requests()
        self.assertEqual(len(requests), 4)      # one that does not count and two on the GPU, one on the CPU
        for request in requests:
            self.assertEqual(request['fields'], requests[0]['fields'])
            self.assertEqual(request['wav_bytes'], requests[0]['wav_bytes'])
        self.assertEqual(requests[0]['fields']['temperature_inc'], '0.00')
        self.assertNotIn('--vad-model', gpu['argv'] + cpu['argv'])

    def test_a_near_result_gets_a_second_pass(self):
        self.measured(take_s={'gpu': 0.5, 'cpu': 0.4})
        self.assertEqual(len(self.requests()), 5)

    def test_another_device_than_the_one_that_is_meant_is_no_result(self):
        self.assertIsNone(self.measured(**CARD))
        self.assertEqual(self.requests(), [])

    def test_a_server_that_does_not_start_is_no_result(self):
        self.assertIsNone(self.measured(exit_on_start=3))

    def test_a_dictation_in_the_middle_is_not_slower_and_the_server_is_gone(self):
        control = dict(INTEGRATED, take_s={'gpu': 0.3, 'cpu': 0.3})
        backend = self.backend(**control)
        backend.transcribe(SECOND)
        usual = []
        for _ in range(3):
            begun = time.monotonic()
            backend.transcribe(SECOND)
            usual.append(time.monotonic() - begun)
        # from here on every server but the one that runs takes 60 s for a pass
        slow = self.opts(**dict(control, take_s={'gpu': 60, 'cpu': 60}))
        running = device_check.Measurement(device_check.Engine(slow, slow['model_path'], 'off'),
                                           log=lambda _m: None)
        gate, results = engine_gate.EngineGate(), []
        gate.on_work = running.stop
        worker = threading.Thread(target=lambda: results.append(running.run()))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(running.stop)
        assert_within(self, lambda: len([e for e in self.events() if 'argv' in e]) == 2
                      and getattr(running._server, 'load_s', None) is not None,
                      'the measuring server to be ready', pump=sleep_pump)
        pid = running._server.proc.pid
        begun = time.monotonic()
        with gate.dictation():
            backend.transcribe(SECOND)
        self.assertLess(time.monotonic() - begun, statistics.mean(usual) + 0.3)
        worker.join(5)
        self.assertEqual(results, [None])
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_stopped_before_it_begins(self):
        running = device_check.Measurement(self.engine(), log=lambda _m: None)
        running.stop()
        self.assertIsNone(running.run())


class Script(FakeServerCase):
    """tools/device_speed.py, for the day on a real device."""

    def test_it_prints_both_devices_and_the_ratio(self):
        self.opts(**INTEGRATED, take_s={'gpu': 0.4, 'cpu': 0.2})
        model = os.path.join(self.tmp.name, 'some-model.bin')
        open(model, 'wb').close()
        wrapper = os.path.join(self.tmp.name, 'server')
        with open(wrapper, 'w', encoding='utf-8') as f:
            f.write(f'#!/bin/sh\nexec {self.binary} "$@" --fake-control {self.tmp.name}/control.json\n')
        os.chmod(wrapper, 0o700)
        done = subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'device_speed.py'), wrapper, model,
                               '--passes', '2', '--threads', '2'],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout, rf'GPU: {CHIP}.*\n.*load .* first pass .*peak memory')
        self.assertIn('CPU: CPU', done.stdout)
        self.assertRegex(done.stdout, r'the processor has [12]\.\d\d times')
        self.assertNotIn(self.tmp.name, done.stdout)


class Takes(FakeServerCase):
    """What the backend tells about its dictations."""

    def test_the_first_one_after_a_start_and_long_ones_do_not_count(self):
        backend = self.backend(**INTEGRATED)
        self.assertTrue(backend.integrated)
        backend.transcribe(SECOND)
        self.assertEqual(len(backend.takes), 0)
        backend.transcribe(SECOND)
        backend.transcribe(np.zeros(16000 * 31, dtype=np.int16))
        backend.transcribe_segments(SECOND)     # (a file's sentence)
        self.assertEqual(len(backend.takes), 1)

    def test_a_dictation_during_which_the_server_started_again_does_not_count(self):
        backend = self.backend(**INTEGRATED)
        backend.transcribe(SECOND)
        backend.transcribe(SECOND)
        self.assertEqual(len(backend.takes), 1)
        backend.server.proc.kill()
        backend.server.proc.wait(20)
        backend.transcribe(SECOND)
        self.assertEqual(len(backend.takes), 1)

    def test_a_computer_that_has_a_card_too_gets_no_advice(self):
        """A laptop with both can compute on the integrated GPU: the card would be right there, not the processor."""
        both = {**INTEGRATED, 'device_lines': [*INTEGRATED['device_lines'],
                                               'ggml_vulkan: 1 = Some Card (driver) | uma: 0 | fp16: 1']}
        backend = self.backend(**both)
        self.assertTrue(backend.server.device_log.integrated(), 'control: that one computes')
        self.assertFalse(backend.integrated)

    def test_a_card_and_the_processor_are_not_integrated(self):
        self.assertFalse(self.backend(**CARD).integrated)
        self.assertFalse(self.backend(whispercpp={'device': 'cpu'}, **INTEGRATED).integrated)


class Gate(unittest.TestCase):
    def test_every_kind_of_work_ends_what_runs(self):
        def turn(manager):
            with manager:
                pass
        for begin in (lambda g: turn(g.dictation()), lambda g: turn(g.exclusive()),
                      lambda g: turn(g.recording(lambda: False)), lambda g: turn(g.transcript(lambda: False)),
                      lambda g: g.set_paused('dictation', True)):
            gate, calls = engine_gate.EngineGate(), []
            gate.on_work = lambda: calls.append(1)
            begin(gate)
            self.assertEqual(calls, [1])
            gate.set_paused('dictation', False)
            self.assertEqual(calls, [1])


class StateCase(unittest.TestCase):
    """ui-state.json in a temporary folder, and an engine that only has what the advice reads."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = os.path.join(folder.name, 'ui-state.json')
        self.model = os.path.join(folder.name, 'model.bin')
        with open(self.model, 'wb') as f:
            f.write(b'x' * 10)
        patcher = mock.patch.object(app_paths, 'ui_state_path', lambda environ=None: self.state)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(setattr, engine_gate.GATE, 'on_work', None)

    def engine(self, gpu=True, takes=(4.0,) * 5, preview=False):
        return types.SimpleNamespace(
            opts={'model_path': self.model, 'server_path': None, 'threads': 4, 'use_gpu': gpu,
                  'flash_attn': 'auto'},
            running_model=self.model, flash_attn='off', integrated=gpu,
            device_name=CHIP if gpu else 'CPU', takes=collections.deque(takes, maxlen=5),
            preview=types.SimpleNamespace(ready=preview))

    def stored(self):
        with open(self.state, encoding='utf-8') as f:
            return json.load(f)[device_advice.KEY]


class Advice(StateCase):
    def setUp(self):
        super().setUp()
        self.now, self.free, self.fixed, self.told = self.engine(), True, False, []
        self.speed, self.measured, self.today = 1.89, 0, TODAY

    def advice(self):
        case = self

        class Measured:
            def __init__(self, _engine):
                self.stopped = threading.Event()

            def stop(self):
                self.stopped.set()

            def run(self):
                case.measured += 1
                return None if self.stopped.is_set() else case.speed

        advice = device_advice.DeviceAdvice(
            lambda: self.now, lambda: self.free, lambda: self.fixed, self.told.append,
            today=lambda: self.today, measurement=Measured, quiet=lambda size, stopped: size == 10)
        self.addCleanup(advice.deleteLater)
        advice.engine_changed()
        return advice

    def measure(self, advice):
        """What the timer does after a dictation, and the worker's answer."""
        advice.dictated()
        self.assertTrue(advice._timer.isActive())
        advice._timer.stop()
        advice._look()
        assert_within(self, lambda: advice._running is None, 'the measurement to end')

    def test_not_worth_it_not_integrated_or_set_by_a_profile_starts_no_timer(self):
        for takes, gpu, fixed in (((1.0,) * 5, True, False), ((4.0,) * 5, False, False),
                                  ((4.0,) * 5, True, True)):
            self.now, self.fixed = self.engine(gpu, takes), fixed
            advice = self.advice()
            advice.dictated()
            self.assertFalse(advice._timer.isActive())

    def test_faster_says_so_once_and_asks(self):
        advice = self.advice()
        self.assertEqual(advice.row(CHIP), f'{CHIP}（內建顯示晶片）')
        self.measure(advice)
        self.assertEqual(self.told, ['這台電腦用 CPU 轉寫比較快，速度約是 1.8 倍。按這裡看看。'])
        self.assertEqual(advice.question(),
                         ('這台電腦用 CPU 轉寫比較快，速度約是內建顯示晶片的 1.8 倍。',
                          [('改用 CPU', 'changed'), ('維持 GPU', 'kept')]))
        self.assertEqual(advice.row(CHIP), f'{CHIP}（內建顯示晶片）')
        advice.dictated()
        self.assertFalse(advice._timer.isActive())
        self.advice().dictated()                # the program starts again
        self.assertEqual((len(self.told), self.measured), (1, 1))

    def test_the_preview_is_named_where_it_runs(self):
        self.now = self.engine(preview=True)
        advice = self.advice()
        self.measure(advice)
        self.assertTrue(advice.question()[0].endswith('1.8 倍。\n改用 CPU 之後，錄音時不會有即時預覽。'))

    def test_not_faster_says_it_in_the_row_only(self):
        self.speed = 1.29
        advice = self.advice()
        self.measure(advice)
        self.assertEqual((self.told, advice.question()), ([], None))
        self.assertEqual(advice.row(CHIP), f'{CHIP}（內建顯示晶片）。量過了，改用 CPU 不會明顯變快。')

    def test_no_result_leaves_everything_as_it_is_three_times_a_day(self):
        self.speed = None
        advice = self.advice()
        for _ in range(3):
            self.measure(advice)
        advice._look()
        self.assertEqual(self.measured, 3)
        self.assertEqual((advice.row(CHIP), advice.question()), (f'{CHIP}（內建顯示晶片）', None))
        self.assertFalse(os.path.exists(self.state))
        self.today += datetime.timedelta(days=1)
        self.measure(advice)
        self.assertEqual(self.measured, 4)

    def test_nothing_begins_while_something_runs(self):
        advice = self.advice()
        self.free = False
        advice._look()
        self.assertIsNone(advice._running)

    def test_a_notice_waits_for_the_end_of_a_dictation(self):
        advice = self.advice()
        advice.dictated()
        advice._look()
        self.free = False                       # a dictation began just as the result came
        assert_within(self, lambda: advice._running is None, 'the measurement to end')
        self.assertEqual(self.told, [])
        advice.dictated()
        self.assertTrue(advice._timer.isActive())
        self.free = True
        advice._look()
        self.assertEqual(len(self.told), 1)

    def test_work_ends_the_measurement(self):
        advice = self.advice()
        entered, go = threading.Event(), threading.Event()

        def wait(size, stopped):
            entered.set()
            go.wait(20)
            return True
        advice._quiet = wait
        advice._look()
        entered.wait(20)
        engine_gate.GATE.set_paused('dictation', True)
        engine_gate.GATE.set_paused('dictation', False)
        go.set()
        assert_within(self, lambda: advice._running is None, 'the measurement to end')
        self.assertFalse(os.path.exists(self.state))
        self.assertIsNone(engine_gate.GATE.on_work)

    def test_who_keeps_the_gpu_hears_nothing_more_of_nearly_the_same(self):
        advice = self.advice()
        self.measure(advice)
        self.assertIsNone(advice.answer('kept'))
        self.assertIsNone(advice.question())
        self.assertEqual(advice.row(CHIP), f'{CHIP}（內建顯示晶片）。CPU 的速度約是 1.8 倍，你選了 GPU。')
        self.today += datetime.timedelta(days=200)
        self.speed = 2.1
        advice = self.advice()
        self.measure(advice)
        self.assertEqual((len(self.told), advice.question()), (1, None))
        self.today += datetime.timedelta(days=200)
        self.speed = 3.0
        advice = self.advice()
        self.measure(advice)
        self.assertEqual(len(self.told), 2)
        self.assertIsNotNone(advice.question())

    def changed_to_the_cpu(self, takes):
        advice = self.advice()
        self.measure(advice)
        self.assertEqual(advice.answer('changed'), 'cpu')
        self.now = self.engine(gpu=False, takes=())
        advice = self.advice()                  # (also what a new start of the program finds)
        self.assertTrue(device_advice.concerns(self.now))
        self.assertEqual(advice.row('CPU'), 'CPU。量過了，速度約是內建顯示晶片的 1.8 倍。')
        for took in takes:
            self.now.takes.append(took)
            advice.dictated()
        return advice

    def test_after_the_change_five_dictations_are_compared(self):
        advice = self.changed_to_the_cpu([2.0] * 5)
        self.assertEqual((self.stored()['before'], self.stored()['after']), (4.0, 2.0))
        self.assertIsNone(advice.question())
        self.assertEqual(advice.row('CPU'), 'CPU。量過了，速度約是內建顯示晶片的 1.8 倍。')

    def test_slower_after_all_offers_the_way_back(self):
        advice = self.changed_to_the_cpu([5.0] * 4)
        self.assertIsNone(advice.question())
        self.now.takes.append(5.0)
        advice.dictated()
        self.assertEqual(advice.question(), ('實際用起來，CPU 沒有比較快。',
                                             [('改回 GPU', 'back'), ('維持 CPU', 'stay')]))
        self.assertEqual(advice.row('CPU'), 'CPU。實際用起來沒有比較快。')
        self.assertEqual(advice.answer('back'), 'gpu')
        self.now = self.engine()
        advice = self.advice()
        self.assertEqual(self.stored()['answer'], 'kept')
        self.assertIsNone(advice.question())

    def test_changed_after_a_new_start_it_is_compared_with_the_time_at_the_measurement(self):
        self.measure(self.advice())
        self.now = self.engine(takes=())
        advice = self.advice()
        advice.answer('changed')
        self.assertEqual(self.stored()['before'], 4.0)

    def test_slower_and_kept_asks_no_more(self):
        advice = self.changed_to_the_cpu([5.0] * 5)
        self.assertIsNone(advice.answer('stay'))
        self.assertIsNone(advice.question())
        self.assertIsNone(self.advice().question())

    def test_a_setting_that_could_not_be_saved_leaves_the_question(self):
        advice = self.advice()
        self.measure(advice)
        advice.answer('changed')
        advice.not_changed('changed')
        self.assertIsNotNone(advice.question())

    def test_another_model_is_another_question(self):
        self.measure(self.advice())
        with open(self.model, 'ab') as f:
            f.write(b'y')
        advice = self.advice()
        self.assertIsNone(advice.question())


class Page(StateCase):
    def test_the_question_comes_goes_and_answers(self):
        page = status_page.StatusPage()
        self.addCleanup(page.deleteLater)
        answers = []
        page.deviceAnswered.connect(answers.append)
        page.refresh_facts()
        self.assertIsNone(page.device_message)          # nothing is built where nothing is asked
        facts = {'device': CHIP, 'device_question': ('text', [('one', 'a'), ('two', 'b')])}
        page.set_facts_provider(lambda: facts)
        page.refresh_facts()
        self.assertFalse(page.device_message.isHidden())
        self.assertEqual([b.text() for b in page.device_buttons], ['one', 'two'])
        for button in page.device_buttons:
            button.click()
        self.assertEqual(answers, ['a', 'b'])
        facts['device_question'] = None
        page.refresh_facts()
        self.assertTrue(page.device_message.isHidden())


class Host:
    on_device_answered = main.WhisperWriterApp.on_device_answered
    note_transcription_timing = main.WhisperWriterApp.note_transcription_timing
    result_thread = None

    def __init__(self, engine):
        self.local_model, self.settings_window, self.notify = engine, None, mock.Mock()


class Wiring(StateCase):
    def setUp(self):
        super().setUp()
        patched_config(self)

    def test_a_computer_without_integrated_graphics_pays_nothing(self):
        card = self.engine()
        card.integrated = False
        psutil = mock.MagicMock()
        with mock.patch.object(main, 'QObject', object), mock.patch.dict(sys.modules, psutil=psutil), \
                mock.patch.object(device_advice.ui_state, 'read') as read, \
                mock.patch.object(device_advice, 'QTimer') as timer:
            for engine in (card, None, types.SimpleNamespace(transcribe=None)):
                host = Host(engine)
                main._tell_window_the_engine_changed(host)
                host.note_transcription_timing({'seconds': 9.0})
                self.assertFalse(hasattr(host, 'device_advice'))
        read.assert_not_called()
        timer.assert_not_called()
        self.assertEqual(psutil.mock_calls, [])

    def test_the_processor_by_hand_is_left_alone(self):
        host = Host(self.engine(gpu=False))
        main._look_at_the_device(host)
        self.assertFalse(hasattr(host, 'device_advice'))

    def test_a_dictation_starts_the_waiting_and_the_notice_opens_the_page(self):
        host = Host(self.engine())
        main._look_at_the_device(host)
        self.addCleanup(host.device_advice.deleteLater)
        host.note_transcription_timing({'seconds': 9.0})
        self.assertTrue(host.device_advice._timer.isActive())
        host.device_advice._tell('text')
        host._ensure_settings_window = mock.Mock()
        host.notify.call_args.args[2]()
        host._ensure_settings_window.return_value.open_status.assert_called_once_with()

    def test_what_counts_as_nothing_to_do(self):
        host = Host(None)
        self.assertTrue(main._nothing_to_do(host))
        host.program_recording = types.SimpleNamespace(recording=lambda: True)
        self.assertFalse(main._nothing_to_do(host))
        host.program_recording = types.SimpleNamespace(recording=lambda: False)
        host.transcripts_queue = types.SimpleNamespace(active=lambda: True)
        self.assertFalse(main._nothing_to_do(host))
        del host.transcripts_queue
        with engine_gate.GATE.dictation():
            self.assertFalse(main._nothing_to_do(host))
        host._engine_loading = True
        self.assertFalse(main._nothing_to_do(host))


class TheButton(StateCase):
    """「改用 CPU」 writes the setting as 「套用」 does."""

    def setUp(self):
        super().setUp()
        cm = patched_config(self)
        cm.config = cm.load_default_config()
        for patch in (mock.patch.object(sw, 'credentials'), mock.patch.object(ConfigManager, 'save_config')):
            self.save = patch.start()
            self.addCleanup(patch.stop)
        self.window = sw.SettingsWindow()
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.applied = []
        self.window.settings_applied.connect(lambda *what: self.applied.append(what))
        self.host = Host(None)
        self.host.settings_window = self.window
        self.host.device_advice = mock.Mock()
        self.host.device_advice.answer.return_value = 'cpu'

    def device(self):
        return ConfigManager.get_config_value(*main.DEVICE.split('.'))

    def test_the_setting_is_saved_shown_and_applied(self):
        self.assertEqual(self.device(), 'gpu')
        self.host.on_device_answered('changed')
        self.assertEqual(self.device(), 'cpu')
        self.save.assert_called_once()
        self.assertEqual(self.window.settings[main.DEVICE].value(), 'cpu')
        self.assertFalse(self.window.has_unsaved_changes())
        self.assertEqual(self.applied, [('reload_backend', [main.DEVICE])])
        self.host.device_advice.not_changed.assert_not_called()

    def test_other_edits_stay_unapplied(self):
        setting = self.window.settings['misc.print_to_terminal']
        setting.set_value(not setting.value())
        self.host.on_device_answered('changed')
        self.assertEqual(self.window.unapplied_settings(), [setting])

    def test_not_saved(self):
        self.save.side_effect = OSError('full')
        with mock.patch.object(sw, 'cannot_save') as said:
            self.host.on_device_answered('changed')
        said.assert_called_once()
        self.assertEqual((self.device(), self.applied), ('gpu', []))
        self.host.device_advice.not_changed.assert_called_once_with('changed')


if __name__ == '__main__':
    unittest.main()
