# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Config and install-path resolution for the development layout and the frozen Windows build.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_app_paths

Nothing here touches the real src/config.yaml or %APPDATA%: every path is a temp dir or is
passed explicitly (frozen=, executable=, environ=).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import shutil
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
        # a machine that never had the old app (#44 step 3): the new folder name
        env = {'APPDATA': r'C:\Users\u\AppData\Roaming'}
        self.assertEqual(app_paths.user_config_path(frozen=True, environ=env),
                         os.path.join(env['APPDATA'], 'WhisperNib', 'config.yaml'))

    def test_frozen_config_of_an_upgraded_machine_stays_in_the_old_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'WhisperWriter'))
            open(os.path.join(tmp, 'WhisperWriter', 'config.yaml'), 'w').close()
            self.assertEqual(app_paths.user_config_path(frozen=True, environ={'APPDATA': tmp}),
                             os.path.join(tmp, 'WhisperWriter', 'config.yaml'))
            self.assertFalse(os.path.exists(os.path.join(tmp, 'WhisperNib')))

    def test_frozen_config_without_appdata_falls_back_to_home_config(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {'HOME': home}):
            path = app_paths.user_config_path(frozen=True, environ={})
        self.assertTrue(path.endswith(os.path.join('.config', 'WhisperNib', 'config.yaml')), path)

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
                         os.path.join(env['APPDATA'], 'WhisperNib', 'profiles'))
        # the same folder as the frozen build's config.yaml
        self.assertEqual(os.path.dirname(app_paths.user_profiles_dir(environ=env, platform='win32')),
                         os.path.dirname(app_paths.user_config_path(frozen=True, environ=env)))

    def test_windows_ignores_xdg(self):
        env = {'APPDATA': r'C:\R', 'XDG_CONFIG_HOME': '/x'}
        self.assertEqual(app_paths.user_profiles_dir(environ=env, platform='win32'),
                         os.path.join(r'C:\R', 'WhisperNib', 'profiles'))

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


class FolderRule(unittest.TestCase):
    """#44 Q4: the legacy folder when it exists with content, else the new name; decided in one
    place, looking at the disk and never changing it. Step 3 set the new name to WhisperNib; the
    patch below pins it so these cases do not depend on the shipped constant."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name
        self.old = os.path.join(self.base, 'WhisperWriter')
        self.new = os.path.join(self.base, 'WhisperNib')
        patch = mock.patch.object(app_paths, 'NEW_APP_DIR_NAME', 'WhisperNib')
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, *parts, folder=None):
        path = os.path.join(folder or self.old, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('x')

    def candidates(self):
        return app_paths.app_dir_candidates(self.base, app_paths.USER_DATA_MARKERS)

    def test_the_shipped_names(self):
        self.assertEqual(vars(app_paths)['NEW_APP_DIR_NAME'], 'WhisperNib')
        self.assertEqual(app_paths.LEGACY_APP_DIR_NAME, 'WhisperWriter')

    def test_with_equal_names_there_is_one_candidate(self):
        with mock.patch.object(app_paths, 'NEW_APP_DIR_NAME', app_paths.LEGACY_APP_DIR_NAME):
            env = {'APPDATA': self.base}
            self.assertEqual(app_paths.user_data_dir(env), self.old)
            self.assertEqual(app_paths.user_data_dir_candidates(env), [self.old])
            self.assertEqual(app_paths.local_data_dir_candidates(self.base), [self.old])
        self.assertEqual(app_paths.NEW_APP_DIR_NAME, 'WhisperNib', 'the patch of this class is back')
        self.assertEqual(app_paths.LEGACY_APP_DIR_NAME, 'WhisperWriter')

    def test_neither_folder_means_the_new_name_with_the_legacy_one_as_the_other_candidate(self):
        self.assertEqual(self.candidates(), [self.new, self.old])

    def test_the_legacy_folder_with_a_config_is_used(self):
        self.put('config.yaml')
        self.assertEqual(self.candidates(), [self.old, self.new])

    def test_a_legacy_folder_with_only_recordings_or_only_logs_is_used(self):
        self.put('recordings', 'a.wav')
        self.assertEqual(self.candidates()[0], self.old)
        for name in os.listdir(self.old):
            shutil.rmtree(os.path.join(self.old, name))
        self.assertEqual(self.candidates()[0], self.new, 'emptied again')
        self.put('logs', 'whisper-server.log')
        self.assertEqual(self.candidates()[0], self.old)

    def test_an_empty_or_unrelated_legacy_folder_is_not_content(self):
        os.makedirs(self.old)
        self.assertEqual(self.candidates()[0], self.new)
        self.put('notes.txt')
        self.assertEqual(self.candidates()[0], self.new, 'a file that is not one of the markers')

    def test_both_with_content_means_the_legacy_one_and_both_are_listed(self):
        self.put('config.yaml')
        self.put('config.yaml', folder=self.new)
        self.assertEqual(self.candidates(), [self.old, self.new])

    def test_only_the_new_folder_with_content_means_the_new_one(self):
        self.put('config.yaml', folder=self.new)
        self.assertEqual(self.candidates()[0], self.new)

    def test_asking_again_gives_the_same_answer_and_touches_nothing(self):
        self.put('config.yaml')
        before = sorted(os.walk(self.base))
        refused = AssertionError('the folder rule must only look')
        with mock.patch('os.makedirs', side_effect=refused), mock.patch('os.mkdir', side_effect=refused), \
                mock.patch('os.remove', side_effect=refused), mock.patch('os.rename', side_effect=refused), \
                mock.patch('os.replace', side_effect=refused), mock.patch('shutil.move', side_effect=refused), \
                mock.patch('shutil.copyfile', side_effect=refused), \
                mock.patch('builtins.open', side_effect=refused):
            answers = {tuple(self.candidates()) for _ in range(3)}
            answers.add(tuple(app_paths.user_data_dir_candidates({'APPDATA': self.base})))
            self.assertEqual(app_paths.local_data_dir_candidates(self.base), [self.new, self.old],
                             'no models/updates here, so this side is decided differently')
            # control: the spies do catch a write, so the silence above means something
            with self.assertRaises(AssertionError):
                os.makedirs(os.path.join(self.base, 'probe'))
            with self.assertRaises(AssertionError):
                open(os.path.join(self.base, 'probe'), 'w')
        self.assertEqual(answers, {(self.old, self.new)})
        self.assertEqual(sorted(os.walk(self.base)), before)

    def test_the_appdata_and_the_local_side_are_decided_separately(self):
        self.put('config.yaml')                              # content only on the %APPDATA% side
        local = os.path.join(self.base, 'local')
        os.makedirs(local)
        self.assertEqual(app_paths.user_data_dir({'APPDATA': self.base}), self.old)
        self.assertEqual(app_paths.local_data_dir_candidates(local)[0], os.path.join(local, 'WhisperNib'))
        self.put('models', 'm.bin', folder=os.path.join(local, 'WhisperWriter'))
        self.assertEqual(app_paths.local_data_dir_candidates(local)[0], os.path.join(local, 'WhisperWriter'))
        self.assertEqual(app_paths.user_data_dir({'APPDATA': local}), os.path.join(local, 'WhisperNib'),
                         'models are not what makes an %APPDATA% folder worth keeping')

    def test_everything_per_user_follows_user_data_dir(self):
        self.put('config.yaml')
        env = {'APPDATA': self.base}
        self.assertEqual(app_paths.user_config_path(frozen=True, environ=env),
                         os.path.join(self.old, 'config.yaml'))
        self.assertEqual(app_paths.default_log_dir(env), os.path.join(self.old, 'logs'))
        self.assertEqual(app_paths.default_recordings_dir(env, frozen=True), os.path.join(self.old, 'recordings'))
        self.assertEqual(app_paths.load_times_path(env), os.path.join(self.old, 'load-times.json'))
        self.assertEqual(app_paths.user_profiles_dir(env, platform='win32'), os.path.join(self.old, 'profiles'))

    def test_the_single_instance_names_do_not_follow_the_folder_rule(self):
        """A15 (#44, Q10): the lock, the socket and the mutex / pipe name are how a new program
        finds a running old one, so they never move, whichever folder the rule picked."""
        from whisperwriter import correction_ipc
        uid, home, tag = 1000, '/home/u', correction_ipc.host_tag('machine-1')
        want_base = f'/home/u/.config/WhisperWriter/whisperwriter-{uid}-{tag}'
        env = {'APPDATA': self.base}
        for with_legacy_content in (False, True):
            with self.subTest(legacy_folder_has_content=with_legacy_content):
                if with_legacy_content:
                    self.put('config.yaml')
                chosen = app_paths.user_data_dir(env)
                self.assertEqual(chosen, self.old if with_legacy_content else self.new,
                                 'control: the rule does choose differently in the two cases')
                self.assertEqual(correction_ipc.posix_paths(uid, home, 'machine-1'),
                                 (want_base + '.sock', want_base + '.lock'))
        self.assertEqual(correction_ipc.APP_DIR, os.path.join('.config', 'WhisperWriter'))
        with mock.patch.object(correction_ipc, 'windows_user', return_value='DOM\\u'):
            self.assertEqual(correction_ipc.ipc_name({}, 'win32'), 'whisperwriter-DOM_u')

    def test_the_marker_names_are_the_folders_the_app_really_uses(self):
        self.assertEqual(app_paths.USER_DATA_MARKERS, ('config.yaml', 'recordings', 'logs'))
        self.assertIn(app_paths.RECORDINGS_DIR_NAME, app_paths.USER_DATA_MARKERS)
        self.assertIn(app_paths.LOG_DIR_NAME, app_paths.USER_DATA_MARKERS)
        self.assertIn(app_paths.CONFIG_FILE, app_paths.USER_DATA_MARKERS)


if __name__ == '__main__':
    unittest.main()
