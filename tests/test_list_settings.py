# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.8 item 3: the four list settings (hotwords, activation_key, replacements, opencc_keep) are
YAML lists, configuration schema version 4. The upgrade step 3 -> 4, the models that still
accept a legacy comma string, the loader and saver, the consumers, the iOS export.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_list_settings
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from whisperwriter import config_models  # noqa: E402
from whisperwriter import config_upgrade  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

PATHS = (('model_options', 'common', 'hotwords'), ('recording_options', 'activation_key'),
         ('post_processing', 'replacements'), ('post_processing', 'opencc_keep'))

VERSION_3 = {
    'schema_version': 3,
    'model_options': {'common': {'hotwords': 'Claude Code, glab snippet,  K8s ,, 私鑰'}},
    'recording_options': {'activation_key': 'f13, ctrl+shift+space'},
    'post_processing': {
        # a malformed item (no =>), a loose rule, a CJK rule and a trailing comma
        'replacements': 'Darker=>Docker, ~cloud code=>Claude Code, 收按=>提案, notarule,',
        'opencc_keep': '文件, 參數',
    },
}
VERSION_3_ITEMS = (
    ['Claude Code', 'glab snippet', 'K8s', '私鑰'],
    ['f13', 'ctrl+shift+space'],
    ['Darker=>Docker', '~cloud code=>Claude Code', '收按=>提案', 'notarule'],
    ['文件', '參數'],
)


# what the loader can load: the same file without the item the DSL rejects (a rejected list is
# replaced by the default, as a rejected string always was)
LOADABLE = json.loads(json.dumps(VERSION_3))
LOADABLE['post_processing']['replacements'] = (
    'Darker=>Docker, ~cloud code=>Claude Code, 收按=>提案,')
LOADABLE_ITEMS = VERSION_3_ITEMS[:2] + (VERSION_3_ITEMS[2][:3],) + VERSION_3_ITEMS[3:]


def at(config, keys):
    for key in keys:
        config = config[key]
    return config


class TheStep(unittest.TestCase):
    def test_it_is_the_fourth_version_and_its_step(self):
        self.assertGreaterEqual(config_models.SCHEMA_VERSION, 4)
        self.assertEqual(config_upgrade.STEPS[2].__name__, 'upgrade_3_to_4')
        self.assertEqual([s.__name__ for s in config_upgrade.STEPS[:2]],
                         ['upgrade_1_to_2', 'upgrade_2_to_3'])

    def test_every_string_becomes_the_list_of_its_items_in_order(self):
        config = json.loads(json.dumps(VERSION_3))
        outcome = config_upgrade.upgrade(config)
        self.assertEqual((outcome.from_version, outcome.to_version, outcome.questions),
                         (3, config_models.SCHEMA_VERSION, ()))
        for keys, expected in zip(PATHS, VERSION_3_ITEMS):
            with self.subTest(setting='.'.join(keys)):
                self.assertEqual(at(config, keys), expected)

    def test_the_items_are_the_ones_the_old_readers_made(self):
        # item by item against the old readers' own split (trim, drop empty items)
        for text in ('a, b,,c', ' x ', '', ',', 'one'):
            self.assertEqual(config_models.comma_items(text),
                             [p.strip() for p in text.split(',') if p.strip()])
        spec = VERSION_3['post_processing']['replacements']
        old = [item.strip() for item in spec.split(',') if item.strip()]
        self.assertEqual(old, VERSION_3_ITEMS[2])
        # a malformed item is carried over, not dropped
        self.assertIn('notarule', VERSION_3_ITEMS[2])

    def test_it_asks_nothing(self):
        config_upgrade.upgrade_3_to_4(json.loads(json.dumps(VERSION_3)),
                                      config_upgrade.refuse_to_ask)

    def test_a_file_already_at_four_is_left_alone(self):
        config = {'schema_version': 4,
                  'model_options': {'common': {'hotwords': ['a, b', 'c']}},
                  'recording_options': {'activation_key': ['f13']},
                  'post_processing': {'replacements': ['a,b=>c'], 'opencc_keep': []}}
        before = json.loads(json.dumps(config))
        config_upgrade.upgrade(config)
        before.pop('schema_version')
        self.assertEqual(config, before)

    def test_null_and_absent_values_are_not_invented(self):
        config = {'schema_version': 3, 'post_processing': {'replacements': None}}
        config_upgrade.upgrade(config)
        self.assertEqual(config, {'post_processing': {'replacements': None}})
        self.assertEqual(config_upgrade.upgrade({'schema_version': 3, 'misc': {}}).to_version,
                         config_models.SCHEMA_VERSION)

    def test_a_file_without_a_version_runs_the_whole_chain(self):
        config = {'post_processing': {'replacements': 'a=>b, c=>d'}}
        outcome = config_upgrade.upgrade(config)
        self.assertEqual((outcome.from_version, outcome.to_version),
                         (1, config_models.SCHEMA_VERSION))
        self.assertEqual(config['post_processing']['replacements'], ['a=>b', 'c=>d'])

    def test_a_value_of_another_type_is_not_touched(self):
        config = {'schema_version': 3, 'recording_options': {'activation_key': 5}}
        config_upgrade.upgrade(config)
        self.assertEqual(config['recording_options']['activation_key'], 5)


class TheModels(unittest.TestCase):
    def test_the_four_settings_are_lists_of_strings_in_the_schema(self):
        schema = config_models.ui_schema()
        for keys in PATHS:
            entry = at(schema, keys)
            self.assertEqual(entry['type'], 'list', keys)
            self.assertIsInstance(entry['value'], list, keys)
        self.assertEqual(config_models.list_setting_paths(), list(PATHS))

    def test_the_defaults(self):
        defaults = config_models.Config().model_dump()
        self.assertEqual(at(defaults, PATHS[0]), [])
        self.assertEqual(at(defaults, PATHS[1]), ['ctrl+shift+space'])
        self.assertEqual(at(defaults, PATHS[2]), [])
        self.assertEqual(at(defaults, PATHS[3]), [])

    def test_the_default_of_the_schema_is_a_copy(self):
        config_models.ui_schema()['recording_options']['activation_key']['value'].append('x')
        self.assertEqual(config_models.Config().recording_options.activation_key,
                         ['ctrl+shift+space'])

    def test_a_legacy_comma_string_and_null_are_still_accepted(self):
        for keys, text, items in (
                (PATHS[0], 'a, b,,c', ['a', 'b', 'c']),
                (PATHS[1], 'f13, ctrl+shift+space', ['f13', 'ctrl+shift+space']),
                (PATHS[2], 'a=>b, c=>d', ['a=>b', 'c=>d']),
                (PATHS[3], '文件, 參數', ['文件', '參數'])):
            with self.subTest(setting='.'.join(keys)):
                self.assertIsNone(config_models.field_error(keys, text))
                self.assertIsNone(config_models.field_error(keys, items))
                self.assertEqual(config_models.list_items(text), items)
        for keys in (PATHS[0], PATHS[2], PATHS[3]):
            self.assertIsNone(config_models.field_error(keys, None))

    def test_a_list_of_something_else_is_rejected(self):
        self.assertIsNotNone(config_models.field_error(PATHS[0], [1, 2]))
        self.assertIsNotNone(config_models.field_error(PATHS[0], 5))

    def test_the_activation_key_needs_one_chord_and_rejects_unknown_names(self):
        key = PATHS[1]
        self.assertIsNone(config_models.field_error(key, ['f13']))
        self.assertIsNotNone(config_models.field_error(key, []))
        self.assertIsNotNone(config_models.field_error(key, ['ctrl+banana']))
        self.assertIsNotNone(config_models.field_error(key, ['f13', 'f13']))

    def test_a_replacements_item_may_contain_a_comma(self):
        rules, problems = transcription.parse_replacement_rules(['a,b=>c, d', '~x=>y'])
        self.assertEqual((rules, problems), ([('a,b', 'c, d', False), ('x', 'y', True)], []))
        self.assertIsNone(config_models.field_error(PATHS[2], ['a,b=>c, d']))
        self.assertEqual(transcription.apply_replacements('say a,b now', ['a,b=>c, d']),
                         'say c, d now')

    def test_the_string_form_still_splits_on_every_comma(self):
        rules, problems = transcription.parse_replacement_rules('a,b=>c')
        self.assertEqual(rules, [('b', 'c', False)])
        self.assertEqual([item for item, _code in problems], ['a'])

    def test_a_malformed_item_is_still_reported(self):
        self.assertIsNotNone(config_models.field_error(PATHS[2], ['notarule']))
        self.assertIsNotNone(config_models.field_error(PATHS[2], ['~收按=>提案']))
        self.assertIsNone(config_models.field_error(PATHS[2], ['', '  ']))

    def test_the_items_as_text_and_the_helper_forms(self):
        self.assertEqual(config_models.items_text(['a', ' b ', '']), 'a, b')
        self.assertEqual(config_models.items_text(None), '')
        self.assertEqual(config_models.items_text('a,b'), 'a, b')
        self.assertEqual(config_models.list_items(None), [])
        self.assertEqual(config_models.list_items(5), [])


class Case(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.tmp = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)

    def write(self, data, name='config.yaml'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(data) if isinstance(data, str) else yaml.safe_dump(data, f, allow_unicode=True)
        return path

    def load(self, path, profile=None):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        patcher = mock.patch('whisperwriter.app_paths.user_config_path', return_value=path)
        patcher.start()
        self.addCleanup(patcher.stop)
        cm.load_user_config(path)
        return cm


class TheLoaderAndSaver(Case):
    def test_a_version_3_file_loads_as_lists(self):
        cm = self.load(self.write(LOADABLE))
        self.assertEqual(cm.get_upgrade_state().file_version, 3)
        for keys, expected in zip(PATHS, LOADABLE_ITEMS):
            self.assertEqual(cm.get_config_value(*keys), expected)
        self.assertEqual(cm.get_problems(), [])

    def test_saving_writes_yaml_lists_and_a_backup_of_the_old_file(self):
        path = self.write(LOADABLE)
        original = open(path, 'rb').read()
        cm = self.load(path)
        cm.save_config()
        text = open(path, encoding='utf-8').read()
        self.assertEqual(text.splitlines()[0], f'schema_version: {config_models.SCHEMA_VERSION}')
        saved = yaml.safe_load(text)
        for keys, expected in zip(PATHS, LOADABLE_ITEMS):
            self.assertEqual(at(saved, keys), expected)
        self.assertEqual(open(path + '.v3.bak', 'rb').read(), original)

    def test_a_string_in_a_current_file_is_read_and_saved_as_a_list(self):
        path = self.write({'schema_version': 4,
                           'recording_options': {'activation_key': 'f13, ctrl+shift+space'},
                           'post_processing': {'opencc_keep': None}})
        cm = self.load(path)
        self.assertEqual(cm.get_config_value('recording_options', 'activation_key'),
                         ['f13', 'ctrl+shift+space'])
        self.assertEqual(cm.get_config_value('post_processing', 'opencc_keep'), [])
        cm.save_config()
        saved = yaml.safe_load(open(path, encoding='utf-8').read())
        self.assertEqual(saved['recording_options']['activation_key'], ['f13', 'ctrl+shift+space'])
        self.assertEqual(saved['post_processing']['opencc_keep'], [])

    def test_a_profile_overlay_goes_through_the_same_step(self):
        profiles = os.path.join(self.tmp, 'profiles')
        os.makedirs(profiles)
        with open(os.path.join(profiles, 'p.yaml'), 'w', encoding='utf-8') as f:
            f.write('model_options:\n  common:\n    hotwords: "Avro, Claude"\n')
        path = self.write({'schema_version': 4, 'model_options': {'common': {'hotwords': ['x']}}})
        with mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'p'}), \
                mock.patch('whisperwriter.utils.PROFILES_DIR', profiles):
            cm = self.load(path)
        self.assertEqual(cm.get_config_value('model_options', 'common', 'hotwords'),
                         ['Avro', 'Claude'])
        cm.save_config()      # the profile's value is not written into the base file
        saved = yaml.safe_load(open(path, encoding='utf-8').read())
        self.assertEqual(saved['model_options']['common']['hotwords'], ['x'])

    def test_an_invalid_list_falls_back_to_the_default(self):
        cm = self.load(self.write({'schema_version': 4,
                                   'recording_options': {'activation_key': ['ctrl+banana']}}))
        self.assertEqual([p for p, _m in cm.get_problems()], ['recording_options.activation_key'])
        self.assertEqual(cm.get_config_value('recording_options', 'activation_key'),
                         ['ctrl+shift+space'])

    def test_the_committed_templates_hold_lists(self):
        # issue #43: hotwords and replacements are empty (no maintainer's vocabulary is shipped);
        # activation_key and opencc_keep still hold items
        neutral = (('model_options', 'common', 'hotwords'), ('post_processing', 'replacements'))
        for name in ('config.zh-TW.yaml', 'config.zh-TW.windows.yaml'):
            with open(os.path.join(REPO, name), encoding='utf-8-sig') as f:
                data = yaml.safe_load(f)
            self.assertEqual(data['schema_version'], config_models.SCHEMA_VERSION, name)
            for keys in PATHS:
                value = at(data, keys)
                self.assertIsInstance(value, list, (name, keys))
                if keys in neutral:
                    self.assertEqual(value, [], (name, keys))
                else:
                    self.assertTrue(value, (name, keys))
                self.assertTrue(all(isinstance(i, str) and i == i.strip() and i for i in value))
            self.assertEqual(config_models.problems(data), [], name)

    def test_the_twin_templates_differ_only_in_the_five_windows_keys(self):
        with open(os.path.join(REPO, 'config.zh-TW.yaml'), encoding='utf-8-sig') as f:
            linux = yaml.safe_load(f)
        with open(os.path.join(REPO, 'config.zh-TW.windows.yaml'), encoding='utf-8-sig') as f:
            windows = yaml.safe_load(f)
        windows_keys = {('model_options', 'use_api'), ('model_options', 'api', 'base_url'),
                        ('model_options', 'local', 'device'), ('recording_options', 'activation_key'),
                        ('recording_options', 'recording_mode')}

        def leaves(tree, trail=()):
            for key, value in tree.items():
                if isinstance(value, dict):
                    yield from leaves(value, trail + (key,))
                else:
                    yield trail + (key,), value

        a, b = dict(leaves(linux)), dict(leaves(windows))
        self.assertGreater(len(a), 30)   # control: the files were walked (37 leaves at #43)
        self.assertEqual(set(a), set(b))
        self.assertEqual({k for k in a if a[k] != b[k]}, windows_keys)


class TheConsumers(Case):
    def test_the_key_listener_reads_a_list_of_chords(self):
        from whisperwriter import key_listener
        cm = self.load(self.write({'schema_version': 4,
                                   'recording_options': {'activation_key': ['f13', 'ctrl+shift+space']}}))
        listener = key_listener.KeyListener.__new__(key_listener.KeyListener)
        listener.load_activation_keys()
        self.assertIsInstance(listener.key_chord, key_listener.AnyKeyChord)
        self.assertEqual(len(listener.key_chord.chords), 2)
        cm.config['recording_options']['activation_key'] = ['f13']
        listener.load_activation_keys()
        self.assertIsInstance(listener.key_chord, key_listener.KeyChord)

    def test_the_engines_take_the_hotwords_joined_with_comma_space(self):
        from whisperwriter import whispercpp_backend
        section = {'common': {'hotwords': ['Claude Code', 'K8s'], 'language': 'zh'},
                   'local': {}, 'whispercpp': {'server_path': 'x', 'model_path': 'y'}}
        with mock.patch('whisperwriter.app_paths.resolve_install_path', side_effect=lambda p, *_: p):
            opts = whispercpp_backend.parse_options(section)
        self.assertEqual(opts['hotwords'], 'Claude Code, K8s')

    def test_the_opencc_keep_list_shields_each_item(self):
        # convert_keeping lives in postprocess (re-exported by transcription), so the converter
        # it calls is looked up there; the text is Simplified, or OpenCC would not be asked (#303)
        postprocess = transcription.postprocess
        with mock.patch.object(postprocess, 'convert_with_opencc', side_effect=lambda t, c: t):
            self.assertEqual(transcription.convert_keeping('文件 参数', 's2twp', ['文件']), '文件 参数')
        with mock.patch.object(postprocess, 'convert_with_opencc',
                               side_effect=lambda t, c: t.replace('文件', '檔案').replace('参数', '引數')):
            self.assertEqual(transcription.convert_keeping('文件 参数', 's2twp', ['文件']),
                             '文件 引數')
            self.assertEqual(transcription.convert_keeping('文件 参数', 's2twp', '文件'),
                             '文件 引數')


class TheIosExport(Case):
    def test_the_lists_are_joined_with_comma_space_and_a_version_3_file_exports_the_same(self):
        import export_ios_settings as exp
        new = self.write({'schema_version': 4,
                          'model_options': {'common': {'hotwords': ['Kafka', 'Claude Code']}},
                          'post_processing': {'opencc_keep': ['文件', '參數'],
                                              'replacements': ['Darker=>Docker', '~clode=>Claude']}},
                         'new.yaml')
        old = self.write({'model_options': {'common': {'hotwords': 'Kafka, Claude Code'}},
                          'post_processing': {'opencc_keep': '文件, 參數',
                                              'replacements': 'Darker=>Docker, ~clode=>Claude'}},
                         'old.yaml')
        payloads = [exp.build_payload(exp.load_config(p), 'abc') for p in (new, old)]
        for payload in payloads:
            self.assertEqual(payload['hotwords'], 'Kafka, Claude Code')
            self.assertEqual(payload['post_processing']['opencc_keep'], '文件, 參數')
            self.assertEqual(payload['post_processing']['replacements'],
                             'Darker=>Docker, ~clode=>Claude')
            self.assertEqual(payload['schema_version'], 2)
        self.assertEqual(exp.content_of(payloads[0]), exp.content_of(payloads[1]))

    def test_a_rule_with_a_comma_cannot_be_exported(self):
        import export_ios_settings as exp
        self.assertEqual(exp.replacement_problems(['a=>b', 'x,y=>z']),
                         [(2, 'contains a comma (the iOS app splits rules on commas)')])
        self.assertEqual(exp.replacement_problems(['a=>b', '~c=>d']), [])
        path = self.write({'schema_version': 4,
                           'post_processing': {'replacements': ['x,y=>z']}})
        out = os.path.join(self.tmp, 'out.json')
        with mock.patch('sys.stderr') as err:
            code = exp.main(['--config', path, '--out', out, '--ios-repo',
                             os.path.join(self.tmp, 'noios'), '--dry-run',
                             '--source-repo', REPO])
        self.assertEqual(code, 2)
        self.assertTrue(any('contains a comma' in str(c) for c in err.write.call_args_list))


if __name__ == '__main__':
    unittest.main()
