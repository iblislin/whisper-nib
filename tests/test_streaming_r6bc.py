# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71, r6 against the block-causal fine-tunes: the model-free parts of tools/streaming-c/r6bc_eval.py.
  - a clip set is selected as chunk_whisper.load_set does (length filter first, then the first N);
  - a long clip is cut into pieces as the live stream cuts it, and nothing is lost or doubled;
  - a clip's rows keep the earlier pieces' text in front, and only the clip's last row is `last`;
  - only paired LoRA weights of the trained modules count as an adapter;
  - the identical-text check counts per clip.
Run:  $PY -m unittest tests.test_streaming_r6bc -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-c'))
import r6bc_eval as ev  # noqa: E402


class ClipSet(unittest.TestCase):
    def test_spec(self):
        self.assertEqual(ev.parse_set('formosa=m.jsonl:/d:20:30'),
                         dict(name='formosa', manifest='m.jsonl', root='/d', limit=20, max_seconds=30.0))
        self.assertEqual(ev.parse_set('cv=m.jsonl:/d'), dict(name='cv', manifest='m.jsonl', root='/d', limit=0,
                                                              max_seconds=0.0))

    def test_length_filter_before_the_limit(self):
        rows = [dict(duration=d) for d in (10, 40, 20, 35, 5)]
        self.assertEqual([r['duration'] for r in ev.select_rows(rows, 3, 30.0)], [10, 20, 5])
        self.assertEqual(len(ev.select_rows(rows)), 5)


class Pieces(unittest.TestCase):
    def test_long_clip_cut_without_loss(self):
        rng = np.random.default_rng(0)
        x = rng.normal(0, 0.1, int(70 * ev.SR)).astype(np.float32)
        x[int(25.0 * ev.SR):int(25.1 * ev.SR)] = 0.0         # the quietest place after 24 s
        pieces = ev.causal_pieces(x)
        self.assertGreaterEqual(len(pieces), 3)
        self.assertEqual(sum(len(p) for p in pieces), len(x))
        self.assertTrue(np.array_equal(np.concatenate(pieces), x))
        self.assertTrue(all(len(p) <= 30 * ev.SR for p in pieces))
        self.assertTrue(all(len(p) >= 24 * ev.SR for p in pieces[:-1]))
        self.assertAlmostEqual(len(pieces[0]) / ev.SR, 25.05, places=2)

    def test_short_clip_is_one_piece(self):
        x = np.ones(int(20 * ev.SR), np.float32)
        self.assertEqual(len(ev.causal_pieces(x)), 1)

    def test_schedule_ends_with_the_whole_piece(self):
        steps = ev.schedule(int(9 * ev.SR))
        self.assertEqual([s[0] for s in steps], [1, 2, 3, 4])
        self.assertEqual(steps[-1], (4, int(9 * ev.SR), True))
        self.assertFalse(any(last for _, _, last in steps[:-1]))


class Rows(unittest.TestCase):
    def test_earlier_pieces_stay_in_front(self):
        steps = [(25.0, [(4.0, '', '今', 0.1), (6.0, '今天', '天', 0.1), (25.0, '今天很好', '', 0.2)]),
                 (5.0, [(4.03, '我', '們', 0.1), (5.0, '我們', '', 0.1)]),
                 (2.0, [(2.0, '走', '', 0.1)])]
        rows = ev.clip_rows('c1', 'ref', 32.0, steps)
        self.assertEqual([r['k'] for r in rows], [1, 2, 3, 4, 5, 6])
        self.assertEqual([r['last'] for r in rows], [False] * 5 + [True])
        self.assertEqual(rows[3]['final'], '今天很好我')
        self.assertEqual(rows[3]['t_audio'], 29.03)
        self.assertEqual(rows[5]['t_audio'], 32.0)
        self.assertEqual(rows[2]['prov'], '')
        self.assertEqual(ev.final_texts(rows), {'c1': '今天很好我們走'})
        self.assertEqual(rows[0]['spans'], [[0.0, 32.0, 'ref']])
        self.assertIsNone(rows[1]['spans'])


class Adapter(unittest.TestCase):
    A = 'layers.0.self_attn.q_proj.lora_A.default.weight'
    B = 'layers.0.self_attn.q_proj.lora_B.default.weight'

    def test_paired_lora_weights(self):
        self.assertEqual(sorted(ev.lora_only({self.A: 1, self.B: 2})), [self.A, self.B])

    def test_refused(self):
        for state in ({}, {self.A: 1}, {self.A: 1, self.B: 2, 'layers.0.self_attn.q_proj.weight': 3},
                      {'conv1.lora_A.default.weight': 1, 'conv1.lora_B.default.weight': 2}):
            with self.assertRaises(ValueError, msg=sorted(state)):
                ev.lora_only(state)


class SameTexts(unittest.TestCase):
    def test_per_clip(self):
        def row(c, k, f, p=''):
            return dict(clip=c, k=k, final=f, prov=p)
        a =[row('x', 1, 'a'), row('x', 2, 'ab'), row('y', 1, 'c'), row('z', 1, 'z')]
        b = [row('x', 1, 'ab'), row('y', 1, 'c', 'd')]
        self.assertEqual(ev.same_texts(a, b), (2, 1, 1))


if __name__ == '__main__':
    unittest.main()
