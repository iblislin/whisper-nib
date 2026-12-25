# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 design section 6: per-model values of the model-scoped settings, stored sparsely in the same
file under `model_overrides`, keyed by the model id. The resolution has three layers and the
recommendations are NOT one of them:

    built-in default  <  the user's global value  <  the user's override for the model in use

plus, while profiles/ still exist, the profile on top (section 9). A variant id wins over its
family id. Saving puts every value back in the layer it came from; a profile value never reaches
the file. Every test works in a temp dir, never on the user's real configuration.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_overrides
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

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_models  # noqa: E402
from whisperwriter import config_upgrade  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import utils  # noqa: E402
from whisperwriter.utils import ConfigManager, ConfigReadOnlyError  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'
PROMPT = ('model_options', 'common', 'initial_prompt')
HOTWORDS = ('model_options', 'common', 'hotwords')
TEMPERATURE = ('model_options', 'common', 'temperature')
SUPPRESS = ('model_options', 'whispercpp', 'suppress_nst')
MODEL_PATH = ('model_options', 'whispercpp', 'model_path')
R32_FILE = '/m/ggml-breeze-turbo-r32.bin'       # its name before #42, of no known precision
R3_FILE = '/m/ggml-breeze-turbo-r3.bin'
WITH_R32 = {'model_options': {'local': {'backend': 'whispercpp'}, 'whispercpp': {'model_path': R32_FILE}}}
WITH_R3 = {'model_options': {'local': {'backend': 'whispercpp'}, 'whispercpp': {'model_path': R3_FILE}}}


def as_configured(path):
    """A `ConfigManager.model_resolver` for which every configured file exists."""
    return models.ModelChoice(path, 'configured') if path else models.NO_MODEL


def at(config, keys):
    return config_models.lookup(config, keys)


def deep(base, *more):
    out = yaml.safe_load(yaml.safe_dump(base))
    for extra in more:
        utils._merge_into(out, yaml.safe_load(yaml.safe_dump(extra)))
    return out


class Case(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.tmp = tempfile.mkdtemp()
        self.profiles = os.path.join(self.tmp, 'profiles')
        os.makedirs(self.profiles)
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)
        prof = mock.patch.object(utils, 'PROFILES_DIR', self.profiles)
        prof.start()
        self.addCleanup(prof.stop)
        resolver = mock.patch.object(ConfigManager, 'model_resolver', staticmethod(as_configured))
        resolver.start()
        self.addCleanup(resolver.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)

    def path(self, name='config.yaml'):
        return os.path.join(self.tmp, name)

    def write(self, data, name='config.yaml'):
        with open(self.path(name), 'w', encoding='utf-8') as f:
            if isinstance(data, str):
                f.write(data)
            else:
                yaml.safe_dump(data, f, allow_unicode=True)
        return self.path(name)

    def load(self, data, profile=''):
        path = self.write(data) if not isinstance(data, str) or '\n' in data else data
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        for target in (mock.patch('whisperwriter.app_paths.user_config_path', return_value=path),
                       mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': profile})):
            target.start()
            self.addCleanup(target.stop)
        with mock.patch('sys.stdout'):
            cm.load_user_config(path)
        return cm

    def saved(self):
        with open(self.path(), encoding='utf-8') as f:
            return yaml.safe_load(f)


class Resolution(Case):
    def test_without_overrides_the_global_value_is_used(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}}}))
        self.assertEqual(at(cm.config, PROMPT), 'G')
        self.assertEqual(cm.value_source(PROMPT), 'global')

    def test_an_untouched_setting_comes_from_the_default(self):
        cm = self.load(WITH_R32)
        self.assertEqual(cm.value_source(TEMPERATURE), 'default')

    def test_the_override_of_the_model_in_use_wins_over_the_global_value(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}},
                                      'model_overrides': {R32: {'model_options': {'common': {
                                          'initial_prompt': None}}}}}))
        self.assertIsNone(at(cm.config, PROMPT))
        self.assertEqual(cm.value_source(PROMPT), 'model')
        self.assertEqual(cm.current_model_id().family, R32)

    def test_another_models_override_is_ignored(self):
        cm = self.load(deep(WITH_R3, {'model_options': {'common': {'initial_prompt': 'G'}},
                                     'model_overrides': {R32: {'model_options': {'common': {
                                         'initial_prompt': None}}}}}))
        self.assertEqual(at(cm.config, PROMPT), 'G')

    def test_an_override_under_the_legacy_name_is_the_same_model(self):
        cm = self.load(deep(WITH_R32, {'model_overrides': {'breeze-turbo-r32': {
            'model_options': {'common': {'temperature': 0.4}}}}}))
        self.assertEqual(at(cm.config, TEMPERATURE), 0.4)
        self.assertEqual(list(cm.model_overrides), [R32])

    def test_the_variant_wins_over_the_family(self):
        data = {'model_options': {'local': {'backend': 'whispercpp'},
                                  'whispercpp': {'model_path': '/m/ggml-whisper-turbo-zhtw-r3.2-q8_0.bin'}},
                'model_overrides': {
                    R32: {'model_options': {'whispercpp': {'suppress_nst': False},
                                            'common': {'temperature': 0.2}}},
                    R32 + '-q8_0': {'model_options': {'whispercpp': {'suppress_nst': True}}}}}
        cm = self.load(data)
        self.assertIs(at(cm.config, SUPPRESS), True)       # the variant
        self.assertEqual(at(cm.config, TEMPERATURE), 0.2)   # the family, where the variant is silent

    def test_the_profile_is_on_top_of_everything(self):
        with open(os.path.join(self.profiles, 'p.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump({'model_options': {'whispercpp': {'model_path': R32_FILE},
                                              'common': {'initial_prompt': 'P'}}}, f)
        cm = self.load({'model_options': {'common': {'initial_prompt': 'G'}},
                        'model_overrides': {R32: {'model_options': {'common': {
                            'initial_prompt': 'M', 'temperature': 0.3}}}}}, profile='p')
        self.assertEqual(at(cm.config, PROMPT), 'P')
        self.assertEqual(cm.value_source(PROMPT), 'profile')
        # the profile chose the model, so the model's other override applies
        self.assertEqual(at(cm.config, TEMPERATURE), 0.3)

    def test_only_model_scoped_settings_are_taken_from_an_override(self):
        cm = self.load(deep(WITH_R32, {'model_overrides': {R32: {
            'model_options': {'whispercpp': {'device': 'cpu'}, 'common': {'temperature': 0.5}},
            'misc': {'save_recordings': 1}}}}))
        self.assertEqual(at(cm.config, ('model_options', 'whispercpp', 'device')), 'gpu')
        self.assertEqual(at(cm.config, ('misc', 'save_recordings')),
                         config_models.Config().misc.save_recordings)
        self.assertEqual(cm.model_overrides, {R32: {'model_options': {'common': {'temperature': 0.5}}}})

    def test_an_invalid_override_value_is_dropped(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'temperature': 0.1}},
                                      'model_overrides': {R32: {'model_options': {'common': {
                                          'temperature': 7}}}}}))
        self.assertEqual(at(cm.config, TEMPERATURE), 0.1)
        self.assertEqual(cm.model_overrides, {})

    def test_a_hotwords_override_may_be_a_legacy_comma_string(self):
        cm = self.load(deep(WITH_R32, {'model_overrides': {R32: {'model_options': {'common': {
            'hotwords': 'a, b'}}}}}))
        self.assertEqual(at(cm.config, HOTWORDS), ['a', 'b'])


class OldFilesLoadUnchanged(Case):
    def test_a_version_four_file_without_overrides_loads_as_before(self):
        data = {'schema_version': 4, 'model_options': {'common': {'initial_prompt': 'x'}}}
        cm = self.load(data)
        self.assertEqual(at(cm.config, PROMPT), 'x')
        self.assertEqual(cm.model_overrides, {})
        self.assertNotIn('model_overrides', cm.config)
        self.assertNotIn('model_reviews', cm.config)

    def test_a_version_four_program_reads_a_version_five_file_read_only(self):
        data = deep(WITH_R32, {'schema_version': 5, 'model_overrides': {R32: {
            'model_options': {'common': {'temperature': 0.4}}}}})
        with mock.patch.object(config_upgrade, 'STEPS', config_upgrade.STEPS[:3]), \
                mock.patch.object(config_models, 'SCHEMA_VERSION', 4):
            cm = self.load(data)
            self.assertTrue(cm.read_only)
            with self.assertRaises(ConfigReadOnlyError):
                ConfigManager.save_config()


class Saving(Case):
    def test_globals_and_overrides_go_back_where_they_were(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}},
                                      'model_overrides': {R32: {'model_options': {'common': {
                                          'initial_prompt': None}}}}}))
        ConfigManager.save_config()
        saved = self.saved()
        self.assertEqual(at(saved, PROMPT), 'G')
        self.assertEqual(saved['model_overrides'],
                         {R32: {'model_options': {'common': {'initial_prompt': None}}}})
        again = self.load(self.path())
        self.assertEqual(at(again.config, PROMPT), None)
        self.assertEqual(cm.model_overrides, again.model_overrides)

    def test_no_overrides_no_key(self):
        self.load(WITH_R32)
        ConfigManager.save_config()
        self.assertNotIn('model_overrides', self.saved())
        self.assertNotIn('model_reviews', self.saved())

    def test_a_legacy_override_key_is_saved_under_the_current_name(self):
        self.load(deep(WITH_R32, {'model_overrides': {'breeze-turbo-r32': {
            'model_options': {'common': {'temperature': 0.4}}}}}))
        ConfigManager.save_config()
        self.assertEqual(list(self.saved()['model_overrides']), [R32])

    def test_a_profile_value_never_reaches_the_file(self):
        with open(os.path.join(self.profiles, 'p.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump({'model_options': {'whispercpp': {'model_path': R32_FILE},
                                              'common': {'initial_prompt': 'P'}}}, f)
        self.load({'model_options': {'common': {'initial_prompt': 'G'}},
                   'model_overrides': {R32: {'model_options': {'common': {'temperature': 0.3}}}}},
                  profile='p')
        ConfigManager.save_config()
        saved = self.saved()
        self.assertEqual(at(saved, PROMPT), 'G')
        self.assertIsNone(at(saved, MODEL_PATH))
        self.assertEqual(at(saved, TEMPERATURE), 0.0)
        self.assertEqual(saved['model_overrides'][R32]['model_options']['common'],
                         {'temperature': 0.3})

    def test_reviews_are_kept(self):
        reviews = {R32: {'accepted': {'model_options.common.initial_prompt': None},
                         'declined': {}}}
        cm = self.load(deep(WITH_R32, {'model_reviews': reviews}))
        self.assertEqual(cm.model_reviews, reviews)
        ConfigManager.save_config()
        self.assertEqual(self.saved()['model_reviews'], reviews)


class Editing(Case):
    """set_config_values writes a CHANGED model-scoped value to the layer that provides it now."""

    def overridden(self):
        return self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}},
                                        'model_overrides': {R32: {'model_options': {'common': {
                                            'initial_prompt': 'M'}}}}}))

    def test_a_change_to_an_overridden_value_changes_the_override(self):
        cm = self.overridden()
        ConfigManager.set_config_value('M2', *PROMPT)
        self.assertEqual(at(cm.config, PROMPT), 'M2')
        self.assertEqual(cm.model_overrides[R32]['model_options']['common']['initial_prompt'], 'M2')
        self.assertEqual(cm.global_value(PROMPT), 'G')

    def test_a_change_to_a_global_value_changes_the_global(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}}}))
        ConfigManager.set_config_value('G2', *PROMPT)
        self.assertEqual(cm.global_value(PROMPT), 'G2')
        self.assertEqual(cm.model_overrides, {})

    def test_switching_the_model_switches_the_values(self):
        cm = self.overridden()
        ConfigManager.set_config_value(R3_FILE, *MODEL_PATH)
        self.assertEqual(at(cm.config, PROMPT), 'G')
        ConfigManager.set_config_value(R32_FILE, *MODEL_PATH)
        self.assertEqual(at(cm.config, PROMPT), 'M')

    def test_an_unchanged_scoped_value_in_a_batch_with_a_model_switch_is_not_copied(self):
        # the settings window applies the whole form: the old model's value must not leak
        cm = self.overridden()
        ConfigManager.set_config_values([
            (MODEL_PATH, R3_FILE),
            (PROMPT, 'M')])
        self.assertEqual(at(cm.config, PROMPT), 'G')
        self.assertEqual(cm.global_value(PROMPT), 'G')

    def test_scope_model_makes_an_override_from_the_current_value(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}}}))
        ConfigManager.set_scope(PROMPT, 'model')
        self.assertEqual(cm.value_source(PROMPT), 'model')
        ConfigManager.set_config_value('M', *PROMPT)
        self.assertEqual(cm.global_value(PROMPT), 'G')
        self.assertEqual(at(cm.config, PROMPT), 'M')

    def test_reset_to_global_removes_the_override(self):
        cm = self.overridden()
        ConfigManager.reset_to_global(PROMPT)
        self.assertEqual(at(cm.config, PROMPT), 'G')
        self.assertEqual(cm.model_overrides, {})
        self.assertEqual(cm.value_source(PROMPT), 'global')

    def test_a_refused_batch_leaves_the_layers_alone(self):
        cm = self.overridden()
        with self.assertRaises(ValueError):
            ConfigManager.set_config_values([(PROMPT, 'M3'), (TEMPERATURE, 9.0)])
        self.assertEqual(cm.model_overrides[R32]['model_options']['common']['initial_prompt'], 'M')
        self.assertEqual(at(cm.config, PROMPT), 'M')

    def test_set_model_override_for_another_model_does_not_touch_the_effective_value(self):
        cm = self.load(deep(WITH_R3, {'model_options': {'common': {'initial_prompt': 'G'}}}))
        ConfigManager.set_model_override(R32, PROMPT, None)
        self.assertEqual(at(cm.config, PROMPT), 'G')
        self.assertEqual(cm.model_overrides, {R32: {'model_options': {'common': {'initial_prompt': None}}}})

    def test_set_model_override_for_the_model_in_use_applies_now(self):
        cm = self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}}}))
        ConfigManager.set_model_override(R32, PROMPT, None)
        self.assertIsNone(at(cm.config, PROMPT))

    def test_set_model_override_refuses_a_setting_that_is_not_model_scoped(self):
        self.load(WITH_R32)
        with self.assertRaises(ValueError):
            ConfigManager.set_model_override(R32, ('misc', 'save_recordings'), 3)


class MalformedSections(Case):
    """A file whose model_options (or a section of it) is null or not a mapping loaded before
    the per-model layer without crashing (the section stayed as it was, docs/rewrite-specs/
    utils.md section 6); it still must."""

    def test_an_empty_common_section(self):
        cm = self.load('model_options:\n  common:\n')
        self.assertIsNone(cm.config['model_options']['common'])

    def test_model_options_null(self):
        cm = self.load('model_options: null\n')
        self.assertIsNone(cm.config['model_options'])
        self.assertIsNone(cm.current_model_id())

    def test_model_options_a_number(self):
        cm = self.load('model_options: 5\n')
        self.assertEqual(cm.config['model_options'], 5)
        self.assertIsNone(cm.current_model_id())

    def test_a_scalar_local_section(self):
        cm = self.load('model_options:\n  local: 3\n')
        self.assertEqual(cm.config['model_options']['local'], 3)


class InvalidScopedValuesAreReported(Case):
    """A model-scoped setting the file gives a refused value is reported like any other:
    printed, in get_problems(), and the default is used."""

    def load_printing(self, data):
        import contextlib
        import io
        out = io.StringIO()
        path = self.write(data)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        with contextlib.redirect_stdout(out), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''}):
            cm.load_user_config(path)
        return cm, out.getvalue()

    def test_a_global_value(self):
        cm, said = self.load_printing(deep(WITH_R3, {'model_options': {'common': {'temperature': 7}}}))
        self.assertIn('Configuration problem at model_options.common.temperature', said)
        self.assertIn('using the default 0.0', said)
        self.assertIn('model_options.common.temperature', [p for p, _ in cm.problems])
        self.assertEqual(at(cm.config, TEMPERATURE), 0.0)
        self.assertEqual(cm.global_value(TEMPERATURE), 0.0)

    def test_a_global_value_hidden_by_an_override_is_still_reported_and_not_reset(self):
        cm, said = self.load_printing(deep(WITH_R32, {
            'model_options': {'common': {'temperature': 7}},
            'model_overrides': {R32: {'model_options': {'common': {'temperature': 0.4}}}}}))
        self.assertIn('Configuration problem at model_options.common.temperature', said)
        self.assertIn('model_options.common.temperature', [p for p, _ in cm.problems])
        self.assertEqual(at(cm.config, TEMPERATURE), 0.4)
        self.assertEqual(cm.global_value(TEMPERATURE), 0.0)


class EditingWithABaseline(Case):
    """The settings window passes what the form was loaded with: a value equal to it is
    unchanged, even when the model in use changed meanwhile (a download, #13 review 1)."""

    def overridden(self):
        return self.load(deep(WITH_R32, {'model_options': {'common': {'initial_prompt': 'G'}},
                                        'model_overrides': {R32: {'model_options': {'common': {
                                            'temperature': 0.3}}}}}))

    def test_a_stale_form_value_is_not_written_after_the_model_changed(self):
        cm = self.overridden()
        cm.config['model_options']['whispercpp']['model_path'] = R3_FILE
        self.assertTrue(ConfigManager.refresh_model())
        self.assertEqual(at(cm.config, TEMPERATURE), 0.0)
        # the form still shows r32's 0.3; the user changed something else
        ConfigManager.set_config_values([(TEMPERATURE, 0.3), (('misc', 'save_recordings'), 5)],
                                         baseline={TEMPERATURE: 0.3})
        self.assertEqual(cm.global_value(TEMPERATURE), 0.0)
        self.assertEqual(at(cm.config, TEMPERATURE), 0.0)
        self.assertEqual(list(cm.model_overrides), [R32])

    def test_an_edit_and_a_model_switch_in_one_apply_go_to_the_old_models_override(self):
        # ruling 5: the edit lands in the layer it was displayed from, then the model switches
        cm = self.overridden()
        ConfigManager.set_config_values([
            (MODEL_PATH, R3_FILE),
            (TEMPERATURE, 0.5)], baseline={TEMPERATURE: 0.3})
        self.assertEqual(cm.override_value(R32, TEMPERATURE), 0.5)
        self.assertEqual(cm.global_value(TEMPERATURE), 0.0)
        self.assertEqual(at(cm.config, TEMPERATURE), 0.0)      # r3 now: the global value

    def test_an_edit_and_a_model_switch_go_to_the_global_value_without_an_override(self):
        cm = self.overridden()
        ConfigManager.set_config_values([
            (MODEL_PATH, R3_FILE),
            (PROMPT, 'X')], baseline={PROMPT: 'G'})
        self.assertEqual(cm.global_value(PROMPT), 'X')
        self.assertEqual(at(cm.config, PROMPT), 'X')
        self.assertEqual(cm.override_value(R32, PROMPT, 'none'), 'none')


if __name__ == '__main__':
    unittest.main()
