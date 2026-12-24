# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#310: with a fresh configuration, dictated text is written to no output; with 「輸出到終端機」 on
it is. A real recorder (fake microphone) and the real transcribe() with post-processing run; only
the engine is replaced, and it "hears" a made-up sentence.

"Output" is stdout, stderr (the installed program's whisperwriter.log) and every logging record.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_log_default
"""
import contextlib
import io
import logging
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import test_capture as capture_tests  # noqa: E402  (the fake microphone and the VAD)
import yaml  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import make_linux_default_config  # noqa: E402
import make_windows_default_config  # noqa: E402
from whisperwriter import input_simulation  # noqa: E402
from whisperwriter import result_thread as rt  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

SENTENCE = 'purple walrus reads the timetable'


class Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.text = []

    def emit(self, record):
        self.text.append(record.getMessage())


class DictatedTextInTheOutput(unittest.TestCase):
    record = capture_tests.Recorders.record

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()        # a fresh configuration
        cm.config['recording_options']['silence_duration'] = 300
        self.config = cm.config
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(transcription, 'transcribe_local',
                                          lambda *args, **kwargs: SENTENCE),
                        mock.patch.object(rt, 'resolve_input_device', lambda value: None),
                        mock.patch.object(rt, 'webrtcvad', capture_tests.LoudIsSpeech())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def dictate(self, mode):
        """One finished dictation of `mode`: (the texts it delivered, everything it wrote)."""
        self.config['recording_options']['recording_mode'] = mode
        recorder = (rt.ContinuousRecorder if mode == 'continuous' else rt.ResultThread)(None)
        mic = capture_tests.FakeMic(capture_tests.noise(capture_tests.FRAME * 50), 16000)
        out, records, root = io.StringIO(), Records(), logging.getLogger()
        level = root.level
        root.addHandler(records)
        root.setLevel(logging.DEBUG)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                results = self.record(mic, recorder)
        finally:
            root.removeHandler(records)
            root.setLevel(level)
        return [str(r[1] if isinstance(r, tuple) else r) for r in results], \
            out.getvalue() + '\n'.join(records.text)

    def test_a_fresh_configuration_leaves_the_text_in_no_output(self):
        for mode in ('press_to_toggle', 'continuous'):
            with self.subTest(mode=mode):
                texts, written = self.dictate(mode)
                self.assertIn(SENTENCE, ' '.join(texts))        # the dictation did finish
                self.assertNotIn('walrus', written)

    def test_with_the_setting_on_the_text_is_written(self):
        self.config['misc']['print_to_terminal'] = True
        for mode in ('press_to_toggle', 'continuous'):
            with self.subTest(mode=mode):
                _, written = self.dictate(mode)
                self.assertIn(SENTENCE, written)


class AFailedPasteCommand(unittest.TestCase):
    """ydotool gets the text as an argument, so the error of subprocess holds it."""

    def test_the_failure_line_names_the_command_and_not_the_text(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()        # print to terminal is off
        cm.config['post_processing']['input_method'] = 'ydotool'
        commands = []

        def fail(command, **kwargs):
            commands.append(command)
            raise subprocess.CalledProcessError(2, command)
        out = io.StringIO()
        with mock.patch.object(ConfigManager, '_instance', cm), \
                mock.patch.object(input_simulation.subprocess, 'run', fail), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            with self.assertRaises(SystemExit):
                input_simulation.run_command_or_exit_on_failure(
                    ['ydotool', 'type', '--', SENTENCE])
            simulator = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
            simulator.input_method = 'ydotool'
            simulator._route = mock.Mock()
            with self.assertRaises(SystemExit), \
                    mock.patch.object(input_simulation, '_stop_if_blocked'):
                simulator._typewrite(SENTENCE, None)
        self.assertIn(SENTENCE, commands[-1])          # the control: the command did hold it
        self.assertIn('Error running command: ydotool exited with status 2', out.getvalue())
        self.assertNotIn('walrus', out.getvalue())


class NewInstallations(unittest.TestCase):
    def test_every_shipped_default_configuration_has_it_off(self):
        shipped = {'the Windows installer': make_windows_default_config.build_config(),
                   'the AppImage': make_linux_default_config.build_config()}
        for name in ('config.zh-TW.yaml', 'config.zh-TW.windows.yaml'):
            with open(os.path.join(REPO, name), encoding='utf-8-sig') as f:
                shipped[name] = yaml.safe_load(f)
        for name, config in shipped.items():
            with self.subTest(name):
                self.assertIs(config['misc']['print_to_terminal'], False)


if __name__ == '__main__':
    unittest.main()
