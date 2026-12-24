# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/lora_rank_use.py (#293): the warning when a training has used up its LoRA rank.

Run:  python -m unittest tests.test_lora_rank_use
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import numpy as np  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'gpu-train'))

import lora_rank_use  # noqa: E402

R = 16
NAMES = ('base_model.model.model.encoder.layers.0.self_attn.q_proj', 'base_model.model.model.encoder.layers.0.fc1',
         'base_model.model.model.decoder.layers.0.encoder_attn.v_proj', 'base_model.model.model.decoder.layers.0.fc2')


def write_safetensors(path, tensors, dtype='F32'):
    header, blob = {'__metadata__': {'format': 'pt'}}, b''
    for name, values in tensors.items():
        raw = values.astype(lora_rank_use._TYPES.get(dtype, '<f4')).tobytes()
        header[name] = {'dtype': dtype, 'shape': list(values.shape), 'data_offsets': [len(blob), len(blob) + len(raw)]}
        blob += raw
    head = json.dumps(header).encode()
    with open(path, 'wb') as f:
        f.write(struct.pack('<Q', len(head)) + head + blob)


class RankUse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder, self.rng = tmp.name, np.random.default_rng(0)

    def adapter(self, used, where=None, folder=None, dtype='F32'):
        """An adapter whose matrices use `used` of the R directions (`where`: {name: used} instead)."""
        folder = folder or self.folder
        os.makedirs(folder, exist_ok=True)
        tensors = {}
        for name in NAMES:
            n = (where or {}).get(name, used)
            b = self.rng.normal(size=(300, R)) * (np.arange(R) < n)
            tensors[f'{name}.lora_A.weight'] = self.rng.normal(size=(R, 200))
            tensors[f'{name}.lora_B.weight'] = b
        write_safetensors(os.path.join(folder, 'adapter_model.safetensors'), tensors, dtype)

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(lora_rank_use.main([self.folder, *args]), 0, 'it never stops a merge')
        return out.getvalue()

    def test_a_rank_that_is_used_up_is_a_warning(self):
        self.adapter(R)
        said = self.run_it()
        self.assertIn('WARNING', said)
        self.assertIn(f'try rank {2 * R}', said)

    def test_half_of_it_is_no_warning(self):
        self.adapter(R // 2)
        said = self.run_it()
        self.assertNotIn('WARNING', said)
        self.assertIn('the rank is not used up', said)

    def test_one_full_part_is_enough_and_is_named(self):
        self.adapter(R // 2, where={NAMES[3]: R})
        warning = [line for line in self.run_it().splitlines() if line.startswith('WARNING')]
        self.assertEqual(len(warning), 1)
        self.assertIn('decoder, feed-forward', warning[0])
        self.assertNotIn('encoder,', warning[0].replace('decoder,', ''))

    def test_a_rank_that_is_far_too_large_is_a_note(self):
        self.adapter(2)
        self.assertIn(f'note: rank {R // 2} would hold', self.run_it())

    def test_the_share_is_that_of_the_whole_product(self):
        a, b = self.rng.normal(size=(R, 60)), self.rng.normal(size=(70, R)) * np.linspace(1, 0.05, R)
        energy = np.linalg.svd(b @ a, compute_uv=False)[:R] ** 2
        held = np.cumsum(energy) / energy.sum()
        self.assertEqual(lora_rank_use.share_used(a, b), (np.argmax(held >= 0.9) + 1) / R)

    def test_a_checkpoint_folder_half_precision_and_the_record(self):
        self.adapter(R, folder=os.path.join(self.folder, 'best-dev'), dtype='F16')
        record = os.path.join(self.folder, 'rank.json')
        self.assertIn('WARNING', self.run_it('--json', record))
        with open(record, encoding='utf-8') as f:
            wrote = json.load(f)
        self.assertEqual(wrote['rank'], R)
        self.assertEqual(len(wrote['median_share_used']), 4)
        self.assertGreaterEqual(min(wrote['median_share_used'].values()), lora_rank_use.FULL_AT)

    def test_matrices_that_did_not_change_are_counted_apart(self):
        self.adapter(R // 2, where={NAMES[0]: 0})
        self.assertIn('1 matrices have not changed at all', self.run_it())

    def test_what_cannot_be_read_is_said_and_stops_nothing(self):
        self.assertIn('not measured', self.run_it())
        self.adapter(R, dtype='BF16')
        self.assertIn('BF16', self.run_it())

    def test_every_merge_runs_it(self):
        with open(os.path.join(ROOT, 'tools', 'gpu-train', 'merge_and_convert.sh'), encoding='utf-8') as f:
            script = f.read()
        merge, check = script.index('merge_adapter.py" '), script.index('python3 "$RANK_USE" "$ADAPTER_DIR" || true')
        self.assertLess(merge, check)


if __name__ == '__main__':
    unittest.main()
