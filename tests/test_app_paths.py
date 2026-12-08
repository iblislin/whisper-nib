# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Config and install-path resolution for the development layout and the frozen Windows build.

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_app_paths

Nothing here touches the real src/config.yaml or %APPDATA%: every path is a temp dir or is
passed explicitly (frozen=, executable=, environ=).
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


class Resolution(unittest.TestCase):
    def test_development_config_is_the_relative_src_config_yaml(self):
        self.assertEqual(app_paths.user_config_path(frozen=False), os.path.join('src', 'config.yaml'))

    def test_frozen_config_is_under_appdata(self):
        env = {'APPDATA': r'C:\Users\u\AppData\Roaming'}
        self.assertEqual(app_paths.user_config_path(frozen=True, environ=env),
                         os.path.join(env['APPDATA'], 'WhisperWriter', 'config.yaml'))

    def test_frozen_config_without_appdata_falls_back_to_home_config(self):
        path = app_paths.user_config_path(frozen=True, environ={})
        self.assertTrue(path.endswith(os.path.join('.config', 'WhisperWriter', 'config.yaml')), path)

    def test_install_dir_is_the_executables_dir_when_frozen_and_the_repo_otherwise(self):
        exe = os.path.join(os.sep, 'opt', 'ww', 'WhisperWriter.exe')
        self.assertEqual(app_paths.install_dir(frozen=True, executable=exe), os.path.dirname(exe))
        self.assertEqual(app_paths.install_dir(frozen=False), REPO)

    def test_bundle_dir_is_meipass_when_frozen(self):
        self.assertEqual(app_paths.bundle_dir(frozen=True, meipass='/x/_internal'), '/x/_internal')
        self.assertEqual(app_paths.bundle_dir(frozen=False), REPO)

    def test_relative_paths_resolve_against_the_install_dir(self):
        exe = os.path.join(os.sep, 'opt', 'ww', 'WhisperWriter.exe')
        got = app_paths.resolve_install_path('whisper.cpp/whisper-server.exe', frozen=True, executable=exe)
        self.assertEqual(got, os.path.normpath(os.path.join(os.sep, 'opt', 'ww', 'whisper.cpp', 'whisper-server.exe')))

    def test_absolute_and_empty_paths_are_unchanged(self):
        self.assertEqual(app_paths.resolve_install_path('/m/q8.bin', frozen=True, executable='/x/a.exe'), '/m/q8.bin')
        self.assertIsNone(app_paths.resolve_install_path(None))
        self.assertEqual(app_paths.resolve_install_path(''), '')

    def test_environment_variables_and_home_are_expanded(self):
        with mock.patch.dict(os.environ, {'WW_TEST_MODELS': '/srv/models'}):
            self.assertEqual(app_paths.resolve_install_path('$WW_TEST_MODELS/q8.bin'), '/srv/models/q8.bin')
        self.assertEqual(app_paths.resolve_install_path('~/q8.bin'), os.path.expanduser('~/q8.bin'))


class UserProfilesDir(unittest.TestCase):
    """#43: the folder of the user's own profiles, searched before the repository's profiles/."""

    def test_windows_uses_appdata_next_to_the_config(self):
        env = {'APPDATA': r'C:\Users\u\AppData\Roaming'}
        self.assertEqual(app_paths.user_profiles_dir(environ=env, platform='win32'),
                         os.path.join(env['APPDATA'], 'WhisperWriter', 'profiles'))
        # the same folder as the frozen build's config.yaml
        self.assertEqual(os.path.dirname(app_paths.user_profiles_dir(environ=env, platform='win32')),
                         os.path.dirname(app_paths.user_config_path(frozen=True, environ=env)))

    def test_windows_ignores_xdg(self):
        env = {'APPDATA': r'C:\R', 'XDG_CONFIG_HOME': '/x'}
        self.assertEqual(app_paths.user_profiles_dir(environ=env, platform='win32'),
                         os.path.join(r'C:\R', 'WhisperWriter', 'profiles'))

    def test_linux_uses_xdg_config_home(self):
        self.assertEqual(app_paths.user_profiles_dir(environ={'XDG_CONFIG_HOME': '/x/cfg'}, platform='linux'),
                         os.path.join('/x/cfg', 'whisperwriter', 'profiles'))

    def test_linux_without_xdg_uses_dot_config_next_to_the_profile_selection_file(self):
        with mock.patch.dict(os.environ, {'HOME': '/h'}):
            self.assertEqual(app_paths.user_profiles_dir(environ={}, platform='linux'),
                             os.path.join('/h', '.config', 'whisperwriter', 'profiles'))
            self.assertEqual(app_paths.user_profiles_dir(environ={'XDG_CONFIG_HOME': ''}, platform='linux'),
                             os.path.join('/h', '.config', 'whisperwriter', 'profiles'))

    def test_the_variable_overrides_on_every_platform(self):
        for platform in ('win32', 'linux', 'darwin'):
            with self.subTest(platform=platform):
                env = {'WHISPERWRITER_PROFILES_DIR': ' /mine ', 'APPDATA': r'C:\R',
                       'XDG_CONFIG_HOME': '/x'}
                self.assertEqual(app_paths.user_profiles_dir(environ=env, platform=platform), '/mine')

    def test_a_blank_variable_counts_as_unset(self):
        env = {'WHISPERWRITER_PROFILES_DIR': '  ', 'XDG_CONFIG_HOME': '/x'}
        self.assertEqual(app_paths.user_profiles_dir(environ=env, platform='linux'),
                         os.path.join('/x', 'whisperwriter', 'profiles'))

    def test_nothing_is_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = app_paths.user_profiles_dir(environ={'XDG_CONFIG_HOME': tmp}, platform='linux')
            self.assertFalse(os.path.exists(path))
            self.assertEqual(os.listdir(tmp), [])


class Seeding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.default = os.path.join(self.tmp.name, 'default-config.yaml')
        with open(self.default, 'w', encoding='utf-8') as f:
            f.write('misc:\n  save_recordings: 500\n')

    def test_seeds_a_missing_config_creating_its_directory(self):
        target = os.path.join(self.tmp.name, 'Roaming', 'WhisperWriter', 'config.yaml')
        self.assertTrue(app_paths.seed_user_config(target, self.default))
        with open(target, encoding='utf-8') as f:
            self.assertIn('save_recordings: 500', f.read())

    def test_never_overwrites_an_existing_config(self):
        target = os.path.join(self.tmp.name, 'config.yaml')
        with open(target, 'w', encoding='utf-8') as f:
            f.write('mine\n')
        self.assertFalse(app_paths.seed_user_config(target, self.default))
        with open(target, encoding='utf-8') as f:
            self.assertEqual(f.read(), 'mine\n')

    def test_development_run_prepares_nothing(self):
        self.assertIsNone(app_paths.prepare_frozen_environment())


class ConfigManagerUsesTheResolvedPath(unittest.TestCase):
    """ConfigManager reads, writes and checks existence at app_paths.user_config_path()."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'config.yaml')
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('misc:\n  save_recordings: 7\n')
        p = mock.patch.object(app_paths, 'user_config_path', return_value=self.path)
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(ConfigManager, '_instance', None)
        q.start()
        self.addCleanup(q.stop)

    def test_load_exists_and_save(self):
        ConfigManager.initialize()
        self.assertTrue(ConfigManager.config_file_exists())
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 7)
        ConfigManager.set_config_value(9, 'misc', 'save_recordings')
        ConfigManager.save_config()
        with open(self.path, encoding='utf-8') as f:
            self.assertIn('save_recordings: 9', f.read())

    def test_missing_file_means_no_config(self):
        os.remove(self.path)
        ConfigManager.initialize()
        self.assertFalse(ConfigManager.config_file_exists())
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 0, 'schema default')

    def test_schema_has_the_correction_popup_hotkey_default(self):
        ConfigManager.initialize()
        self.assertEqual(ConfigManager.get_config_value('correction_popup', 'hotkey'), 'win+q')


if __name__ == '__main__':
    unittest.main()
