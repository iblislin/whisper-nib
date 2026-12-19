# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 stage 1: the PyTorch engine of the live Whisper preview (whisper_stream_engine.py).

Skipped where torch is not installed (the app's own environments). With torch, and no model:
  - load() refuses without CUDA and with less free GPU memory than the preview's cap, before it
    reads anything or changes the process's GPU limit;
  - greedy decoding stops with Cancelled at the next token once the take is cancelled;
  - a repetition loop is cut to one copy.

Run:  $PY -m unittest tests.test_whisper_stream_engine -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

HAVE_TORCH = importlib.util.find_spec('torch') is not None

if HAVE_TORCH:
    import torch  # noqa: E402
    from whisperwriter import whisper_stream as ws  # noqa: E402
    from whisperwriter import whisper_stream_engine as eng  # noqa: E402


@unittest.skipUnless(HAVE_TORCH, 'torch is not installed')
class Load(unittest.TestCase):
    paths = {'encoder': 'never-read', 'base': 'never-read', 'rule': {}}

    def test_no_cuda_is_refused(self):
        with mock.patch.object(torch.cuda, 'is_available', return_value=False), \
                mock.patch.object(eng, 'Model') as model:
            with self.assertRaisesRegex(RuntimeError, 'no CUDA'):
                eng.load(self.paths)
        model.assert_not_called()

    def test_too_little_free_gpu_memory_is_refused_before_anything_changes(self):
        free, total = int(2.9 * 2 ** 30), 8 * 2 ** 30
        with mock.patch.object(torch.cuda, 'is_available', return_value=True), \
                mock.patch.object(torch.cuda, 'mem_get_info', return_value=(free, total)), \
                mock.patch.object(torch.cuda, 'set_per_process_memory_fraction') as cap, \
                mock.patch.object(eng, 'Model') as model:
            with self.assertRaisesRegex(RuntimeError, 'GB of GPU memory free'):
                eng.load(self.paths, gpu_gb=3.0)
        model.assert_not_called()
        cap.assert_not_called()


class FakeDecoder:
    """Answers every token with the same logits; counts the calls."""

    def __init__(self, vocab, token):
        self.calls = 0
        self.vocab, self.token = vocab, token

    def __call__(self, input_ids, encoder_hidden_states, past_key_values, use_cache, output_attentions):
        self.calls += 1
        hidden = torch.zeros(1, 1, self.vocab)
        hidden[0, 0, self.next()] = 1.0
        attention = torch.zeros(1, 1, 1, encoder_hidden_states.shape[1])
        return types.SimpleNamespace(last_hidden_state=hidden, cross_attentions=[attention] * 3)

    def next(self):
        return self.token if not callable(self.token) else self.token(self.calls)


def fake_model(decoder, vocab=50, eot=49):
    m = eng.Model.__new__(eng.Model)
    m.device, m.dtype = 'cpu', torch.float32
    m.prompt, m.eot = [1, 2, 3, 4], eot
    m.decoder = decoder
    m.model = types.SimpleNamespace(proj_out=lambda h: h)
    m.suppress = torch.tensor([0])
    m.begin_suppress = torch.tensor([eot])
    m.heads = [(2, 0)]
    m.new_cache = lambda: None
    return m


@unittest.skipUnless(HAVE_TORCH, 'torch is not installed')
class Greedy(unittest.TestCase):
    def test_a_cancel_stops_it_at_the_next_token(self):
        decoder = FakeDecoder(50, lambda n: 5 + n % 30)      # never ends by itself
        m = fake_model(decoder)
        asked = []

        def cancelled():
            asked.append(True)
            return len(asked) > 3
        with self.assertRaises(ws.Cancelled):
            m.greedy(torch.zeros(1, 10, 8), [], 100, False, cancelled)
        self.assertEqual(decoder.calls, 3)

    def test_it_ends_at_the_end_token(self):
        decoder = FakeDecoder(50, lambda n: 7 if n < 3 else 49)
        toks, frames = fake_model(decoder).greedy(torch.zeros(1, 10, 8), [], 100, False, lambda: False)
        self.assertEqual(toks, [7, 7])
        self.assertEqual(len(frames), 2)

    def test_a_loop_is_cut_to_one_copy(self):
        decoder = FakeDecoder(50, lambda n: (8, 9)[n % 2])
        toks, _ = fake_model(decoder).greedy(torch.zeros(1, 10, 8), [], 100, False, lambda: False)
        self.assertEqual(toks, [9, 8])


@unittest.skipUnless(HAVE_TORCH, 'torch is not installed')
class LoopPeriod(unittest.TestCase):
    def test_periods(self):
        self.assertEqual(eng.loop_period([1, 2] * 4), 2)
        self.assertEqual(eng.loop_period([5] * 7), 0)      # one token must come 8 times
        self.assertEqual(eng.loop_period([5] * 8), 1)
        self.assertEqual(eng.loop_period([1, 2, 3]), 0)


if __name__ == '__main__':
    unittest.main()
