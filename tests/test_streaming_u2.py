# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#72 option D, two-pass (U2 shape): the model-free parts of tools/streaming-d/{u2stream,export_u2,score_ctc}.py.
  - the head step with its own cache gives every frame what the whole CTC head gives it over the
    finished blocks and the edge (skipped without torch);
  - the live texts: committed from the finished frames, provisional from the edge, a repeat across the
    border not emitted twice (skipped without onnxruntime);
  - the ONNX runner's decode cap and short window are eval_ctc's;
  - the paired comparison of two runs' final-text CER.
Run:  $PY -m unittest tests.test_streaming_u2 -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-d'))
import ctc_common as cc  # noqa: E402
import eval_ctc  # noqa: E402
import score_ctc  # noqa: E402

HAVE_TORCH = importlib.util.find_spec('torch') is not None
HAVE_ORT = importlib.util.find_spec('onnxruntime') is not None


@unittest.skipUnless(HAVE_TORCH, 'torch is not installed')
class HeadStep(unittest.TestCase):
    def test_cached_steps_match_the_whole_head(self):
        import torch
        import export_u2
        torch.manual_seed(0)
        head = cc.make_head(16, 9, layers=2, d=32, heads=4, ff=64).eval()
        step = export_u2.HeadStep(head, frames=400, logits=True).eval()
        blocks = [torch.randn(1, cc.CHUNK, 16) for _ in range(3)]
        cache = export_u2.empty_cache(head, frames=400)
        with torch.no_grad():
            for k in range(3):
                edge = torch.randn(1, cc.CHUNK, 16)
                got, *cache = step(blocks[k], edge, torch.tensor(k * cc.CHUNK), *cache)
                # the whole head over the finished blocks and this step's edge
                want = head(torch.cat(blocks[:k + 1] + [edge], 1))[:, k * cc.CHUNK:]
                self.assertTrue(torch.allclose(got, want, atol=1e-4), (k, float((got - want).abs().max())))

    def test_one_call_over_several_blocks_matches_the_whole_head(self):
        """The CTC-only last step: one call over the rest of the piece (several blocks, split anywhere
        between block and look) gives what the whole head gives those frames."""
        import torch
        import export_u2
        import u2stream
        torch.manual_seed(1)
        head = cc.make_head(16, 9, layers=2, d=32, heads=4, ff=64).eval()
        step = export_u2.HeadStep(head, frames=600, logits=True).eval()
        feats = torch.randn(1, 437, 16)
        with torch.no_grad():
            cache = export_u2.empty_cache(head, frames=600)
            _, *cache = step(feats[:, :cc.CHUNK], feats[:, cc.CHUNK:2 * cc.CHUNK], torch.tensor(0), *cache)
            block, look = u2stream.last_head_input(feats[:, cc.CHUNK:].numpy())
            self.assertEqual((block.shape[1], look.shape[1]), (336, 1))
            got, *_ = step(torch.from_numpy(block), torch.from_numpy(look), torch.tensor(cc.CHUNK), *cache)
            want = head(feats)[:, cc.CHUNK:]
        self.assertTrue(torch.allclose(got, want, atol=1e-4), float((got - want).abs().max()))


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class LiveTexts(unittest.TestCase):
    def test_committed_and_provisional(self):
        import u2stream
        v = cc.Vocab(['我', '們', '好'])
        self.assertEqual(u2stream.ctc_texts(v, [0, 1, 1, 0, 2], [2, 3, 0]), ('我們', '好'))
        # the edge starts with the character the finished frames ended on: not shown twice
        self.assertEqual(u2stream.ctc_texts(v, [1, 1], [1, 0, 2]), ('我', '們'))
        self.assertEqual(u2stream.ctc_texts(v, [], [3]), ('', '好'))

    def test_same_cap_and_window_as_the_pytorch_run(self):
        import u2stream
        for seconds in (0.5, 3.7, 12.0, 28.0, 29.9, 45.0):
            self.assertEqual(u2stream.decode_cap(seconds), eval_ctc.u2_cap(seconds), seconds)
            frames = cc.frames_of(seconds)
            self.assertEqual(u2stream.short_frames(seconds), min(cc.MAX_FRAMES, (-(-frames // cc.CHUNK) + 1) * cc.CHUNK))
        self.assertEqual(eval_ctc.u2_cap(60.0), 444)

    def test_pieces_share_the_empty_caches(self):
        import u2stream

        class FakeRunner:
            inplace, meta = False, {'cache': 'fixed'}

            def __init__(self):
                self.made = {}

            def zeros(self, which):
                return self.made.setdefault(which, {'past_k_0': object()})
        r = FakeRunner()
        a, b = u2stream.Piece(r), u2stream.Piece(r)
        self.assertIs(a.enc.cache, r.zeros('block'))
        self.assertIs(b.enc.cache, r.zeros('block'))
        self.assertIs(a.cache, r.zeros('head'))
        self.assertIs(b.cache, r.zeros('head'))
        fresh = u2stream.Piece(r, shared_zeros=False)
        self.assertIsNone(fresh.enc.cache)
        self.assertIsNone(fresh.cache)


@unittest.skipUnless(HAVE_ORT, 'onnxruntime is not installed')
class CtcOnly(unittest.TestCase):
    """u2stream.Piece(ctc_only=True): the text at the end of a piece is the greedy CTC over every
    frame up to cc.frames_of(seconds), as eval_ctc.py --engine ctc's last step. The fake encoder's
    frame f carries f + 1 and the fake head's id of a frame is that value, so the text spells out
    exactly which frames were read, once each."""

    def run_clip(self, seconds, short=True):
        from unittest import mock
        import numpy as np
        import u2stream             # puts tools/streaming-c/onnx on the path
        import ortstream as osr
        frames = np.arange(1, cc.MAX_FRAMES + 1, dtype=np.float32).reshape(1, -1, 1)

        class FakeRunner:
            inplace, meta, filters = False, {'cache': 'fixed'}, None
            vocab = cc.Vocab([chr(0x4e00 + i) for i in range(cc.MAX_FRAMES)])

            def __init__(self):
                self.calls, self.edge = [], None

            def zeros(self, which):
                return {}

            def run(self, name, inputs, device_outputs=()):
                assert name == 'head', name
                self.calls.append((int(inputs['past_len']), inputs['block'].shape[1], inputs['look'].shape[1]))
                both = np.concatenate([inputs['block'], inputs['look']], 1)
                return {'ids': both[:, :, 0].astype(np.int64)}

        class FakeBlocks:
            inplace = False

            def __init__(self, r):
                self.r, self.states = r, []

            def front(self, mel):
                return frames

            def add(self, conv, upto):
                while len(self.states) * cc.CHUNK < upto:
                    i = len(self.states)
                    self.states.append(conv[:, i * cc.CHUNK:(i + 1) * cc.CHUNK])
                    self.r.edge = conv[:, (i + 1) * cc.CHUNK:(i + 2) * cc.CHUNK]

            def ahead(self, conv):
                return [conv[:, i * cc.CHUNK:(i + 1) * cc.CHUNK]
                        for i in range(len(self.states), -(-conv.shape[1] // cc.CHUNK))]
        r = FakeRunner()
        with mock.patch.object(osr, 'Blocks', FakeBlocks), mock.patch.object(osr, 'log_mel', return_value=None):
            piece = u2stream.Piece(r, short=short, ctc_only=True)
            x = np.zeros(int(seconds * osr.SAMPLE_RATE), np.float32)
            out = [piece.step(x[:upto] if not last else x, k, last) for k, upto, last in osr.schedule(len(x))]
        return r, out

    def test_the_last_step_reads_every_frame_once(self):
        for seconds in (7.3, 2.5, 25.9):
            r, out = self.run_clip(seconds)
            want = r.vocab.decode(list(range(1, cc.frames_of(seconds) + 1)))
            self.assertEqual(out[-1], (want, ''), seconds)
            done = (len(out) - 1) * cc.CHUNK
            self.assertEqual(r.calls[-1], (done, cc.frames_of(seconds) - done - 1, 1), seconds)

    def test_live_steps_commit_finished_frames_and_show_the_edge_grey(self):
        r, out = self.run_clip(7.3)
        dec = r.vocab.decode
        self.assertEqual(out[0], (dec(list(range(1, 101))), dec(list(range(101, 201)))))
        self.assertEqual(out[1], (dec(list(range(1, 201))), dec(list(range(201, 301)))))

    def test_the_whole_window_gives_the_same_frames(self):
        """Without short, the rest of the 30 s window is encoded but the head still reads only up to
        frames_of (eval_ctc.py without --short-last: the same text, docs section 4.1)."""
        for seconds in (7.3, 25.9):
            self.assertEqual(self.run_clip(seconds, short=False)[1][-1], self.run_clip(seconds)[1][-1])


class Paired(unittest.TestCase):
    def test_same_run(self):
        run = {'a': (1, 10), 'b': (0, 10), 'c': (2, 20)}
        got = score_ctc.paired_interval(run, run, boot=200)
        self.assertEqual((got['diff'], got['lo'], got['hi'], got['differing']), (0.0, 0.0, 0.0, 0))

    def test_worse_run(self):
        base = {c: (1, 10) for c in 'abcdefgh'}
        run = dict(base, a=(4, 10))
        got = score_ctc.paired_interval(run, base, boot=500)
        self.assertEqual(got['clips'], 8)
        self.assertAlmostEqual(got['diff'], 100 * 3 / 80, places=2)
        self.assertGreaterEqual(got['lo'], 0.0)
        self.assertGreater(got['hi'], got['diff'])
        self.assertEqual(got['differing'], 1)

    def test_final_errors_take_the_last_step(self):
        rows = [dict(clip='a', k=1, final='我', prov='們', ref='我們好'),
                dict(clip='a', k=2, final='我們好', prov='', ref='我們好')]
        self.assertEqual(score_ctc.final_errors(rows), {'a': (0, 3)})


if __name__ == '__main__':
    unittest.main()
