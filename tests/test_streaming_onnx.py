# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: the torch-free parts of tools/streaming-c/onnx/ortstream.py, which must do
what the app's live preview does (whisper_stream.py, whisper_stream_engine.py) for the ONNX
results to say anything about it. No model is needed:
  - the step constants and the decoding rule are the app's;
  - the step schedule reads need(k) seconds at step k and ends with one last step over the clip;
  - the STFT is torch.stft's (reflect padding, periodic Hann), checked against a direct DFT;
  - the causal log-mel floor: later loud sound never changes earlier frames;
  - a repetition loop is found as whisper_stream_engine.loop_period finds it.

Skipped where onnxruntime or tokenizers is not installed.
Run:  $PY -m unittest tests.test_streaming_onnx -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import unittest  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-c', 'onnx'))

HAVE_ORT = importlib.util.find_spec('onnxruntime') is not None

if HAVE_ORT:
    import ortstream as osr  # noqa: E402
    from whisperwriter import whisper_stream as ws  # noqa: E402


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class SameAsTheApp(unittest.TestCase):
    def test_constants_and_rule(self):
        for name in ('SAMPLE_RATE', 'FPS', 'CHUNK', 'LOOK', 'EDGE'):
            self.assertEqual(getattr(osr, name), getattr(ws, name), name)
        self.assertEqual(osr.RULE['pad'], ws.RULE_DEFAULTS['pad'])
        self.assertEqual(osr.RULE['empty'], ws.RULE_DEFAULTS['empty'])
        for k in range(1, 15):
            self.assertEqual(osr.need(k), ws.need(k))

    def test_schedule(self):
        n = int(5.0 * osr.SAMPLE_RATE)          # need(1) = 4.03 s, need(2) = 6.03 s
        self.assertEqual(osr.schedule(n), [(1, int(round(osr.need(1) * osr.SAMPLE_RATE)), False), (2, n, True)])
        short = int(3.0 * osr.SAMPLE_RATE)      # shorter than the first live step: the last step only
        self.assertEqual(osr.schedule(short), [(1, short, True)])

    def test_loop_period(self):
        self.assertEqual(osr.loop_period([1, 2] * 4), 2)
        self.assertEqual(osr.loop_period([5] * 7), 0)
        self.assertEqual(osr.loop_period([5] * 8), 1)
        self.assertEqual(osr.loop_period([1, 2, 3]), 0)


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class Fallback(unittest.TestCase):
    """bench.py must not report CPU numbers as GPU ones: onnxruntime falls back to the CPU EP with
    only a printed notice (seen with DirectML on a machine without a D3D12 device)."""

    def test_a_session_on_the_cpu_is_a_fallback(self):
        import bench
        got = bench.fallback('dml', {'front': 'DmlExecutionProvider', 'block': 'CPUExecutionProvider'})
        self.assertEqual(got, {'block': 'CPUExecutionProvider'})

    def test_a_real_adapter_comes_before_warp(self):
        import bench
        from types import SimpleNamespace as NS
        warp = NS(device=NS(metadata={'Description': 'Microsoft Basic Render Driver'}))
        gpu = NS(device=NS(metadata={'Description': 'AMD Radeon RX 9070 XT'}))
        self.assertEqual(sorted([warp, gpu], key=bench.software_adapter), [gpu, warp])

    def test_no_fallback(self):
        import bench
        self.assertEqual(bench.fallback('webgpu', {'block': 'WebGpuExecutionProvider'}), {})
        self.assertEqual(bench.fallback('cpu', {'block': 'CPUExecutionProvider'}), {})


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class Features(unittest.TestCase):
    def test_stft_matches_a_direct_dft(self):
        rng = np.random.default_rng(0)
        x = rng.standard_normal(4000).astype(np.float32)
        got = osr.stft_power(x)
        n = osr.N_FFT
        window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)        # periodic Hann
        padded = np.pad(x.astype(np.float64), (n // 2, n // 2), mode='reflect')
        frames = 1 + (len(padded) - n) // osr.HOP
        self.assertEqual(got.shape, (n // 2 + 1, frames - 1))
        dft = np.exp(-2j * np.pi * np.outer(np.arange(n // 2 + 1), np.arange(n)) / n)
        for f in (0, 7, frames - 2):
            seg = padded[f * osr.HOP:f * osr.HOP + n] * window
            np.testing.assert_allclose(got[:, f], np.abs(dft @ seg) ** 2, rtol=1e-3, atol=1e-2)

    def test_causal_floor_never_reads_later_sound(self):
        filters = np.abs(np.random.default_rng(1).standard_normal((128, osr.N_FFT // 2 + 1))).astype(np.float32)
        quiet = (0.001 * np.random.default_rng(2).standard_normal(osr.SAMPLE_RATE * 4)).astype(np.float32)
        loud = quiet.copy()
        loud[osr.SAMPLE_RATE * 3:] *= 1e5                      # from 3 s on, 100 dB louder
        a, b = osr.log_mel(quiet, filters), osr.log_mel(loud, filters)
        upto = 3 * osr.FPS * 2 - 2                             # mel frames (100 per s) before 3 s
        np.testing.assert_array_equal(a[..., :upto], b[..., :upto])
        self.assertFalse(np.array_equal(osr.log_mel(quiet, filters, causal=False)[..., :upto],
                                        osr.log_mel(loud, filters, causal=False)[..., :upto]),
                         'control: the whole-window floor does see the later sound')


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class Scoring(unittest.TestCase):
    """score.py: the numbers the int8 / int4 comparison rests on."""

    def rows(self, tmp, steps):
        import json
        import tempfile
        path = os.path.join(tempfile.mkdtemp(dir=tmp), 'run.jsonl')
        with open(path, 'w', encoding='utf-8') as f:
            for k, (final, prov, last) in enumerate(steps, 1):
                f.write(json.dumps({'clip': 'a', 'k': k, 'last': last, 'final': final, 'prov': prov,
                                    'sec': 0.1}, ensure_ascii=False) + '\n')
        return path

    def test_committed_text_is_scored_against_the_start_of_the_reference(self):
        import score
        self.assertEqual(score.best_prefix_edits(list('今天天氣很好'), list('今天')), 0)
        self.assertEqual(score.best_prefix_edits(list('今天天氣很好'), list('今大')), 1)
        self.assertEqual(score.best_prefix_edits(list('今天'), list('今天天氣')), 2)

    def test_flicker_and_retractions(self):
        import shutil
        import tempfile
        import score
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        # step 1 shows 今天天汽 (committed 今天), step 2 shows 今天天氣很 -> 1 shown character withdrawn;
        # the last step ends at 今天天氣很好 (6 characters)
        path = self.rows(tmp, [('今天', '天汽', False), ('今天天氣', '很', False), ('今天天氣很好', '', True)])
        d = score.per_clip(path, {'a': '今天天氣很好'})['a']
        self.assertEqual((d['flicker'], d['retract'], d['final_chars'], d['e'], d['live']), (1, 0, 6, 0, 2))
        self.assertEqual((d['ce'], d['cn']), (0, 4))
        # control: a committed prefix that changes is counted
        path = self.rows(tmp, [('今大', '', False), ('今天天氣很好', '', True)])
        self.assertEqual(score.per_clip(path, {'a': '今天天氣很好'})['a']['retract'], 1)


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class Quantize(unittest.TestCase):
    def test_refuses_a_folder_that_is_not_empty(self):
        """onnx.save_model appends to an existing external-data file, so writing into an old folder
        mixes old and new weights; quantize.py must stop before touching it."""
        import shutil
        import subprocess
        import tempfile
        out, src = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out)
        self.addCleanup(shutil.rmtree, src)
        with open(os.path.join(out, 'block.onnx.data'), 'wb') as f:
            f.write(b'old')
        r = subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'streaming-c', 'onnx', 'quantize.py'),
                            '--src', src, '--out', out, '--bits', '8'],
                           capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not empty', r.stderr)
        with open(os.path.join(out, 'block.onnx.data'), 'rb') as f:
            self.assertEqual(f.read(), b'old')


if __name__ == '__main__':
    unittest.main()
