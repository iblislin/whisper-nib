# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#42: the profile breeze-turbo-r32 was renamed whisper-turbo-zhtw-r3.2. The old name is a git
symlink to the new file, so every reader that asks "does profiles/<name>.yaml exist" (the
service's ConfigManager.apply_profile, bin/whisper-profile, src/whisperwriter/evalset/score.py, the iOS
repo's eval script) keeps working with either name, and the two can never diverge.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_profile_alias
"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import utils  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

OLD = 'breeze-turbo-r32'
NEW = 'whisper-turbo-zhtw-r3.2'
PROFILES = os.path.join(REPO, 'profiles')


class TheSymlink(unittest.TestCase):
    def test_git_stores_the_old_name_as_a_symlink_to_the_new_file(self):
        out = subprocess.run(['git', '-C', REPO, 'ls-files', '-s', '--', f'profiles/{OLD}.yaml',
                              f'profiles/{NEW}.yaml'], capture_output=True, text=True, check=True)
        modes = {line.split('\t')[1]: line.split()[0] for line in out.stdout.splitlines()}
        self.assertEqual(modes, {f'profiles/{OLD}.yaml': '120000', f'profiles/{NEW}.yaml': '100644'},
                         'a copy instead of a symlink would diverge')
        self.assertEqual(os.readlink(os.path.join(PROFILES, OLD + '.yaml')), NEW + '.yaml')

    def test_the_new_profile_keeps_the_existing_local_model_directory(self):
        # #42 decision 8: no user's files are moved, so the path keeps its old directory name
        with open(os.path.join(PROFILES, NEW + '.yaml'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('/.local/share/whisper-models/breeze-turbo-r32\n', text)


class ApplyProfile(unittest.TestCase):
    def overlaid(self, name):
        from unittest import mock
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        out = io.StringIO()
        # utils.PROFILES_DIR is relative to the service's working directory (the repo root)
        with contextlib.redirect_stdout(out), mock.patch.object(utils, 'PROFILES_DIR', PROFILES):
            cm.apply_profile(name)
        return cm.config, out.getvalue()

    def test_both_names_lay_the_same_overlay(self):
        base, _ = self.overlaid('')
        old, said_old = self.overlaid(OLD)
        new, said_new = self.overlaid(NEW)
        self.assertEqual(old, new)
        self.assertNotEqual(new, base, 'control: the profile changed something')
        self.assertIn(f"Profile '{OLD}' applied", said_old)
        self.assertIn(f"Profile '{NEW}' applied", said_new)
        self.assertTrue(new['model_options']['local']['model_path'].endswith('breeze-turbo-r32'))

    def test_a_missing_profile_still_says_so(self):
        # control for the reader: a name with no file is reported, not silently accepted
        _, said = self.overlaid('no-such-profile-42')
        self.assertIn('does not exist', said)


class WhisperProfileCommand(unittest.TestCase):
    """bin/whisper-profile run with a throwaway HOME (whose ~/git/whisper-writer is this checkout)
    and a fake systemctl: nothing outside the temp dir is touched."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(os.path.join(home, 'git'))
        os.symlink(REPO, os.path.join(home, 'git', 'whisper-writer'))
        fakebin = os.path.join(self.tmp.name, 'bin')
        os.makedirs(fakebin)
        self.systemctl_log = os.path.join(self.tmp.name, 'systemctl.log')
        with open(os.path.join(fakebin, 'systemctl'), 'w', encoding='utf-8') as f:
            f.write(f'#!/bin/sh\necho "$@" >> {self.systemctl_log}\n')
        os.chmod(os.path.join(fakebin, 'systemctl'), 0o755)
        self.env = {'HOME': home, 'PATH': fakebin + os.pathsep + '/usr/bin:/bin'}

    def run_cmd(self, *args):
        return subprocess.run([os.path.join(REPO, 'bin', 'whisper-profile'), *args], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def profile_file(self):
        with open(os.path.join(self.home, '.config', 'whisperwriter', 'profile'), encoding='utf-8') as f:
            return f.read().strip()

    def test_the_old_name_switches_like_the_new_one(self):
        for name in (OLD, NEW):
            with self.subTest(name=name):
                r = self.run_cmd(name)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.profile_file(), name)
        with open(self.systemctl_log, encoding='utf-8') as f:
            self.assertEqual(f.read().count('--user restart whisperwriter.service'), 2)

    def test_an_unknown_name_is_refused(self):
        r = self.run_cmd('no-such-profile-42')
        self.assertEqual(r.returncode, 1)
        self.assertIn('no such profile', r.stderr)

    def test_the_listing_names_both(self):
        r = self.run_cmd()
        self.assertEqual(r.returncode, 0, r.stderr)
        available = r.stdout.split('available:')[1].split()
        self.assertIn(OLD, available)
        self.assertIn(NEW, available)


class EvalsetScore(unittest.TestCase):
    def test_both_names_give_the_same_hotwords(self):
        from whisperwriter.evalset import score
        self.assertEqual(score.profile_hotwords(REPO, OLD), score.profile_hotwords(REPO, NEW))
        for name in (OLD, NEW):
            self.assertTrue(os.path.isfile(os.path.join(REPO, 'profiles', f'{name}.yaml')), name)


if __name__ == '__main__':
    unittest.main()
