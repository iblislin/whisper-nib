# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #68: a setting that still holds an OLD DEFAULT follows the new default.

Two halves:

- behaviour (utils.ConfigManager over temp files, never the user's real config): an old default
  in the file loads as the current default and is written by the first save, with the old file
  kept as a `.bak`; any other value is untouched; the per-model layer follows the same rule; the
  load log and the Diagnostics page say what moved;
- the guard: every default that changed since a committed snapshot of an earlier release
  (tests/fixtures/defaults-*.json, written by tools/snapshot_defaults.py) must have its old value
  listed in config_defaults.HISTORICAL_DEFAULTS.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_default_migration
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import glob
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_defaults  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import diagnostics  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

FIXTURES = os.path.join(REPO, 'tests', 'fixtures')
MAX_DURATION = ('recording_options', 'max_duration')
R32 = 'whisper-turbo-zhtw-r3.2'
TEMPERATURE = ('model_options', 'common', 'temperature')


def read_bytes(path):
    with open(path, 'rb') as handle:
        return handle.read()


class Case(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.tmp = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)

    def path(self, name='config.yaml'):
        return os.path.join(self.tmp, name)

    def write(self, data):
        with open(self.path(), 'w', encoding='utf-8') as f:
            yaml.safe_dump(data, f, allow_unicode=True)
        return self.path()

    def load(self, path):
        """A ConfigManager made the way the app makes it, reading `path`; saving writes there.
        Returns (manager, what the load printed)."""
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        patcher = mock.patch('whisperwriter.app_paths.user_config_path', return_value=path)
        patcher.start()
        self.addCleanup(patcher.stop)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cm.load_user_config(path)
        return cm, out.getvalue()

    def saved(self):
        with open(self.path(), encoding='utf-8') as f:
            return yaml.safe_load(f)

    def max_duration_file(self, value):
        return self.write({'schema_version': config_models.SCHEMA_VERSION,
                           'recording_options': {'max_duration': value}})


class AnOldDefaultFollowsTheNewOne(Case):
    def test_the_current_default_is_300_seconds_and_120_seconds_is_the_registered_old_one(self):
        self.assertEqual(config_models.lookup(config_models.Config().model_dump(), MAX_DURATION),
                         300000)
        self.assertEqual(config_defaults.HISTORICAL_DEFAULTS['recording_options.max_duration'],
                         (120000,))

    def test_120000_in_the_file_loads_as_300000(self):
        cm, _ = self.load(self.max_duration_file(120000))
        self.assertEqual(cm.get_config_value(*MAX_DURATION), 300000)

    def test_loading_writes_nothing(self):
        path = self.max_duration_file(120000)
        before = read_bytes(path)
        self.load(path)
        self.assertEqual(read_bytes(path), before)
        self.assertEqual(os.listdir(self.tmp), ['config.yaml'])

    def test_the_first_save_writes_300000_and_keeps_the_old_file_as_a_bak(self):
        path = self.max_duration_file(120000)
        original = read_bytes(path)
        cm, _ = self.load(path)
        cm.save_config()
        self.assertEqual(self.saved()['recording_options']['max_duration'], 300000)
        backup = self.path(f'config.yaml.v{config_models.SCHEMA_VERSION}.bak')
        self.assertEqual(read_bytes(backup), original)

    def test_a_later_save_does_not_replace_the_backup(self):
        path = self.max_duration_file(120000)
        original = read_bytes(path)
        cm, _ = self.load(path)
        cm.save_config()
        cm.save_config()
        backup = self.path(f'config.yaml.v{config_models.SCHEMA_VERSION}.bak')
        self.assertEqual(read_bytes(backup), original)

    def test_an_older_bak_of_the_same_version_stays_and_the_file_is_kept_beside_it(self):
        plain = f'config.yaml.v{config_models.SCHEMA_VERSION}.bak'
        with open(self.path(plain), 'wb') as handle:
            handle.write(b'the oldest copy\n')
        path = self.max_duration_file(120000)
        original = read_bytes(path)
        cm, _ = self.load(path)
        cm.save_config()
        self.assertEqual(read_bytes(self.path(plain)), b'the oldest copy\n')
        new = [n for n in os.listdir(self.tmp) if n.endswith('.bak') and n != plain]
        self.assertEqual(len(new), 1)
        self.assertRegex(new[0], re.escape(plain[:-4]) + r'\.\d{4}-\d\d-\d\d\.bak$')
        self.assertEqual(read_bytes(self.path(new[0])), original)

    def test_the_saved_file_loads_again_without_a_migration(self):
        cm, _ = self.load(self.max_duration_file(120000))
        cm.save_config()
        again, log = self.load(self.path())
        self.assertEqual(again.default_migrations, [])
        self.assertNotIn('old default', log)

    def test_90000_stays_90000_and_nothing_is_backed_up(self):
        cm, log = self.load(self.max_duration_file(90000))
        self.assertEqual(cm.get_config_value(*MAX_DURATION), 90000)
        self.assertEqual(cm.default_migrations, [])
        cm.save_config()
        self.assertEqual(self.saved()['recording_options']['max_duration'], 90000)
        self.assertEqual(os.listdir(self.tmp), ['config.yaml'])
        self.assertNotIn('old default', log)

    def test_the_current_default_and_unlimited_are_left_alone(self):
        for value in (300000, 0):
            with self.subTest(value=value):
                cm, _ = self.load(self.max_duration_file(value))
                self.assertEqual(cm.get_config_value(*MAX_DURATION), value)
                self.assertEqual(cm.default_migrations, [])

    def test_a_file_without_the_setting_gets_the_default_and_no_migration(self):
        cm, _ = self.load(self.write({'schema_version': config_models.SCHEMA_VERSION,
                                      'misc': {'print_to_terminal': True}}))
        self.assertEqual(cm.get_config_value(*MAX_DURATION), 300000)
        self.assertEqual(cm.default_migrations, [])

    def test_a_profile_value_is_never_migrated(self):
        self.max_duration_file(300000)
        profile = os.path.join(self.tmp, 'long.yaml')
        with open(profile, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'recording_options': {'max_duration': 120000}}, f)
        with mock.patch('whisperwriter.utils.profile_path', return_value=profile), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'long'}):
            cm, _ = self.load(self.path())
        self.assertEqual(cm.get_config_value(*MAX_DURATION), 120000)
        self.assertEqual(cm.default_migrations, [])

    def test_a_file_newer_than_the_program_is_left_exactly_as_it_is(self):
        path = self.write({'schema_version': config_models.SCHEMA_VERSION + 1,
                           'recording_options': {'max_duration': 120000}})
        cm, _ = self.load(path)
        self.assertEqual(cm.default_migrations, [])
        self.assertEqual(cm.get_config_value(*MAX_DURATION), 120000)


class TheApiBaseUrlDefaultIsEmpty(Case):
    """#86: OpenAI's address, the old default, is what an empty (null) Base URL now means."""
    BASE_URL = ('model_options', 'api', 'base_url')

    def base_url_file(self, value):
        return self.write({'schema_version': config_models.SCHEMA_VERSION,
                           'model_options': {'api': {'base_url': value}}})

    def test_the_old_openai_address_loads_as_empty(self):
        cm, _ = self.load(self.base_url_file('https://api.openai.com/v1'))
        self.assertIsNone(cm.get_config_value(*self.BASE_URL))
        self.assertEqual([m.path for m in cm.default_migrations], ['model_options.api.base_url'])

    def test_a_server_of_the_users_own_stays(self):
        cm, _ = self.load(self.base_url_file('http://127.0.0.1:8080/v1'))
        self.assertEqual(cm.get_config_value(*self.BASE_URL), 'http://127.0.0.1:8080/v1')
        self.assertEqual(cm.default_migrations, [])


class TheTypingSpeedDefaultIs20(Case):
    """#93 (2026-12-14): the typing speed's default is 20 ms. A file that still holds rc.10's 50 ms
    or the 30 ms of the same day reads as 20, a value the user chose stays, and a missing key gets
    the default."""
    TYPING = ('misc', 'transcript_typing_ms')

    def typing_file(self, value):
        return self.write({'schema_version': config_models.SCHEMA_VERSION,
                           'misc': {'transcript_typing_ms': value}})

    def test_the_old_50_loads_as_20_and_the_log_says_so(self):
        cm, log = self.load(self.typing_file(50))
        self.assertEqual(cm.get_config_value(*self.TYPING), 20)
        self.assertEqual([(m.path, m.old, m.new) for m in cm.default_migrations],
                         [('misc.transcript_typing_ms', 50, 20)])
        self.assertIn('[misc.transcript_typing_ms]', log)

    def test_the_old_30_loads_as_20_and_the_log_says_so(self):
        cm, log = self.load(self.typing_file(30))
        self.assertEqual(cm.get_config_value(*self.TYPING), 20)
        self.assertEqual([(m.path, m.old, m.new) for m in cm.default_migrations],
                         [('misc.transcript_typing_ms', 30, 20)])
        self.assertIn('[misc.transcript_typing_ms]', log)

    def test_a_value_the_user_chose_stays(self):
        cm, _ = self.load(self.typing_file(40))
        self.assertEqual(cm.get_config_value(*self.TYPING), 40)
        self.assertEqual(cm.default_migrations, [])

    def test_a_missing_key_gets_20_and_no_migration(self):
        cm, _ = self.load(self.write({'schema_version': config_models.SCHEMA_VERSION,
                                      'misc': {'print_to_terminal': True}}))
        self.assertEqual(cm.get_config_value(*self.TYPING), 20)
        self.assertEqual(cm.default_migrations, [])


class TheValueTypeMatters(unittest.TestCase):
    def test_a_bool_is_not_a_number(self):
        self.assertFalse(config_defaults.same_value(True, 1))
        self.assertFalse(config_defaults.same_value(0, False))
        self.assertTrue(config_defaults.same_value(True, True))

    def test_an_int_equals_the_float_of_the_same_value(self):
        self.assertTrue(config_defaults.same_value(0, 0.0))
        self.assertFalse(config_defaults.same_value(1, 0.5))

    def test_a_string_is_not_the_number_it_spells(self):
        self.assertFalse(config_defaults.same_value('120000', 120000))

    def test_lists_compare_item_by_item(self):
        self.assertTrue(config_defaults.same_value(['a', 1], ('a', 1)))
        self.assertFalse(config_defaults.same_value(['a', 1], ['a', True]))
        self.assertFalse(config_defaults.same_value(['a'], ['a', 'b']))


class ThePerModelLayerFollows(Case):
    """No model-scoped setting has changed its default yet, so the table is given one here."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(config_defaults.HISTORICAL_DEFAULTS,
                                  {'model_options.common.temperature': (0.3,)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, global_value, override_value):
        return self.write({
            'schema_version': config_models.SCHEMA_VERSION,
            'model_options': {'common': {'temperature': global_value}},
            'model_overrides': {R32: {'model_options': {'common': {'temperature': override_value}}}}})

    def test_an_override_at_an_old_default_becomes_the_current_default(self):
        cm, _ = self.load(self.file(0.5, 0.3))
        self.assertEqual(cm.model_overrides,
                         {R32: {'model_options': {'common': {'temperature': 0.0}}}})
        self.assertEqual([(m.path, m.old, m.new, m.model) for m in cm.default_migrations],
                         [('model_options.common.temperature', 0.3, 0.0, R32)])

    def test_any_other_override_is_untouched(self):
        cm, _ = self.load(self.file(0.5, 0.7))
        self.assertEqual(cm.model_overrides,
                         {R32: {'model_options': {'common': {'temperature': 0.7}}}})
        self.assertEqual(cm.default_migrations, [])

    def test_the_global_value_of_a_model_scoped_setting_follows_too(self):
        cm, _ = self.load(self.file(0.3, 0.7))
        self.assertEqual([(m.path, m.model) for m in cm.default_migrations],
                         [('model_options.common.temperature', '')])
        self.assertEqual(cm._globals[TEMPERATURE], 0.0)

    def test_the_first_save_writes_the_override_and_keeps_a_bak(self):
        path = self.file(0.5, 0.3)
        original = read_bytes(path)
        cm, _ = self.load(path)
        cm.save_config()
        overrides = self.saved()['model_overrides'][R32]
        self.assertEqual(overrides['model_options']['common']['temperature'], 0.0)
        self.assertEqual(self.saved()['model_options']['common']['temperature'], 0.5)
        backup = self.path(f'config.yaml.v{config_models.SCHEMA_VERSION}.bak')
        self.assertEqual(read_bytes(backup), original)


class TheUserIsToldWhatMoved(Case):
    def test_the_load_log_names_the_setting_and_both_values(self):
        _, log = self.load(self.max_duration_file(120000))
        self.assertIn('Max duration was updated from the old default 120000 to 300000', log)
        self.assertIn('[recording_options.max_duration]', log)

    def test_the_diagnostics_page_lists_it_with_the_schema_rows(self):
        cm, _ = self.load(self.max_duration_file(120000))
        rows = diagnostics.schema_rows(cm.get_upgrade_state(),
                                       migrations=cm.default_migrations)
        self.assertIn(('Default updated',
                       'Max duration was updated from the old default 120000 to 300000'), rows)

    def test_no_migration_adds_no_row(self):
        cm, _ = self.load(self.max_duration_file(90000))
        rows = diagnostics.schema_rows(cm.get_upgrade_state(), migrations=cm.default_migrations)
        self.assertEqual(len(rows), 3)

    def test_collect_current_passes_the_migrations_on(self):
        cm, _ = self.load(self.max_duration_file(120000))
        sections = diagnostics.collect_current(cm.config, {}, environment=mock.MagicMock(
            capabilities=set(), platform='test'))
        rows = dict(next(rows for title, rows in sections
                         if title == diagnostics.SCHEMA_SECTION))
        self.assertIn('Max duration', rows['Default updated'])

    def test_the_translated_texts_exist_in_the_catalogue(self):
        with open(os.path.join(REPO, 'translations', 'whisperwriter_zh_TW.ts'),
                  encoding='utf-8') as f:
            catalogue = f.read()
        for text in (config_defaults.MIGRATED_TEXT, config_defaults.MIGRATED_OVERRIDE_TEXT):
            self.assertIn(f'<source>{text}</source>', catalogue)


class TheGuard(unittest.TestCase):
    """A default that changed since a released snapshot, with its old value not listed in
    config_defaults.HISTORICAL_DEFAULTS, is a setting whose users would never get the new
    default."""

    @classmethod
    def setUpClass(cls):
        cls.snapshots = []
        for path in sorted(glob.glob(os.path.join(FIXTURES, 'defaults-*.json'))):
            with open(path, encoding='utf-8') as f:
                cls.snapshots.append((os.path.basename(path), json.load(f)['defaults']))
        dumped = config_models.Config().model_dump()
        cls.current = {'.'.join(keys): config_models.lookup(dumped, keys)
                       for keys in config_models.setting_paths()}

    def test_the_snapshots_exist_and_are_not_empty(self):
        names = [name for name, _ in self.snapshots]
        self.assertIn('defaults-0.2.1-rc.2.json', names)
        for name, defaults in self.snapshots:
            self.assertGreater(len(defaults), 40, name)
        self.assertIn('recording_options.max_duration', self.current)    # the control

    def test_every_changed_default_has_its_old_value_registered(self):
        unregistered = []
        for name, defaults in self.snapshots:
            for path, old in defaults.items():
                if path not in self.current:
                    continue    # a removed setting has nothing to migrate to
                if config_defaults.same_value(old, self.current[path]):
                    continue
                if path in config_defaults.CHANGED_BY_A_STEP:
                    continue
                if path in config_defaults.STORED_VALUE_KEPT:
                    continue
                if not any(config_defaults.same_value(old, listed)
                           for listed in config_defaults.HISTORICAL_DEFAULTS.get(path, ())):
                    unregistered.append(f'{path}: {old!r} (default in {name}) -> '
                                        f'{self.current[path]!r}')
        self.assertEqual(
            unregistered, [],
            'a default changed without its old value in config_defaults.HISTORICAL_DEFAULTS')

    def test_a_registration_names_a_real_setting_and_never_the_current_default(self):
        for path, olds in config_defaults.HISTORICAL_DEFAULTS.items():
            self.assertIn(path, self.current, f'{path} is not a setting')
            self.assertTrue(olds, f'{path} lists no value')
            for old in olds:
                self.assertFalse(config_defaults.same_value(old, self.current[path]),
                                 f'{path}: {old!r} is the current default')

    def test_a_default_that_a_step_changed_is_not_changed_again_at_every_load(self):
        for path, version in config_defaults.CHANGED_BY_A_STEP.items():
            self.assertIn(path, self.current)
            self.assertNotIn(path, config_defaults.HISTORICAL_DEFAULTS)
            self.assertTrue(2 <= version <= config_models.SCHEMA_VERSION)

    def test_a_setting_whose_stored_value_is_kept_says_why_and_is_never_migrated(self):
        for path, reason in config_defaults.STORED_VALUE_KEPT.items():
            self.assertIn(path, self.current, f'{path} is not a setting')
            self.assertTrue(reason.strip(), f'{path} gives no reason')
            self.assertNotIn(path, config_defaults.HISTORICAL_DEFAULTS)
            self.assertNotIn(path, config_defaults.CHANGED_BY_A_STEP)

    def test_the_guard_notices_a_default_changed_behind_its_back(self):
        """Pretend max_duration's default moved on again: the snapshot test must object."""
        changed = dict(self.current, **{'recording_options.max_duration': 600000})
        with mock.patch.object(type(self), 'current', changed):
            with self.assertRaises(AssertionError):
                self.test_every_changed_default_has_its_old_value_registered()


if __name__ == '__main__':
    unittest.main()
