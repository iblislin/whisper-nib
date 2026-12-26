# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The places in the transcription path where the dev switch (`simulate.py`, #69) makes a failure: a take
of the local engine, the build of that engine, the choice of an engine, and the paste. Each fires once,
and only the kind that was armed.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_simulated_failures
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import error_log, load_progress, simulate, whispercpp_backend  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = (np.arange(3200, dtype=np.int16) - 1600) * 7


class Engine:
    calls = 0

    def transcribe(self, audio, rate):
        self.calls += 1
        return ' text'


class Base(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc'].update(save_recordings=0, print_to_terminal=False)
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(tr, '_adopt_whispercpp_options')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(simulate.disarm)
        self.engine = Engine()


class ATake(Base):
    def test_a_graphics_card_that_fails(self):
        for kind in ('cuda-oom', 'cuda-device'):
            with self.subTest(kind):
                simulate.arm(kind)
                with self.assertRaises(RuntimeError) as caught:
                    tr.transcribe_local(AUDIO, self.engine)
                self.assertTrue(caught.exception.simulated)
                self.assertEqual(error_log.classify(caught.exception, 'transcribe')[1], kind)
                self.assertEqual(tr.transcribe_local(AUDIO, self.engine), ' text')      # once

    def test_the_other_kinds_do_not_fire_here(self):
        simulate.arm('paste')
        self.assertEqual(tr.transcribe_local(AUDIO, self.engine), ' text')
        self.assertEqual(simulate.armed(), ['paste'])

    def test_network_fires_where_the_engine_is_chosen(self):
        simulate.arm('network')
        with self.assertRaises(ConnectionError) as caught:
            tr.transcribe(AUDIO, self.engine)
        self.assertTrue(caught.exception.simulated)
        self.assertEqual(self.engine.calls, 0)          # before any engine was used
        self.assertEqual(tr.transcribe(AUDIO, self.engine).strip(), 'text')     # once


class TheEngine(Base):
    def test_a_model_that_does_not_load(self):
        simulate.arm('model-load')
        with mock.patch.object(tr, 'whispercpp_options', return_value={'model_path': '/m'}), \
                mock.patch.object(load_progress, 'preread'), \
                mock.patch.object(whispercpp_backend, 'WhisperCppBackend', return_value='ENGINE') as build:
            with self.assertRaises(RuntimeError) as caught:
                tr.create_local_model()
            self.assertTrue(caught.exception.simulated)
            build.assert_not_called()
            self.assertEqual(tr.create_local_model(), 'ENGINE')         # once


class APaste(Base):
    def test_for_a_text_and_not_for_a_blank_one(self):
        from whisperwriter.input_simulation import InputSimulator
        simulator = InputSimulator.__new__(InputSimulator)
        simulate.arm('paste')
        self.assertFalse(simulator._typewrite('   ', None).pasted)
        self.assertEqual(simulate.armed(), ['paste'])   # a blank text is skipped before the site
        with self.assertRaises(OSError) as caught:
            simulator._typewrite('hello', None)
        self.assertTrue(caught.exception.simulated)
        self.assertEqual(simulate.armed(), [])


if __name__ == '__main__':
    unittest.main()
