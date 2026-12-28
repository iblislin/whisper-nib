# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`WhisperWriter --selftest ... --load-only` (#12): the engine is started and the run stops there.

Why it exists: whisper.cpp's encoder runs a fixed 30 s window, so every whisper-server request
costs the same on a 1 s clip as on an 11 s one (the Windows runner: 46-49 s). The load-only run
sends none: no transcription, and since #49 no prompt-token probe either (the count comes from
the model file), so the hotwords stay and the report says where the count came from.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_selftest_load_only
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True

import fake_keyring  # noqa: E402
from whispernib import app_paths  # noqa: E402
from whispernib import selftest  # noqa: E402
from whispernib import transcription  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402


class FakeModel:
    """What create_local_model() returns, minus the server: nothing here can transcribe."""
    server = None


class LoadOnly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, ConfigManager, '_instance', ConfigManager._instance)
        ConfigManager._instance = None
        patches = [
            mock.patch.object(app_paths, 'user_config_path', lambda *a, **k: os.path.join(tmp.name, 'c.yaml')),
            mock.patch.object(selftest, 'model_state', lambda options: ('bundled', 'm.bin', False)),
            mock.patch.object(transcription, 'create_local_model', self.create),
            mock.patch.object(transcription, 'transcribe_local', self.transcribe),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # the selftest probes the credential store (#48 P1): never the real one of this machine
        fake_keyring.install(self)
        self.hotwords_seen = None
        self.transcribed = []

    def create(self):
        # the hotwords the engine would probe at start-up
        self.hotwords_seen = ConfigManager.get_config_value('model_options', 'common', 'hotwords')
        return FakeModel()

    def transcribe(self, audio, model):
        self.transcribed.append(audio)
        return ' ask not what your country can do for you'

    def run_selftest(self, **over):
        ConfigManager.initialize()
        ConfigManager.set_config_value(['Claude Code', 'glab'], 'model_options', 'common', 'hotwords')
        args = argparse.Namespace(wav=os.path.join(REPO, 'no-such.wav'), no_gpu=True, load_only=False)
        vars(args).update(over)
        with contextlib.redirect_stdout(io.StringIO()):
            _model, report = selftest.run(args)
        return report

    def test_the_report_carries_the_keyring_backend_and_round_trip_in_both_kinds_of_run(self):
        # #48 P1: the probe runs through the fake store set up above, never the machine's real one
        import numpy as np
        for load_only in (True, False):
            with self.subTest(load_only=load_only), mock.patch.object(
                    selftest, '_read_wav', lambda path: np.zeros(16000, dtype=np.int16)):
                report = self.run_selftest(load_only=load_only)
                self.assertEqual(report['keyring_backend'], 'FakeKeyring')
                self.assertIs(report['keyring_roundtrip'], True)

    def test_a_load_only_run_sends_no_request_and_says_so(self):
        # the wav does not exist: a load-only run must not even read it
        report = self.run_selftest(load_only=True)
        self.assertTrue(report['load_only'])
        self.assertEqual(self.transcribed, [])
        for key in ('transcribe_s', 'post_chars', 'raw_text'):
            self.assertNotIn(key, report)
        self.assertIn('load_s', report)
        self.assertIn('opencc_probe', report)        # the post-processing check needs no request

    def test_a_load_only_run_keeps_the_hotwords_since_counting_them_needs_no_request(self):
        # #49: the engine counts the prompt tokens from the model file, so the run exercises that
        self.run_selftest(load_only=True)
        self.assertEqual(self.hotwords_seen, ['Claude Code', 'glab'])

    def test_a_full_run_keeps_the_hotwords_and_transcribes(self):
        import numpy as np
        with mock.patch.object(selftest, '_read_wav', lambda path: np.zeros(16000, dtype=np.int16)):
            report = self.run_selftest()
        self.assertEqual(self.hotwords_seen, ['Claude Code', 'glab'])
        self.assertEqual(len(self.transcribed), 1)
        self.assertNotIn('load_only', report)
        self.assertGreater(report['post_chars'], 0)

    def test_a_file_is_transcribed_as_on_the_transcripts_page(self):
        """--transcript (#509): FFmpeg, found as the page finds it, and the job to its end."""
        import numpy as np
        from whispernib.transcripts import media
        self.assertIsNotNone(media.ffmpeg_path(), 'this test needs FFmpeg (docs/dev-setup.md)')
        file = os.path.join(REPO, 'tests', 'fixtures', 'transcripts', 'tones.mp4')
        with (mock.patch.object(selftest, '_read_wav', lambda path: np.zeros(16000, dtype=np.int16)),
              mock.patch.object(transcription, 'transcribe_timed',
                                lambda audio, model, context=None: [transcription.TimedText(0.0, 0.5, 'tone')])):
            found = self.run_selftest(transcript=file)['transcript']
            self.assertEqual((found['status'], found['error']), ('done', None))
            self.assertIn('tone', found['text'])
            self.assertEqual(found['ffmpeg'], media.ffmpeg_path(), 'not the bundled one, so its path')
            with mock.patch.object(media, 'ffmpeg_path', lambda: None):
                found = self.run_selftest(transcript=file)['transcript']
            self.assertEqual((found['ffmpeg'], found['status']), (None, 'failed'))
            self.assertNotIn('transcript', self.run_selftest())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'asks the loader of Linux')
    def test_the_loader_says_whose_libraries_a_program_takes(self):
        own, other = selftest.libraries_of(sys.executable, prefixes=('libc.',))
        self.assertEqual(own, [])
        self.assertEqual([os.path.basename(path) for path in other], ['libc.so.6'])

    def test_a_load_only_run_exits_zero(self):
        with mock.patch.object(selftest, 'run', lambda args: (None, {'load_only': True, 'resource_problems': []})):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(selftest.main(['--selftest', 'x.wav', '--load-only']), 0)
        with mock.patch.object(selftest, 'run', lambda args: (None, {'post_chars': 0, 'resource_problems': []})):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(selftest.main(['--selftest', 'x.wav']), 1)     # control: empty text still fails

    def test_the_flag_is_parsed(self):
        seen = []
        with mock.patch.object(selftest, 'run', lambda args: seen.append(args) or (None, {'load_only': True})):
            with contextlib.redirect_stdout(io.StringIO()):
                selftest.main(['--selftest', 'x.wav', '--load-only'])
                selftest.main(['--selftest', 'x.wav'])
        self.assertEqual([a.load_only for a in seen], [True, False])


if __name__ == '__main__':
    unittest.main()
