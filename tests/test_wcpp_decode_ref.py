# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#170 M3: tools/streaming-d/wcpp_decode_ref.py writes the PyTorch reference for whisper.cpp's
streaming decoder path and compares a C run with it. Pinned here without torch:

- the take-level text the reference writes follows PreviewWorker._steps: a block step shows the
  closed pieces' text plus the piece's final text, and the piece's provisional text; a cut or the
  end of the take adds the piece's final text and shows no provisional text; a piece without sound
  is not decoded (the C stream has no frames for it);
- `compare` counts a step as the same only when schedule, tokens and texts all agree, and lists
  the takes whose final text differs;
- `rows` writes the rows score_ctc.py reads, the last row of a take carrying its final text.

Run:  $PY -m unittest tests.test_wcpp_decode_ref -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
import types  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, 'tools', 'streaming-d')
sys.path.insert(0, TOOLS)
_spec = importlib.util.spec_from_file_location('wcpp_decode_ref', os.path.join(TOOLS, 'wcpp_decode_ref.py'))
ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ref)

SR = 16000


def text(tokens):
    return ''.join(chr(0x4e00 + t) for t in tokens)


class FakePiece:
    """Piece.step's contract: each live step commits one token and proposes the next one; the last
    step commits two more. Records what it was given."""

    def __init__(self, log):
        self.log, self.committed, self.previous = log, [], []

    def step(self, x, k, last, cancelled):
        self.log.append((k, len(x), last))
        if last:
            self.committed += [k, k + 1]
            self.previous = []
        else:
            self.committed += [k]
            self.previous = [k + 1]
        final = text(self.committed)
        return final, text(self.committed + self.previous)[len(final):]


def run_reference(seconds):
    log = []
    out = io.StringIO()
    r = ref.Reference(lambda: FakePiece(log), text, out)
    r.start('take')
    ref.schedule(np.zeros(int(seconds * SR), np.float32), r, 480, 24.0, finish=True)
    return [json.loads(line) for line in out.getvalue().splitlines()], log


class ReferenceTakeText(unittest.TestCase):
    def test_block_steps_show_committed_and_provisional(self):
        rows, log = run_reference(7.0)
        self.assertEqual([(r['kind'], r['piece'], r['k']) for r in rows],
                         [('block', 0, 1), ('block', 0, 2), ('finish', 0, 3)])
        self.assertEqual(rows[0]['committed'], text([1]))
        self.assertEqual(rows[0]['provisional'], text([2]))
        self.assertEqual(rows[1]['ctok'], [1, 2])
        self.assertEqual(rows[1]['ptok'], [3])
        self.assertEqual(rows[2]['committed'], text([1, 2, 3, 4]))
        self.assertEqual(rows[2]['provisional'], '')
        self.assertEqual(rows[2]['ptok'], [])
        self.assertEqual(log[-1], (3, int(7.0 * SR), True))

    def test_a_cut_closes_the_piece_and_the_next_one_starts_from_its_text(self):
        rows, _ = run_reference(40.0)
        cut = [r for r in rows if r['kind'] == 'cut']
        self.assertEqual(len(cut), 1)
        self.assertEqual(cut[0]['provisional'], '')
        after = rows[rows.index(cut[0]) + 1]
        self.assertEqual((after['kind'], after['piece'], after['k']), ('block', 1, 1))
        self.assertEqual(after['committed'], cut[0]['committed'] + text([1]))
        self.assertEqual(rows[-1]['kind'], 'finish')
        self.assertTrue(rows[-1]['committed'].startswith(cut[0]['committed']))

    def test_a_piece_without_sound_is_not_decoded(self):
        log = []
        out = io.StringIO()
        r = ref.Reference(lambda: FakePiece(log), text, out)
        r.start('take')
        r.new_piece()
        r.last(np.zeros(0, np.float32), 1, True)
        row = json.loads(out.getvalue())
        self.assertEqual(log, [])
        self.assertEqual((row['kind'], row['committed'], row['ctok']), ('finish', '', []))


def write(path, rows):
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def row(take, kind, k, committed, provisional='', ctok=(), ptok=()):
    return dict(take=take, kind=kind, piece=0, k=k, committed=committed, provisional=provisional,
                ctok=list(ctok), ptok=list(ptok))


class CompareAndRows(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.ref_rows = [row('a', 'block', 1, '一', '二', [1], [2]), row('a', 'finish', 2, '一二', '', [1, 2]),
                         row('b', 'finish', 1, '三', '', [3])]

    def compare(self, got_rows):
        a, b = os.path.join(self.dir.name, 'ref.jsonl'), os.path.join(self.dir.name, 'got.jsonl')
        write(a, self.ref_rows)
        write(b, got_rows)
        buf = io.StringIO()
        with redirect_stdout(buf):
            ref.compare(types.SimpleNamespace(ref=a, got=b, show=5))
        return json.loads(buf.getvalue())

    def test_identical_runs(self):
        d = self.compare(self.ref_rows)
        self.assertEqual((d['steps'], d['same_step'], d['same_final'], d['takes_with_a_difference']), (3, 3, 2, 0))

    def test_a_provisional_token_alone_makes_the_step_differ(self):
        got = [dict(r) for r in self.ref_rows]
        got[0] = dict(got[0], ptok=[9])
        d = self.compare(got)
        self.assertEqual((d['same_step'], d['same_committed'], d['same_final']), (2, 3, 2))
        self.assertEqual(d['first_differences'][0]['take'], 'a')

    def test_a_final_text_difference_is_listed(self):
        got = [dict(r) for r in self.ref_rows]
        got[2] = dict(got[2], committed='四', ctok=[4])
        d = self.compare(got)
        self.assertEqual(d['same_final'], 1)
        self.assertEqual(d['final_differences'], [dict(take='b', ref='三', got='四')])

    def test_a_different_schedule_is_counted(self):
        got = [dict(r) for r in self.ref_rows]
        got[0] = dict(got[0], k=7)
        d = self.compare(got)
        self.assertEqual(d['same_schedule'], 1)

    def test_rows_for_the_scorer(self):
        inp, out = os.path.join(self.dir.name, 'in.jsonl'), os.path.join(self.dir.name, 'out.rows')
        refs = os.path.join(self.dir.name, 'refs.json')
        write(inp, self.ref_rows)
        with open(refs, 'w', encoding='utf-8') as f:
            json.dump({'a': '一二', 'b': '三'}, f, ensure_ascii=False)
        ref.rows(types.SimpleNamespace(refs=refs, inp=inp, out=out))
        with open(out, encoding='utf-8') as f:
            rows = [json.loads(line) for line in f]
        self.assertEqual([(r['clip'], r['k'], r['last']) for r in rows], [('a', 1, False), ('a', 2, True), ('b', 1, True)])
        self.assertEqual((rows[1]['final'], rows[1]['prov'], rows[1]['ref']), ('一二', '', '一二'))
        self.assertEqual(rows[0]['prov'], '二')


if __name__ == '__main__':
    unittest.main()
