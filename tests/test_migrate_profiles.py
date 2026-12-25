# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 answer 9: tools/migrate_profiles.py moves the profiles' model-scoped values into the
configuration's `model_overrides` and leaves each profile only what picks its model. It writes
only when the effective configuration of every profile (and of none) is identical before and
after. Run on temp COPIES of tests/fixtures/profiles_before_migration (the shapes of the
pre-#13 profiles; the real ones left the repository in #43) and a synthetic configuration: never
the user's src/config.yaml, never a profiles folder in use.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_migrate_profiles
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

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import config_models  # noqa: E402
import migrate_profiles  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'


class Migration(unittest.TestCase):
    def setUp(self):
        saved = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', saved)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.profiles = os.path.join(self.tmp, 'profiles')
        shutil.copytree(os.path.join(REPO, 'tests', 'fixtures', 'profiles_before_migration'),
                        self.profiles, symlinks=True)
        self.config = os.path.join(self.tmp, 'config.yaml')
        shutil.copyfile(os.path.join(REPO, 'config.zh-TW.yaml'), self.config)
        self.out_config = os.path.join(self.tmp, 'out', 'config.yaml')
        self.out_profiles = os.path.join(self.tmp, 'out', 'profiles')
        os.makedirs(os.path.dirname(self.out_config))

    def migrate(self):
        return migrate_profiles.migrate(self.config, self.profiles, self.out_config,
                                        self.out_profiles)

    def test_every_effective_configuration_is_identical(self):
        report, equal = self.migrate()
        self.assertTrue(equal, '\n'.join(report))
        lines = [line.strip() for line in report]
        self.assertIn('(no profile): identical', lines)
        self.assertGreaterEqual(sum(line.endswith(': identical') for line in lines), 7)

    def test_the_profiles_keep_only_the_model_path(self):
        self.migrate()
        for name in ('breeze', 'breeze-turbo-r3', 'whisper-turbo-zhtw-r3.2'):
            with open(os.path.join(self.out_profiles, name + '.yaml'), encoding='utf-8') as f:
                data = yaml.safe_load(f)
            self.assertEqual(list(data['model_options']), ['local'], name)
            self.assertEqual(list(data['model_options']['local']), ['model_path'], name)

    def test_the_measurement_comments_are_kept(self):
        self.migrate()
        with open(os.path.join(self.out_profiles, 'breeze-turbo-r3.yaml'), encoding='utf-8') as f:
            self.assertIn('initial_prompt is OFF, measured', f.read())

    def test_the_symlink_stays_a_symlink(self):
        self.migrate()
        self.assertTrue(os.path.islink(os.path.join(self.out_profiles, 'breeze-turbo-r32.yaml')))

    def test_the_values_are_overrides_and_r32s_is_accepted(self):
        self.migrate()
        with open(self.out_config, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        overrides = saved['model_overrides']
        self.assertIsNone(overrides[R32]['model_options']['common']['initial_prompt'])
        self.assertIsNone(overrides['breeze-turbo-r3']['model_options']['common']['initial_prompt'])
        self.assertEqual(overrides['breeze-asr-25-ct2']['model_options']['common']['hotwords'],
                         ['Avro', 'Schema Registry', 'Claude'])
        self.assertEqual(saved['model_reviews'][R32]['accepted'],
                         {'model_options.common.initial_prompt': None})
        self.assertEqual(saved['schema_version'], config_models.SCHEMA_VERSION)

    def test_control_a_change_is_detected_and_refused(self):
        # the base configuration itself runs r3.2: its override would now change the
        # no-profile configuration, so the comparison must catch it
        with open(self.config, encoding='utf-8') as f:
            data = yaml.safe_load(f)
        data['model_options']['local']['model_path'] = '/m/breeze-turbo-r32'
        data['model_options']['common']['initial_prompt'] = '會議紀錄。'      # the profile has none
        with open(self.config, 'w', encoding='utf-8') as f:
            yaml.safe_dump(data, f, allow_unicode=True)
        report, equal = self.migrate()
        self.assertFalse(equal)
        self.assertIn('(no profile): DIFFERENT', [line.strip() for line in report])

    def test_the_command_is_a_dry_run_by_default(self):
        before = open(self.config, 'rb').read()
        profile = open(os.path.join(self.profiles, 'breeze.yaml'), 'rb').read()
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = migrate_profiles.main(['--config', self.config, '--profiles', self.profiles])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn('Dry run', out.getvalue())
        self.assertEqual(open(self.config, 'rb').read(), before)
        self.assertEqual(open(os.path.join(self.profiles, 'breeze.yaml'), 'rb').read(), profile)


class Writing(Migration):
    """--write keeps a backup of every file it replaces, and never skips one because an
    older backup exists (review finding 7)."""

    def write(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = migrate_profiles.main(['--config', self.config, '--profiles', self.profiles,
                                          '--write'])
        self.assertEqual(code, 0, out.getvalue())

    def backups(self, path):
        folder, name = os.path.split(path)
        return sorted(n for n in os.listdir(folder)
                      if n.startswith(name + '.before-profile-migration') and n.endswith('.bak'))

    def test_the_config_and_every_rewritten_profile_are_backed_up(self):
        original = open(self.config, 'rb').read()
        profile = os.path.join(self.profiles, 'breeze.yaml')
        before = open(profile, 'rb').read()
        self.write()
        self.assertEqual(len(self.backups(self.config)), 1)
        self.assertEqual(open(os.path.join(self.tmp, self.backups(self.config)[0]), 'rb').read(),
                         original)
        self.assertEqual(len(self.backups(profile)), 1)
        self.assertEqual(open(os.path.join(self.profiles, self.backups(profile)[0]), 'rb').read(),
                         before)
        # a profile with nothing to move is not rewritten, so not backed up
        self.assertEqual(self.backups(os.path.join(self.profiles, 'breeze-turbo.yaml')), [])

    def test_an_existing_backup_is_kept_and_a_new_one_is_written(self):
        old = self.config + '.before-profile-migration.bak'
        with open(old, 'w', encoding='utf-8') as f:
            f.write('an older backup\n')
        original = open(self.config, 'rb').read()
        self.write()
        self.assertEqual(open(old, encoding='utf-8').read(), 'an older backup\n')
        found = self.backups(self.config)
        self.assertEqual(len(found), 2)
        newer = [n for n in found if os.path.join(self.tmp, n) != old]
        self.assertEqual(open(os.path.join(self.tmp, newer[0]), 'rb').read(), original)


if __name__ == '__main__':
    unittest.main()
