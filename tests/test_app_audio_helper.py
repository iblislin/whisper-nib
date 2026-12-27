# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows helper for the sound of one program (tools/app-audio, #376), as far as it can be looked at
without Rust and without Windows. Its own tests are in its sources; .github/workflows/app-audio.yml
runs them.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import array
import importlib.util
import re
import tempfile
import unittest
import wave
from types import SimpleNamespace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = os.path.join(REPO, 'tools', 'app-audio')
sys.path.insert(0, os.path.join(REPO, 'src'))


def read(*parts):
    with open(os.path.join(HELPER, *parts), encoding='utf-8') as f:
        return f.read()


def load(name, *parts):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, *parts))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Sources(unittest.TestCase):
    def test_the_exe_has_the_names_of_the_program(self):
        exe_version = load('exe_version_for_helper', 'packaging', 'windows', 'exe_version.py')
        said = dict(re.findall(r'const (\w+): &str = "(.*)";', read('build.rs')))
        self.assertEqual((said['COMPANY'], said['PRODUCT'], said['COPYRIGHT']),
                         (exe_version.COMPANY, exe_version.PRODUCT, exe_version.COPYRIGHT))
        self.assertTrue(said['DESCRIPTION'].startswith(exe_version.PRODUCT))

    def test_it_never_asks_for_the_sound_of_all_others(self):
        """`false` there is PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE."""
        calls = re.findall(r'new_application_loopback_client\(([^)]*)\)', read('src', 'win.rs'))
        self.assertEqual(calls, ['pid, true'])

    def test_the_guide_names_the_end_that_windows_asks_for(self):
        self.assertIn('Some("asked_to_end")', read('src', 'win.rs'))
        self.assertIn('`asked_to_end`', read('README.md'))

    def test_every_exit_code_is_in_the_guide(self):
        codes = set(re.findall(r'const EXIT_\w+: i32 = (\d+);', read('src', 'win.rs')))
        self.assertEqual(len(codes), 7, 'control')
        self.assertEqual(set(re.findall(r'^\| (\d+) \|', read('README.md'), re.M)), codes)

    def test_the_format_is_the_one_that_the_disk_is_reckoned_with(self):
        from whispernib.transcripts import program_recording
        pacer = read('src', 'pacer.rs')
        self.assertIn(f'RATE: u32 = {program_recording.RATE:_};', pacer)
        self.assertIn(f'CHANNELS: u16 = {program_recording.CHANNELS};', pacer)
        self.assertIn('BITS: u16 = 16;', pacer)


class LeakCheck(unittest.TestCase):
    """analyze_leak.py reads what the helper writes."""

    def setUp(self):
        self.check = load('analyze_leak', 'tools', 'app-audio', 'analyze_leak.py')
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def pcm(self, frames, tail=b''):
        path = os.path.join(self.folder.name, 'a.pcm')
        data = array.array('h', [value for frame in frames for value in frame])
        if sys.byteorder == 'big':
            data.byteswap()
        with open(path, 'wb') as f:
            f.write(data.tobytes() + tail)
        return path

    def test_both_channels_count_and_half_a_frame_does_not(self):
        path = self.pcm([(100, 300), (-4, -8), (32767, 32767)], tail=b'\x01\x02\x03')
        self.assertEqual(list(self.check.read_pcm(path)), [200, -6, 32767])

    def test_the_wav_to_listen_to(self):
        out = os.path.join(self.folder.name, 'a.wav')
        self.check.cmd_wav(SimpleNamespace(pcm=self.pcm([(1, 2)] * 48000, tail=b'\x01'), wav=out))
        with wave.open(out) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getnframes()), (48000, 2, 48000))

    def test_a_tone_is_found_and_its_absence_too(self):
        analyse, verdict = self.check.analyse, self.check.verdict
        for tone, expect, wanted in ((1234.5, 'present', 'PASS'), (None, 'absent', 'PASS'), (1234.5, 'absent', 'FAIL')):
            samples = self.check.synthetic_content(3, 1, tone, -45.0)
            self.assertEqual(verdict(analyse(samples, 1234.5), expect)[0], wanted, (tone, expect))


if __name__ == '__main__':
    unittest.main()
