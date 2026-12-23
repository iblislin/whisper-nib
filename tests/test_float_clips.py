# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#284: a 32-bit or 64-bit float clip is not read as silence by the training tools.

`soundfile.read(..., dtype='int16')` does not scale a float file, so fetch_ntuml_subset.py wrote
silent clips with real texts, decontam_check.py and build_train_mix_r6.py gave every float clip the
digest of silence, and package_dataset.py packed and verified silence. The reading is in
tools/gpu-train/pcm16.py (a copy of its lines in decontam_check.py, which runs alone).

The expected digests of the integer files were computed by b1381cd6, before this change: lists of
digests of earlier rounds depend on them.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_float_clips
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import importlib.util
import io
import json
import tempfile
import types
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, 'tools', 'gpu-train')
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, TOOLS)


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dc = load('tools/decontam_check.py', 'dc_float')
r6 = load('tools/gpu-train/build_train_mix_r6.py', 'r6_float')
pk = load('tools/gpu-train/package_dataset.py', 'pk_float')
fn = load('tools/gpu-train/fetch_ntuml_subset.py', 'fn_float')
wsr = load('tools/streaming-d/wcpp_stream_ref.py', 'wsr_float')

N = 4000
A = ((np.arange(N) * 7919) % 65536 - 32768).astype(np.int16)
B = ((np.arange(N) * 104729) % 65536 - 32768).astype(np.int16)
C = (((np.arange(N) * 104729) % (1 << 24)) - (1 << 23)).astype(np.int32) * 256
# computed by b1381cd6 from the files of integer_files()
DIGEST_16 = '2686ae3c21602e2d4cb19fee8ea228f2bfc0fb579ed545a4c8165eba9c75aeae'
DIGEST_24 = '753915557e55035764417e000aa851c7c48097341279196f05ff574d638e9a56'
FLOATS = ('FLOAT', 'DOUBLE')


def as_float(samples):
    return samples.astype(np.float64) / 32768.0


def wav_bytes(data, subtype):
    buffer = io.BytesIO()
    sf.write(buffer, data, 16000, format='WAV', subtype=subtype)
    return buffer.getvalue()


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def clip(self, name, data, subtype='PCM_16', rate=16000):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        sf.write(path, data, rate, subtype=subtype)
        return path

    def integer_files(self):
        stereo = np.column_stack((A, B))
        for name, data, subtype, digest in (
                ('mono.wav', A, 'PCM_16', DIGEST_16), ('stereo.wav', stereo, 'PCM_16', DIGEST_16),
                ('mono.flac', A, 'PCM_16', DIGEST_16), ('stereo.flac', stereo, 'PCM_16', DIGEST_16),
                ('24.wav', C, 'PCM_24', DIGEST_24), ('24.flac', C, 'PCM_24', DIGEST_24),
                ('32.wav', C, 'PCM_32', DIGEST_24)):
            yield name, self.clip(name, data, subtype), digest

    def float_files(self):
        """(name, path) of the sound A as float mono, float stereo and double."""
        stereo = np.column_stack((as_float(A), as_float(B)))
        for subtype in FLOATS:
            yield f'{subtype}-mono', self.clip(f'{subtype}.wav', as_float(A), subtype)
            yield f'{subtype}-stereo', self.clip(f'{subtype}-2.wav', stereo, subtype)


class Digests(Folder):
    """decontam_check.py and build_train_mix_r6.py."""

    TOOLS = (dc.audio_digest, r6.audio_digest)

    def test_integer_files_keep_their_digests(self):
        for name, path, expected in self.integer_files():
            for digest in self.TOOLS:
                with self.subTest(name=name, tool=digest.__module__):
                    self.assertEqual(digest(path), expected)

    def test_a_float_clip_is_the_same_clip_as_its_16_bit_samples(self):
        for name, path in self.float_files():
            for digest in self.TOOLS:
                with self.subTest(name=name, tool=digest.__module__):
                    self.assertEqual(digest(path), DIGEST_16)

    def test_values_above_full_scale_are_clipped_not_wrapped(self):
        loud = np.array([1.5, -1.5, 1.0, -1.0, 0.5])
        clipped = np.array([32767, -32768, 32767, -32768, 16384], dtype=np.int16)
        path = self.clip('loud.wav', loud, 'FLOAT')
        for digest in self.TOOLS:
            self.assertEqual(digest(path), hashlib.sha256(clipped.tobytes()).hexdigest())

    def test_the_decontamination_check_and_the_shared_reader_agree(self):
        import pcm16
        files = [path for _name, path in self.float_files()]
        files += [path for _name, path, _digest in self.integer_files()]
        files.append(self.clip('odd.wav', np.array([2.0, -2.0, 0.5 / 32768, 1.5 / 32768, 0.1]), 'FLOAT'))
        for path in files:
            with self.subTest(path=os.path.basename(path)):
                data, _rate = pcm16.read_pcm16(path, always_2d=True)
                self.assertEqual(dc.audio_digest(path), hashlib.sha256(data[:, 0].tobytes()).hexdigest())

    def test_the_samples_are_the_ones_the_app_gives_a_model(self):
        import pcm16
        from whisperwriter import audio_clip
        values = np.array([2.0, -2.0, 0.5 / 32768, 1.5 / 32768, -2.5 / 32768, 0.123456789])
        for subtype in FLOATS:
            path = self.clip(f'app-{subtype}.wav', values, subtype)
            np.testing.assert_array_equal(pcm16.read_pcm16(path)[0], audio_clip.read_model(path))


class FakeSource:
    def __init__(self, rows):
        self.rows = rows

    def list_shards(self):
        return ['train-0']

    def num_rows(self, shard):
        return len(self.rows)

    def fetch(self, shard):
        return shard

    def release(self, path):
        pass


class Fetch(Folder):
    def fetch(self, *rows):
        """rows: (audio, subtype, text). -> the samples of the clips written."""
        source = FakeSource([({'bytes': wav_bytes(data, subtype)}, text, f'clips/r{i}.wav')
                             for i, (data, subtype, text) in enumerate(rows)])

        class Batch:
            def to_pydict(self):
                return dict(zip(('audio', 'transcription', 'file'), map(list, zip(*source.rows))))

        parquet = types.ModuleType('pyarrow.parquet')
        parquet.ParquetFile = lambda path: types.SimpleNamespace(iter_batches=lambda **k: [Batch()])
        pyarrow = types.ModuleType('pyarrow')
        pyarrow.parquet = parquet
        out = os.path.join(self.dir, 'out')
        with mock.patch.dict(sys.modules, {'pyarrow': pyarrow, 'pyarrow.parquet': parquet}):
            fn.fetch(source, out, sample_n=len(rows), log=lambda *a: None)
        with open(os.path.join(out, 'manifest.jsonl'), encoding='utf-8') as f:
            return [sf.read(os.path.join(out, json.loads(line)['audio']), dtype='int16')[0]
                    for line in f]

    def test_float_and_double_clips_come_out_with_their_sound(self):
        for got in self.fetch((as_float(A), 'FLOAT', '甲'), (as_float(A), 'DOUBLE', '乙'),
                              (np.column_stack((as_float(A), as_float(A))), 'FLOAT', '丙')):
            np.testing.assert_array_equal(got, A)

    def test_float_channels_are_averaged_before_the_conversion(self):
        stereo = np.array([[1.5, 0.0], [0.4 / 32768, 1.4 / 32768], [-1.5, -1.5]])
        got, = self.fetch((stereo, 'FLOAT', '甲'))
        self.assertEqual(got.tolist(), [24576, 1, -32768])

    def test_integer_channels_are_averaged_as_before(self):
        stereo = np.array([[-3, -2], [3, 2], [32767, 32767]], dtype=np.int16)
        got, = self.fetch((stereo, 'PCM_16', '甲'))
        self.assertEqual(got.tolist(), [-2, 2, 32767])

    def test_a_clip_without_sound_stops_the_run_and_names_the_row(self):
        with self.assertRaises(SystemExit) as stop:
            self.fetch((as_float(A), 'FLOAT', '甲'), (np.zeros(100), 'FLOAT', '乙'))
        self.assertIn('row 1', str(stop.exception))
        self.assertIn('clips/r1.wav', str(stop.exception))

    def test_a_row_that_says_nothing_may_be_silent(self):
        got, = self.fetch((np.zeros(100), 'FLOAT', ' '))
        self.assertFalse(got.any())


class Package(Folder):
    def manifest(self, split, rows):
        """rows: (name, data, subtype, text)."""
        folder = os.path.join(self.dir, split)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'manifest.jsonl')
        with open(path, 'w', encoding='utf-8') as f:
            for name, data, subtype, text in rows:
                self.clip(os.path.join(split, name), data, subtype)
                f.write(json.dumps({'audio': name, 'text': text, 'duration': len(data) / 16000,
                                    'speaker': 'a'}, ensure_ascii=False) + '\n')
        return path

    def build(self, train, dev=(('d.wav', as_float(A), 'FLOAT', '丁'),)):
        out = os.path.join(self.dir, 'package')
        with mock.patch('sys.stdout', io.StringIO()):
            pk.main(['build', '--cv-train-manifest', self.manifest('train', train),
                     '--cv-dev-manifest', self.manifest('dev', dev), '--out', out])
        return out

    def sources(self):
        return {os.path.join('cv-zhtw', split): (lambda row, split=split: os.path.join(
            self.dir, split, os.path.basename(row['audio']).replace('.flac', '.wav')))
            for split in ('train', 'dev')}

    def test_float_and_double_clips_are_packed_with_their_sound(self):
        out = self.build([('a.wav', as_float(A), 'FLOAT', '甲'), ('b.wav', as_float(A), 'DOUBLE', '乙')])
        self.assertEqual(pk.verify(out, source_manifests=self.sources()), [])
        for name in ('a', 'b'):
            payload, _duration = pk._flac_bytes(os.path.join(self.dir, 'train', f'{name}.wav'))
            np.testing.assert_array_equal(sf.read(io.BytesIO(payload), dtype='int16')[0], A)

    def test_values_above_full_scale_are_clipped(self):
        payload, _duration = pk._flac_bytes(self.clip('loud.wav', np.array([1.5, -1.5] * 50), 'FLOAT'))
        self.assertEqual(sf.read(io.BytesIO(payload), dtype='int16')[0][:2].tolist(), [32767, -32768])

    def test_a_float_stereo_clip_is_refused_as_every_stereo_clip(self):
        with self.assertRaisesRegex(SystemExit, 'expected 16 kHz mono'):
            self.build([('a.wav', np.column_stack((as_float(A), as_float(B))), 'FLOAT', '甲')])

    def test_a_clip_without_sound_is_refused_and_named(self):
        with self.assertRaisesRegex(SystemExit, r'silent\.wav.*no sound'):
            self.build([('silent.wav', np.zeros(1600), 'FLOAT', '甲')])

    def test_verify_reports_a_clip_without_sound_that_has_a_text(self):
        out = self.build([('a.wav', as_float(A), 'FLOAT', '甲'), ('silent.wav', np.zeros(1600), 'FLOAT', '')])
        self.assertEqual(pk.verify(out), [])            # a row that says nothing may be silent
        path = os.path.join(out, 'cv-zhtw', 'train', 'manifest.jsonl')
        with open(path, encoding='utf-8') as f:
            rows = [json.loads(line) for line in f]
        for row in rows:
            row['text'] = row['text'] or '乙'
        with open(path, 'w', encoding='utf-8') as f:
            f.writelines(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)
        pk.write_sums(out)
        problems = pk.verify(out)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('silent.flac', problems[0])
        self.assertIn('no sound', problems[0])


class StreamReference(Folder):
    """tools/streaming-d/wcpp_stream_ref.py wav2f32."""

    def convert(self, path):
        out = os.path.join(self.dir, 'out.f32')
        with mock.patch.object(sys, 'argv', ['x', 'wav2f32', path, out]), \
                mock.patch('sys.stdout', io.StringIO()):
            wsr.main()
        return np.fromfile(out, np.float32)

    def test_a_float_clip_gives_what_its_16_bit_copy_gives(self):
        expected = self.convert(self.clip('i.wav', A))
        for subtype in FLOATS:
            np.testing.assert_array_equal(self.convert(self.clip(f'{subtype}.wav', as_float(A), subtype)),
                                          expected)


if __name__ == '__main__':
    unittest.main()
