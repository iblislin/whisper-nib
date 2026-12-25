# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#43: the maintainer's research profiles left the repository. profiles/ ships one neutral example,
and the user's own profiles live in app_paths.user_profiles_dir() -- WHISPERWRITER_PROFILES_DIR,
else ${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles on Linux (resolution on both platforms:
tests/test_app_paths.py) -- searched BEFORE profiles/ by ConfigManager.apply_profile
(tests/rewrite_specs/test_utils_spec.py, section 7), bin/whisper-profile and the eval-set scorer.
The launcher needs to export nothing for the service to find it.

The commands run with a throwaway HOME (a ~/git/whisper-writer link to this checkout stays, so
a launcher that still looked there would be caught by its path in the output), a fake
systemctl and a fake venv python: nothing outside the temp dir is touched.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_profile_dirs
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import config_models  # noqa: E402

EXAMPLE = 'whisper-turbo-zhtw-r3.2'


class TheShippedExample(unittest.TestCase):
    def test_the_repository_ships_only_the_example(self):
        self.assertEqual(sorted(os.listdir(os.path.join(REPO, 'profiles'))), [EXAMPLE + '.yaml'])

    def test_the_example_names_no_home_directory_and_no_absolute_path(self):
        path = os.path.join(REPO, 'profiles', EXAMPLE + '.yaml')
        with open(path, encoding='utf-8') as f:
            text = f.read()
        self.assertNotIn('/home/', text)
        model_path = yaml.safe_load(text)['model_options']['whispercpp']['model_path']
        self.assertTrue(model_path)                          # control: the key was read
        self.assertFalse(os.path.isabs(model_path), model_path)
        self.assertFalse(model_path.startswith('~'), model_path)
        self.assertIn('WHISPERWRITER_PROFILES_DIR', text)    # the comment says where yours go

    def test_the_example_is_a_valid_overlay(self):
        with open(os.path.join(REPO, 'profiles', EXAMPLE + '.yaml'), encoding='utf-8') as f:
            self.assertEqual(config_models.problems(yaml.safe_load(f)), [])


class Shell(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = self.home = os.path.join(self.tmp.name, 'home')
        os.makedirs(os.path.join(home, 'git'))
        os.symlink(REPO, os.path.join(home, 'git', 'whisper-writer'))
        fakebin = os.path.join(self.tmp.name, 'bin')
        os.makedirs(fakebin)
        self.systemctl_log = os.path.join(self.tmp.name, 'systemctl.log')
        self.executable(os.path.join(fakebin, 'systemctl'),
                        f'#!/bin/sh\necho "$@" >> {self.systemctl_log}\n')
        self.env = {'HOME': home, 'PATH': fakebin + os.pathsep + '/usr/bin:/bin'}

    @staticmethod
    def executable(path, text):
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(path, 0o755)

    def folder(self, *parts, names=()):
        path = os.path.join(self.tmp.name, *parts)
        os.makedirs(path, exist_ok=True)
        for name in names:
            with open(os.path.join(path, name + '.yaml'), 'w', encoding='utf-8') as f:
                f.write('model_options:\n  local:\n    model_path: /m/' + name + '\n')
        return path


class WhisperProfileCommand(Shell):
    def run_cmd(self, *args, **env):
        return subprocess.run([os.path.join(REPO, 'bin', 'whisper-profile'), *args],
                              env={**self.env, **env}, capture_output=True, text=True, timeout=30)

    def available(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split('available:')[1].splitlines()[0].split()

    def selected(self):
        with open(os.path.join(self.home, '.config', 'whisperwriter', 'profile'), encoding='utf-8') as f:
            return f.read().strip()

    def test_the_listing_names_the_external_and_the_repository_profiles(self):
        ext = self.folder('ext', names=('mine-a', 'mine-b'))
        names = self.available(self.run_cmd(WHISPERWRITER_PROFILES_DIR=ext))
        self.assertEqual(names, ['none', 'mine-a', 'mine-b', EXAMPLE])

    def test_a_name_in_both_folders_is_listed_once(self):
        ext = self.folder('ext', names=(EXAMPLE, 'mine'))
        names = self.available(self.run_cmd(WHISPERWRITER_PROFILES_DIR=ext))
        self.assertEqual(names.count(EXAMPLE), 1, names)
        self.assertIn('mine', names)

    def test_without_the_variable_only_the_repository_is_listed(self):
        self.assertEqual(self.available(self.run_cmd()), ['none', EXAMPLE])   # no default folder

    def test_the_default_folder_is_used_when_the_variable_is_unset(self):
        os.makedirs(os.path.join(self.home, '.config', 'whisperwriter', 'profiles'))
        with open(os.path.join(self.home, '.config', 'whisperwriter', 'profiles', 'mine.yaml'),
                  'w', encoding='utf-8') as f:
            f.write('{}\n')
        self.assertIn('mine', self.available(self.run_cmd()))

    def test_xdg_config_home_moves_the_default_folder(self):
        xdg = self.folder('xdg', 'whisperwriter', 'profiles', names=('mine-xdg',))
        names = self.available(self.run_cmd(XDG_CONFIG_HOME=os.path.dirname(os.path.dirname(xdg))))
        self.assertIn('mine-xdg', names)

    def test_the_variable_wins_over_the_default_folder(self):
        self.folder('xdg', 'whisperwriter', 'profiles', names=('in-default',))
        ext = self.folder('ext', names=('in-variable',))
        names = self.available(self.run_cmd(XDG_CONFIG_HOME=os.path.join(self.tmp.name, 'xdg'),
                                            WHISPERWRITER_PROFILES_DIR=ext))
        self.assertIn('in-variable', names)
        self.assertNotIn('in-default', names)

    def test_a_missing_external_folder_falls_back_to_the_repository(self):
        r = self.run_cmd(WHISPERWRITER_PROFILES_DIR=os.path.join(self.tmp.name, 'nope'))
        self.assertEqual(self.available(r), ['none', EXAMPLE])

    def test_an_external_profile_can_be_selected(self):
        ext = self.folder('ext', names=('mine',))
        r = self.run_cmd('mine', WHISPERWRITER_PROFILES_DIR=ext)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.selected(), 'mine')
        with open(self.systemctl_log, encoding='utf-8') as f:
            self.assertIn('--user restart whispernib.service', f.read())

    def test_the_repository_example_can_still_be_selected(self):
        ext = self.folder('ext', names=('mine',))
        r = self.run_cmd(EXAMPLE, WHISPERWRITER_PROFILES_DIR=ext)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.selected(), EXAMPLE)

    def test_an_unknown_name_is_refused_and_both_folders_are_named(self):
        ext = self.folder('ext')
        r = self.run_cmd('no-such-profile-43', WHISPERWRITER_PROFILES_DIR=ext)
        self.assertEqual(r.returncode, 1)
        self.assertIn('no such profile', r.stderr)
        self.assertIn(ext, r.stderr)
        # The script finds its checkout from its own path, not from a fixed clone folder.
        self.assertIn(os.path.join(os.path.realpath(REPO), 'profiles'), r.stderr)
        self.assertFalse(os.path.exists(self.systemctl_log))     # nothing restarted


class LauncherExportsNothing(Shell):
    """bin/whisperwriter execs $HOME/venv/whisper-nib-314/bin/python (#35); a fake one prints the
    variable (and answers the launcher's isolated site-packages question with a path inside the
    venv). The default folder comes from app_paths, so the launcher leaves the variable alone."""

    def setUp(self):
        super().setUp()
        venv = os.path.join(self.home, 'venv', 'whisper-nib-314')
        venv_bin = os.path.join(venv, 'bin')
        os.makedirs(venv_bin)
        self.executable(os.path.join(venv_bin, 'python'),
                        '#!/bin/sh\n'
                        f'if [ "$1" = -I ] && [ "$2" = -c ]; then echo "{venv}/lib/python3.99/site-packages"; exit 0; fi\n'
                        'printf "dir=[%s]\\n" "${WHISPERWRITER_PROFILES_DIR-UNSET}"\n')

    def launch(self, **env):
        r = subprocess.run([os.path.join(REPO, 'bin', 'whisperwriter')], env={**self.env, **env},
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_nothing_is_exported_even_when_the_default_folder_exists(self):
        os.makedirs(os.path.join(self.home, '.config', 'whisperwriter', 'profiles'))
        self.assertEqual(self.launch(), 'dir=[UNSET]')

    def test_an_explicit_variable_passes_through(self):
        self.assertEqual(self.launch(WHISPERWRITER_PROFILES_DIR='/elsewhere'), 'dir=[/elsewhere]')


class ConfigManagerFindsTheDefaultFolder(Shell):
    """End to end on Linux: with only XDG_CONFIG_HOME set, a profile in its whisperwriter/profiles
    folder is applied (no launcher, no variable)."""

    def test_a_profile_in_the_xdg_folder_is_applied(self):
        xdg = os.path.join(self.tmp.name, 'xdg')
        self.folder('xdg', 'whisperwriter', 'profiles', names=('mine',))
        code = ('import sys; sys.path.insert(0, "src"); '
                'from whisperwriter import utils; print(utils.profile_path("mine"))')
        env = {**self.env, 'XDG_CONFIG_HOME': xdg}
        r = subprocess.run([sys.executable, '-c', code], cwd=REPO, env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), os.path.join(xdg, 'whisperwriter', 'profiles', 'mine.yaml'))


if __name__ == '__main__':
    unittest.main()
