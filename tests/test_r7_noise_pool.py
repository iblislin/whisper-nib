# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/r7_noise_pool.py (#177 r7): pieces, the VAD and level drops, MUSAN's vocals filter."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import argparse
import json
import shutil
import tempfile
import unittest

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import r7_noise_pool as p  # noqa: E402


class Pieces(unittest.TestCase):
    def test_cut_into_30_s_pieces_and_drop_a_tail_under_1_s(self):
        x = np.zeros(int(16000 * 65.5), dtype=np.int16)
        self.assertEqual([len(a) for a in p.pieces(x)], [480000, 480000, 88000])
        x = np.zeros(int(16000 * 60.5), dtype=np.int16)
        self.assertEqual([len(a) for a in p.pieces(x)], [480000, 480000])


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='r7-pool-test-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        rng = np.random.default_rng(0)
        sc = os.path.join(self.tmp, 'sc', '_background_noise_')
        os.makedirs(sc)
        sf.write(os.path.join(sc, 'loud.wav'), rng.standard_normal(16000 * 3) * 0.1, 16000)
        sf.write(os.path.join(sc, 'quiet.wav'), rng.standard_normal(16000 * 3) * 1e-5, 16000)
        sf.write(os.path.join(sc, 'voice.wav'), rng.standard_normal(48000 * 2) * 0.1, 48000)
        sf.write(os.path.join(sc, 'copy.wav'), sf.read(os.path.join(sc, 'loud.wav'))[0], 16000)
        music = os.path.join(self.tmp, 'musan', 'music', 'fma')
        os.makedirs(music)
        os.makedirs(os.path.join(self.tmp, 'musan', 'noise'))
        for stem in ('m1', 'm2'):
            sf.write(os.path.join(music, stem + '.wav'), rng.standard_normal(16000 * 2) * 0.1, 16000)
        with open(os.path.join(music, 'ANNOTATIONS'), 'w') as f:
            f.write('m1 pop Y Someone\nm2 jazz N Other\n')

    def args(self, **kw):
        a = dict(out=os.path.join(self.tmp, 'out'), fsd50k_pool=None, musan=None, sonyc=None,
                 speech_commands=os.path.join(self.tmp, 'sc'), music_hours=2.0, seed=1)
        a.update(kw)
        return argparse.Namespace(**a)

    def test_quiet_voice_and_duplicate_pieces_are_dropped_and_the_rest_kept_at_16k(self):
        def fake_vad(samples):              # the 48 kHz file resampled to 32,000 samples "has speech"
            return 1.0 if len(samples) == 32000 else 0.0
        rows, summary = p.build(self.args(), speech_seconds=fake_vad, log=lambda *_: None)
        c = summary['speech-commands']
        self.assertEqual((c['kept'], c['dropped_quiet'], c['dropped_vad_speech'], c['dropped_duplicate']),
                         (1, 1, 1, 1))
        self.assertEqual(len(rows), 1)
        data, rate = sf.read(os.path.join(self.tmp, 'out', rows[0]['file']))
        self.assertEqual(rate, 16000)
        with open(os.path.join(self.tmp, 'out', 'manifest.jsonl')) as f:
            row = json.loads(f.readline())
        for k in ('file', 'sha256', 'dur_s', 'licence', 'url', 'source'):
            self.assertIn(k, row)

    def test_musan_music_keeps_only_files_without_vocals(self):
        self.assertEqual(p.musan_without_vocals(os.path.join(self.tmp, 'musan', 'music')), {'m2': 'Other'})
        rows, _ = p.build(self.args(speech_commands=None, musan=os.path.join(self.tmp, 'musan')),
                          speech_seconds=lambda s: 0.0, log=lambda *_: None)
        self.assertEqual([r['title'] for r in rows], ['m2'])

    def test_the_output_must_be_outside_the_repository(self):
        with self.assertRaises(SystemExit):
            with open(os.devnull, 'w') as null:
                stderr, sys.stderr = sys.stderr, null
                try:
                    p.main(['--out', os.path.join(REPO, 'pool-here')])
                finally:
                    sys.stderr = stderr


if __name__ == '__main__':
    unittest.main()
