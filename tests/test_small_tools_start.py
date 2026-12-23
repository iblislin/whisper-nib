# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#269: tools/replay.py and tools/keyprobe.py start. Both had broken at their first lines when a name
they used in src/ was renamed (2026-12-06), and nothing noticed: no test had ever run them.

Each is started as a developer starts it, as far as its help, with no X server, no sound device
and no key grab; then the part behind the help, which is what used the renamed names, runs with
stand-ins for the engine and for the keyboard.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_small_tools_start
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.key_listener import KeyCode  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


def tool(name):
    return os.path.join(REPO, 'tools', name + '.py')


def load(name):
    spec = importlib.util.spec_from_file_location(f'tool_{name}', tool(name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TheHelpIsShown(unittest.TestCase):
    def started(self, name):
        # no DISPLAY: a tool that connects to an X server before its help fails here
        env = {k: v for k, v in os.environ.items() if k not in ('DISPLAY', 'WAYLAND_DISPLAY', 'PYNPUT_BACKEND')}
        return subprocess.run([sys.executable, tool(name), '--help'], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120)

    def test_replay(self):
        done = self.started('replay')
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn('usage: replay.py', done.stdout)

    def test_keyprobe(self):
        done = self.started('keyprobe')
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn('usage: keyprobe.py', done.stdout)


class ReplaySendsARecording(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())      # the tool works from the repository root
        for name in ('20261201-101010-001.wav', '20261202-101010-001.wav'):
            sf.write(os.path.join(folder.name, name), np.zeros(1600, np.int16), 16000)
        self.sent = []

        def answer(audio):
            self.sent.append(len(audio))
            return 'the answer'
        for patch in (mock.patch.dict(os.environ, {app_paths.RECORDINGS_ENV: folder.name}),
                      mock.patch('dotenv.load_dotenv'),         # a developer's .env is not read here
                      mock.patch.object(ConfigManager, 'initialize'),
                      mock.patch.object(transcription, 'transcribe_api', answer),
                      mock.patch.object(transcription, 'post_process_transcription', str.upper)):
            patch.start()
            self.addCleanup(patch.stop)

    def replay(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            load('replay').main(list(args))
        return out.getvalue().splitlines()

    def test_the_newest_one_by_default(self):
        lines = self.replay()
        self.assertEqual(self.sent, [1600])
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('20261202-101010-001.wav  run 0:'), lines)
        self.assertTrue(lines[0].endswith('THE ANSWER'), lines)

    def test_a_named_one_several_times(self):
        lines = self.replay('20261201-101010-001.wav', '3')
        self.assertEqual(self.sent, [1600] * 3)
        self.assertTrue(all(line.startswith('20261201-') for line in lines), lines)


class KeyprobeKnowsTheProgramsMap(unittest.TestCase):
    def test_the_map_and_its_virtual_keys(self):
        # stand-ins for pynput's modules: importing pynput may connect to an X server
        class Key:
            f1, esc = 'key f1', 'key esc'
        keyboard = SimpleNamespace(Key=Key, KeyCode=SimpleNamespace(from_char=lambda c: c, from_vk=lambda v: v))
        mouse = SimpleNamespace(Button=SimpleNamespace(left='left', right='right', middle='middle'))
        key_map = load('keyprobe').program_key_map(keyboard, mouse)
        self.assertEqual(key_map[Key.f1], KeyCode.F1)
        self.assertEqual(key_map[Key.esc], KeyCode.ESC)


if __name__ == '__main__':
    unittest.main()
