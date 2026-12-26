# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whisperwriter/utils.py (clean-room rewrite, rc.8 stage 1).

They pin the behaviour described in docs/rewrite-specs/utils.md through the public interface of
`ConfigManager` (and the names `ConfigReadOnlyError`, `UpgradeState`, `PROFILE_ENV`,
`PROFILES_DIR`): construction, the singleton, the readers and writers of values, load / merge /
profile overlay / validation, save, the rc.7 schema-version machinery, and `console_print`.

What the existing tests already pin is NOT repeated here; the list is in the spec, section 13
(tests/test_config_schema_version.py, tests/test_settings_upgrade.py, tests/test_config_models.py,
tests/test_config_rc4d.py, tests/test_app_paths.py, ...).

Everything works on temp directories: `app_paths.user_config_path` is patched to a file in a temp
dir for every test, `utils.PROFILES_DIR` to a temp folder, `app_paths.configure` to a recorder,
and the profile environment variable is blanked. Never the user's real src/config.yaml.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_utils_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import contextlib
import copy
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication  # noqa: E402

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import config_upgrade  # noqa: E402
from whisperwriter import utils  # noqa: E402
from whisperwriter.config_upgrade import Option, Question  # noqa: E402
from whisperwriter.utils import ConfigManager, ConfigReadOnlyError, UpgradeState  # noqa: E402

TRANSLATIONS = os.path.join(REPO, 'translations', 'whisperwriter_zh_TW.ts')
NOT_READY = 'every state-dependent call refuses to work before initialisation'


def asking_step(config, ask):
    """A step that asks one question (the shape of a future upgrade that needs a choice)."""
    config['speed_mode'] = ask(Question(
        id='v4.speed', title='Speed', explanation='Where does the old speed go?',
        options=(Option('fast', 'Fast'), Option('slow', 'Slow')), default='slow'))


class Case(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cfg = os.path.join(self.tmp, 'config.yaml')
        self.profiles = os.path.join(self.tmp, 'profiles')
        os.makedirs(self.profiles)
        self.configure = mock.Mock()
        # the user's profiles folder points at a folder that does not exist: never the real one
        no_user_profiles = os.path.join(self.tmp, 'no-user-profiles')
        for patcher in (mock.patch.dict(os.environ, {utils.PROFILE_ENV: '',
                                                     utils.PROFILES_DIR_ENV: no_user_profiles}),
                        mock.patch.object(utils, 'PROFILES_DIR', self.profiles),
                        mock.patch.object(app_paths, 'user_config_path', return_value=self.cfg),
                        mock.patch.object(app_paths, 'configure', self.configure)):
            patcher.start()
            self.addCleanup(patcher.stop)

    # -- files and managers ---------------------------------------------------------------------
    def write(self, data, path=None, encoding='utf-8'):
        path = path or self.cfg
        with open(path, 'w', encoding=encoding) as f:
            f.write(data if isinstance(data, str) else yaml.safe_dump(data, allow_unicode=True))
        return path

    def write_profile(self, name, data, encoding='utf-8'):
        return self.write(data, os.path.join(self.profiles, f'{name}.yaml'), encoding)

    def read(self, path=None):
        with open(path or self.cfg, 'rb') as f:
            return f.read()

    def fresh(self):
        """A manager made the way the app (and every other test) makes one by hand."""
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        return cm

    def capture(self, fn, *args, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = fn(*args, **kwargs)
        return result, out.getvalue().splitlines()

    def load(self, data=None, profile=None):
        """(manager, printed lines) after load_user_config on the temp config (or no file)."""
        if data is not None:
            self.write(data)
        cm = self.fresh()
        env = {utils.PROFILE_ENV: profile} if profile is not None else {}
        with mock.patch.dict(os.environ, env):
            _, lines = self.capture(cm.load_user_config)
        return cm, lines

    def defaults(self):
        return config_models.Config().model_dump()

    def with_asking_step(self):
        steps = config_upgrade.STEPS + (asking_step,)
        for target, name, value in ((config_upgrade, 'STEPS', steps),
                                    (config_models, 'SCHEMA_VERSION', len(steps) + 1)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


# ============================================================================================
# 1. The module's names and the shape of a fresh manager
# ============================================================================================

class ModuleSurfaceSpec(Case):
    def test_the_two_fixed_names(self):
        self.assertEqual(utils.PROFILE_ENV, 'WHISPERWRITER_PROFILE')   # ~/bin/whisperwriter, score.py
        self.assertEqual(os.environ.get(utils.PROFILE_ENV), '')        # (blanked by setUp)
        # the shipped default, checked on a fresh import so the setUp patch is not what we see
        out = subprocess.run(
            [sys.executable, '-I', '-c',
             f'import sys; sys.path.insert(0, {os.path.join(REPO, "src")!r}); from whisperwriter import utils; '
             f'print(utils.PROFILES_DIR)'],
            capture_output=True, text=True, timeout=120, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})
        self.assertEqual(out.stdout.strip(), 'profiles', out.stderr)

    def test_read_only_error_is_a_runtime_error_with_its_own_type(self):
        self.assertTrue(issubclass(ConfigReadOnlyError, RuntimeError))
        self.assertIsNot(ConfigReadOnlyError, RuntimeError)
        self.assertEqual(str(ConfigReadOnlyError('why')), 'why')

    def test_upgrade_state_is_a_tuple_with_four_named_fields_in_this_order(self):
        self.assertTrue(issubclass(UpgradeState, tuple))
        self.assertEqual(UpgradeState._fields,
                         ('file_version', 'program_version', 'read_only', 'pending'))
        state = UpgradeState(4, 5, True, ['q'])
        self.assertEqual((state.file_version, state.program_version, state.read_only, state.pending),
                         (4, 5, True, ['q']))

    def test_a_fresh_manager_starts_empty(self):
        cm = ConfigManager()
        self.assertIsNone(cm.config)
        self.assertIsNone(cm.schema)
        self.assertEqual((cm.problems, cm.warnings), ([], []))
        self.assertIsNone(cm.file_version)
        self.assertIs(cm.read_only, False)
        self.assertEqual(cm.pending_questions, [])
        self.assertEqual(cm.upgrade_answers, {})

    def test_the_singleton_slot_is_a_class_attribute(self):
        self.assertIn('_instance', vars(ConfigManager))

    def test_importing_the_module_pulls_in_no_gui_toolkit(self):
        # app_paths runs before anything imports Qt widgets; utils sits under it
        code = (f'import sys; sys.path.insert(0, {os.path.join(REPO, "src")!r}); from whisperwriter import utils; '
                f'print(sorted(m for m in sys.modules if m in '
                f'("PySide6.QtWidgets", "PySide6.QtGui", "PySide6.QtCore")))')
        out = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True,
                             timeout=120, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})
        self.assertEqual(out.stdout.strip(), "['PySide6.QtCore']", out.stderr)


# ============================================================================================
# 2. Before initialisation
# ============================================================================================

class UninitialisedSpec(Case):
    def test_every_state_dependent_call_raises_runtime_error(self):
        ConfigManager._instance = None
        calls = {
            'get_schema': lambda: ConfigManager.get_schema(),
            'get_config_section': lambda: ConfigManager.get_config_section('misc'),
            'get_config_value': lambda: ConfigManager.get_config_value('misc'),
            'set_config_value': lambda: ConfigManager.set_config_value(1, 'misc', 'x'),
            'set_config_values': lambda: ConfigManager.set_config_values([]),
            'get_problems': lambda: ConfigManager.get_problems(),
            'get_warnings': lambda: ConfigManager.get_warnings(),
            'save_config': lambda: ConfigManager.save_config(os.path.join(self.tmp, 'x.yaml')),
            'get_upgrade_state': lambda: ConfigManager.get_upgrade_state(),
            'get_notices': lambda: ConfigManager.get_notices(),
            'answer_upgrade': lambda: ConfigManager.answer_upgrade({}),
            'reload_config': lambda: ConfigManager.reload_config(),
        }
        for name, call in calls.items():
            with self.subTest(call=name):
                with self.assertRaises(RuntimeError):
                    call()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'x.yaml')), NOT_READY)

    def test_the_refusal_is_a_plain_runtime_error_not_the_read_only_type(self):
        ConfigManager._instance = None
        with self.assertRaises(RuntimeError) as caught:
            ConfigManager.get_schema()
        self.assertIs(type(caught.exception), RuntimeError)

    def test_console_print_is_silent_and_does_not_raise(self):
        ConfigManager._instance = None
        _, lines = self.capture(ConfigManager.console_print, 'hello')
        self.assertEqual(lines, [])

    def test_config_file_exists_needs_no_instance(self):
        ConfigManager._instance = None
        self.assertFalse(ConfigManager.config_file_exists())
        self.write('')
        self.assertTrue(ConfigManager.config_file_exists())      # any file, valid or not
        os.remove(self.cfg)
        os.makedirs(self.cfg)
        self.assertFalse(ConfigManager.config_file_exists())     # a folder is not a file


# ============================================================================================
# 3. initialize(), the schema and the defaults
# ============================================================================================

class InitializeSpec(Case):
    def test_initialize_builds_the_singleton_from_the_models_and_the_user_file(self):
        self.write({'misc': {'save_recordings': 7}})
        ConfigManager._instance = None
        self.capture(ConfigManager.initialize)
        cm = ConfigManager._instance
        self.assertIsInstance(cm, ConfigManager)
        self.assertEqual(cm.schema, config_models.ui_schema())
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 7)
        self.assertEqual(ConfigManager.get_config_value('misc', 'status_indicator'), True)  # a default

    def test_a_second_initialize_changes_nothing(self):
        self.write({'misc': {'save_recordings': 7}})
        ConfigManager._instance = None
        self.capture(ConfigManager.initialize)
        first = ConfigManager._instance
        self.write({'misc': {'save_recordings': 8}})
        self.capture(ConfigManager.initialize)
        self.assertIs(ConfigManager._instance, first)
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 7)
        self.assertEqual(self.configure.call_count, 1)

    def test_the_schema_path_argument_is_accepted_and_ignored(self):
        ConfigManager._instance = None
        self.capture(ConfigManager.initialize, '/no/such/schema.yaml')
        self.assertEqual(ConfigManager.get_schema(), config_models.ui_schema())

    def test_the_configured_folders_are_handed_to_app_paths_once_by_keyword(self):
        self.write({'misc': {'recordings_dir': self.tmp, 'log_dir': None}})
        ConfigManager._instance = None
        self.capture(ConfigManager.initialize)
        self.assertEqual(self.configure.call_args_list,
                         [mock.call(recordings_dir=self.tmp, log_dir=None)])

    def test_reload_does_not_hand_the_folders_over_again(self):
        self.write({'misc': {'recordings_dir': self.tmp}})
        ConfigManager._instance = None
        self.capture(ConfigManager.initialize)
        self.capture(ConfigManager.reload_config)
        self.assertEqual(self.configure.call_count, 1)    # a change applies after the restart

    def test_a_load_that_raises_leaves_a_half_built_instance_behind(self):
        # a malformed profile is the one load failure that is not caught (section 6)
        self.write_profile('bad', ':\n  - [')
        ConfigManager._instance = None
        with mock.patch.dict(os.environ, {utils.PROFILE_ENV: 'bad'}):
            with self.assertRaises(yaml.YAMLError):
                self.capture(ConfigManager.initialize)
        self.assertIsNotNone(ConfigManager._instance)
        self.assertEqual(self.configure.call_count, 0)    # it never got as far as the folders


class SchemaAndDefaultsSpec(Case):
    def test_load_config_schema_ignores_its_argument_and_needs_no_instance(self):
        cm = ConfigManager()
        self.assertEqual(cm.load_config_schema(), config_models.ui_schema())
        self.assertEqual(ConfigManager.load_config_schema('x.yaml'), config_models.ui_schema())

    def test_get_schema_returns_the_schema_of_the_instance(self):
        cm = self.fresh()
        cm.schema = {'sentinel': 1}
        self.assertIs(ConfigManager.get_schema(), cm.schema)

    def test_the_default_config_is_the_models_defaults_as_plain_dicts(self):
        cm = ConfigManager()
        self.assertEqual(cm.load_default_config(), self.defaults())
        self.assertIs(type(cm.load_default_config()['misc']), dict)

    def test_every_call_returns_an_independent_copy(self):
        cm = ConfigManager()
        first = cm.load_default_config()
        first['misc']['save_recordings'] = 999
        self.assertEqual(cm.load_default_config()['misc']['save_recordings'],
                         self.defaults()['misc']['save_recordings'])


# ============================================================================================
# 4. Reading values
# ============================================================================================

class ReaderSpec(Case):
    def setUp(self):
        super().setUp()
        self.cm = self.fresh()

    def test_a_section_is_returned_by_reference_not_copied(self):
        section = ConfigManager.get_config_section('misc')
        self.assertIs(section, self.cm.config['misc'])
        section['save_recordings'] = 41
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 41)

    def test_a_value_is_returned_by_reference_too(self):
        self.assertIs(ConfigManager.get_config_value('model_options'), self.cm.config['model_options'])

    def test_no_keys_means_the_whole_configuration(self):
        self.assertIs(ConfigManager.get_config_section(), self.cm.config)
        self.assertIs(ConfigManager.get_config_value(), self.cm.config)

    def test_a_missing_key_is_an_empty_dict_for_sections_and_none_for_values(self):
        self.assertEqual(ConfigManager.get_config_section('nope'), {})
        self.assertEqual(ConfigManager.get_config_section('misc', 'nope'), {})
        self.assertIsNone(ConfigManager.get_config_value('nope'))
        self.assertIsNone(ConfigManager.get_config_value('misc', 'nope', 'deeper'))

    def test_walking_through_a_non_dict_counts_as_missing(self):
        self.assertEqual(ConfigManager.get_config_section('misc', 'save_recordings', 'x'), {})
        self.assertIsNone(ConfigManager.get_config_value('misc', 'save_recordings', 'x'))

    def test_a_section_call_may_return_a_scalar_and_a_stored_null_is_returned_as_null(self):
        self.assertIs(ConfigManager.get_config_section('misc', 'print_to_terminal'), False)
        self.assertIsNone(ConfigManager.get_config_section('misc', 'recordings_dir'))   # present, null
        self.assertEqual(ConfigManager.get_config_section('misc', 'nope'), {})          # absent

    def test_a_falsy_stored_value_is_still_found(self):
        self.cm.config['misc']['save_recordings'] = 0
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 0)

    def test_problems_and_warnings_come_back_as_new_lists(self):
        self.cm.problems = [('a.b', 'bad')]
        self.cm.warnings = [('c.d', 'meh')]
        got_problems, got_warnings = ConfigManager.get_problems(), ConfigManager.get_warnings()
        self.assertEqual(got_problems, [('a.b', 'bad')])
        self.assertEqual(got_warnings, [('c.d', 'meh')])
        got_problems.append('x')
        got_warnings.append('y')
        self.assertEqual(ConfigManager.get_problems(), [('a.b', 'bad')])
        self.assertEqual(ConfigManager.get_warnings(), [('c.d', 'meh')])


# ============================================================================================
# 5. Writing values
# ============================================================================================

class SetterSpec(Case):
    def setUp(self):
        super().setUp()
        self.cm = self.fresh()

    def test_set_config_value_is_a_one_item_batch_with_the_value_first(self):
        ConfigManager.set_config_value(5, 'misc', 'save_recordings')
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 5)
        with mock.patch.object(ConfigManager, 'set_config_values') as batch:
            ConfigManager.set_config_value(1, 'a', 'b')
        batch.assert_called_once_with([(('a', 'b'), 1)])

    def test_a_rejected_value_raises_value_error_naming_path_and_reason(self):
        before = self.cm.config['recording_options']['min_duration']
        with self.assertRaises(ValueError) as caught:
            ConfigManager.set_config_value('x', 'recording_options', 'min_duration')
        reason = dict(config_models.problems(
            {'recording_options': {'min_duration': 'x'}}))['recording_options.min_duration']
        self.assertEqual(str(caught.exception), f'recording_options.min_duration: {reason}')
        self.assertEqual(ConfigManager.get_config_value('recording_options', 'min_duration'), before)

    def test_a_batch_is_all_or_nothing_and_judged_after_every_value_is_in(self):
        before = self.cm.config['misc']['save_recordings']
        with self.assertRaises(ValueError):
            ConfigManager.set_config_values([(('misc', 'save_recordings'), 3),
                                             (('recording_options', 'min_duration'), 'x')])
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), before)

    def test_every_rejection_of_a_batch_is_reported_joined_by_semicolons(self):
        with self.assertRaises(ValueError) as caught:
            ConfigManager.set_config_values([(('recording_options', 'min_duration'), 'x'),
                                             (('recording_options', 'silence_duration'), 'y')])
        parts = str(caught.exception).split('; ')
        order = ['.'.join(k) for k in config_models.setting_paths()]          # the models' order
        self.assertEqual([p.split(':')[0] for p in parts],
                         sorted(['recording_options.min_duration',
                                 'recording_options.silence_duration'], key=order.index))
        self.assertEqual(len(parts), 2)

    def test_the_outcome_does_not_depend_on_the_order_of_a_batch(self):
        # api.base_url is only judged while model_options.use_api is on
        bad = 'ftp://nowhere'
        ConfigManager.set_config_values([(('model_options', 'api', 'base_url'), bad),
                                         (('model_options', 'use_api'), False)])
        self.assertEqual(ConfigManager.get_config_value('model_options', 'api', 'base_url'), bad)
        for items in ([(('model_options', 'use_api'), True), (('model_options', 'api', 'base_url'), bad)],
                      [(('model_options', 'api', 'base_url'), bad), (('model_options', 'use_api'), True)]):
            with self.assertRaises(ValueError):
                ConfigManager.set_config_values(items)

    def test_a_value_of_a_setting_that_does_not_apply_is_stored_not_refused(self):
        self.assertIs(self.cm.config['model_options']['use_api'], False)
        ConfigManager.set_config_value('ftp://nowhere', 'model_options', 'api', 'base_url')
        self.assertEqual(ConfigManager.get_config_value('model_options', 'api', 'base_url'),
                         'ftp://nowhere')

    def test_only_the_touched_settings_are_judged(self):
        # a value that is already bad elsewhere does not block an unrelated edit
        self.cm.config['recording_options']['min_duration'] = 'x'
        ConfigManager.set_config_value(5, 'misc', 'save_recordings')
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 5)

    def test_a_clashing_hotkey_is_refused_like_any_other_rejected_value(self):
        windows = config_models.Environment('win32', frozenset({'updater'}))
        with mock.patch.object(config_models, 'current_environment', return_value=windows):
            with self.assertRaises(ValueError) as caught:
                ConfigManager.set_config_value('f13, meta+q', 'recording_options', 'activation_key')
        self.assertIn('recording_options.activation_key', str(caught.exception))
        self.assertEqual(ConfigManager.get_config_value('recording_options', 'activation_key'),
                         ['ctrl+shift+space'])

    def test_a_refusal_swaps_in_a_restored_copy_of_the_whole_configuration(self):
        # [QUIRK] the rollback replaces the configuration object, so a section fetched
        # earlier is no longer the live one
        section = ConfigManager.get_config_section('misc')
        old_config = self.cm.config
        pristine = copy.deepcopy(old_config)
        with self.assertRaises(ValueError):
            ConfigManager.set_config_value('x', 'recording_options', 'min_duration')
        self.assertIsNot(self.cm.config, old_config)
        self.assertIsNot(self.cm.config['misc'], section)
        self.assertEqual(self.cm.config, pristine)

    def test_a_success_keeps_the_same_configuration_object(self):
        old_config, section = self.cm.config, self.cm.config['misc']
        ConfigManager.set_config_value(5, 'misc', 'save_recordings')
        self.assertIs(self.cm.config, old_config)
        self.assertIs(self.cm.config['misc'], section)

    def test_missing_levels_are_created_and_non_dict_levels_are_replaced(self):
        ConfigManager.set_config_value(1, 'brand_new', 'a', 'b')
        self.assertEqual(ConfigManager.get_config_value('brand_new'), {'a': {'b': 1}})
        # a number in the way becomes a dict (and the setting that held it is no longer valid,
        # which nothing checks here: only touched paths are judged)
        ConfigManager.set_config_value('v', 'misc', 'save_recordings', 'inner')
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), {'inner': 'v'})

    def test_keys_that_are_not_settings_are_stored_without_judgement(self):
        ConfigManager.set_config_value(1, 'misc', 'invented')
        self.assertEqual(ConfigManager.get_config_value('misc', 'invented'), 1)
        ConfigManager.set_config_value({'bogus': 1}, 'misc')          # a whole section: no path matches
        self.assertEqual(ConfigManager.get_config_value('misc'), {'bogus': 1})

    def test_no_coercion_and_no_copy_of_the_stored_value(self):
        marker = ['a']
        ConfigManager.set_config_value(marker, 'misc', 'invented')
        self.assertIs(ConfigManager.get_config_value('misc', 'invented'), marker)
        ConfigManager.set_config_value(1, 'model_options', 'common', 'temperature')
        self.assertIs(type(ConfigManager.get_config_value('model_options', 'common', 'temperature')), int)

    def test_an_empty_batch_changes_nothing(self):
        before = self.cm.config
        ConfigManager.set_config_values([])
        self.assertIs(self.cm.config, before)


# ============================================================================================
# 6. Loading the user file
# ============================================================================================

class LoadFileSpec(Case):
    def test_no_argument_reads_the_path_app_paths_gives_at_call_time(self):
        self.write({'misc': {'save_recordings': 4}})
        cm = self.fresh()
        self.capture(cm.load_user_config)
        self.assertEqual(cm.config['misc']['save_recordings'], 4)
        other = self.write({'misc': {'save_recordings': 6}}, os.path.join(self.tmp, 'other.yaml'))
        with mock.patch.object(app_paths, 'user_config_path', return_value=other):
            self.capture(cm.load_user_config)
        self.assertEqual(cm.config['misc']['save_recordings'], 6)

    def test_an_explicit_path_wins_over_app_paths(self):
        self.write({'misc': {'save_recordings': 4}})
        other = self.write({'misc': {'save_recordings': 8}}, os.path.join(self.tmp, 'other.yaml'))
        cm = self.fresh()
        self.capture(cm.load_user_config, other)
        self.assertEqual(cm.config['misc']['save_recordings'], 8)

    def test_a_missing_file_or_an_empty_path_leaves_the_defaults_and_says_nothing_of_a_file(self):
        for path in (os.path.join(self.tmp, 'absent.yaml'), ''):
            cm = self.fresh()
            _, lines = self.capture(cm.load_user_config, path)
            self.assertEqual(cm.config, self.defaults())
            self.assertIsNone(cm.file_version)
            self.assertEqual(lines, [])

    def test_a_folder_is_not_a_file(self):
        os.makedirs(self.cfg)
        cm = self.fresh()
        self.capture(cm.load_user_config)
        self.assertEqual(cm.config, self.defaults())
        self.assertIsNone(cm.file_version)

    def test_values_are_deep_merged_and_unknown_keys_survive(self):
        cm, _ = self.load({'misc': {'save_recordings': 4, 'invented': 'kept'},
                           'future': {'a': {'b': [1, 2]}}})
        self.assertEqual(cm.config['misc']['save_recordings'], 4)
        self.assertEqual(cm.config['misc']['invented'], 'kept')
        self.assertEqual(cm.config['misc']['print_to_terminal'], False)      # a sibling default stays
        self.assertEqual(cm.config['future'], {'a': {'b': [1, 2]}})
        self.assertEqual(cm.config['updates'], self.defaults()['updates'])   # an absent section too

    def test_a_stored_null_overrides_what_is_there(self):
        cm = self.fresh()
        cm.config['misc']['invented'] = 5
        self.write({'misc': {'invented': None}})
        self.capture(cm.load_user_config)
        self.assertIn('invented', cm.config['misc'])
        self.assertIsNone(cm.config['misc']['invented'])

    def test_a_list_is_replaced_not_merged(self):
        cm = self.fresh()
        cm.config['misc']['invented'] = [1, 2, 3]
        self.write({'misc': {'invented': [9]}})
        self.capture(cm.load_user_config)
        self.assertEqual(cm.config['misc']['invented'], [9])

    def test_loading_merges_over_the_current_configuration_it_does_not_reset_it(self):
        cm = self.fresh()
        cm.config['misc']['save_recordings'] = 9
        self.write({'misc': {'status_indicator': False}})
        self.capture(cm.load_user_config)
        self.assertEqual(cm.config['misc']['save_recordings'], 9)
        self.assertIs(cm.config['misc']['status_indicator'], False)

    def test_a_dict_in_the_file_where_the_default_is_a_scalar_raises_type_error(self):
        # [QUIRK] the merge assumes the same shape on both sides
        self.write('model_options:\n  common:\n    language:\n      a: 1\n')
        cm = self.fresh()
        with self.assertRaises(TypeError):
            self.capture(cm.load_user_config)

    def test_a_scalar_in_the_file_where_the_default_is_a_section_replaces_the_section(self):
        cm, _ = self.load('misc: 5\n')
        self.assertEqual(cm.config['misc'], 5)

    def test_a_file_that_is_not_a_mapping_counts_as_empty_but_has_version_one(self):
        for text in ('- a\n- b\n', 'just a string\n', '', '# only a comment\n'):
            with self.subTest(text=text):
                cm, lines = self.load(text)
                self.assertEqual(cm.config, self.defaults())
                self.assertEqual(cm.file_version, 1)
                self.assertEqual(lines, [])

    def test_a_leading_byte_order_mark_is_dropped(self):
        self.write('﻿misc:\n  save_recordings: 4\n', encoding='utf-8')
        cm = self.fresh()
        self.capture(cm.load_user_config)
        self.assertEqual(cm.config['misc']['save_recordings'], 4)

    def test_the_file_is_read_as_utf8_so_chinese_text_survives(self):
        text = '收按=>提案'
        # a file without a version is version 1: the string becomes a list of its items (rc.8)
        cm, _ = self.load({'post_processing': {'replacements': text}})
        self.assertEqual(cm.config['post_processing']['replacements'], [text])
        cm, _ = self.load({'schema_version': 4, 'post_processing': {'replacements': [text]}})
        self.assertEqual(cm.config['post_processing']['replacements'], [text])

    def test_malformed_yaml_keeps_the_defaults_and_prints_one_line_about_it(self):
        cm, lines = self.load(':\n  - [')
        self.assertEqual(cm.config, self.defaults())
        self.assertEqual(len(lines), 1)
        self.assertIn('error', lines[0].lower())       # the wording is free: it says the file
        self.assertIn('default', lines[0].lower())     # has an error and defaults are used
        self.assertIsNone(cm.file_version)
        self.assertIs(cm.read_only, False)
        self.assertEqual(cm.pending_questions, [])

    def test_a_file_that_is_not_utf8_raises_unicode_decode_error(self):
        # [QUIRK] only YAML errors are caught
        with open(self.cfg, 'wb') as f:
            f.write(b'misc:\n  invented: \xff\xfe\n')
        cm = self.fresh()
        with self.assertRaises(UnicodeDecodeError):
            self.capture(cm.load_user_config)

    def test_the_version_state_of_the_previous_load_is_forgotten_first(self):
        self.write({'schema_version': 99})
        cm = self.fresh()
        self.capture(cm.load_user_config)
        self.assertEqual((cm.file_version, cm.read_only), (99, True))
        os.remove(self.cfg)
        self.capture(cm.load_user_config)
        self.assertEqual((cm.file_version, cm.read_only, cm.pending_questions), (None, False, []))

    def test_answers_given_earlier_are_not_forgotten_by_a_load(self):
        cm = self.fresh()
        cm.upgrade_answers = {'v9.x': 1}
        self.capture(cm.load_user_config)
        self.assertEqual(cm.upgrade_answers, {'v9.x': 1})

    def test_notes_about_the_schema_are_printed_unconditionally_with_a_fixed_prefix(self):
        cm, lines = self.load({'schema_version': 99, 'misc': {'print_to_terminal': False}})
        notes = [line for line in lines if line.startswith('Configuration note: ')]
        self.assertEqual(notes, [f'Configuration note: {n}' for n in ConfigManager.get_notices()])
        self.assertEqual(len(notes), 1)

    def test_a_current_file_prints_no_schema_note(self):
        _, lines = self.load({'schema_version': config_models.SCHEMA_VERSION})
        self.assertEqual(lines, [])


# ============================================================================================
# 7. Profiles
# ============================================================================================

class ProfileSpec(Case):
    def test_the_named_profile_is_laid_over_the_file_and_wins(self):
        self.write_profile('fast', {'model_options': {'whispercpp': {'threads': 2},
                                                      'local': {'vad_filter': True}}})
        cm, lines = self.load({'model_options': {'whispercpp': {'threads': 8}}}, profile='fast')
        self.assertEqual(cm.config['model_options']['whispercpp']['threads'], 2)
        self.assertIs(cm.config['model_options']['local']['vad_filter'], True)
        self.assertEqual(cm.config['model_options']['whispercpp']['server_path'], None)   # untouched

    def test_it_applies_with_no_user_file_at_all(self):
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        cm = self.fresh()
        with mock.patch.dict(os.environ, {utils.PROFILE_ENV: 'p'}):
            self.capture(cm.load_user_config, os.path.join(self.tmp, 'absent.yaml'))
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    def test_the_name_is_trimmed(self):
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        cm, _ = self.load({}, profile='  p \n')
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    def test_no_name_or_a_blank_one_means_no_profile_and_no_message(self):
        self.write_profile('', {'misc': {'save_recordings': 3}})      # a file named ".yaml"
        for value in (None, '', '   '):
            with self.subTest(value=value):
                env = {} if value is None else {utils.PROFILE_ENV: value}
                if value is None:
                    os.environ.pop(utils.PROFILE_ENV, None)
                self.write({})
                cm = self.fresh()
                with mock.patch.dict(os.environ, env):
                    _, lines = self.capture(cm.load_user_config)
                self.assertEqual(cm.config['misc']['save_recordings'], 0)
                self.assertFalse([line for line in lines if 'rofile' in line], lines)

    def test_the_applied_keys_are_listed_in_one_line(self):
        self.write_profile('p', {'misc': {'save_recordings': 3},
                                 'model_options': {'whispercpp': {'threads': 2}}})
        _, lines = self.load({}, profile='p')
        self.assertIn("Profile 'p' applied: misc.save_recordings, model_options.whispercpp.threads", lines)

    def test_an_empty_profile_file_applies_nothing(self):
        self.write_profile('p', '')
        cm, lines = self.load({}, profile='p')
        self.assertEqual(cm.config, self.defaults())
        self.assertIn("Profile 'p' applied: ", lines)

    def test_an_unknown_profile_is_reported_loudly_and_the_base_config_runs(self):
        cm, lines = self.load({'misc': {'save_recordings': 4}}, profile='typo')
        self.assertEqual(cm.config['misc']['save_recordings'], 4)
        wanted = [line for line in lines if "'typo'" in line]
        self.assertEqual(len(wanted), 1, lines)
        self.assertIn(os.path.join(self.profiles, 'typo.yaml'), wanted[0])
        self.assertNotIn('applied', wanted[0])

    def test_a_byte_order_mark_in_a_profile_is_tolerated(self):
        self.write_profile('p', '﻿misc:\n  save_recordings: 3\n', encoding='utf-8')
        cm, _ = self.load({}, profile='p')
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    def test_a_malformed_profile_raises_yaml_error_out_of_the_load(self):
        # [QUIRK] unlike the user file, a broken overlay is not caught
        self.write_profile('p', ':\n  - [')
        self.write({'misc': {'save_recordings': 4}})
        cm = self.fresh()
        with mock.patch.dict(os.environ, {utils.PROFILE_ENV: 'p'}):
            with self.assertRaises(yaml.YAMLError):
                self.capture(cm.load_user_config)

    def test_the_profiles_folder_is_looked_up_relative_to_the_working_directory_at_call_time(self):
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(self.tmp)
        cm = self.fresh()
        with mock.patch.object(utils, 'PROFILES_DIR', 'profiles'), \
                mock.patch.dict(os.environ, {utils.PROFILE_ENV: 'p'}):
            self.capture(cm.load_user_config, os.path.join(self.tmp, 'absent.yaml'))
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    # -- #43: an external profiles directory, searched before PROFILES_DIR --------------------
    def external_dir(self):
        path = os.path.join(self.tmp, 'external')
        os.makedirs(path, exist_ok=True)
        return path

    def test_the_external_directory_wins_over_the_repository_folder(self):
        ext = self.external_dir()
        self.write_profile('p', {'misc': {'save_recordings': 3}})            # repo folder
        with open(os.path.join(ext, 'p.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump({'misc': {'save_recordings': 7}}, f)
        with mock.patch.dict(os.environ, {utils.PROFILES_DIR_ENV: ext}):
            cm, lines = self.load({}, profile='p')
        self.assertEqual(cm.config['misc']['save_recordings'], 7)
        self.assertIn("Profile 'p' applied: misc.save_recordings", lines)

    def test_a_name_only_the_repository_folder_has_still_applies(self):
        ext = self.external_dir()                                            # empty
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        with mock.patch.dict(os.environ, {utils.PROFILES_DIR_ENV: ext}):
            cm, _ = self.load({}, profile='p')
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    def test_a_missing_external_directory_falls_back_to_the_repository_folder(self):
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        with mock.patch.dict(os.environ, {utils.PROFILES_DIR_ENV: os.path.join(self.tmp, 'nope')}):
            cm, _ = self.load({}, profile='p')
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    def test_an_unknown_profile_names_both_candidates(self):
        ext = self.external_dir()
        with mock.patch.dict(os.environ, {utils.PROFILES_DIR_ENV: ext}):
            _, lines = self.load({}, profile='typo')
        wanted = [line for line in lines if "'typo'" in line]
        self.assertEqual(len(wanted), 1, lines)
        self.assertIn(os.path.join(ext, 'typo.yaml') + ' or ' + os.path.join(self.profiles, 'typo.yaml'),
                      wanted[0])

    def test_the_external_directory_expands_a_tilde(self):
        with mock.patch.dict(os.environ, {utils.PROFILES_DIR_ENV: ' ~/my-profiles ',
                                          'HOME': self.tmp}):
            self.assertEqual(utils.profile_dirs(),
                             [os.path.join(self.tmp, 'my-profiles'), self.profiles])

    def test_profile_values_are_validated_like_the_files_and_a_bad_one_gets_the_default(self):
        self.write_profile('p', {'recording_options': {'min_duration': 'x'}})
        cm, lines = self.load({'recording_options': {'min_duration': 200}}, profile='p')
        self.assertEqual([p for p, _ in cm.problems], ['recording_options.min_duration'])
        self.assertEqual(cm.config['recording_options']['min_duration'], 100)

    def test_only_questions_of_the_user_file_become_pending_not_those_of_a_profile(self):
        self.with_asking_step()
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        cm, _ = self.load({}, profile='p')
        self.assertEqual([q.id for q in cm.pending_questions], ['v4.speed'])

    # -- saving while a profile is active -------------------------------------------------------
    def saved(self, cm, name='saved.yaml'):
        path = os.path.join(self.tmp, name)
        cm.save_config(path)
        with open(path, encoding='utf-8') as f:
            return yaml.safe_load(f)

    def test_the_profile_never_reaches_the_saved_file_and_the_base_value_returns(self):
        self.write_profile('p', {'model_options': {'whispercpp': {'threads': 2}}})
        cm, _ = self.load({'model_options': {'whispercpp': {'threads': 8}}}, profile='p')
        self.assertEqual(self.saved(cm)['model_options']['whispercpp']['threads'], 8)

    def test_a_key_the_base_never_had_is_saved_as_the_models_default(self):
        self.write_profile('p', {'model_options': {'whispercpp': {'threads': 2}}})
        cm, _ = self.load({}, profile='p')
        self.assertEqual(self.saved(cm)['model_options']['whispercpp']['threads'],
                         self.defaults()['model_options']['whispercpp']['threads'])

    def test_an_edit_made_to_a_profile_covered_setting_is_lost_on_save(self):
        # [QUIRK] the base value is put back over whatever the settings window stored
        self.write_profile('p', {'model_options': {'whispercpp': {'threads': 2}}})
        cm, _ = self.load({'model_options': {'whispercpp': {'threads': 8}}}, profile='p')
        ConfigManager.set_config_value(5, 'model_options', 'whispercpp', 'threads')
        self.assertEqual(ConfigManager.get_config_value('model_options', 'whispercpp', 'threads'), 5)
        self.assertEqual(self.saved(cm)['model_options']['whispercpp']['threads'], 8)

    def test_an_edit_to_a_setting_the_profile_does_not_cover_is_saved(self):
        self.write_profile('p', {'model_options': {'whispercpp': {'threads': 2}}})
        cm, _ = self.load({}, profile='p')
        ConfigManager.set_config_value(5, 'misc', 'save_recordings')
        self.assertEqual(self.saved(cm)['misc']['save_recordings'], 5)

    def test_a_bad_profile_value_replaced_at_load_is_saved_as_the_base_value(self):
        self.write_profile('p', {'recording_options': {'min_duration': 'x'}})
        cm, _ = self.load({'recording_options': {'min_duration': 200}}, profile='p')
        self.assertEqual(self.saved(cm)['recording_options']['min_duration'], 200)

    def test_a_key_only_the_profile_adds_is_left_out_of_the_saved_file(self):
        # Fixed in rc.8 (user-delegated design choice); it used to write a bare Python object
        # into the YAML, which safe_load cannot read back.
        self.write_profile('p', {'invented_section': {'x': 1},
                                 'misc': {'invented_setting': 2, 'save_recordings': 3}})
        cm, _ = self.load({'misc': {'save_recordings': 5}}, profile='p')
        self.assertEqual(cm.config['invented_section'], {'x': 1})     # live while it is active
        path = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(path)
        text = self.read(path).decode('utf-8')
        self.assertNotIn('!!python', text)
        saved = yaml.safe_load(text)                                  # reads back safely
        self.assertNotIn('invented_section', saved)
        self.assertNotIn('invented_setting', saved['misc'])
        self.assertEqual(saved['misc']['save_recordings'], 5)         # the base value returns
        self.assertEqual(cm.config['invented_section'], {'x': 1})     # saving left it alone


# ============================================================================================
# 8. Validation at load
# ============================================================================================

class ValidationSpec(Case):
    WINDOWS = config_models.Environment('win32', frozenset({'updater'}))

    def load_on_windows(self, data):
        with mock.patch.object(config_models, 'current_environment', return_value=self.WINDOWS):
            return self.load(data)

    def test_a_clean_file_has_no_problems_no_warnings_and_prints_nothing(self):
        cm, lines = self.load({'misc': {'save_recordings': 4}})
        self.assertEqual((cm.problems, cm.warnings, lines), ([], [], []))

    def test_a_rejected_value_is_reported_and_replaced_by_its_default(self):
        cm, lines = self.load({'recording_options': {'min_duration': 'x', 'silence_duration': 500}})
        reason = cm.problems[0][1]
        self.assertEqual(cm.problems, [('recording_options.min_duration', reason)])
        self.assertEqual(cm.config['recording_options']['min_duration'], 100)
        self.assertEqual(cm.config['recording_options']['silence_duration'], 500)
        self.assertEqual(lines, [f"Configuration problem at recording_options.min_duration: "
                                 f"{reason}; using the default 100."])

    def test_the_default_is_shown_with_repr_and_a_null_default_is_replaced_too(self):
        cm, lines = self.load({'recording_options': {'activation_key': 'ctrl+banana'},
                               'misc': {'status_indicator': None}})
        self.assertEqual(sorted(p for p, _ in cm.problems),
                         ['misc.status_indicator', 'recording_options.activation_key'])
        self.assertIs(cm.config['misc']['status_indicator'], True)
        self.assertTrue(any(line.endswith("using the default ['ctrl+shift+space'].") for line in lines))
        self.assertTrue(any(line.endswith('using the default True.') for line in lines))

    def test_a_problem_in_a_setting_that_does_not_apply_is_a_kept_warning_not_a_problem(self):
        cm, lines = self.load({'model_options': {'api': {'base_url': 'ftp://nowhere'}}})
        self.assertEqual(cm.problems, [])
        self.assertEqual([p for p, _ in cm.warnings], ['model_options.api.base_url'])
        self.assertEqual(cm.config['model_options']['api']['base_url'], 'ftp://nowhere')   # kept
        reason = cm.warnings[0][1]
        self.assertEqual(lines, [f'Configuration warning at model_options.api.base_url '
                                 f'(not in use now): {reason}'])

    def test_the_same_value_becomes_a_problem_once_its_section_applies(self):
        cm, _ = self.load({'model_options': {'use_api': True, 'api': {'base_url': 'ftp://nowhere'}}})
        self.assertEqual([p for p, _ in cm.problems], ['model_options.api.base_url'])
        self.assertIsNone(cm.config['model_options']['api']['base_url'])   # #86: empty is the default

    def test_two_settings_that_clash_are_kept_listed_as_warnings_and_not_as_problems(self):
        cm, lines = self.load_on_windows({'recording_options': {'activation_key': 'f13, meta+q'}})
        self.assertEqual(cm.problems, [])
        self.assertEqual([p for p, _ in cm.warnings],
                         ['recording_options.activation_key', 'correction_popup.hotkey'])
        self.assertEqual(cm.config['recording_options']['activation_key'], ['f13', 'meta+q'])
        self.assertEqual(cm.config['correction_popup']['hotkey'], 'win+q')
        self.assertEqual([line.split(' at ')[1].split(' (')[0].split(':')[0] for line in lines],
                         ['recording_options.activation_key', 'correction_popup.hotkey'])
        self.assertTrue(all('(kept as it is)' in line for line in lines))

    def test_the_three_kinds_print_in_a_fixed_order_and_warnings_list_clashes_first(self):
        cm, lines = self.load_on_windows({
            'recording_options': {'activation_key': 'f13, meta+q', 'min_duration': 'x'},
            'model_options': {'api': {'base_url': 'ftp://nowhere'}}})
        kinds = []
        for line in lines:
            if line.startswith('Configuration problem at '):
                kinds.append('problem')
            elif '(kept as it is)' in line:
                kinds.append('kept')
            elif '(not in use now)' in line:
                kinds.append('unused')
        self.assertEqual(kinds, ['problem', 'kept', 'kept', 'unused'])
        self.assertEqual([p for p, _ in cm.problems], ['recording_options.min_duration'])
        self.assertEqual([p for p, _ in cm.warnings],
                         ['recording_options.activation_key', 'correction_popup.hotkey',
                          'model_options.api.base_url'])

    def test_on_a_platform_where_the_clash_cannot_happen_it_is_a_not_in_use_warning(self):
        cm, lines = self.load({'recording_options': {'activation_key': 'f13, meta+q'}})
        self.assertEqual(cm.problems, [])
        self.assertEqual(len(cm.warnings), 2)
        self.assertTrue(all('(not in use now)' in line for line in lines))

    def test_the_problems_and_warnings_of_a_previous_load_are_replaced(self):
        cm, _ = self.load({'recording_options': {'min_duration': 'x'}})
        self.assertEqual(len(cm.problems), 1)
        self.write({})
        self.capture(cm.load_user_config)
        self.assertEqual((cm.problems, cm.warnings), ([], []))

    def test_a_stored_rate_other_than_16000_is_kept_with_one_note(self):
        cm, lines = self.load({'recording_options': {'sample_rate': 44100}})
        self.assertEqual(cm.config['recording_options']['sample_rate'], 44100)
        self.assertEqual(lines, ['Configuration note: recording_options.sample_rate is 44100 in the '
                                 'file; recordings are always made at 16000 Hz.'])
        self.assertEqual(cm.problems, [])

    def test_a_rate_the_models_reject_is_a_problem_and_gets_no_note(self):
        cm, lines = self.load({'recording_options': {'sample_rate': 'fast'}})
        self.assertEqual([p for p, _ in cm.problems], ['recording_options.sample_rate'])
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('Configuration problem at '))
        self.assertEqual(cm.config['recording_options']['sample_rate'], 16000)

    def test_hand_edited_folders_are_checked_and_only_printed(self):
        def fake(path):
            return 'no good' if path == '/bad/place' else None
        with mock.patch.object(app_paths, 'folder_problem', side_effect=fake) as check:
            cm, lines = self.load({'misc': {'recordings_dir': '/bad/place', 'log_dir': '/fine'}})
        self.assertEqual(lines, ["Configuration warning at misc.recordings_dir: '/bad/place': no good"])
        self.assertEqual(sorted(c.args[0] for c in check.call_args_list if c.args[0]),
                         ['/bad/place', '/fine'])
        self.assertEqual(cm.warnings, [])                     # not in the warnings list
        self.assertEqual(cm.config['misc']['recordings_dir'], '/bad/place')

    def test_only_settings_marked_as_folders_are_checked(self):
        folders = [k for k in config_models.setting_paths()
                   if config_models.field_meta(k).get('path') == 'directory']
        self.assertEqual(folders, [('misc', 'recordings_dir'), ('misc', 'log_dir')])
        with mock.patch.object(app_paths, 'folder_problem', return_value=None) as check:
            self.load({})
        self.assertEqual(check.call_count, 2)

    def test_the_whole_load_prints_in_one_fixed_order(self):
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        data = {'schema_version': 99,
                'recording_options': {'min_duration': 'x', 'sample_rate': 44100},
                'model_options': {'api': {'base_url': 'ftp://nowhere'}},
                'misc': {'recordings_dir': '/bad/place'}}
        with mock.patch.object(app_paths, 'folder_problem',
                               side_effect=lambda p: 'no good' if p else None):
            _, lines = self.load(data, profile='p')
        kinds = []
        for line in lines:
            if line.startswith('Configuration note: The'):
                kinds.append('schema note')
            elif line.startswith("Profile 'p' applied"):
                kinds.append('profile')
            elif line.startswith('Configuration problem at'):
                kinds.append('problem')
            elif '(not in use now)' in line:
                kinds.append('unused')
            elif line.startswith('Configuration note: recording_options.sample_rate'):
                kinds.append('rate note')
            elif line.startswith('Configuration warning at misc.recordings_dir'):
                kinds.append('folder')
        self.assertEqual(kinds, ['schema note', 'profile', 'problem', 'unused', 'rate note', 'folder'])
        self.assertEqual(len(lines), 6)

    def test_diagnostics_are_printed_whatever_print_to_terminal_says(self):
        _, lines = self.load({'misc': {'print_to_terminal': False},
                              'recording_options': {'min_duration': 'x'}})
        self.assertEqual(len(lines), 1)


# ============================================================================================
# 9. Saving
# ============================================================================================

class SaveSpec(Case):
    def setUp(self):
        super().setUp()
        self.cm = self.fresh()

    def test_the_file_is_block_style_with_every_level_sorted_by_key(self):
        self.cm.config['misc']['invented'] = 'zzz'
        self.cm.config['aaa_section'] = {'b': 1, 'a': 2}
        self.cm.save_config(self.cfg)
        text = self.read().decode('utf-8')
        data = yaml.safe_load(text)
        top = list(data)
        self.assertEqual(top[0], 'schema_version')
        self.assertEqual(top[1:], sorted(top[1:]))
        self.assertEqual(list(data['aaa_section']), ['a', 'b'])
        self.assertEqual(list(data['misc']), sorted(data['misc']))
        self.assertNotIn('{', text)                         # no flow-style mappings

    def test_non_ascii_text_is_written_as_escapes_and_reads_back_the_same(self):
        # [QUIRK] the dumper is not told to allow unicode: the file is pure ASCII
        self.cm.config['post_processing']['replacements'] = ['收按=>提案']
        self.cm.save_config(self.cfg)
        raw = self.read()
        self.assertTrue(all(b < 128 for b in raw))
        self.assertIn(b'\\u6536', raw)
        with open(self.cfg, encoding='utf-8') as f:
            self.assertEqual(yaml.safe_load(f)['post_processing']['replacements'], ['收按=>提案'])

    def test_the_version_line_is_the_programs_and_never_duplicated_from_the_dict(self):
        self.cm.config['schema_version'] = 1       # must not end up as a second entry
        self.cm.save_config(self.cfg)
        lines = self.read().decode('utf-8').splitlines()
        self.assertEqual(lines[0], f'schema_version: {config_models.SCHEMA_VERSION}')
        self.assertEqual([l for l in lines if l.startswith('schema_version')], lines[:1])

    def test_the_live_configuration_is_not_changed_by_saving(self):
        self.write_profile('p', {'misc': {'save_recordings': 3}})
        cm, _ = self.load({}, profile='p')
        before = yaml.safe_dump(cm.config)
        cm.save_config(self.cfg)
        self.assertEqual(yaml.safe_dump(cm.config), before)
        self.assertEqual(cm.config['misc']['save_recordings'], 3)

    def test_invalid_values_are_refused_with_the_joined_message_and_nothing_is_touched(self):
        self.write({'schema_version': 1, 'misc': {'save_recordings': 2}})
        original = self.read()
        self.cm.config['recording_options']['min_duration'] = 'x'
        self.cm.config['recording_options']['silence_duration'] = 'y'
        wanted = '; '.join(f'{p}: {m}' for p, m in config_models.problems(self.cm.config))
        with self.assertRaises(ValueError) as caught:
            self.cm.save_config(self.cfg)
        self.assertEqual(str(caught.exception), wanted)
        self.assertEqual(self.read(), original)
        self.assertEqual(sorted(os.listdir(self.tmp)), ['config.yaml', 'profiles'])    # no backup either

    def test_a_clash_between_valid_hotkeys_blocks_saving_too(self):
        windows = config_models.Environment('win32', frozenset({'updater'}))
        self.cm.config['recording_options']['activation_key'] = 'f13, meta+q'
        with mock.patch.object(config_models, 'current_environment', return_value=windows):
            with self.assertRaises(ValueError):
                self.cm.save_config(self.cfg)

    def test_a_setting_that_does_not_apply_may_hold_a_bad_value_and_is_saved_as_it_is(self):
        self.cm.config['model_options']['api']['base_url'] = 'ftp://nowhere'
        self.cm.save_config(self.cfg)
        with open(self.cfg, encoding='utf-8') as f:
            self.assertEqual(yaml.safe_load(f)['model_options']['api']['base_url'], 'ftp://nowhere')

    def test_the_default_path_is_asked_of_app_paths_at_call_time(self):
        self.cm.save_config()
        self.assertTrue(os.path.isfile(self.cfg))

    def test_a_folder_that_does_not_exist_is_not_created(self):
        with self.assertRaises(OSError):
            self.cm.save_config(os.path.join(self.tmp, 'no_such_dir', 'config.yaml'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'no_such_dir')))

    # -- newer files ----------------------------------------------------------------------------
    def test_the_read_only_check_comes_before_the_validity_check(self):
        self.write({'schema_version': 99})
        cm, _ = self.load()
        cm.config['recording_options']['min_duration'] = 'x'
        with self.assertRaises(ConfigReadOnlyError):
            cm.save_config()

    def test_a_file_that_became_newer_after_the_load_is_not_overwritten_either(self):
        # [QUIRK] the refusal text then quotes what was loaded: no file, so "None"
        self.assertIsNone(self.cm.file_version)
        newer = self.write({'schema_version': 99, 'misc': {'x': 1}})
        before = self.read(newer)
        with self.assertRaises(ConfigReadOnlyError) as caught:
            self.cm.save_config()
        self.assertEqual(self.read(newer), before)
        self.assertIn('None', str(caught.exception))
        self.assertIn(str(config_models.SCHEMA_VERSION), str(caught.exception))

    def test_a_file_declaring_a_version_equal_to_the_programs_is_written_without_a_backup(self):
        self.write({'schema_version': config_models.SCHEMA_VERSION, 'misc': {'save_recordings': 2}})
        self.cm.save_config()
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith('.bak')], [])

    # -- unreadable files on disk ---------------------------------------------------------------
    def test_a_file_on_disk_that_cannot_be_parsed_counts_as_version_one_and_is_backed_up(self):
        garbage = b':\n  - [\n'
        with open(self.cfg, 'wb') as f:
            f.write(garbage)
        self.cm.save_config()
        self.assertEqual(self.read(self.cfg + '.v1.bak'), garbage)
        self.assertEqual(self.read().decode('utf-8').splitlines()[0],
                         f'schema_version: {config_models.SCHEMA_VERSION}')

    def test_a_file_on_disk_that_is_not_utf8_is_backed_up_the_same_way(self):
        with open(self.cfg, 'wb') as f:
            f.write(b'misc:\n  x: \xff\xfe\n')
        self.cm.save_config()
        self.assertTrue(os.path.isfile(self.cfg + '.v1.bak'))

    def test_a_file_that_is_not_a_mapping_is_version_one_for_the_backup_too(self):
        self.write('- just\n- a list\n')
        self.cm.save_config()
        self.assertTrue(os.path.isfile(self.cfg + '.v1.bak'))

    def test_the_backup_keeps_the_timestamps_and_bytes_of_the_original(self):
        self.write({'misc': {'save_recordings': 2}})
        os.utime(self.cfg, (1_000_000_000, 1_000_000_000))
        self.cm.save_config()
        stat = os.stat(self.cfg + '.v1.bak')
        self.assertEqual(int(stat.st_mtime), 1_000_000_000)

    def test_a_backup_that_exists_is_left_and_the_file_goes_to_a_dated_name(self):
        older = self.cfg + '.v1.bak'
        with open(older, 'wb') as f:
            f.write(b'older\n')
        self.write({'misc': {'save_recordings': 2}})
        present = self.read()
        self.cm.save_config()
        self.assertEqual(self.read(older), b'older\n')
        dated = [n for n in os.listdir(self.tmp)
                 if n.endswith('.bak') and n != 'config.yaml.v1.bak']
        self.assertEqual(len(dated), 1)
        self.assertRegex(dated[0], r'^config\.yaml\.v1\.\d{4}-\d\d-\d\d\.bak$')
        self.assertEqual(self.read(os.path.join(self.tmp, dated[0])), present)

    def test_a_declared_version_that_is_not_a_positive_int_counts_as_one(self):
        for declared in ('"2"', 'true', '0', '-3', '2.5'):
            with self.subTest(declared=declared):
                for name in os.listdir(self.tmp):
                    if name.endswith('.bak'):
                        os.remove(os.path.join(self.tmp, name))
                self.write(f'schema_version: {declared}\nmisc:\n  save_recordings: 2\n')
                self.cm.save_config()
                self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith('.bak')],
                                 ['config.yaml.v1.bak'])


# ============================================================================================
# 10. The schema-version machinery (rc.7), beyond tests/test_config_schema_version.py
# ============================================================================================

class UpgradeStateSpec(Case):
    def test_the_state_reports_the_file_the_program_the_flag_and_a_copy_of_the_questions(self):
        cm = self.fresh()
        cm.file_version, cm.read_only, cm.pending_questions = 5, True, ['q1']
        state = ConfigManager.get_upgrade_state()
        self.assertIsInstance(state, UpgradeState)
        self.assertEqual(tuple(state), (5, config_models.SCHEMA_VERSION, True, ['q1']))
        state.pending.append('q2')
        self.assertEqual(cm.pending_questions, ['q1'])

    def test_the_programs_version_is_read_when_asked(self):
        self.fresh()
        with mock.patch.object(config_models, 'SCHEMA_VERSION', 17):
            self.assertEqual(ConfigManager.get_upgrade_state().program_version, 17)

    def test_the_file_version_is_none_without_a_file_one_for_an_unversioned_file_else_declared(self):
        cases = ((None, None), ('', 1), ({'misc': {}}, 1), ({'schema_version': 2}, 2),
                 ({'schema_version': config_models.SCHEMA_VERSION}, config_models.SCHEMA_VERSION),
                 ({'schema_version': 99}, 99), ({'schema_version': 'two'}, 1))
        for data, wanted in cases:
            with self.subTest(data=data):
                if os.path.exists(self.cfg):
                    os.remove(self.cfg)
                cm, _ = self.load(data)
                self.assertEqual(cm.file_version, wanted)
                self.assertEqual(cm.read_only, wanted == 99)

    def test_a_declared_version_between_one_and_the_programs_is_upgraded_from_there(self):
        # the steps before the declared version do not run on the file
        data = {'schema_version': 2, 'misc': {'hide_status_window': True},
                'model_options': {'whispercpp': {'use_gpu': False}}}
        cm, _ = self.load(data)
        self.assertEqual(cm.file_version, 2)
        self.assertEqual(cm.config['misc'].get('hide_status_window'), True)     # step 1->2 not run
        self.assertEqual(cm.config['model_options']['whispercpp']['device'], 'cpu')   # step 2->3 run

    def test_a_newer_file_is_merged_unchanged_apart_from_the_version_key(self):
        cm, _ = self.load({'schema_version': 99, 'misc': {'hide_status_window': True},
                           'from_the_future': {'a': 1}})
        self.assertNotIn('schema_version', cm.config)
        self.assertEqual(cm.config['from_the_future'], {'a': 1})
        self.assertEqual(cm.config['misc']['hide_status_window'], True)
        self.assertEqual(cm.pending_questions, [])


class NoticeSpec(Case):
    """The notices are looked up in the catalogue (context 'config_upgrade') at the moment they
    are asked for; the stub below stands in for the installed translator."""

    def stub(self, calls):
        def fake(context, text, disambiguation=None, n=-1):
            calls.append((context, text))
            return 'T:' + text
        return mock.patch.object(QCoreApplication, 'translate', staticmethod(fake))

    def catalogue_sources(self):
        root = ET.parse(TRANSLATIONS).getroot()
        return {m.findtext('source') for c in root.iter('context')
                if c.findtext('name') == 'config_upgrade' for m in c.iter('message')}

    def test_nothing_to_say_means_no_notices(self):
        cm = self.fresh()
        self.assertEqual(ConfigManager.get_notices(), [])
        self.assertEqual(cm.notices(), [])

    def test_the_newer_notice_comes_first_then_the_pending_one(self):
        cm = self.fresh()
        cm.read_only, cm.file_version, cm.pending_questions = True, 9, ['q']
        calls = []
        with self.stub(calls):
            notices = ConfigManager.get_notices()
        self.assertEqual(len(notices), 2)
        self.assertEqual([c for c, _ in calls], ['config_upgrade', 'config_upgrade'])
        self.assertTrue(notices[0].startswith('T:') and notices[1].startswith('T:'))
        self.assertIn('9', notices[0])
        self.assertIn(str(config_models.SCHEMA_VERSION), notices[0])
        self.assertNotIn('9', notices[1].replace(str(config_models.SCHEMA_VERSION), ''))

    def test_the_source_texts_are_the_catalogue_keys_so_they_must_not_change(self):
        cm = self.fresh()
        cm.read_only, cm.file_version, cm.pending_questions = True, 9, ['q']
        calls = []
        with self.stub(calls):
            ConfigManager.get_notices()
        catalogue = self.catalogue_sources()
        self.assertGreaterEqual(len(catalogue), 2, 'control: the catalogue was read')
        for context, text in calls:
            self.assertIn(text, catalogue)
        self.assertIn('{file}', calls[0][1])
        self.assertIn('{program}', calls[0][1])
        self.assertNotIn('{', calls[1][1])

    def test_the_translated_text_is_what_gets_the_two_versions_filled_in(self):
        cm = self.fresh()
        cm.read_only, cm.file_version = True, 9

        def fake(context, text, disambiguation=None, n=-1):
            return 'file {file} / program {program}'
        with mock.patch.object(QCoreApplication, 'translate', staticmethod(fake)):
            self.assertEqual(ConfigManager.get_notices(),
                             [f'file 9 / program {config_models.SCHEMA_VERSION}'])

    def test_the_refusal_to_save_carries_the_same_translated_text(self):
        cm = self.fresh()
        cm.read_only, cm.file_version = True, 9
        calls = []
        with self.stub(calls), self.assertRaises(ConfigReadOnlyError) as caught:
            cm.save_config(self.cfg)
        self.assertTrue(str(caught.exception).startswith('T:'))
        self.assertEqual(calls[0][0], 'config_upgrade')
        self.assertFalse(os.path.exists(self.cfg))


class AnswerUpgradeSpec(Case):
    def setUp(self):
        super().setUp()
        self.with_asking_step()

    def test_the_order_is_remember_answers_then_reload_then_save(self):
        cm = self.load({})[0]
        events = []
        with mock.patch.object(ConfigManager, 'reload_config',
                               side_effect=lambda: events.append(('reload', dict(cm.upgrade_answers)))), \
                mock.patch.object(ConfigManager, 'save_config',
                                  side_effect=lambda: events.append(('save',))):
            ConfigManager.answer_upgrade({'v4.speed': 'fast'})
        self.assertEqual(events, [('reload', {'v4.speed': 'fast'}), ('save',)])

    def test_answers_accumulate_across_calls(self):
        cm = self.load({})[0]
        with mock.patch.object(ConfigManager, 'reload_config'), \
                mock.patch.object(ConfigManager, 'save_config'):
            ConfigManager.answer_upgrade({'a': 1})
            ConfigManager.answer_upgrade({'b': 2})
        self.assertEqual(cm.upgrade_answers, {'a': 1, 'b': 2})

    def test_a_read_only_file_is_refused_before_anything_is_remembered(self):
        cm = self.load({'schema_version': 99})[0]
        with mock.patch.object(ConfigManager, 'reload_config') as reload_, \
                mock.patch.object(ConfigManager, 'save_config') as save, \
                self.assertRaises(ConfigReadOnlyError):
            ConfigManager.answer_upgrade({'v4.speed': 'fast'})
        self.assertEqual(cm.upgrade_answers, {})
        reload_.assert_not_called()
        save.assert_not_called()

    def test_an_answer_that_is_not_one_of_the_options_counts_as_answered_and_the_default_is_used(self):
        cm = self.load({})[0]
        ConfigManager.answer_upgrade({'v4.speed': 'warp'})
        self.assertEqual(cm.get_upgrade_state().pending, [])
        self.assertEqual(cm.config['speed_mode'], 'slow')
        with open(self.cfg, encoding='utf-8') as f:
            self.assertEqual(yaml.safe_load(f)['speed_mode'], 'slow')

    def test_a_failing_save_propagates_and_nothing_is_answered(self):
        cm = self.load({})[0]
        asked = [question.id for question in cm.pending_questions]
        with mock.patch.object(ConfigManager, 'save_config', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                ConfigManager.answer_upgrade({'v4.speed': 'fast'})
        # #400: the user is told that it was not saved, so it is not in force either
        self.assertEqual(cm.upgrade_answers, {})
        self.assertEqual(cm.config['speed_mode'], 'slow')
        self.assertEqual([question.id for question in cm.pending_questions], asked)
        self.assertTrue(asked, 'the control')

    def test_unsaved_edits_are_lost_to_the_reload(self):
        cm = self.load({'misc': {'save_recordings': 2}})[0]
        ConfigManager.set_config_value(5, 'misc', 'save_recordings')
        ConfigManager.answer_upgrade({'v4.speed': 'fast'})
        self.assertEqual(cm.config['misc']['save_recordings'], 2)


class ReloadSpec(Case):
    def test_reload_starts_from_the_defaults_and_reads_the_file_again(self):
        self.write({'misc': {'save_recordings': 2}})
        cm = self.fresh()
        self.capture(cm.load_user_config)
        ConfigManager.set_config_value(5, 'misc', 'save_recordings')
        ConfigManager.set_config_value(1, 'misc', 'invented')
        self.write({'misc': {'status_indicator': False}})
        self.capture(ConfigManager.reload_config)
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), 0)
        self.assertIsNone(ConfigManager.get_config_value('misc', 'invented'))
        self.assertIs(ConfigManager.get_config_value('misc', 'status_indicator'), False)

    def test_reload_replaces_the_configuration_object(self):
        cm = self.fresh()
        old = cm.config
        self.capture(ConfigManager.reload_config)
        self.assertIsNot(cm.config, old)

    def test_the_schema_is_not_rebuilt_by_a_reload(self):
        cm = self.fresh()
        cm.schema = {'sentinel': 1}
        self.capture(ConfigManager.reload_config)
        self.assertEqual(cm.schema, {'sentinel': 1})


# ============================================================================================
# 11. console_print
# ============================================================================================

class ConsolePrintSpec(Case):
    def setUp(self):
        super().setUp()
        self.cm = self.fresh()

    def test_it_prints_the_message_as_one_line_while_the_setting_is_on(self):
        self.assertIs(self.cm.config['misc']['print_to_terminal'], False)   # the default (#310)
        self.cm.config['misc']['print_to_terminal'] = True
        _, lines = self.capture(ConfigManager.console_print, 'hello there')
        self.assertEqual(lines, ['hello there'])

    def test_it_prints_nothing_while_the_setting_is_off_and_follows_it_live(self):
        self.cm.config['misc']['print_to_terminal'] = False
        _, lines = self.capture(ConfigManager.console_print, 'hidden')
        self.assertEqual(lines, [])
        ConfigManager.set_config_value(True, 'misc', 'print_to_terminal')
        _, lines = self.capture(ConfigManager.console_print, 'shown')
        self.assertEqual(lines, ['shown'])

    def test_any_truthy_value_counts_as_on(self):
        self.cm.config['misc']['print_to_terminal'] = 'yes'
        _, lines = self.capture(ConfigManager.console_print, 'x')
        self.assertEqual(lines, ['x'])

    def test_the_message_is_printed_as_given_not_formatted(self):
        self.cm.config['misc']['print_to_terminal'] = True
        _, lines = self.capture(ConfigManager.console_print, 'a {b} 100%')
        self.assertEqual(lines, ['a {b} 100%'])

    def test_a_configuration_without_the_flag_raises(self):
        # [QUIRK] the lookup is not defensive once an instance exists
        del self.cm.config['misc']['print_to_terminal']
        with self.assertRaises(KeyError):
            ConfigManager.console_print('x')
        self.cm.config = {}
        with self.assertRaises(KeyError):
            ConfigManager.console_print('x')

    def test_it_is_a_class_level_call_that_works_through_the_singleton_only(self):
        ConfigManager._instance = None
        _, lines = self.capture(ConfigManager.console_print, 'x')
        self.assertEqual(lines, [])


if __name__ == '__main__':
    unittest.main()
