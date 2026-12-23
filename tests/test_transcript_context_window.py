# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#218: how much sound the speech model hears at once, read from the model's own files.

The model files are tiny synthetic ones made here; no engine is started and no real model is read.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_context_window
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import struct
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.transcripts.context_window import ContextWindowError, context_window_s  # noqa: E402

# whisper_model_load: n_vocab, n_audio_ctx, n_audio_state, n_audio_head, n_audio_layer,
# n_text_ctx, n_text_state, n_text_head, n_text_layer, n_mels, ftype. All different, so that
# reading the wrong one gives another number.
HPARAMS = [51866, 1500, 1280, 20, 32, 448, 1281, 21, 4, 128, 7]


def ggml_header(n_audio_ctx=1500, magic=0x67676d6c):
    return struct.pack('<I11i', magic, HPARAMS[0], n_audio_ctx, *HPARAMS[2:])


class Headers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def ggml(self, data):
        path = os.path.join(self.dir, 'ggml-tiny.bin')
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def ct2(self, text):
        with open(os.path.join(self.dir, 'preprocessor_config.json'), 'w', encoding='utf-8') as f:
            f.write(text)
        return self.dir

    def assert_unreadable(self, *args):
        with self.assertRaises(ContextWindowError):
            context_window_s(*args)

    def test_whisper_cpp_reads_the_header(self):
        self.assertAlmostEqual(context_window_s(self.ggml(ggml_header(1500)), 'whispercpp'), 30.0)
        self.assertAlmostEqual(context_window_s(self.ggml(ggml_header(600)), 'whispercpp'), 12.0)

    def test_a_file_cut_off_in_the_header_raises(self):
        whole = ggml_header()
        for size in range(len(whole)):
            with self.subTest(size=size):
                self.assert_unreadable(self.ggml(whole[:size]), 'whispercpp')

    def test_a_file_that_is_not_ggml_or_has_no_length_raises(self):
        self.assert_unreadable(self.ggml(ggml_header(magic=0x46554747)), 'whispercpp')    # GGUF
        self.assert_unreadable(self.ggml(ggml_header(0)), 'whispercpp')
        self.assert_unreadable(self.ggml(ggml_header(-1500)), 'whispercpp')
        self.assert_unreadable(os.path.join(self.dir, 'none.bin'), 'whispercpp')
        self.assert_unreadable(None, 'whispercpp')

    def test_faster_whisper_reads_chunk_length(self):
        folder = self.ct2(json.dumps({'chunk_length': 12, 'n_samples': 480000, 'hop_length': 160}))
        self.assertEqual(context_window_s(folder, 'ctranslate2'), 12.0)

    def test_a_broken_preprocessor_config_raises(self):
        for text in ('{"chunk_length": 3', '[]', '{}', '{"chunk_length": null}',
                     '{"chunk_length": 0}', '{"chunk_length": true}', '{"chunk_length": "30"}',
                     '{"chunk_length": NaN}', '{"chunk_length": Infinity}'):
            with self.subTest(text=text):
                self.assert_unreadable(self.ct2(text), 'ctranslate2')
        with open(os.path.join(self.dir, 'preprocessor_config.json'), 'wb') as f:
            f.write(b'\xff\xfe\x00')
        self.assert_unreadable(self.dir, 'ctranslate2')
        self.assert_unreadable(os.path.join(self.dir, 'none'), 'ctranslate2')
        self.assert_unreadable(None, 'ctranslate2')

    def test_a_catalogue_value_wins(self):
        self.assertEqual(context_window_s(self.ggml(ggml_header(1500)), 'whispercpp', 15), 15.0)
        # a model without a fixed window has no file to ask
        self.assertEqual(context_window_s(None, 'another engine', 20.0), 20.0)
        for wrong in (0, -1, float('nan'), '30', True):
            with self.subTest(wrong=wrong):
                self.assert_unreadable(self.ggml(ggml_header(1500)), 'whispercpp', wrong)

    def test_an_engine_nobody_knows_needs_a_catalogue_value(self):
        self.assert_unreadable(self.ggml(ggml_header(1500)), 'another engine')


if __name__ == '__main__':
    unittest.main()
