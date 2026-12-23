# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The pydantic config models (src/whisperwriter/config_models.py) against the rc.3 settings (key, default, type
and UI metadata), plus loading, validation, applicability, conflicts and persistence. One test
class per entry of docs/config-pydantic-test-list.md; expected values come from the rc.3
settings fixture or are written by hand, never from the models themselves.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_config_models
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation

# The rc.3 settings as plain data ({dotted path: {value, type, min, max, options, ...}}, no
# description text), frozen as a fixture when the app stopped reading its YAML schema: the
# reference the models must keep reproducing (cycle K).
RC3_SETTINGS = os.path.join(REPO, 'tests', 'fixtures', 'config_rc3_settings.json')


def entries(schema):
    """{dotted path: entry} for every setting of a schema in the rc.3 YAML's shape."""
    out = {}

    def walk(node, trail):
        for key, value in node.items():
            if isinstance(value, dict) and 'value' in value:
                out['.'.join(trail + (key,))] = value
            elif isinstance(value, dict):
                walk(value, trail + (key,))
    walk(schema, ())
    return out


# rc.3 settings the models no longer have (rc.5 item 10 merged them into misc.status_indicator;
# config_models.migrate_stored carries an old file over): rc3_entries() leaves them out.
REMOVED_SINCE_RC3 = ('misc.hide_status_window', 'misc.recording_indicator',
                     'model_options.whispercpp.use_gpu')    # rc.6 item 6: became device


# rc.8 item 3: the four list settings were comma-separated strings in rc.3; they are lists of the
# same items now (configuration schema 4). Only their type and the form of their default differ.
LISTS_SINCE_RC3 = ('model_options.common.hotwords', 'recording_options.activation_key',
                   'post_processing.replacements', 'post_processing.opencc_keep')


def as_list(text):
    return [part.strip() for part in (text or '').split(',') if part.strip()]


# Defaults changed after rc.3: the models' value, where it is not the fixture's. #86: the API
# base URL is empty (null) and the window shows OpenAI's address as a placeholder.
CHANGED_SINCE_RC3 = {'model_options.api.base_url': None}


def rc3_entries():
    """{dotted path: entry} for every setting of the rc.3 fixture the models still have, the list
    settings in their rc.8 form (a list of the same items), the changed defaults as they are now."""
    with open(RC3_SETTINGS, encoding='utf-8') as f:
        found = json.load(f)
    assert all(path in found for path in REMOVED_SINCE_RC3)   # control: the fixture has them
    out = {path: dict(entry) for path, entry in found.items() if path not in REMOVED_SINCE_RC3}
    for path, value in CHANGED_SINCE_RC3.items():
        assert out[path]['value'] != value     # control: the fixture still has the old default
        out[path]['value'] = value
    for path in LISTS_SINCE_RC3:
        assert out[path]['type'] == 'str' and 'list' in out[path]   # control: rc.3 had a string
        out[path]['type'] = 'list'
        out[path]['value'] = as_list(out[path]['value'])
    return out


def flatten(tree, trail=()):
    out = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(flatten(value, trail + (key,)))
        else:
            out['.'.join(trail + (key,))] = value
    return out


# rc.6 item 9: the lowest value the models take for these, where it is below the rc.3 minimum
# (the number in the window still starts at the rc.3 minimum: -1 is the 「不限」 toggle's).
UNLIMITED_SINCE_RC3 = {'misc.save_recordings': -1}

# Settings added after rc.3, with their defaults: every parity test below expects exactly
# the rc.3 keys plus these (rc.4 wave D: the recordings and log folders, null = default).
ADDED_SINCE_RC3 = {'misc.recordings_dir': None, 'misc.log_dir': None,
                   'misc.ui_language': 'auto',   # rc.4 wave F: the interface language
                   'recording_options.use_previous_context': True,    # rc.5 item 12
                   'misc.status_indicator': True,                     # rc.5 item 10
                   'correction_popup.history_length': 100,            # rc.5 item 25
                   'model_options.whispercpp.device': 'gpu',          # rc.6 item 6
                   'misc.status_position': 'top',                     # rc.8 item 4
                   'misc.playful_status_text': True,                  # 0.2.2 #70
                   'misc.status_opacity': 80,                         # 0.2.2 #10
                   'post_processing.fullwidth_comma': True,           # postproc, 2026-12-10
                   'post_processing.numerals_to_digits': True,        # #5, 2026-12-18
                   'post_processing.paste_key_hold_ms': 50,           # #184, 2026-12-20
                   'post_processing.exact_replace': False,            # #85, 2026-12-23
                   'misc.streaming_partials': False,                  # #66 M0, 2026-12-11
                   'misc.whisper_stream_preview': True,               # #71; on by default: #235
                   'model_options.whispercpp.stream_precision': 'q8_0',   # #208, 2026-12-22
                   'misc.transcript_font': 'label',                   # #89
                   'misc.transcript_typing_ms': 20,                   # 2026-12-14
                   'misc.transcript_box_width': 100,                  # #254
                   'misc.status_place.x': 0.5,                        # #254 (one mapping
                   'misc.status_place.y': 0.0,                        # setting, two leaves)
                   'misc.status_style': 'bar',                        # #255, 2026-12-23
                   'misc.status_style_custom': False,                 # #255
                   'misc.status_waveform': 'time',                    # #255
                   'misc.status_ripples': True,                       # #255
                   'misc.status_ripple_waves': 0,                     # #255
                   'misc.status_ripples_follow_voice': False,         # #255
                   'recording_options.max_duration': 300000,          # 0.2.1 #60
                   'recording_options.normalise_audio': True,         # #83
                   'misc.recording_quality': 'original',              # #247, 2026-12-23
                   'misc.transcripts_low_priority': True}             # #79


class K1KeysAndDefaults(unittest.TestCase):
    def test_every_yaml_key_exists_in_the_models_with_the_same_default(self):
        from whisperwriter.config_models import Config
        expected = {path: (e['value'], type(e['value'])) for path, e in rc3_entries().items()}
        # Control: the reference really was read (hand count: 24 + 7 + 11 + 5 + 1 + 2, less the two settings rc.5 merged and use_gpu, which rc.6 made `device`).
        self.assertEqual(len(expected), 47)
        expected.update({p: (v, type(v)) for p, v in ADDED_SINCE_RC3.items()})
        got = {path: (v, type(v)) for path, v in flatten(Config().model_dump()).items()}
        self.assertEqual(got, expected)


def generated_entries():
    """{dotted path: entry} of the schema the models generate, in the YAML's shape."""
    from whisperwriter.config_models import ui_schema
    return entries(ui_schema())


# Every entry key of the fixture except value (K1) and enabled_when (K3).
K2_KEYS = ('type', 'min', 'max', 'step', 'decimals', 'suffix', 'options', 'options_from',
           'suggestions', 'rows', 'list', 'hotkey', 'path', 'secret', 'format', 'display_after')


class K2TypesAndMetadata(unittest.TestCase):
    def test_every_key_has_the_same_type_range_options_and_ui_metadata(self):
        reference = rc3_entries()
        known = {k for e in reference.values() for k in e} - {'value', 'enabled_when'}
        self.assertEqual(known, set(K2_KEYS))   # control: no YAML metadata key goes unchecked
        expected = {p: {k: e[k] for k in K2_KEYS if k in e} for p, e in reference.items()}
        for path, low in UNLIMITED_SINCE_RC3.items():
            expected[path]['min'] = low
        # rc.6 item 12: save_recordings shows on the correction tab, right after the list length
        expected['misc.save_recordings']['display_after'] = 'correction_popup.history_length'
        # 0.2.1 #33: the sound device is shown before the recording mode (the mode sits next to
        # the silence and minimum durations it governs); the declaration order stays
        expected['recording_options.sound_device']['display_after'] = 'input_backend'
        # (0.2.1 #59 placed VAD filter after the whispercpp model path with display_after; #53
        # put it in the shared Decoding section instead, so it carries none)
        expected['model_options.local.vad_filter'].pop('display_after', None)
        # a CTranslate2 model is a folder, not a file: it is checked as a model folder
        # (app_paths.model_dir_problem), where rc.3 declared it a file
        expected['model_options.local.model_path']['path'] = 'model_dir'
        # 0.2.1 #59: use_api opens the Model tab (declaration order, no display_after)
        del expected['model_options.use_api']['display_after']
        # #51: every compute type CTranslate2 accepts is valid (older files keep loading); the
        # ones offered follow Device (option_when), the rest are never offered
        expected['model_options.local.compute_type']['options'] = [
            'default', 'float16', 'int8_float16', 'int8', 'float32', 'bfloat16',
            'int8_bfloat16', 'int8_float32', 'int16', 'auto']
        got = {p: {k: e[k] for k in K2_KEYS if k in e} for p, e in generated_entries().items()
               if p not in ADDED_SINCE_RC3 and f'{p}.x' not in ADDED_SINCE_RC3}    # (a place)
        self.assertEqual(got, expected)


class K3EnabledWhenBecomesAppliesWhen(unittest.TestCase):
    def test_every_enabled_when_is_an_applies_when_condition(self):
        reference = {p: e['enabled_when'] for p, e in rc3_entries().items() if 'enabled_when' in e}
        # Control (hand count): cjk_latin_spacing, opencc_keep, opencc_config.
        self.assertEqual(len(reference), 3)
        generated = generated_entries()
        from whisperwriter.i18n import translate
        for path, condition in reference.items():
            # rc.4 wave F: the reason is an English source text now; the rc.3 zh-TW reason is
            # its translation, give or take the field names (Language is 「語言」 in zh_TW)
            got = [dict(c, reason=None) for c in generated[path].get('applies_when', [])]
            self.assertIn(dict(condition, reason=None), got, path)
            reasons = [translate('config_models', c['reason'])
                       for c in generated[path]['applies_when']]
            self.assertTrue(any(condition['reason'].replace('Language ', '語言') == r
                                for r in reasons), (path, reasons))


class K4Descriptions(unittest.TestCase):
    # rc.4 wave D (item 13) rewrote the descriptions in our own words, so the fixture carries
    # none; test_config_rc4d.R1 checks that none reuses an upstream sentence.
    def test_every_rc3_setting_still_has_a_description(self):
        reference = rc3_entries()
        self.assertGreater(len(reference), 40, 'control: the reference was read')
        got = generated_entries()
        self.assertEqual([p for p in reference if not got[p].get('description')], [])


# A user config with a value of every shape: non-default scalars, a falsy value, a null, a
# whole section left out (updates) and a key the schema does not know.
SAMPLE_USER_CONFIG = {
    'model_options': {
        'use_api': False,
        'common': {'language': 'zh', 'temperature': 0.2, 'hotwords': 'Kafka, GitLab'},
        'local': {'model': 'large-v3-turbo', 'device': 'cuda', 'vad_filter': True,
                  'backend': 'whispercpp'},
        'whispercpp': {'device': 'cpu', 'threads': 8, 'flash_attn': 'off'},
    },
    'recording_options': {'activation_key': 'f13, ctrl+shift+space', 'sample_rate': 16000,
                          'sound_device': None, 'recording_mode': 'press_to_toggle'},
    'post_processing': {'replacements': 'Darker=>Docker, ~cloud code=>Claude Code',
                        'opencc_config': 's2tw', 'add_trailing_space': False},
    'misc': {'save_recordings': 3, 'unknown_future_key': 'kept'},
}


def with_lists(tree):
    """`tree` with the four list settings (when they are strings, as a hand-written file or
    SAMPLE_USER_CONFIG has them) as the lists of items the loader makes of them."""
    import copy
    out = copy.deepcopy(tree)
    for path in LISTS_SINCE_RC3:
        *parents, leaf = path.split('.')
        node = out
        for key in parents:
            node = node.get(key, {})
        if isinstance(node.get(leaf), str):
            node[leaf] = as_list(node[leaf])
    return out


def deep_merged(base, overrides):
    """base deep-updated by overrides, as rc.3's ConfigManager.load_user_config did."""
    import copy
    out = copy.deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merged(out[key], value)
        else:
            out[key] = value
    return out


def current_defaults():
    """rc3_defaults() plus the settings added since (ADDED_SINCE_RC3)."""
    tree = rc3_defaults()
    for path, value in ADDED_SINCE_RC3.items():
        *parents, leaf = path.split('.')
        node = tree
        for key in parents:
            node = node.setdefault(key, {})
        node[leaf] = value
    return tree


def rc3_defaults():
    """The default config the rc.3 schema describes, nested: {category: {...: value}}."""
    tree = {}
    for path, entry in rc3_entries().items():
        node = tree
        *parents, leaf = path.split('.')
        for key in parents:
            node = node.setdefault(key, {})
        node[leaf] = entry['value']
    return tree


class FacadeCase(unittest.TestCase):
    """Builds a ConfigManager from a COPY of a user config in a temp dir, as the app does."""

    def setUp(self):
        import tempfile
        from unittest import mock
        from whisperwriter.utils import ConfigManager
        self.ConfigManager = ConfigManager
        self.saved_instance = ConfigManager._instance
        self.tmp = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        import shutil
        self.ConfigManager._instance = self.saved_instance
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, data, name='config.yaml'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            if isinstance(data, str):
                f.write(data)
            else:
                yaml.safe_dump(data, f, allow_unicode=True)
        return path

    def load(self, data):
        cm = self.ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.ConfigManager._instance = cm
        cm.load_user_config(self.write(data) if not isinstance(data, type(None)) else None)
        return cm

    def load_copy(self, path):
        """Load a COPY of a config file (the original is never touched); return (cm, raw)."""
        import shutil
        copy = os.path.join(self.tmp, 'copy-' + os.path.basename(path))
        shutil.copyfile(path, copy)
        with open(copy, encoding='utf-8-sig') as f:
            raw = yaml.safe_load(f)
        cm = self.ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.ConfigManager._instance = cm
        cm.load_user_config(copy)
        return cm, raw


LIVE_CONFIG = os.path.join(REPO, 'src', 'config.yaml')   # gitignored: absent on CI


class A1LiveLinuxConfig(FacadeCase):
    @unittest.skipUnless(os.path.isfile(LIVE_CONFIG), 'no live src/config.yaml here')
    def test_loads_with_no_problems_and_no_changed_values(self):
        import hashlib
        import copy
        from whisperwriter import config_upgrade
        cm, raw = self.load_copy(LIVE_CONFIG)
        self.assertEqual(cm.get_problems(), [])
        # The file may predate a schema step (e.g. rc.8's lists, version 4): the expected
        # values are what the upgrade chain makes of the file, not its raw representation.
        # The chain's own tests pin each step; this one pins that nothing ELSE changes.
        upgraded = copy.deepcopy(raw)
        config_upgrade.upgrade(upgraded)
        leaves = flatten(upgraded)
        self.assertGreater(len(leaves), 30)   # control: the file really was read
        secret = 'model_options.api.api_key'  # compared by hash, never shown in a failure
        # rc.5 item 10 folds these into misc.status_indicator at load time (its own tests
        # pin the migration); a live file written before rc.5 still carries them.
        # A file saved since rc.7 item 1 starts with `schema_version`: the file's version.
        # A file saved by rc.10's Apply may hold the old typing default 50, or the 30 of the same day,
        # which now loads as 20 (config_defaults.HISTORICAL_DEFAULTS; test_default_migration pins it).
        migrated = {'misc.hide_status_window', 'misc.recording_indicator', 'schema_version',
                    'misc.transcript_typing_ms'}
        for path, value in leaves.items():
            if path in migrated:
                continue
            got = cm.get_config_value(*path.split('.'))
            if path == secret:
                digest = lambda v: hashlib.sha256(repr(v).encode()).hexdigest()   # noqa: E731
                self.assertEqual(digest(got), digest(value), path)
            else:
                self.assertEqual((got, type(got)), (value, type(value)), path)


class A3MissingSections(FacadeCase):
    def test_a_config_without_whole_sections_gets_their_defaults(self):
        cm = self.load({'misc': {'save_recordings': 5}})
        self.assertEqual(cm.get_problems(), [])
        # Hand-written from the rc.3 YAML.
        self.assertEqual(cm.get_config_section('updates'), {'auto_check': True, 'channel': 'stable'})
        self.assertEqual(cm.get_config_section('correction_popup'),
                         {'hotkey': 'win+q', 'history_length': 100})
        self.assertEqual(cm.get_config_section('model_options', 'whispercpp'), {
            'server_path': None, 'model_path': None, 'vad_model_path': None, 'device': 'gpu',
            'flash_attn': 'auto', 'threads': 4, 'stream_precision': 'q8_0',
            'suppress_nst': True, 'extra_args': None})
        self.assertEqual(cm.get_config_value('misc', 'save_recordings'), 5)
        self.assertIs(cm.get_config_value('misc', 'print_to_terminal'), True)


class A4UnknownKeysSurvive(FacadeCase):
    def test_unknown_keys_survive_load_then_save(self):
        data = deep_merged(SAMPLE_USER_CONFIG, {
            'future_section': {'a': 1, 'nested': {'b': [1, 2]}},
            'model_options': {'whispercpp': {'future_flag': True}}})
        cm = self.load(data)
        self.assertEqual(cm.get_problems(), [])
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        self.assertEqual(saved['future_section'], {'a': 1, 'nested': {'b': [1, 2]}})
        self.assertIs(saved['model_options']['whispercpp']['future_flag'], True)
        self.assertEqual(saved['misc']['unknown_future_key'], 'kept')


class A5ProfileOverlay(FacadeCase):
    def test_a_profile_applies_on_top_and_is_not_saved(self):
        from unittest import mock
        from whisperwriter import utils
        profiles = os.path.join(self.tmp, 'profiles')
        os.makedirs(profiles)
        self.write({'model_options': {'local': {'model': 'small'},
                                      'whispercpp': {'threads': 2}}},
                   os.path.join('profiles', 'fast.yaml'))
        with mock.patch.object(utils, 'PROFILES_DIR', profiles), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'fast'}):
            cm = self.load(SAMPLE_USER_CONFIG)
        self.assertEqual(cm.get_problems(), [])
        self.assertEqual(cm.get_config_value('model_options', 'local', 'model'), 'small')
        self.assertEqual(cm.get_config_value('model_options', 'whispercpp', 'threads'), 2)
        self.assertEqual(cm.get_config_value('model_options', 'local', 'device'), 'cuda')
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        # The base values come back, not the profile's.
        self.assertEqual(saved['model_options']['local']['model'], 'large-v3-turbo')
        self.assertEqual(saved['model_options']['whispercpp']['threads'], 8)


class A6WronglyTypedValue(FacadeCase):
    def test_reported_with_its_path_and_replaced_by_the_default(self):
        cm = self.load({'recording_options': {'sample_rate': 'fast', 'min_duration': 200}})
        self.assertEqual([p for p, _ in cm.get_problems()], ['recording_options.sample_rate'])
        self.assertEqual(cm.get_config_value('recording_options', 'sample_rate'), 16000)
        self.assertEqual(cm.get_config_value('recording_options', 'min_duration'), 200)


class A7NullMeansDefault(FacadeCase):
    def test_null_language_and_sound_device_load_as_null(self):
        cm = self.load({'model_options': {'common': {'language': None}},
                        'recording_options': {'sound_device': None}})
        self.assertEqual(cm.get_problems(), [])
        self.assertIsNone(cm.get_config_value('model_options', 'common', 'language'))
        self.assertIsNone(cm.get_config_value('recording_options', 'sound_device'))


class A8UnquotedOnOff(FacadeCase):
    def test_flash_attn_off_as_a_yaml_boolean_loads_and_keeps_its_value(self):
        cm = self.load('model_options:\n  whispercpp:\n    flash_attn: off\n')
        self.assertEqual(cm.get_problems(), [])
        self.assertIs(cm.get_config_value('model_options', 'whispercpp', 'flash_attn'), False)
        cm = self.load('model_options:\n  whispercpp:\n    flash_attn: on\n')
        self.assertEqual(cm.get_problems(), [])
        self.assertIs(cm.get_config_value('model_options', 'whispercpp', 'flash_attn'), True)


class B1Ranges(unittest.TestCase):
    def test_every_number_rejects_values_outside_its_yaml_range(self):
        from whisperwriter.config_models import field_error
        numbers = {p: e for p, e in rc3_entries().items() if e['type'] in ('int', 'float')}
        self.assertEqual(len(numbers), 7)   # control (hand count): 2 float + 5 int
        for path, e in numbers.items():
            keys = path.split('.')
            delta = 1 if e['type'] == 'int' else 0.001
            low = UNLIMITED_SINCE_RC3.get(path, e['min'])     # rc.6 item 9: -1 is "keep all"
            self.assertIsNone(field_error(keys, e['min']), path)
            self.assertIsNone(field_error(keys, e['max']), path)
            self.assertIsNone(field_error(keys, low), path)
            self.assertIsNotNone(field_error(keys, low - delta), path)
            self.assertIsNotNone(field_error(keys, e['max'] + delta), path)
        # spelled out for two of them
        self.assertIsNotNone(field_error(['model_options', 'common', 'temperature'], 1.5))
        self.assertIsNotNone(field_error(['model_options', 'whispercpp', 'threads'], 65))


class B2Options(unittest.TestCase):
    def test_every_option_field_accepts_its_options_and_nothing_else(self):
        from whisperwriter.config_models import field_error
        fields = {p: e['options'] for p, e in rc3_entries().items() if 'options' in e}
        # control (hand count): local 4, whispercpp 1, recording 2, post 2, updates 1
        self.assertEqual(len(fields), 10)
        for path, options in fields.items():
            keys = path.split('.')
            for option in options:
                self.assertIsNone(field_error(keys, option), f'{path}={option}')
            self.assertIsNotNone(field_error(keys, 'not-an-option'), path)
        self.assertIsNotNone(field_error(['model_options', 'local', 'device'], 'rocm'))


class B3UrlFormat(unittest.TestCase):
    def test_url_fields_accept_only_http_and_https_urls(self):
        from whisperwriter.config_models import field_error
        urls = [p for p, e in rc3_entries().items() if e.get('format') == 'url']
        self.assertEqual(urls, ['model_options.api.base_url'])   # control
        keys = urls[0].split('.')
        # #86: empty (null, or an emptied field) is valid: it means OpenAI's own address
        for good in ('https://api.openai.com/v1', 'http://127.0.0.1:8000/v1', None, ''):
            self.assertIsNone(field_error(keys, good), good)
        for bad in ('ftp://example.com/v1', 'api.openai.com/v1', 'https://', '   '):
            self.assertIsNotNone(field_error(keys, bad), bad)

    def test_the_base_url_is_empty_by_default_and_its_placeholder_is_openais_address(self):
        from whisperwriter.config_models import Config
        self.assertIsNone(Config().model_options.api.base_url)
        entry = generated_entries()['model_options.api.base_url']
        self.assertIsNone(entry['value'])
        self.assertEqual(entry['placeholder'], 'https://api.openai.com/v1')


class B4ReplacementsDsl(unittest.TestCase):
    KEYS = ['post_processing', 'replacements']

    def test_what_the_dsl_parser_accepts_is_valid(self):
        from whisperwriter.config_models import field_error
        for spec in (None, 'Darker=>Docker, 收按=>提案', '~cloud code=>Claude Code',
                     'a=>b,'):   # a trailing comma's empty item carries nothing (as the UI)
            self.assertIsNone(field_error(self.KEYS, spec), spec)

    def test_what_the_dsl_parser_reports_as_a_problem_is_rejected(self):
        from whisperwriter.config_models import field_error
        # docs/replacements-dsl.md: no '=>', an empty pattern, '~' with a non-ASCII pattern
        for spec in ('Darker', 'Darker=>Docker, =>x', '~收按=>提案'):
            self.assertIsNotNone(field_error(self.KEYS, spec), spec)


class B5ListFormatOnSave(FacadeCase):
    def test_list_fields_are_saved_as_yaml_lists_of_the_same_items(self):
        # the user's config here still holds strings (a hand-written file): the loader reads them,
        # the file written holds lists (rc.8 item 3)
        data = deep_merged(SAMPLE_USER_CONFIG, {'post_processing': {'opencc_keep': '文件, 參數'}})
        cm = self.load(data)
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        lists = [p for p, e in rc3_entries().items() if e.get('list')]
        self.assertEqual(len(lists), 4)   # control: hotwords, activation_key, replacements, opencc_keep
        expected = {'model_options.common.hotwords': ['Kafka', 'GitLab'],
                    'recording_options.activation_key': ['f13', 'ctrl+shift+space'],
                    'post_processing.replacements': ['Darker=>Docker', '~cloud code=>Claude Code'],
                    'post_processing.opencc_keep': ['文件', '參數']}
        self.assertEqual({p: flatten(saved)[p] for p in lists}, expected)


class B6HotkeyNames(unittest.TestCase):
    ACTIVATION = ['recording_options', 'activation_key']
    POPUP = ['correction_popup', 'hotkey']

    def test_activation_key_accepts_every_name_the_key_listener_produces(self):
        from whisperwriter.config_models import field_error
        from whisperwriter.key_capture import chord_name
        from whisperwriter.key_listener import KeyCode
        names = [chord_name({k}) for k in KeyCode]
        names = [n for n in names if n]          # mouse buttons have no chord name
        self.assertGreater(len(names), 80)       # control: the enum was really walked
        for name in names:
            self.assertIsNone(field_error(self.ACTIVATION, name), name)
        for chord in ('ctrl+shift+space', 'ctrl_right', 'f13, ctrl+shift+space', 'scroll_lock'):
            self.assertIsNone(field_error(self.ACTIVATION, chord), chord)

    def test_activation_key_rejects_unknown_names_and_an_empty_list(self):
        from whisperwriter.config_models import field_error
        for bad in ('ctrl+banana', 'f13, nokey', '', ' , '):
            self.assertIsNotNone(field_error(self.ACTIVATION, bad), repr(bad))

    def test_popup_hotkey_accepts_modifier_plus_letter_digit_or_f_key_only(self):
        from whisperwriter.config_models import field_error
        for good in ('win+q', 'ctrl+alt+q', 'shift+win+7', 'ctrl+f13'):
            self.assertIsNone(field_error(self.POPUP, good), good)
        for bad in ('q', 'win', 'win+space', 'win+q+w', ''):
            self.assertIsNotNone(field_error(self.POPUP, bad), repr(bad))


class B7SoundDevice(unittest.TestCase):
    def test_accepts_a_legacy_index_a_name_and_null(self):
        from whisperwriter.config_models import field_error
        keys = ['recording_options', 'sound_device']
        for value in (3, 0, 'USB Audio Device: Mic (hw:2,0)', None):
            self.assertIsNone(field_error(keys, value), repr(value))
        for value in (True, 1.5, ['a']):
            self.assertIsNotNone(field_error(keys, value), repr(value))


class B8WhatTheRc3WindowStores(unittest.TestCase):
    def test_an_emptied_api_model_is_stored_as_null_and_accepted(self):
        # rc.3: Setting.value() of an editable dropdown is `w.value() or None`, and the window
        # shows no error for an empty api.model.
        from whisperwriter.config_models import field_error
        self.assertIsNone(field_error(['model_options', 'api', 'model'], None))
        self.assertIsNone(field_error(['model_options', 'api', 'model'], 'my-endpoint-model'))


class F1RoundTrip(FacadeCase):
    def test_load_save_load_is_identity_for_every_field(self):
        first = self.load(SAMPLE_USER_CONFIG)
        before = flatten(first.config)
        out = os.path.join(self.tmp, 'saved.yaml')
        first.save_config(out)
        with open(out, encoding='utf-8') as f:
            second = self.load(f.read())
        after = flatten(second.config)
        self.assertEqual(len(before), 80)   # control: 2 (the place, x and y) + 1 (#254) + 1 (#85) + 6 (#255) + 1 (#247) + 48 + 3 (rc.4) + 3 (rc.5) + 1 (rc.8) + 1 (#60) + 1 (#70) + 1 (#10) + 1 (fullwidth_comma) + 1 (#66) + 1 (#83) + 1 (#79) + 1 (#89) + 1 (2026-12-14) + 1 (#71) + 1 (#5) + 1 (#184) + 1 (#208) + the unknown key
        self.assertEqual({p: (v, type(v)) for p, v in after.items()},
                         {p: (v, type(v)) for p, v in before.items()})


class F2SaveOnlyValid(FacadeCase):
    def test_an_invalid_value_is_never_written(self):
        cm = self.load(SAMPLE_USER_CONFIG)
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            good = f.read()
        # An edit that went around set_config_value (which already refuses it).
        cm.config['model_options']['common']['temperature'] = 5.0
        with self.assertRaises(ValueError):
            cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            self.assertEqual(f.read(), good)


class F3ReadableByRc3(FacadeCase):
    def test_the_saved_file_loads_in_rc3s_loader_to_the_same_values(self):
        cm = self.load(SAMPLE_USER_CONFIG)
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            text = f.read()
        self.assertNotIn('!!', text)   # plain YAML: no python-specific tags
        # rc.3's loader: yaml.safe_load, deep-merged over the rc.3 YAML schema's defaults.
        rc3_view = flatten(deep_merged(rc3_defaults(), yaml.safe_load(text)))
        types = {'bool': bool, 'int': int, 'float': (int, float), 'str': str, 'list': list}
        for path, entry in rc3_entries().items():
            value = rc3_view[path]
            self.assertEqual(value, cm.get_config_value(*path.split('.')), path)
            if value is not None and path != 'recording_options.sound_device':
                self.assertIsInstance(value, types[entry['type']], path)


def config_with(**overrides):
    """The rc.3 default config (nested plain dict) with {'a.b.c': value} overrides."""
    tree = rc3_defaults()
    for path, value in overrides.items():
        node = tree
        *parents, leaf = path.split('.')
        for key in parents:
            node = node[key]
        node[leaf] = value
    return tree


WHISPERCPP = {'model_options.use_api': False, 'model_options.local.backend': 'whispercpp'}


class C1FlashAttnNeedsGpu(unittest.TestCase):
    def test_flash_attn_does_not_apply_while_the_device_is_cpu(self):
        from whisperwriter.config_models import applicability
        keys = ('model_options', 'whispercpp', 'flash_attn')
        off = applicability(keys, config_with(**WHISPERCPP, **{'model_options.whispercpp.device': 'cpu'}))
        self.assertFalse(off.applies)
        self.assertFalse(off.hidden)          # greyed out, not hidden: same feature
        self.assertTrue(off.reason)           # the tooltip says why
        on = applicability(keys, config_with(**WHISPERCPP, **{'model_options.whispercpp.device': 'gpu'}))
        self.assertTrue(on.applies)


class C2OpenccNeedsChinese(unittest.TestCase):
    def test_opencc_settings_apply_only_for_zh_yue_or_auto(self):
        from whisperwriter.config_models import applicability
        for key in ('opencc_config', 'opencc_keep'):
            keys = ('post_processing', key)
            for language in ('zh', 'yue', None):
                got = applicability(keys, config_with(**{'model_options.common.language': language}))
                self.assertTrue(got.applies, (key, language))
            for language in ('en', 'ja', 'ko'):
                got = applicability(keys, config_with(**{'model_options.common.language': language}))
                self.assertEqual((got.applies, got.hidden), (False, False), (key, language))
                self.assertIn('OpenCC', got.reason)


class C3CjkSpacingNeedsHan(unittest.TestCase):
    def test_cjk_latin_spacing_applies_only_for_zh_yue_ja_or_auto(self):
        from whisperwriter.config_models import applicability
        keys = ('post_processing', 'cjk_latin_spacing')
        for language in ('zh', 'yue', 'ja', None):
            got = applicability(keys, config_with(**{'model_options.common.language': language}))
            self.assertTrue(got.applies, language)
        for language in ('en', 'ko', 'de'):
            got = applicability(keys, config_with(**{'model_options.common.language': language}))
            self.assertEqual((got.applies, got.hidden), (False, False), language)
            from whisperwriter.i18n import translate    # the reason is an English source (rc.4 wave F)
            self.assertIn('漢字', translate('config_models', got.reason))


class C4ApiVersusLocal(unittest.TestCase):
    def section_keys(self, section):
        return [tuple(p.split('.')) for p in rc3_entries() if p.startswith(f'model_options.{section}.')]

    def test_api_section_applies_only_with_use_api(self):
        from whisperwriter.config_models import applicability
        api = self.section_keys('api')
        self.assertEqual(len(api), 3)   # control
        for keys in api:
            self.assertTrue(applicability(keys, config_with(**{'model_options.use_api': True})).applies, keys)
            got = applicability(keys, config_with(**{'model_options.use_api': False}))
            self.assertEqual((got.applies, got.hidden), (False, True), keys)

    def test_local_sections_do_not_apply_with_use_api(self):
        from whisperwriter.config_models import applicability
        local = self.section_keys('local') + self.section_keys('whispercpp')
        self.assertEqual(len(local), 15)   # control
        for keys in local:
            got = applicability(keys, config_with(**{'model_options.use_api': True}))
            self.assertEqual((got.applies, got.hidden), (False, True), keys)

    def test_common_settings_apply_in_both_modes(self):
        from whisperwriter.config_models import applicability
        for use_api in (True, False):
            got = applicability(('model_options', 'common', 'temperature'),
                                config_with(**{'model_options.use_api': use_api}))
            self.assertTrue(got.applies, use_api)


class C5BackendSections(unittest.TestCase):
    # By hand, from rc.3's settings_window.model_option_visible.
    CTRANSLATE2_ONLY = ('model', 'device', 'compute_type', 'without_timestamps', 'model_path')
    # condition_on_previous_text: whisper.cpp too since 0.3.0 (it chooses -mc, 224 or N + 1)
    BOTH = ('backend', 'vad_filter', 'condition_on_previous_text')

    def check(self, keys, backend):
        from whisperwriter.config_models import applicability
        return applicability(keys, config_with(**{'model_options.use_api': False,
                                                  'model_options.local.backend': backend}))

    def test_whispercpp_section_applies_only_to_whispercpp(self):
        keys = [tuple(p.split('.')) for p in rc3_entries() if p.startswith('model_options.whispercpp.')]
        self.assertEqual(len(keys), 7)   # control
        for k in keys:
            self.assertEqual(self.check(k, 'ctranslate2')[:2], (False, True), k)
            # Their own conditions besides the backend: flash_attn needs the GPU device (C1),
            # vad_model_path needs local.vad_filter, off by default (C11).
            if k[-1] not in ('flash_attn', 'vad_model_path'):
                self.assertTrue(self.check(k, 'whispercpp').applies, k)

    def test_faster_whisper_local_keys_apply_only_to_ctranslate2(self):
        for key in self.CTRANSLATE2_ONLY:
            k = ('model_options', 'local', key)
            self.assertTrue(self.check(k, 'ctranslate2').applies, key)
            self.assertEqual(self.check(k, 'whispercpp')[:2], (False, True), key)
        for key in self.BOTH:
            k = ('model_options', 'local', key)
            for backend in ('ctranslate2', 'whispercpp'):
                self.assertTrue(self.check(k, backend).applies, (key, backend))


class C6NotApplicableKeepsValue(FacadeCase):
    def test_values_of_not_applicable_settings_survive_a_save(self):
        from whisperwriter.config_models import applicability
        data = {'model_options': {'use_api': False, 'common': {'language': 'en'},
                                  'api': {'model': 'gpt-4o-transcribe',
                                          'base_url': 'http://127.0.0.1:9000/v1'},
                                  'local': {'backend': 'ctranslate2'},
                                  'whispercpp': {'threads': 12}},
                'post_processing': {'opencc_config': 's2tw', 'cjk_latin_spacing': True}}
        cm = self.load(data)
        kept = {'model_options.api.model': 'gpt-4o-transcribe',
                'model_options.api.base_url': 'http://127.0.0.1:9000/v1',
                'model_options.whispercpp.threads': 12,
                'post_processing.opencc_config': 's2tw',
                'post_processing.cjk_latin_spacing': True}
        for path in kept:   # control: each really is not applicable here
            self.assertFalse(applicability(path.split('.'), cm.config).applies, path)
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            saved = flatten(yaml.safe_load(f))
        self.assertEqual({p: saved[p] for p in kept}, kept)


class C7AppliesWhenSelfCheck(unittest.TestCase):
    def test_every_condition_names_an_existing_setting_and_values_it_can_take(self):
        from whisperwriter.config_models import conditions_of, field_error, section_of, setting_paths
        from whisperwriter.whisper_languages import language_options
        runtime_options = {'whisper_languages': [v for v, _ in language_options()]}
        checked = 0
        for keys in setting_paths():
            for condition in conditions_of(keys):
                target = condition['setting'].split('.')
                model, name = section_of(target)
                self.assertIsNotNone(model, (keys, condition['setting']))
                meta = model.model_fields[name].json_schema_extra or {}
                for value in condition['in']:
                    self.assertIsNone(field_error(target, value), (keys, value))
                    if meta.get('options_from') in runtime_options:
                        self.assertIn(value, runtime_options[meta['options_from']], (keys, value))
                self.assertIsInstance(condition.get('reason'), str)
                checked += 1
        self.assertGreater(checked, 20)   # control: the conditions really were walked


class C9SilenceDurationNeedsVad(unittest.TestCase):
    def test_silence_duration_applies_only_in_the_vad_recording_modes(self):
        from whisperwriter.config_models import applicability
        keys = ('recording_options', 'silence_duration')
        for mode in ('continuous', 'voice_activity_detection'):
            got = applicability(keys, config_with(**{'recording_options.recording_mode': mode}))
            self.assertTrue(got.applies, mode)
        for mode in ('press_to_toggle', 'hold_to_record'):
            got = applicability(keys, config_with(**{'recording_options.recording_mode': mode}))
            self.assertEqual((got.applies, got.hidden), (False, False), mode)
            self.assertTrue(got.reason)


class C10KeyDelayNeedsTyping(unittest.TestCase):
    def test_writing_key_press_delay_does_not_apply_to_the_clipboard_method(self):
        from whisperwriter.config_models import applicability
        keys = ('post_processing', 'writing_key_press_delay')
        for method in ('pynput', 'ydotool', 'dotool'):
            got = applicability(keys, config_with(**{'post_processing.input_method': method}))
            self.assertTrue(got.applies, method)
        got = applicability(keys, config_with(**{'post_processing.input_method': 'clipboard'}))
        self.assertEqual((got.applies, got.hidden), (False, False))
        self.assertTrue(got.reason)


class C11VadModelNeedsVadFilter(unittest.TestCase):
    def test_vad_model_path_applies_only_while_vad_filter_is_on(self):
        from whisperwriter.config_models import applicability
        keys = ('model_options', 'whispercpp', 'vad_model_path')
        on = applicability(keys, config_with(**WHISPERCPP, **{'model_options.local.vad_filter': True}))
        self.assertTrue(on.applies)
        off = applicability(keys, config_with(**WHISPERCPP, **{'model_options.local.vad_filter': False}))
        self.assertEqual((off.applies, off.hidden), (False, False))
        self.assertTrue(off.reason)


MO = 'model_options'
USE_API, BACKEND, LANGUAGE = f'{MO}.use_api', f'{MO}.local.backend', f'{MO}.common.language'


class C8ApplicabilitySweep(unittest.TestCase):
    """The C8 review, pinned: every setting with the settings its applicability depends on.

    A setting added later fails this test until someone decides (and writes here) whether
    it needs an applies_when rule.
    """
    REVIEWED = {
        f'{MO}.use_api': set(), f'{MO}.common.language': set(),
        f'{MO}.common.temperature': set(), f'{MO}.common.initial_prompt': set(),
        f'{MO}.common.hotwords': set(),          # C13: unknowable, kept enabled
        **{f'{MO}.api.{k}': {USE_API} for k in ('model', 'base_url', 'api_key')},
        **{f'{MO}.local.{k}': {USE_API, BACKEND} for k in (
            'device', 'compute_type', 'condition_on_previous_text',
            'without_timestamps', 'model_path')},
        # greyed while Model path is set: the model in Model path is loaded instead
        f'{MO}.local.model': {USE_API, BACKEND, f'{MO}.local.model_path'},
        # 0.2.1 #59: VAD filter is in both backends' segments, so it names the backend too
        f'{MO}.local.vad_filter': {USE_API, BACKEND}, f'{MO}.local.backend': {USE_API},
        **{f'{MO}.whispercpp.{k}': {USE_API, BACKEND} for k in (
            'server_path', 'model_path', 'device', 'threads', 'suppress_nst', 'extra_args')},
        f'{MO}.whispercpp.vad_model_path': {USE_API, BACKEND, f'{MO}.local.vad_filter'},
        f'{MO}.whispercpp.flash_attn': {USE_API, BACKEND, f'{MO}.whispercpp.device'},
        # #208: which of the model's files runs while the live preview is on
        f'{MO}.whispercpp.stream_precision': {USE_API, BACKEND, 'misc.whisper_stream_preview'},
        'recording_options.activation_key': set(), 'recording_options.input_backend': set(),
        'recording_options.recording_mode': set(), 'recording_options.sound_device': set(),
        'recording_options.sample_rate': set(), 'recording_options.min_duration': set(),
        'recording_options.normalise_audio': set(),    # #83: always applies
        'misc.transcripts_low_priority': set(),        # #79: always applies
        'recording_options.max_duration': set(),      # 0.2.1 #60: always applies
        'recording_options.silence_duration': {'recording_options.recording_mode'},
        'recording_options.use_previous_context': {'recording_options.recording_mode'},
        'post_processing.writing_key_press_delay': {'post_processing.input_method'},
        'post_processing.paste_key_hold_ms': {'post_processing.input_method'},     # #184
        'post_processing.exact_replace': {'post_processing.input_method'},         # #85
        'post_processing.cjk_latin_spacing': {LANGUAGE},
        'post_processing.fullwidth_comma': {LANGUAGE},     # postproc: like cjk_latin_spacing
        'post_processing.numerals_to_digits': {LANGUAGE},  # #5: Chinese numerals only
        'post_processing.opencc_keep': {LANGUAGE}, 'post_processing.opencc_config': {LANGUAGE},
        **{f'post_processing.{k}': set() for k in (
            'remove_trailing_period', 'add_trailing_space', 'replacements',
            'collapse_punctuation', 'exclamation_to_period', 'remove_capitalization',
            'input_method')},
        **{f'misc.{k}': set() for k in (
            'print_to_terminal', 'status_indicator',
            'noise_on_completion', 'save_recordings', 'recordings_dir', 'log_dir',
            'ui_language')},
        'misc.status_position': {'misc.status_indicator'},    # rc.8 item 4: greyed while it is off
        'misc.playful_status_text': {'misc.status_indicator',    # 0.2.2 #70: the same
                                     'misc.status_style'},       # #255: only the bar has a text
        'misc.status_style': {'misc.status_indicator'},           # #255
        'misc.status_style_custom': {'misc.status_indicator'},    # #255
        # #255: the parts show while the user combines them; the bar has none of them
        'misc.status_waveform': {'misc.status_indicator', 'misc.status_style_custom'},
        'misc.status_ripples': {'misc.status_indicator', 'misc.status_style_custom',
                                'misc.status_style'},
        **{f'misc.{k}': {'misc.status_indicator', 'misc.status_style_custom', 'misc.status_style',
                         'misc.status_ripples'}
           for k in ('status_ripple_waves', 'status_ripples_follow_voice')},
        'misc.status_opacity': {'misc.status_indicator'},    # 0.2.2 #10: the same
        'misc.streaming_partials': {'misc.status_indicator'},    # #66 M0: drawn in the label
        'misc.whisper_stream_preview': set(),    # #235: never greyed; its message says what it needs
        'misc.transcript_font': {'misc.status_indicator'},    # #89: the box beside the label
        'misc.transcript_typing_ms': {'misc.status_indicator'},    # 2026-12-14: the same box
        'misc.transcript_box_width': {'misc.status_indicator'},    # #254: the same box
        'misc.status_place': {'misc.status_indicator', 'misc.status_position'},    # #254
        'misc.recording_quality': {'misc.save_recordings'},    # #247: nothing kept, no quality
        'correction_popup.hotkey': set(),        # C12: Windows only is the platform
        'correction_popup.history_length': set(),   # rc.5 item 25: always applies
        'updates.auto_check': set(), 'updates.channel': set(),
    }

    def test_every_setting_has_its_reviewed_dependencies(self):
        from whisperwriter.config_models import conditions_of, setting_paths
        got = {'.'.join(k): {c['setting'] for c in conditions_of(k)} for k in setting_paths()}
        self.assertEqual(len(self.REVIEWED), 78)   # control: the review covers all 78 (#254: +2, #85: +1, #5: +1, #184: +1, #208: +1, #247: +1, #255: +6)
        self.assertEqual(got, self.REVIEWED)


class A9NotApplicableBadValueIsAWarning(FacadeCase):
    def test_a_bad_value_of_a_not_applicable_setting_is_a_warning_and_kept(self):
        cm = self.load({'model_options': {'use_api': False,
                                          'api': {'base_url': 'ftp://example.com'}}})
        self.assertEqual(cm.get_problems(), [])
        self.assertEqual([p for p, _ in cm.get_warnings()], ['model_options.api.base_url'])
        self.assertEqual(cm.get_config_value('model_options', 'api', 'base_url'),
                         'ftp://example.com')
        # the same value while the api section applies is an error, replaced by the default
        cm = self.load({'model_options': {'use_api': True,
                                          'api': {'base_url': 'ftp://example.com'}}})
        self.assertEqual([p for p, _ in cm.get_problems()], ['model_options.api.base_url'])
        self.assertIsNone(cm.get_config_value('model_options', 'api', 'base_url'))


class D1DuplicateActivationKeys(unittest.TestCase):
    KEYS = ['recording_options', 'activation_key']

    def test_the_same_chord_twice_is_rejected_whatever_the_order_of_its_keys(self):
        from whisperwriter.config_models import field_error
        self.assertIsNone(field_error(self.KEYS, 'f13, ctrl+shift+space'))
        for dup in ('f13, f13', 'ctrl+shift+space, shift+ctrl+space', 'F13, f13'):
            self.assertIsNotNone(field_error(self.KEYS, dup), dup)
        # a sided modifier is a different key from the generic one
        self.assertIsNone(field_error(self.KEYS, 'ctrl_right, ctrl'))


class D2ActivationVersusPopupHotkey(unittest.TestCase):
    ACT, POP = 'recording_options.activation_key', 'correction_popup.hotkey'

    def paths(self, activation, popup):
        from whisperwriter.config_models import Environment, problems
        # the popup hotkey is Windows-only (rc.4 wave D platforms): judge it on Windows
        windows = Environment('win32', frozenset({'updater'}))
        return sorted(p for p, _ in problems(config_with(**{self.ACT: activation, self.POP: popup}),
                                             windows))

    def test_the_same_chord_in_both_is_a_conflict_on_both(self):
        self.assertEqual(self.paths('f13, meta+q', 'win+q'), sorted([self.ACT, self.POP]))
        self.assertEqual(self.paths('ctrl+alt+q', 'Ctrl+Alt+Q'), sorted([self.ACT, self.POP]))
        self.assertEqual(self.paths('ctrl+shift+seven', 'shift+ctrl+7'), sorted([self.ACT, self.POP]))

    def test_different_chords_do_not_conflict(self):
        self.assertEqual(self.paths('ctrl+shift+space', 'win+q'), [])
        self.assertEqual(self.paths('meta+w', 'win+q'), [])


class D3ConflictNotApplicable(unittest.TestCase):
    def test_a_conflict_involving_a_setting_not_in_use_is_a_warning(self):
        # No conflicting pair has an applicability rule today, so one is given to the popup
        # section for this test: it applies only while updates.auto_check is on.
        from unittest import mock
        from whisperwriter import config_models as cm
        rule = [cm.when('updates.auto_check', [True], 'test-only rule')]
        clash = {'recording_options.activation_key': 'meta+q', 'correction_popup.hotkey': 'win+q'}
        windows = cm.Environment('win32', frozenset({'updater'}))   # the popup's platform
        with mock.patch.object(cm.CorrectionPopup, 'applies_when', rule):
            off = config_with(**clash, **{'updates.auto_check': False})
            self.assertEqual(cm.problems(off, windows), [])
            self.assertEqual(sorted(p for p, _ in cm.warnings(off, windows)), sorted(clash))
            on = config_with(**clash, **{'updates.auto_check': True})
            self.assertEqual(sorted(p for p, _ in cm.problems(on, windows)), sorted(clash))


class ModeSwitchCase(FacadeCase):
    def switch(self, keys, value, sections):
        """Flip one mode setting through the facade; return applicability before/after per
        section and whether any value other than the mode setting changed."""
        import copy
        from whisperwriter.config_models import applicability
        cm = self.load(SAMPLE_USER_CONFIG)
        # a setting of each section with no condition of its own besides the section's
        names = {'api': 'model', 'local': 'vad_filter', 'whispercpp': 'model_path'}
        probe = {s: ('model_options', s, names[s]) for s in sections}
        before = {s: applicability(k, cm.config).applies for s, k in probe.items()}
        values_before = copy.deepcopy(cm.config)
        cm.set_config_value(value, *keys)
        after = {s: applicability(k, cm.config).applies for s, k in probe.items()}
        changed = {p for p, v in flatten(cm.config).items()
                   if flatten(values_before).get(p) != v}
        return before, after, changed


class E1SwitchUseApi(ModeSwitchCase):
    def test_use_api_flips_api_and_local_applicability_and_touches_no_value(self):
        before, after, changed = self.switch(('model_options', 'use_api'), True, ('api', 'local'))
        # SAMPLE_USER_CONFIG: use_api off, backend whispercpp
        self.assertEqual(before, {'api': False, 'local': True})
        self.assertEqual(after, {'api': True, 'local': False})
        self.assertEqual(changed, {'model_options.use_api'})
        before, after, changed = self.switch(('model_options', 'use_api'), True, ('whispercpp',))
        self.assertEqual((before, after), ({'whispercpp': True}, {'whispercpp': False}))
        self.assertEqual(changed, {'model_options.use_api'})


class E2SwitchBackend(ModeSwitchCase):
    def test_backend_flips_the_backend_sections_and_touches_no_value(self):
        keys = ('model_options', 'local', 'backend')
        before, after, changed = self.switch(keys, 'ctranslate2', ('whispercpp',))
        self.assertEqual((before, after), ({'whispercpp': True}, {'whispercpp': False}))
        self.assertEqual(changed, {'model_options.local.backend'})
        # the faster-whisper keys of local go the other way
        from whisperwriter.config_models import applicability
        cm = self.load(SAMPLE_USER_CONFIG)
        model = ('model_options', 'local', 'model')
        self.assertFalse(applicability(model, cm.config).applies)
        cm.set_config_value('ctranslate2', *keys)
        self.assertTrue(applicability(model, cm.config).applies)
        self.assertEqual(cm.get_config_value(*model), 'large-v3-turbo')


class A2WindowsTemplate(FacadeCase):
    def test_the_windows_template_loads_with_no_problems_and_no_changed_values(self):
        cm, raw = self.load_copy(os.path.join(REPO, 'config.zh-TW.windows.yaml'))
        self.assertEqual(cm.get_problems(), [])
        leaves = flatten(raw)
        self.assertGreater(len(leaves), 30)   # control: the file really was read
        from whisperwriter import config_models
        for path, value in leaves.items():
            if path == 'schema_version':    # the file's version, not a setting (rc.7 item 1)
                self.assertEqual(value, config_models.SCHEMA_VERSION)
                continue
            got = cm.get_config_value(*path.split('.'))
            self.assertEqual((got, type(got)), (value, type(value)), path)


class G1GetConfigValue(FacadeCase):
    def test_every_key_path_returns_the_rc3_value(self):
        expected = with_lists(deep_merged(current_defaults(), SAMPLE_USER_CONFIG))
        self.load(SAMPLE_USER_CONFIG)
        leaves = flatten(expected)
        self.assertEqual(len(leaves), 80)   # control: 2 (the place, x and y) + 1 (#254) + 1 (#85) + 6 (#255) + 1 (#247) + 48 + 3 (rc.4) + 3 (rc.5) + 1 (rc.8) + 1 (#60) + 1 (#70) + 1 (#10) + 1 (fullwidth_comma) + 1 (#66) + 1 (#83) + 1 (#79) + 1 (#89) + 1 (2026-12-14) + 1 (#71) + 1 (#5) + 1 (#184) + 1 (#208) + the unknown key
        for path, value in leaves.items():
            got = self.ConfigManager.get_config_value(*path.split('.'))
            self.assertEqual((got, type(got)), (value, type(value)), path)
        for category, section in expected.items():
            self.assertEqual(self.ConfigManager.get_config_value(category), section, category)
        self.assertIsNone(self.ConfigManager.get_config_value('misc', 'no_such_key'))


class G2SetConfigValueValidates(FacadeCase):
    def test_an_invalid_value_is_rejected_and_the_old_value_kept(self):
        self.load(SAMPLE_USER_CONFIG)
        cm = self.ConfigManager
        # temperature is 0.0-1.0 (rc.3 YAML min/max); 0.2 is the sample's value
        with self.assertRaises(ValueError):
            cm.set_config_value(1.5, 'model_options', 'common', 'temperature')
        self.assertEqual(cm.get_config_value('model_options', 'common', 'temperature'), 0.2)
        cm.set_config_value(0.7, 'model_options', 'common', 'temperature')
        self.assertEqual(cm.get_config_value('model_options', 'common', 'temperature'), 0.7)


class G3GetConfigSectionPlainDicts(FacadeCase):
    def test_sections_are_plain_dicts_all_the_way_down(self):
        expected = with_lists(deep_merged(current_defaults(), SAMPLE_USER_CONFIG))
        self.load(SAMPLE_USER_CONFIG)
        cm = self.ConfigManager

        def assert_plain(node, path):
            self.assertIs(type(node), dict, path)
            for key, value in node.items():
                if isinstance(value, dict) or hasattr(value, 'model_dump'):
                    assert_plain(value, f'{path}.{key}')

        for path in (('model_options',), ('model_options', 'whispercpp'), ('misc',)):
            section = cm.get_config_section(*path)
            assert_plain(section, '.'.join(path))
            node = expected
            for key in path:
                node = node[key]
            self.assertEqual(section, node)
        self.assertEqual(cm.get_config_section('no_such_section'), {})


if __name__ == '__main__':
    unittest.main()
