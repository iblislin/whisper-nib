# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71: tools/streaming-c/onnx/live_try.py, the stand-alone live try-out on ONNX Runtime. No model is
needed (the decoder is a fake piece that records what it was asked to read):
  - the piece cut is the app's (whisper_stream.closes / quiet_cut);
  - a take of at most 26 s runs exactly the ONNX runner's steps (ortstream.schedule, which bench.py
    runs), however the sound arrives in packets, so its text is the runner's text;
  - a longer take is cut where the app cuts it, and the next piece starts with the rest;
  - WebGPU that cannot be used falls back to the CPU with a note for the window;
  - the window, offscreen, feeds a file through the same path and shows final and provisional text;
  - #72: the two modes (blockcausal1, CTC) each load only their own sessions (CTC: no decoder), a
    mode switch ends the old engine before the new one starts, and the model's own process
    (ProcessEngine, with the fakes of tests/fixtures/live_try_fake_engine.py) runs a take and ends
    when closed;
  - the GPU memory meter: per process where nvidia-smi has it, else the card above its start;
  - the opt-in save of a take (「保存這次的聲音與文字」): the wav and json of a ticked take, nothing
    for an unticked one, and the sound-waiting figure that starts again with each piece.

Skipped where onnxruntime, tokenizers or PySide6 is not installed.
Run:  QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_live_try -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import queue  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
import wave  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402
from unittest import mock  # noqa: E402

import numpy as np  # noqa: E402

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-c', 'onnx'))

HAVE_ORT = all(importlib.util.find_spec(m) is not None for m in ('onnxruntime', 'tokenizers'))
HAVE_QT = importlib.util.find_spec('PySide6') is not None

if HAVE_ORT:
    import live_try as lt  # noqa: E402
    import ortstream as osr  # noqa: E402
    import whisper_stream as ws  # noqa: E402

SR = 16000


class FakePiece:
    """Records each step as (piece number, k, samples read, last); text = the step numbers."""
    made = []

    def __init__(self, runner):
        self.n = len(FakePiece.made)
        self.calls = []
        FakePiece.made.append(self)

    def step(self, x, k, last, timer=None):
        self.calls.append((k, len(x), last))
        return f'{self.n}:{k}{"!" if last else ""} ', 'prov'


def run_take(sound, packet, cut_after=24.0):
    """Feed `sound` in packets of `packet` samples, press Stop, return (events, pieces' calls)."""
    FakePiece.made = []
    events = queue.SimpleQueue()
    with mock.patch.object(osr, 'Piece', FakePiece):
        take = lt.Take(object(), events, cut_after)
        for i in range(0, len(sound), packet):
            take.feed(sound[i:i + packet])
        take.finish()
        take.join(20)
        assert not take._thread.is_alive()
    got = []
    while not events.empty():
        got.append(events.get())
    return got, [p.calls for p in FakePiece.made]


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class SameCutAsTheApp(unittest.TestCase):
    def test_closes(self):
        for cut_after in np.arange(8.0, 29.0, 0.5):     # need(k) is 2k + 2.03: odd values tell 1 s apart
            for k in range(1, 16):
                self.assertEqual(lt.closes(k, cut_after), ws.closes(k, cut_after), (k, cut_after))
        self.assertEqual(lt.CUT_AFTER, ws.CUT_AFTER)
        self.assertEqual(lt.STEP_BUDGET_S, ws.STEP_BUDGET_S)

    def test_quiet_cut(self):
        rng = np.random.default_rng(7)
        for seed in range(5):
            x = rng.normal(0, 0.1, int(27 * SR)).astype(np.float32)
            x[int((24.3 + 0.3 * seed) * SR):int((24.5 + 0.3 * seed) * SR)] = 0.0
            k = next(k for k in range(1, 20) if ws.closes(k))
            self.assertEqual(lt.quiet_cut(x, k), ws.quiet_cut(x, k))


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class TheRunnersSteps(unittest.TestCase):
    def test_a_take_runs_the_schedule_bench_runs(self):
        for seconds in (3.0, 5.0, 12.34, 24.77, 25.9):
            n = int(seconds * SR)
            want = osr.schedule(n)
            for packet in (1600, 4801, n):          # the microphone's 0.1 s, odd sizes, all at once
                _, pieces = run_take(np.zeros(n, np.float32), packet)
                self.assertEqual(pieces, [want], (seconds, packet))

    def test_the_text_is_the_last_steps(self):
        n = int(7 * SR)
        events, _ = run_take(np.zeros(n, np.float32), 1600)
        kinds = [e[0] for e in events]
        self.assertEqual(kinds[-1], 'done')
        self.assertEqual(events[-1][1], '0:3! ')
        texts = [e[1:] for e in events if e[0] == 'text']
        self.assertEqual(texts, [('0:1 ', 'prov'), ('0:2 ', 'prov'), ('0:3! ', '')])
        self.assertEqual([s['last'] for s in events[-1][2]], [False, False, True])

    def test_stop_before_any_sound(self):
        events, pieces = run_take(np.zeros(0, np.float32), 1600)
        self.assertEqual(pieces, [[]])
        self.assertEqual(events, [('done', '', [])])

    def test_a_long_take_is_cut_where_the_app_cuts_it(self):
        rng = np.random.default_rng(3)
        x = rng.normal(0, 0.1, int(40 * SR)).astype(np.float32)
        x[int(25.0 * SR):int(25.2 * SR)] = 0.0       # the quiet spot after 24 s
        events, pieces = run_take(x, 1600)
        k = next(k for k in range(1, 20) if ws.closes(k))
        cut = ws.quiet_cut(x, k)
        self.assertTrue(int(25.0 * SR) <= cut <= int(25.2 * SR), cut)
        first = pieces[0]
        self.assertEqual(first[:-1], [(j, int(round(osr.need(j) * SR)), False) for j in range(1, k)])
        self.assertEqual(first[-1], (k, cut, True))
        rest = len(x) - cut
        self.assertEqual(pieces[1], osr.schedule(rest))
        self.assertTrue(events[-1][1].startswith(f'0:{k}! 1:'), events[-1][1])


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class TheSoundWaiting(unittest.TestCase):
    """The step event's behind_s counts the current piece's sound that is received and not yet
    stepped over: it starts again with each piece (a cut at 24 s once showed -23.4 s)."""

    def long_take(self):
        rng = np.random.default_rng(3)
        x = rng.normal(0, 0.1, int(40 * SR)).astype(np.float32)
        x[int(25.0 * SR):int(25.2 * SR)] = 0.0
        return x

    def test_it_never_goes_negative_across_a_cut(self):
        x = self.long_take()
        for packet in (1600, len(x)):
            events, _ = run_take(x, packet)
            behind = [e[3] for e in events if e[0] == 'step']
            self.assertGreater(len(behind), 12, packet)
            self.assertGreaterEqual(min(behind), 0.0, (packet, behind))

    def test_after_a_cut_it_is_what_the_cut_left(self):
        x = self.long_take()
        events, _ = run_take(x, len(x))         # one packet: everything has been received at the cut
        k = next(k for k in range(1, 20) if ws.closes(k))
        cut = ws.quiet_cut(x, k)
        steps = [e for e in events if e[0] == 'step']
        at_cut = steps[k - 1]
        self.assertTrue(at_cut[2])
        self.assertAlmostEqual(at_cut[3], (len(x) - cut) / SR, places=6)
        first_of_next = steps[k]                # the new piece's step 1 reads need(1) of the rest
        self.assertAlmostEqual(first_of_next[3], (len(x) - cut - int(round(osr.need(1) * SR))) / SR, places=6)

    def test_audio_seconds_run_over_the_whole_take(self):
        x = self.long_take()
        events, _ = run_take(x, 1600)
        audio = [e[4] for e in events if e[0] == 'step']
        self.assertEqual(audio, sorted(audio))
        self.assertAlmostEqual(audio[-1], len(x) / SR, places=6)


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class Resampling(unittest.TestCase):
    """A microphone that takes only its own rate: packets resampled one by one give the samples of
    the whole recording resampled at once."""

    def test_packets_give_the_whole_signal(self):
        rng = np.random.default_rng(5)
        for rate in (44100, 48000, 22050, 8000, 16000):
            x = rng.normal(0, 0.1, rate * 3 + 17).astype(np.float32)
            step = rate / SR
            pos = step * np.arange(int(np.floor((len(x) - 1) / step)) + 1)
            whole = np.interp(pos, np.arange(len(x)), x)
            for packet in (int(0.1 * rate), 1, 7, 333, len(x)):
                r = lt.Resampler(rate)
                got = np.concatenate([r(x[i:i + packet]) for i in range(0, len(x), packet)])
                self.assertEqual(len(got), len(whole), (rate, packet))
                np.testing.assert_allclose(got, whole, atol=1e-6, err_msg=f'{rate} {packet}')


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class Fallback(unittest.TestCase):
    def test_webgpu_that_fails_gives_the_cpu_and_a_note(self):
        import bench
        cpu = NS(active={'block': 'CPUExecutionProvider'})
        with mock.patch.object(bench, 'register_plugin', side_effect=RuntimeError('no plugin here')), \
                mock.patch('onnxruntime.get_available_providers', return_value=['CPUExecutionProvider']), \
                mock.patch.object(osr, 'Runner', return_value=cpu) as runner, \
                mock.patch.object(lt, 'warm_up') as warm, mock.patch.object(lt.log, 'exception'):
            r, what, note = lt.open_runner('MODEL', 'webgpu')
        self.assertIs(r, cpu)
        self.assertEqual(what, 'CPU')
        self.assertIn('no plugin here', note)
        self.assertEqual(runner.call_args.args[:2], ('MODEL', 'cpu'))
        warm.assert_called_once_with(cpu, 'bc1')

    def open_on_a_fake_gpu(self, runners, warm_up=None):
        import bench
        dev = NS(ep_name='WebGpuExecutionProvider', vendor='v', device=NS(metadata={'Description': 'GPU'}, vendor='v'))
        with mock.patch.object(bench, 'register_plugin', return_value='WebGpuExecutionProvider'), \
                mock.patch('onnxruntime.get_available_providers', return_value=['CPUExecutionProvider']), \
                mock.patch('onnxruntime.get_ep_devices', return_value=[dev]), \
                mock.patch('onnxruntime.SessionOptions'), \
                mock.patch.object(bench, 'device_values_work', return_value=True), \
                mock.patch.object(osr, 'Runner', side_effect=runners), \
                mock.patch.object(lt, 'warm_up', side_effect=warm_up), \
                mock.patch.object(lt.log, 'exception'):
            return lt.open_runner('MODEL', 'webgpu', 'D3D12')

    def test_sessions_left_on_the_cpu_count_as_a_fallback(self):
        partial = NS(active={'block': 'WebGpuExecutionProvider', 'decoder': 'CPUExecutionProvider'})
        cpu = NS(active={'block': 'CPUExecutionProvider'})
        r, what, note = self.open_on_a_fake_gpu([partial, cpu])
        self.assertIs(r, cpu)
        self.assertIn('decoder', note)

    def test_a_gpu_that_fails_the_warm_up_gives_the_cpu(self):
        gpu = NS(active={'block': 'WebGpuExecutionProvider'})
        cpu = NS(active={'block': 'CPUExecutionProvider'})

        def warm(r, mode):
            if r is gpu:
                raise RuntimeError('[Device] is lost.')
        r, what, note = self.open_on_a_fake_gpu([gpu, cpu], warm)
        self.assertIs(r, cpu)
        self.assertIn('is lost', note)
        self.assertIn('WhisperNib', note)

    def test_a_working_gpu(self):
        gpu = NS(active={'block': 'WebGpuExecutionProvider'})
        r, what, note = self.open_on_a_fake_gpu([gpu])
        self.assertIs(r, gpu)
        self.assertEqual((what, note), ('WebGPU D3D12 GPU', ''))


def wait_threads(test):
    """The program's own threads (load, take, file) have ended (tests-waiting rule 5)."""
    from wait_support import assert_within
    assert_within(test, lambda: not [t for t in threading.enumerate() if t.name.startswith('live-try')],
                  "live_try's threads to end")


def write_wav(path, seconds, amplitude=0.05):
    x = (amplitude * np.sin(np.arange(int(seconds * SR)) * 2 * np.pi * 440 / SR) * 32767).astype('<i2')
    if amplitude > 0.5:
        x[:2] = (-32768, 32767)         # both ends of the 16-bit range survive the round trip
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(x.tobytes())


@unittest.skipUnless(HAVE_ORT and HAVE_QT, 'onnxruntime, tokenizers or PySide6 is not installed')
class TheWindow(unittest.TestCase):
    def test_a_file_goes_through_the_window(self):
        from PySide6.QtWidgets import QApplication
        from wait_support import assert_within
        QApplication.instance() or QApplication(sys.argv[:1])
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, 'tone.wav')
        write_wav(path, 7.0)
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav=path, fast=True, quit=True, modes=['bc1'])
        FakePiece.made = []
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE GPU', '')), \
                mock.patch.object(lt, 'warm_up'), mock.patch.object(osr, 'Piece', FakePiece):
            w = lt.make_window(a, FakeMeter(), lt.ThreadEngine)
            try:
                w.show()
                assert_within(self, lambda: w.results, 'the take to end')
                self.assertIn('FAKE GPU', w.ep_label.text())
                self.assertEqual([(r['mode'], r['text']) for r in w.results], [('bc1', '0:3! ')])
                self.assertEqual(w.final + w.prov, '0:3! ')
                self.assertEqual(FakePiece.made[0].calls, osr.schedule(7 * SR))
                self.assertIn('上一步', w.step_label.text())
                self.assertEqual(w.start_button.text(), '開始')
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)
                os.remove(path)
                os.rmdir(tmp)

    def take_in_the_window(self, tick, seconds=7.0):
        """Feed a tone file through the window with the save box ticked (or not) before Start (--wav
        presses Start itself once the model is loaded); (tone path, takes folder, status line, args)."""
        from PySide6.QtWidgets import QApplication
        from wait_support import assert_within
        QApplication.instance() or QApplication(sys.argv[:1])
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, 'tone.wav')
        write_wav(path, seconds, amplitude=0.95)     # loud: a wrong scale to 16 bits would show
        takes = os.path.join(tmp, 'takes')
        a = NS(model=os.path.join(tmp, 'MODEL'), ep='webgpu', backend=None, inplace=False, cut_after=24.0,
               device=None, wav=path, fast=True, quit=True, modes=['bc1'], takes=takes)
        FakePiece.made = []
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE GPU', '')), \
                mock.patch.object(lt, 'warm_up'), mock.patch.object(osr, 'Piece', FakePiece):
            w = lt.make_window(a, FakeMeter(), lt.ThreadEngine)
            try:
                self.assertFalse(w.save_box.isChecked())        # off by default
                w.save_box.setChecked(tick)                     # before the event loop runs Start
                w.show()
                assert_within(self, lambda: w.results, 'the take to end')
                status = w.step_label.text()
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)
        return path, takes, status, a

    def test_a_ticked_take_is_saved_as_wav_and_json(self):
        import json
        path, takes, status, a = self.take_in_the_window(True)
        names = sorted(os.listdir(takes))
        self.assertEqual(len(names), 2, names)
        stem = names[0][:-len('.json')]
        self.assertEqual(names, [stem + '.json', stem + '.wav'])
        self.assertRegex(stem, r'^\d{8}-\d{6}-bc1$')
        with wave.open(os.path.join(takes, stem + '.wav'), 'rb') as saved, wave.open(path, 'rb') as sent:
            self.assertEqual((saved.getnchannels(), saved.getsampwidth(), saved.getframerate()), (1, 2, SR))
            self.assertEqual(saved.readframes(saved.getnframes()), sent.readframes(sent.getnframes()))
        with open(os.path.join(takes, stem + '.json'), encoding='utf-8') as f:
            doc = json.load(f)
        self.assertEqual((doc['mode'], doc['engine'], doc['ep']), ('bc1', 'FAKE GPU', 'webgpu'))
        self.assertEqual(doc['model'], os.path.abspath(a.model))
        self.assertEqual(doc['final_text'], '0:3! ')
        self.assertEqual(doc['wav'], stem + '.wav')
        self.assertAlmostEqual(doc['audio_seconds'], 7.0, places=3)
        steps = doc['steps']
        self.assertEqual([s['index'] for s in steps], [1, 2, 3])
        self.assertEqual([s['last'] for s in steps], [False, False, True])
        self.assertEqual([s['committed'] for s in steps], ['0:1 ', '0:2 ', '0:3! '])
        self.assertEqual([s['provisional'] for s in steps], ['prov', 'prov', ''])
        for s, want in zip(steps, (osr.need(1), osr.need(2), 7.0)):
            self.assertAlmostEqual(s['audio_seconds'], want, places=2)
            self.assertGreaterEqual(s['step_seconds'], 0.0)
        self.assertIn(os.path.join(takes, stem + '.wav'), status)

    def test_an_unticked_take_saves_nothing(self):
        path, takes, status, a = self.take_in_the_window(False)
        self.assertFalse(os.path.exists(takes))
        self.assertNotIn('已保存', status)

    def test_the_box_counts_at_start_only(self):
        """Ticked after Start (the box is locked then, so only in code), the running take is not saved."""
        from PySide6.QtWidgets import QApplication
        from wait_support import assert_within
        QApplication.instance() or QApplication(sys.argv[:1])
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav='', fast=False, quit=False, modes=['bc1'], takes=os.path.join(tmp, 'takes'))
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE', '')), \
                mock.patch.object(lt, 'warm_up'), mock.patch.object(osr, 'Piece', FakePiece), \
                mock.patch.object(lt, 'Microphone', lambda sink, device: NS(stop=lambda: None)):
            w = lt.make_window(a, FakeMeter(), lt.ThreadEngine)
            try:
                wait_threads(self)
                w.poll()
                w.start_button.click()
                self.assertTrue(w.running)
                self.assertFalse(w.save_box.isEnabled())
                w.save_box.setChecked(True)
                w.end()
                assert_within(self, lambda: w.poll() or not w.running, 'the take to end')
                self.assertTrue(w.save_box.isEnabled())
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)
        self.assertFalse(os.path.exists(os.path.join(tmp, 'takes')))

    def test_a_slow_step_is_flagged(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication(sys.argv[:1])
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav='', fast=False, quit=False, modes=['bc1'])
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE', '')), \
                mock.patch.object(lt, 'warm_up'):
            w = lt.make_window(a, FakeMeter(), lt.ThreadEngine)
            try:
                wait_threads(self)          # loaded: its event must not land between a step and its check
                w.poll()
                self.assertTrue(w.start_button.isEnabled())
                w.events.put(('step', 2.5, False, 0.4))
                w.poll()
                self.assertIn('⚠', w.step_label.text())
                w.events.put(('step', 0.8, False, 0.1))
                w.poll()
                self.assertNotIn('⚠', w.step_label.text())
                w.events.put(('step', 2.5, True, 0.0))      # the last step has no 2 s budget
                w.poll()
                self.assertNotIn('⚠', w.step_label.text())
                self.assertTrue(w.step_label.text().startswith('blockcausal1｜'), w.step_label.text())
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)

    def test_both_modes_in_turn(self):
        """--mode bc1,ctc: the file runs in blockcausal1, then the CTC button is pressed: the first
        runner is dropped before the CTC sessions are made, the CTC piece reads without a decoder
        (ctc_only, short), and the meter starts a new peak."""
        import weakref
        from PySide6.QtWidgets import QApplication
        from wait_support import assert_within
        QApplication.instance() or QApplication(sys.argv[:1])
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, 'tone.wav')
        write_wav(path, 5.0)
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav=path, fast=True, quit=True, modes=['bc1', 'ctc'])
        loaded, alive_at_ctc_load = [], []

        class Runner:
            active = {}

        def fake_open(model, ep, backend, inplace, mode):
            if mode == 'ctc':
                alive_at_ctc_load.append([ref() is not None for ref in loaded])
            r = Runner()
            loaded.append(weakref.ref(r))
            return r, f'FAKE {mode}', ''

        class FakeCtcPiece(FakePiece):
            def __init__(self, runner, **kw):
                super().__init__(runner)
                self.kw = kw
        FakePiece.made = []
        meter = FakeMeter()
        with mock.patch.object(lt, 'open_runner', side_effect=fake_open), \
                mock.patch.object(lt, 'has_ctc', return_value=True), \
                mock.patch.object(osr, 'Piece', FakePiece), mock.patch.object(lt.u2stream, 'Piece', FakeCtcPiece):
            w = lt.make_window(a, meter, lt.ThreadEngine)
            try:
                w.show()
                assert_within(self, lambda: len(w.results) == 2, 'both takes to end')
                self.assertEqual([(r['mode'], r['text']) for r in w.results], [('bc1', '0:2! '), ('ctc', '1:2! ')])
                self.assertEqual(alive_at_ctc_load, [[False]])
                self.assertIs(type(FakePiece.made[0]), FakePiece)
                self.assertEqual(FakePiece.made[1].kw, {'short': True, 'ctc_only': True})
                self.assertEqual(meter.resets, 1)
                self.assertTrue(w.mode_buttons['ctc'].isChecked())
                self.assertIn('FAKE ctc', w.ep_label.text())
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)
                os.remove(path)
                os.rmdir(tmp)

    def test_a_switch_ends_the_old_engine_before_the_new_one_starts(self):
        """Only ending the model's process gives its GPU memory back, so the old engine is closed
        first; the meter then watches the new engine's process."""
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication(sys.argv[:1])
        story = []

        class Engine:
            n = 0

            def __init__(self, cfg, mode, events):
                Engine.n += 1
                self.mode, self.pid = mode, 1000 + Engine.n
                story.append(f'start {mode}')
                events.put(('loaded', 'FAKE', '', mode))

            def drain(self):
                return []

            def close(self):
                story.append(f'close {self.mode}')
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav='', fast=False, quit=False, modes=['bc1'])
        meter = FakeMeter()
        with mock.patch.object(lt, 'has_ctc', return_value=True):
            w = lt.make_window(a, meter, Engine)
            try:
                w.poll()
                self.assertTrue(w.mode_buttons['ctc'].isEnabled())
                w.mode_buttons['ctc'].setChecked(True)
                self.assertEqual(story, ['start bc1', 'close bc1', 'start ctc'])
                self.assertEqual(meter.pid, 1002)
                w.poll()
                self.assertTrue(w.start_button.isEnabled())
            finally:
                w.close()
                w.deleteLater()
        self.assertEqual(story[-1], 'close ctc')

    def test_a_folder_without_the_head_has_no_ctc_mode(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication(sys.argv[:1])
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav='', fast=False, quit=False, modes=['bc1'])
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE', '')), \
                mock.patch.object(lt, 'warm_up'):
            w = lt.make_window(a, FakeMeter(), lt.ThreadEngine)
            try:
                wait_threads(self)
                w.poll()
                self.assertTrue(w.mode_buttons['bc1'].isEnabled())
                self.assertFalse(w.mode_buttons['ctc'].isEnabled())
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)


class FakeMeter:
    """GpuMeter's surface without nvidia-smi."""

    def __init__(self):
        self.now = self.peak = self.per_process = None
        self.resets = 0

    def text(self):
        return ''

    def sample(self):
        pass

    def reset(self):
        self.resets += 1

    def watch(self, pid):
        self.pid = pid

    def stop(self):
        pass


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class TheModelsOwnProcess(unittest.TestCase):
    """ProcessEngine: the model loads and the take runs in a child process (the fakes of
    tests/fixtures/live_try_fake_engine.py stand in for the model there); close() ends it, which is
    how a mode switch gives the GPU memory back."""

    def setUp(self):
        fixtures = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
        if fixtures not in sys.path:
            sys.path.insert(0, fixtures)        # the spawned child gets this sys.path
        self.cfg = dict(model='MODEL', ep='cpu', backend=None, inplace=False, cut_after=24.0, log=None,
                        opener='live_try_fake_engine:open_runner', pieces='live_try_fake_engine:pieces')

    def events_until(self, engine, kind):
        from wait_support import assert_within
        got = []
        assert_within(self, lambda: got.extend(engine.drain()) or any(e[0] == kind for e in got),
                      f'the child to send {kind!r}', timeout_s=60)
        return got

    def test_a_take_in_the_child(self):
        engine = lt.ProcessEngine(self.cfg, 'ctc')
        try:
            loaded = self.events_until(engine, 'loaded')[-1]
            self.assertEqual(loaded[3], 'ctc')
            self.assertIn(f'pid {engine.pid}', loaded[1])
            self.assertNotEqual(engine.pid, os.getpid())
            engine.begin()
            x = np.zeros(5 * SR, np.float32)
            for i in range(0, len(x), 1600):
                engine.feed(x[i:i + 1600])
            engine.finish()
            got = self.events_until(engine, 'done')
            self.assertEqual(got[-1][1], 'ctc:2! ')
            self.assertEqual([e[1:] for e in got if e[0] == 'text'], [('ctc:1 ', 'prov'), ('ctc:2! ', '')])
        finally:
            engine.close()
        self.assertFalse(engine.proc.is_alive())
        self.assertEqual(engine.proc.exitcode, 0)

    def test_close_ends_a_loaded_child(self):
        engine = lt.ProcessEngine(self.cfg, 'bc1')
        try:
            self.events_until(engine, 'loaded')
        finally:
            engine.close()
        self.assertFalse(engine.proc.is_alive())
        self.assertEqual(engine.proc.exitcode, 0)


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class EachModeLoadsOnlyItsSessions(unittest.TestCase):
    def test_ctc_makes_no_decoder_session(self):
        made = []
        with mock.patch.object(lt.u2stream, 'Runner', side_effect=lambda *x, **kw: made.append(kw) or NS(active={})), \
                mock.patch.object(lt, 'warm_up'):
            lt.open_runner('MODEL', 'cpu', mode='ctc')
        self.assertEqual(made[0]['names'], ('front', 'block', 'head'))

    def test_blockcausal1_makes_no_head_session(self):
        made = []
        with mock.patch.object(osr, 'Runner', side_effect=lambda *x, **kw: made.append(kw) or NS(active={})), \
                mock.patch.object(lt, 'warm_up'):
            lt.open_runner('MODEL', 'cpu', mode='bc1')
        self.assertEqual(made[0]['names'], ('front', 'block', 'cross', 'decoder'))

    def test_the_warm_up_uses_the_modes_piece(self):
        made = []

        class Piece:
            def __init__(self, r, **kw):
                made.append(kw)

            def step(self, x, k, last):
                return '', ''
        with mock.patch.object(lt.u2stream, 'Piece', Piece):
            lt.warm_up(object(), 'ctc')
        self.assertEqual(made, [{'short': True, 'ctc_only': True}])

    def test_modes_on_the_command_line(self):
        import argparse
        self.assertEqual(lt.parse_modes('bc1,ctc'), ['bc1', 'ctc'])
        self.assertEqual(lt.parse_modes('ctc'), ['ctc'])
        with self.assertRaises(argparse.ArgumentTypeError):
            lt.parse_modes('decoder')
        window = mock.Mock(side_effect=AssertionError('a window was opened'))
        with mock.patch('sys.stderr'), mock.patch.object(lt, 'make_window', window), \
                mock.patch.object(lt.logging, 'basicConfig'), self.assertRaises(SystemExit):
            lt.main(['--mode', 'bc1,ctc'])          # two modes only with --wav --quit
        window.assert_not_called()


@unittest.skipUnless(HAVE_ORT, 'onnxruntime or tokenizers is not installed')
class GpuMemory(unittest.TestCase):
    def test_per_process_or_the_card_above_its_start(self):
        state = {'q': (None, 1000)}
        meter = lt.GpuMeter(interval=60, query=lambda pid: state['q'])
        try:
            self.assertEqual(meter.base, 1000)
            state['q'] = (None, 1500)
            meter.sample()
            self.assertEqual((meter.now, meter.peak, meter.per_process), (500, 500, False))
            state['q'] = (None, 1200)
            meter.sample()
            self.assertEqual((meter.now, meter.peak), (200, 500))
            meter.reset()
            meter.sample()
            self.assertEqual(meter.peak, 200)
            self.assertIn('+200 MiB', meter.text())
            state['q'] = (812, 4000)
            meter.sample()
            self.assertEqual((meter.now, meter.per_process), (812, True))
            self.assertIn('本程式 812 MiB', meter.text())
            asked = []
            meter.query = lambda pid: asked.append(pid) or (1, 1)
            meter.watch(4321)                   # the model's child process
            meter.sample()
            self.assertEqual(asked[-1], 4321)
        finally:
            meter.stop()
        self.assertFalse(meter._thread.is_alive())

    def test_nothing_readable_shows_nothing(self):
        meter = lt.GpuMeter(interval=60, query=lambda pid: (None, None))
        try:
            meter.sample()
            self.assertEqual((meter.now, meter.text()), (None, ''))
        finally:
            meter.stop()

    def test_nvidia_smi_answers(self):
        me = os.getpid()

        def answer(per_process):
            def run(args, **kw):
                self.assertEqual(kw.get('creationflags'), getattr(lt.subprocess, 'CREATE_NO_WINDOW', 0))
                out = per_process if any('compute-apps' in x for x in args) else '3000\n'
                return NS(stdout=out)
            return run
        with mock.patch.object(lt.subprocess, 'run', side_effect=answer(f'{me}, [N/A]\n99, 10\n')):
            self.assertEqual(lt.gpu_query(), (None, 3000))         # WDDM: no per-process number
        with mock.patch.object(lt.subprocess, 'run', side_effect=answer(f'99, 10\n{me}, 812\n')):
            self.assertEqual(lt.gpu_query(), (812, 3000))
        with mock.patch.object(lt.subprocess, 'run', side_effect=OSError('no nvidia-smi')):
            self.assertEqual(lt.gpu_query(), (None, None))


if __name__ == '__main__':
    unittest.main()
