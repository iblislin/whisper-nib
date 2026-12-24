# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#72 option D: the model-free parts of tools/streaming-d/ctc_common.py.
  - units: one per character, Whisper-style pieces for ASCII words, letters as the fallback;
  - greedy CTC: repeats collapse, blanks drop, a repeat across a step border is not emitted twice;
  - the partial-text distance picks the best-matching start of the reference;
  - the head's attention is block causal: a finished block's output does not change when more frames
    come (skipped without torch);
  - the encoder layout gives look-ahead copies only to their own block.
Run:  $PY -m unittest tests.test_streaming_ctc -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-d'))
import ctc_common as cc  # noqa: E402

HAVE_TORCH = importlib.util.find_spec('torch') is not None


def pieces(word):
    """A stand-in for Whisper's tokenizer: words split after three letters."""
    w = cc.SPACE + word
    return [w[:4]] + [w[i:i + 3] for i in range(4, len(w), 3)]


class Units(unittest.TestCase):
    def test_split(self):
        self.assertEqual(cc.split_units('我用 GPU，跑 cuda!', pieces), ['我', '用', cc.SPACE + 'gpu', '跑', cc.SPACE + 'cud', 'a'])

    def test_round_trip_and_fallback(self):
        v = cc.build_vocab(['我們用 gradient ascent', '用 gradient'], pieces)
        ids = v.encode_units(cc.split_units('我們用 gradient', pieces))
        self.assertEqual(v.decode(ids), '我們用 gradient')
        # a word never seen is spelt with letters
        ids = v.encode_units(cc.split_units('用 zebra', pieces))
        self.assertEqual(v.decode(ids), '用 zebra')
        self.assertEqual(v.units[0], cc.BLANK)

    def test_unknown_character_dropped(self):
        v = cc.build_vocab(['我們'], pieces)
        self.assertEqual(v.decode(v.encode_units(cc.split_units('我他們', pieces))), '我們')


class Greedy(unittest.TestCase):
    def test_collapse(self):
        self.assertEqual(cc.greedy_ctc([0, 3, 3, 0, 3, 5, 5, 0]), ([3, 3, 5], [1, 4, 5]))

    def test_border(self):
        self.assertEqual(cc.greedy_ctc([3, 3, 4], prev=3)[0], [4])
        self.assertEqual(cc.greedy_ctc([3, 3, 4], prev=0)[0], [3, 4])


class Distance(unittest.TestCase):
    def test_edit(self):
        self.assertEqual(cc.edit_distance('kitten', 'sitting'), 3)
        self.assertEqual(cc.edit_distance('', 'abc'), 3)

    def test_prefix(self):
        self.assertEqual(cc.prefix_distance('今天天', '今天天氣很好'), (0, 3))
        self.assertEqual(cc.prefix_distance('今天天汽', '今天天氣很好'), (1, 4))
        self.assertEqual(cc.prefix_distance('', '今天'), (0, 0))

    def test_key(self):
        self.assertEqual(cc.score_key('Hello, 世界！ ＧＰＵ'), 'hello世界gpu')

    @unittest.skipUnless(importlib.util.find_spec('opencc'), 'opencc is not installed')
    def test_s2twp_scores_a_spaced_reference_like_the_same_words_unspaced(self):
        """The whole script: NTUML2021's references have a space between the characters, and OpenCC finds no
        word in them, so the CER and the MER counted a right word of the output as wrong."""
        def run(*pairs):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, 'run.jsonl')
                with open(path, 'w', encoding='utf-8') as f:
                    for n, (ref, hyp) in enumerate(pairs):
                        f.write(json.dumps(dict(clip=str(n), k=1, last=True, t_audio=1.0, final=hyp, prov='', sec=0.1,
                                                parts={}, ref=ref, spans=[[0.0, 1.0, ref]])) + '\n')
                script = os.path.join(REPO, 'tools', 'streaming-d', 'score_ctc.py')
                done = subprocess.run([sys.executable, script, '--s2twp', '--mer', path], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr[-800:])
            return json.loads(done.stdout)
        right = run(('這 個 model 的 參 數', '這個 model 的參數'))
        self.assertEqual((right['final_cer'], right['mer']['rate'], right['cer_by_script']['zh']['errors']), (0, 0, 0))
        wrong = run(('這 個 參 數', '這個參考'))          # the control: a wrong word still counts
        self.assertGreater(min(wrong['final_cer'], wrong['mer']['rate'], wrong['cer_by_script']['zh']['errors']), 0)

    def test_frames(self):
        self.assertEqual(cc.frames_of(1.0), 75)
        self.assertEqual(cc.frames_of(40.0), cc.MAX_FRAMES)


@unittest.skipUnless(HAVE_TORCH, 'torch is not installed')
class Causal(unittest.TestCase):
    def test_head_is_block_causal(self):
        import torch
        torch.manual_seed(0)
        head = cc.make_head(16, 7, layers=2, d=32, heads=4, ff=64).eval()
        x = torch.randn(1, 350, 16)
        with torch.no_grad():
            full = head(x)
            part = head(x[:, :200])
            changed = x.clone()
            changed[:, 200:] = torch.randn(1, 150, 16)
            other = head(changed)
        self.assertTrue(torch.allclose(full[:, :200], part, atol=1e-5))
        self.assertTrue(torch.allclose(full[:, :200], other[:, :200], atol=1e-5))
        # within a block a frame sees the later frames of its block
        self.assertFalse(torch.allclose(full[:, 200:250], other[:, 200:250], atol=1e-3))

    def test_padding_keys_hidden(self):
        import torch
        torch.manual_seed(0)
        head = cc.make_head(16, 7, layers=2, d=32, heads=4, ff=64).eval()
        x = torch.randn(1, 250, 16)
        y = x.clone()
        y[:, 230:] = 9.0
        with torch.no_grad():
            a = head(x, torch.tensor([230]))
            b = head(y, torch.tensor([230]))
        self.assertTrue(torch.allclose(a[:, :230], b[:, :230], atol=1e-5))

    def test_layout(self):
        idx, mask = cc.block_layout(250, chunk=100, look=100)
        # slots: 250 real frames, then copies 100..199 (of block 0), 200..249 (of block 1)
        self.assertEqual(len(idx), 250 + 100 + 50)
        self.assertEqual(int(idx[250]), 100)
        self.assertTrue(bool(mask[0, 250]))           # block 0 sees its look-ahead copies
        self.assertFalse(bool(mask[0, 100]))          # but not the real frames of block 1
        self.assertFalse(bool(mask[150, 250]))        # block 1 does not see block 0's copies
        self.assertTrue(bool(mask[150, 50]))          # block 1 sees block 0
        self.assertFalse(bool(mask[50, 360]))         # nor does block 0 see block 1's copies


if __name__ == '__main__':
    unittest.main()
