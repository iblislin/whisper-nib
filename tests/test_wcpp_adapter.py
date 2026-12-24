# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#189: tools/streaming-d/wcpp_adapter.py turns the r6-blockcausal1 LoRA adapter (adapter.pt, PEFT names)
into the GGUF file the whisper.cpp fork's whisper_stream_adapter_load reads. Pinned here without torch:

- the fingerprint is FNV-1a 64 over the stored bytes of the first and the last encoder layer's query
  weight (the C loader computes the same): other tensors do not change it, each of those two does, and
  the same weights stored as f16 and as q8_0 give different fingerprints (one per released file);
- convert writes GGUF v3 that reads back with the keys the loader checks, one fingerprint and sha256 per
  base file, every tensor under its whisper.cpp name (k_proj -> attn.key, fc2 -> mlp.2) with ggml's
  dimension order ([n_in, rank] for lora_a, [rank, n_out] for lora_b), the values unchanged in f16, and
  every tensor's data aligned to 32 bytes;
- convert refuses an incomplete adapter, a shape the model does not have, a rank the config does not
  name, and base files of different layouts;
- add-base writes a copy that is byte for byte what convert writes with that file among the bases, leaves
  the old adapter alone, and refuses a file already listed, another layout and an existing target.

Run:  $PY -m unittest tests.test_wcpp_adapter -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import numpy as np  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, 'tools', 'streaming-d')
_spec = importlib.util.spec_from_file_location('wcpp_adapter', os.path.join(TOOLS, 'wcpp_adapter.py'))
wa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wa)

N_STATE, N_LAYER, RANK = 40, 2, 3  # 3*40 f16 values: a tensor's data needs padding to 32 bytes
MODULES = ['self_attn.q_proj', 'self_attn.k_proj', 'self_attn.v_proj', 'self_attn.out_proj', 'fc1', 'fc2']


def write_ggml(path, n_layer=N_LAYER, n_state=N_STATE, ttype=1, seed=0, change=None):
    """A minimal legacy whisper.cpp ggml file: hparams, mel filters, a small vocabulary, the encoder's
    projection weights and one layer norm per layer, stored as f16 (ttype 1), q8_0 (8) or q6_k (14)."""
    rng = np.random.default_rng(seed)
    with open(path, 'wb') as f:
        f.write(struct.pack('<I', 0x67676d6c))
        f.write(struct.pack('<11i', 51866, 1500, n_state, 4, n_layer, 448, n_state, 4, 4, 128, ttype))
        f.write(struct.pack('<2i', 2, 3) + np.zeros(6, '<f4').tobytes())
        f.write(struct.pack('<i', 2))
        for tok in (b'a', b'bc'):
            f.write(struct.pack('<i', len(tok)) + tok)
        for il in range(n_layer):
            for part, (n_in, n_out) in (('attn.query', (n_state, n_state)), ('attn.key', (n_state, n_state)),
                                        ('mlp.0', (n_state, 4 * n_state))):
                name = f'encoder.blocks.{il}.{part}.weight'.encode()
                n = n_in * n_out
                if ttype == 1:
                    data = rng.standard_normal(n).astype('<f2').tobytes()
                else:
                    size = n // 32 * 34 if ttype == 8 else n // 256 * 210  # q8_0, q6_k
                    data = rng.integers(0, 256, size, dtype=np.uint8).tobytes()
                if change == name.decode():
                    data = bytes([data[0] ^ 1]) + data[1:]
                f.write(struct.pack('<3i', 2, len(name), ttype) + struct.pack('<2i', n_in, n_out) + name + data)
            name = f'encoder.blocks.{il}.attn_ln.weight'.encode()
            data = rng.standard_normal(n_state).astype('<f4').tobytes()
            if change == name.decode():
                data = bytes([data[0] ^ 1]) + data[1:]
            f.write(struct.pack('<3i', 1, len(name), 0) + struct.pack('<i', n_state) + name + data)


def fake_lora(n_layer=N_LAYER, n_state=N_STATE, rank=RANK, seed=1):
    rng = np.random.default_rng(seed)
    out = {}
    for il in range(n_layer):
        for m in MODULES:
            n_in = 4 * n_state if m == 'fc2' else n_state
            n_out = 4 * n_state if m == 'fc1' else n_state
            out[f'layers.{il}.{m}.lora_A.default.weight'] = rng.standard_normal((rank, n_in)).astype(np.float32)
            out[f'layers.{il}.{m}.lora_B.default.weight'] = rng.standard_normal((n_out, rank)).astype(np.float32)
    return out


CONFIG = {'r': RANK, 'lora_alpha': 8, 'target_modules': ['q_proj', 'k_proj', 'v_proj', 'out_proj', 'fc1', 'fc2']}


class Fnv(unittest.TestCase):
    def test_known_vectors(self):
        self.assertEqual(wa.fnv1a64(b''), 0xcbf29ce484222325)
        self.assertEqual(wa.fnv1a64(b'a'), 0xaf63dc4c8601ec8c)
        self.assertEqual(wa.fnv1a64(b'foobar'), 0x85944171f73967e8)


class Fingerprint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def fp(self, name, **kw):
        p = os.path.join(self.tmp.name, name)
        write_ggml(p, **kw)
        return wa.fingerprint(p)[1]

    def test_hashes_the_first_and_last_query_weight_only(self):
        base = self.fp('a.bin')
        self.assertRegex(base, r'^fnv1a64:[0-9a-f]{16}$')
        self.assertEqual(self.fp('same.bin'), base)
        self.assertEqual(self.fp('k.bin', change='encoder.blocks.0.attn.key.weight'), base)
        self.assertEqual(self.fp('ln.bin', change='encoder.blocks.1.attn_ln.weight'), base)
        self.assertNotEqual(self.fp('q0.bin', change='encoder.blocks.0.attn.query.weight'), base)
        self.assertNotEqual(self.fp('q1.bin', change='encoder.blocks.1.attn.query.weight'), base)

    def test_matches_the_bytes_in_order(self):
        p = os.path.join(self.tmp.name, 'm.bin')
        write_ggml(p)
        _, t = wa.read_ggml(p, ['encoder.blocks.0.attn.query.weight', 'encoder.blocks.1.attn.query.weight'])
        want = wa.fnv1a64(t['encoder.blocks.1.attn.query.weight'][2],
                          wa.fnv1a64(t['encoder.blocks.0.attn.query.weight'][2]))
        self.assertEqual(wa.fingerprint(p)[1], f'fnv1a64:{want:016x}')

    def test_storage_type_changes_it(self):
        self.assertNotEqual(self.fp('f16.bin', ttype=1), self.fp('q8.bin', ttype=8))


class Convert(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.f16 = os.path.join(self.tmp.name, 'f16.bin')
        self.q8 = os.path.join(self.tmp.name, 'q8.bin')
        write_ggml(self.f16, ttype=1)
        write_ggml(self.q8, ttype=8)
        self.out = os.path.join(self.tmp.name, 'a.gguf')

    def test_round_trip(self):
        lora = fake_lora()
        wa.convert(lora, CONFIG, [self.f16, self.q8], self.out, 'name-x', 'base-y', 'other', 'abc')
        meta, tensors = wa.read_gguf(self.out)
        self.assertEqual(meta['gguf.version'], 3)
        for k, v in (('general.architecture', 'whisper'), ('general.type', 'adapter'), ('adapter.type', 'lora'),
                     ('whisper.adapter.target', 'encoder'), ('whisper.adapter.format_version', 1),
                     ('whisper.adapter.block_frames', 100), ('whisper.adapter.lookahead_frames', 100),
                     ('general.name', 'name-x'), ('whisper.adapter.base.name', 'base-y'),
                     ('whisper.adapter.source_sha256', 'abc')):
            self.assertEqual(meta[k], v, k)
        self.assertEqual(meta['adapter.lora.alpha'], 8.0)
        self.assertEqual(meta['whisper.adapter.base.fingerprints'],
                         [wa.fingerprint(self.f16)[1], wa.fingerprint(self.q8)[1]])
        self.assertEqual(meta['whisper.adapter.base.sha256'], [wa.sha256_file(self.f16), wa.sha256_file(self.q8)])
        self.assertEqual(len(tensors), N_LAYER * 6 * 2)
        a = tensors['encoder.blocks.1.attn.key.weight.lora_a']
        b = tensors['encoder.blocks.1.mlp.2.weight.lora_b']
        self.assertEqual(a[0], 1)  # f16
        self.assertEqual(tuple(a[1]), (N_STATE, RANK))       # ggml [n_in, rank]
        self.assertEqual(tuple(b[1]), (RANK, N_STATE))       # ggml [rank, n_out]
        self.assertEqual(tuple(tensors['encoder.blocks.0.mlp.0.weight.lora_b'][1]), (RANK, 4 * N_STATE))
        np.testing.assert_array_equal(a[2], lora['layers.1.self_attn.k_proj.lora_A.default.weight'].astype(np.float16))
        np.testing.assert_array_equal(b[2], lora['layers.1.fc2.lora_B.default.weight'].astype(np.float16))

    def test_tensor_data_is_aligned(self):
        wa.convert(fake_lora(), CONFIG, [self.f16], self.out)
        _, tensors = wa.read_gguf(self.out)
        for name, t in tensors.items():
            self.assertEqual(t[3] % 32, 0, name)

    def test_refuses_an_incomplete_adapter(self):
        lora = fake_lora()
        del lora['layers.1.fc1.lora_B.default.weight']
        with self.assertRaisesRegex(ValueError, 'misses 1 tensors'):
            wa.convert(lora, CONFIG, [self.f16], self.out)
        self.assertFalse(os.path.exists(self.out))

    def test_refuses_a_shape_the_model_lacks(self):
        lora = fake_lora(n_state=32)
        with self.assertRaisesRegex(ValueError, 'shape'):
            wa.convert(lora, CONFIG, [self.f16], self.out)

    def test_refuses_another_rank_than_the_config(self):
        with self.assertRaisesRegex(ValueError, 'rank'):
            wa.convert(fake_lora(rank=5), CONFIG, [self.f16], self.out)

    def test_refuses_bases_of_different_layouts(self):
        other = os.path.join(self.tmp.name, 'o.bin')
        write_ggml(other, n_layer=3)
        with self.assertRaisesRegex(ValueError, 'layout'):
            wa.convert(fake_lora(), CONFIG, [self.f16, other], self.out)

    def test_refuses_an_unknown_key(self):
        lora = fake_lora()
        lora['layers.0.self_attn.x_proj.lora_A.default.weight'] = np.zeros((RANK, N_STATE), np.float32)
        with self.assertRaisesRegex(ValueError, 'unexpected key'):
            wa.convert(lora, CONFIG, [self.f16], self.out)


class AddBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.f16, self.q8, self.q6, self.old, self.new, self.direct = (
            os.path.join(self.tmp.name, n) for n in ('f16.bin', 'q8.bin', 'q6.bin', 'old.gguf', 'new.gguf', 'd.gguf'))
        write_ggml(self.f16)
        write_ggml(self.q8, ttype=8)
        write_ggml(self.q6, seed=7)  # other stored bytes, the same layout
        self.lora = fake_lora()
        wa.convert(self.lora, CONFIG, [self.f16, self.q8], self.old, 'name-x', 'base-y', 'other', 'abc')

    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def test_is_what_convert_writes_with_that_base(self):
        before = self.read(self.old)
        wa.add_base(self.old, [self.q6], self.new)
        wa.convert(self.lora, CONFIG, [self.f16, self.q8, self.q6], self.direct, 'name-x', 'base-y', 'other', 'abc')
        self.assertEqual(self.read(self.new), self.read(self.direct))
        self.assertEqual(self.read(self.old), before)

    def test_takes_a_q6_k_file(self):
        write_ggml(self.q6, ttype=14, n_state=256)  # q6_k rows are multiples of 256 values
        lora = fake_lora(n_state=256)
        old = os.path.join(self.tmp.name, 'wide.gguf')
        f16 = os.path.join(self.tmp.name, 'wide-f16.bin')
        write_ggml(f16, n_state=256)
        wa.convert(lora, CONFIG, [f16], old)
        meta = wa.add_base(old, [self.q6], self.new)
        _, t = wa.read_ggml(self.q6, ['encoder.blocks.0.attn.query.weight', 'encoder.blocks.1.attn.query.weight'])
        self.assertEqual([len(t[n][2]) for n in sorted(t)], [256 * 210] * 2)
        self.assertEqual(meta['whisper.adapter.base.fingerprints'][1], wa.fingerprint(self.q6)[1])

    def test_refuses_a_listed_base(self):
        with self.assertRaisesRegex(ValueError, 'already'):
            wa.add_base(self.old, [self.q8], self.new)
        self.assertFalse(os.path.exists(self.new))

    def test_refuses_another_layout(self):
        for kw in (dict(n_layer=3), dict(n_layer=1), dict(n_state=64)):
            write_ggml(self.q6, seed=7, **kw)
            with self.subTest(**kw), self.assertRaisesRegex(ValueError, 'layout|shape'):
                wa.add_base(self.old, [self.q6], self.new)
            self.assertFalse(os.path.exists(self.new))

    def test_refuses_an_existing_target(self):
        with self.assertRaisesRegex(ValueError, 'exists'):
            wa.add_base(self.old, [self.q6], self.old)


if __name__ == '__main__':
    unittest.main()
