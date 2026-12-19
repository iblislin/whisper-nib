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
  - the window, offscreen, feeds a file through the same path and shows final and provisional text.

Skipped where onnxruntime, tokenizers or PySide6 is not installed.
Run:  QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_live_try -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import queue  # noqa: E402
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
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-c', 'onnx'))

HAVE_ORT = all(importlib.util.find_spec(m) is not None for m in ('onnxruntime', 'tokenizers'))
HAVE_QT = importlib.util.find_spec('PySide6') is not None

if HAVE_ORT:
    import live_try as lt  # noqa: E402
    import ortstream as osr  # noqa: E402
    from whisperwriter import whisper_stream as ws  # noqa: E402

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
        warm.assert_called_once_with(cpu)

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

        def warm(r):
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


def write_wav(path, seconds):
    x = (0.05 * np.sin(np.arange(int(seconds * SR)) * 2 * np.pi * 440 / SR) * 32767).astype('<i2')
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
               wav=path, fast=True, quit=True)
        FakePiece.made = []
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE GPU', '')), \
                mock.patch.object(lt, 'warm_up'), mock.patch.object(osr, 'Piece', FakePiece):
            w = lt.make_window(a)
            try:
                w.show()
                assert_within(self, lambda: w.result is not None, 'the take to end')
                self.assertIn('FAKE GPU', w.ep_label.text())
                self.assertEqual(w.result[0], '0:3! ')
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

    def test_a_slow_step_is_flagged(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication(sys.argv[:1])
        a = NS(model='MODEL', ep='webgpu', backend=None, inplace=False, cut_after=24.0, device=None,
               wav='', fast=False, quit=False)
        with mock.patch.object(lt, 'open_runner', return_value=(NS(active={}), 'FAKE', '')), \
                mock.patch.object(lt, 'warm_up'):
            w = lt.make_window(a)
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
            finally:
                w.close()
                w.deleteLater()
                wait_threads(self)


if __name__ == '__main__':
    unittest.main()
