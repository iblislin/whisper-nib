# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/readme_screenshot.py: the README's main-window picture is rendered from synthetic data
only and reads nothing of the machine it runs on.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_readme_screenshot
(the render itself runs in a child process, as the tool does from the command line: the pixel
ratio is fixed when the QApplication is created).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import readme_screenshot as shot  # noqa: E402
from whispernib import app_paths  # noqa: E402

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
CANARY_STATE = '{"heatmap_metric": "tokens"}'
CANARY_CONFIG = 'canary: not-this-machines-config\n'


def png_size(path):
    """(width, height) from the IHDR chunk."""
    with open(path, 'rb') as f:
        head = f.read(24)
    assert head[:8] == PNG_SIGNATURE, 'not a PNG'
    return struct.unpack('>II', head[16:24])


def listing(root):
    return sorted(os.path.join(folder, name)
                  for folder, _dirs, names in os.walk(root) for name in names + _dirs)


class SyntheticHotkeyIsValid(unittest.TestCase):
    def test_the_pictured_activation_key_passes_the_settings_check(self):
        # 'right ctrl' was pictured in the README with 「無法辨識的按鍵」 under it (0.3.0)
        from whispernib.config_models import activation_keys_error
        self.assertIsNone(activation_keys_error(shot.ACTIVATION_KEY))


class SyntheticData(unittest.TestCase):
    TODAY = datetime.date(2026, 12, 9)

    def test_the_year_is_the_same_every_time(self):
        self.assertEqual(shot.synthetic_days(self.TODAY), shot.synthetic_days(self.TODAY))

    def test_the_year_is_populated_and_stays_inside_365_days(self):
        days = shot.synthetic_days(self.TODAY)
        first = (self.TODAY - datetime.timedelta(days=364)).isoformat()
        self.assertTrue(all(first <= day <= self.TODAY.isoformat() for day in days))
        self.assertGreater(len(days), 150)      # a populated heatmap...
        self.assertLess(len(days), 330)         # ...with gaps in it
        self.assertTrue(all(c['utterances'] >= 1 and c['han_chars'] > 0 for c in days.values()))

    def test_every_counter_the_page_reads_is_there(self):
        day = next(iter(shot.synthetic_days(self.TODAY).values()))
        self.assertEqual(set(day), {'utterances', 'han_chars', 'latin_words', 'total_chars',
                                    'whisper_tokens'})


class Isolation(unittest.TestCase):
    def test_every_path_the_app_resolves_lands_in_the_temp_dir(self):
        # the variables start out pointing elsewhere, as on a machine that has real folders
        decoys = {name: os.path.join(os.sep, 'decoy', name) for name in (
            'HOME', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
            'XDG_CACHE_HOME', 'WHISPER_RECORDINGS_DIR', 'WHISPER_STATS_TSV',
            'WHISPERWRITER_PROFILES_DIR')}
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, decoys):
            shot.isolate_environment(root)
            paths = [app_paths.user_data_dir(), app_paths.ui_state_path(),
                     app_paths.daily_stats_path(), app_paths.user_profiles_dir(),
                     os.path.expanduser('~'), os.environ['WHISPER_RECORDINGS_DIR'],
                     os.environ['WHISPER_STATS_TSV']]
            for path in paths:
                self.assertTrue(os.path.realpath(path).startswith(os.path.realpath(root)), path)


class Render(unittest.TestCase):
    def render(self, out, lang='en', **env):
        environment = dict(os.environ, **env)
        environment.pop('QT_SCALE_FACTOR', None)
        environment['QT_QPA_PLATFORM'] = 'offscreen'
        return subprocess.run(
            [sys.executable, os.path.join(REPO, 'tools', 'readme_screenshot.py'),
             '--lang', lang, '--scale', '1.0', '--out', out],
            env=environment, capture_output=True, text=True, timeout=120)

    def test_renders_a_sane_png_and_leaves_a_decoy_home_alone(self):
        with tempfile.TemporaryDirectory() as decoy, tempfile.TemporaryDirectory() as out_dir:
            # a stand-in for the user's real folders, with files the tool must not read or touch
            appdata = os.path.join(decoy, 'AppData')
            os.makedirs(os.path.join(appdata, 'WhisperWriter'))
            for name, text in (('config.yaml', CANARY_CONFIG), ('ui-state.json', CANARY_STATE)):
                with open(os.path.join(appdata, 'WhisperWriter', name), 'w') as f:
                    f.write(text)
            before = {p: os.stat(p).st_mtime_ns for p in listing(decoy) if os.path.isfile(p)}
            tree_before = listing(decoy)
            out = os.path.join(out_dir, 'shot.png')
            done = self.render(out, HOME=decoy, APPDATA=appdata, XDG_CONFIG_HOME=decoy)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            width, height = png_size(out)
            # the window's default size at pixel ratio 1: a tab column plus 700 wide, and as high as
            # 「修正」 needs with all its rows (#518: AppWindow.opening_height; 820 until then)
            self.assertTrue(800 <= width <= 1100, width)
            self.assertEqual(height, 934)
            self.assertEqual(listing(decoy), tree_before)
            self.assertEqual({p: os.stat(p).st_mtime_ns for p in before}, before)
            self.assertIn(f'{out}: {width} x {height} px', done.stdout)

    def test_zh_tw_renders_too(self):
        with tempfile.TemporaryDirectory() as out_dir:
            out = os.path.join(out_dir, 'shot.png')
            done = self.render(out, lang='zh_TW')
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            self.assertEqual(png_size(out)[1], 860)


if __name__ == '__main__':
    unittest.main()
