# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#14: configuration export / import (docs/rc7-plan.md "Later (0.2.1)", design section 7).

Export writes the portable settings, `schema_version` and `model_overrides` -- never a machine
setting, a secret or `model_reviews` (answer 11). Import runs the same upgrade chain, then the
shared review rows; machine settings keep this computer's values and a secret is never read.
Temp dirs only.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_config_transfer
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

from test_model_overrides import as_configured  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import config_review  # noqa: E402
from whisperwriter import config_transfer  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'
PROMPT = ('model_options', 'common', 'initial_prompt')
LOCAL = {
    'model_options': {'use_api': False,
                      'common': {'initial_prompt': 'G', 'hotwords': ['Kafka']},
                      'api': {'base_url': 'http://127.0.0.1:8080/v1'},
                      'local': {'backend': 'whispercpp'},
                      'whispercpp': {'model_path': '/home/u/models/ggml-breeze-turbo-r32.bin', 'device': 'cpu'}},
    'misc': {'save_recordings': 30, 'recordings_dir': '/home/u/rec'},
    'model_overrides': {R32: {'model_options': {'common': {'initial_prompt': None}}}},
    'model_reviews': {R32: {'accepted': {'model_options.common.initial_prompt': None},
                            'declined': {}}},
}


class Case(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def write(self, name, data):
        with open(self.path(name), 'w', encoding='utf-8') as f:
            if isinstance(data, str):
                f.write(data)
            else:
                yaml.safe_dump(data, f, allow_unicode=True)
        return self.path(name)

    def load(self, data):
        path = self.write('config.yaml', data)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        for patcher in (mock.patch.object(ConfigManager, 'model_resolver', staticmethod(as_configured)),
                        mock.patch('whisperwriter.app_paths.user_config_path', return_value=path),
                        mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch('sys.stdout'):
            cm.load_user_config(path)
        return cm


class Export(Case):
    def exported(self):
        cm = self.load(LOCAL)
        return yaml.safe_load(config_transfer.export_text(cm))

    def test_it_carries_the_version_first(self):
        cm = self.load(LOCAL)
        text = config_transfer.export_text(cm)
        self.assertEqual(text.splitlines()[0], f'schema_version: {config_models.SCHEMA_VERSION}')

    def test_portable_settings_are_exported_with_their_global_values(self):
        data = self.exported()
        self.assertEqual(data['misc']['save_recordings'], 30)
        self.assertEqual(data['model_options']['common']['initial_prompt'], 'G')
        self.assertEqual(data['model_options']['common']['hotwords'], ['Kafka'])

    def test_overrides_are_exported(self):
        self.assertEqual(self.exported()['model_overrides'],
                         {R32: {'model_options': {'common': {'initial_prompt': None}}}})

    def test_no_machine_setting_no_secret_no_reviews(self):
        data = self.exported()
        self.assertNotIn('model_reviews', data)
        self.assertNotIn('model_path', data['model_options']['whispercpp'])
        self.assertNotIn('device', data['model_options']['whispercpp'])
        self.assertIn('suppress_nst', data['model_options']['whispercpp'], 'control: portable kept')
        self.assertNotIn('recordings_dir', data['misc'])
        self.assertNotIn('use_api', data['model_options'])
        self.assertNotIn('api_key', data['model_options'].get('api', {}))
        self.assertNotIn('base_url', data['model_options'].get('api', {}))
        flat = yaml.safe_dump(data)
        self.assertNotIn('/home/u', flat)

    def test_control_every_exported_setting_is_portable(self):
        data = self.exported()
        found = 0
        for keys in config_models.setting_paths():
            if config_models.lookup(data, keys, config_review.MISSING) is not config_review.MISSING:
                found += 1
                self.assertEqual(config_models.field_meta(keys)['portability'],
                                 config_models.PORTABLE, keys)
        self.assertGreater(found, 20)

    def test_export_to_a_file(self):
        cm = self.load(LOCAL)
        target = self.path('exported.yaml')
        config_transfer.export_to(cm, target)
        with open(target, encoding='utf-8') as f:
            self.assertEqual(yaml.safe_load(f)['misc']['save_recordings'], 30)


class Import(Case):
    def test_a_round_trip_gives_no_row(self):
        cm = self.load(LOCAL)
        target = self.path('exported.yaml')
        config_transfer.export_to(cm, target)
        prepared = config_transfer.read_import(target)
        self.assertEqual(config_transfer.import_review_rows(cm, prepared), [])

    def test_an_old_file_goes_through_the_upgrade_chain(self):
        cm = self.load({})
        old = self.write('old.yaml', {'misc': {'hide_status_window': True},
                                      'model_options': {'common': {'hotwords': 'a, b'}}})
        prepared = config_transfer.read_import(old)
        rows = {row.path: row for row in config_transfer.import_review_rows(cm, prepared)}
        self.assertEqual(rows['misc.status_indicator'].proposed, False)
        self.assertEqual(config_review.normalised(rows['model_options.common.hotwords'].keys,
                                                  rows['model_options.common.hotwords'].proposed),
                         ['a', 'b'])

    def test_machine_settings_keep_the_local_value(self):
        cm = self.load(LOCAL)
        other = self.write('other.yaml', {'model_options': {'whispercpp': {'model_path': '/elsewhere'},
                                                            'use_api': True},
                                          'misc': {'save_recordings': 99}})
        prepared = config_transfer.read_import(other)
        rows = config_transfer.import_review_rows(cm, prepared)
        self.assertEqual([r.path for r in rows], ['misc.save_recordings'])
        config_transfer.apply_import(cm, rows)
        self.assertEqual(cm.config['model_options']['whispercpp']['model_path'],
                         '/home/u/models/ggml-breeze-turbo-r32.bin')
        self.assertIs(cm.config['model_options']['use_api'], False)
        self.assertEqual(cm.config['misc']['save_recordings'], 99)

    def test_a_secret_is_never_read(self):
        cm = self.load({})
        other = self.write('other.yaml', {'model_options': {'api': {'api_key': 'sk-not-for-you',
                                                                    'model': 'gpt-4o-transcribe'}}})
        prepared = config_transfer.read_import(other)
        self.assertNotIn('sk-not-for-you', repr(prepared))
        config_transfer.apply_import(cm, config_transfer.import_review_rows(cm, prepared))
        self.assertIsNone(cm.config['model_options']['api']['api_key'])
        self.assertEqual(cm.config['model_options']['api']['model'], 'gpt-4o-transcribe')

    def test_a_global_row_goes_to_the_global_value_even_under_an_override(self):
        cm = self.load(LOCAL)      # r32 in use, its override hides the global prompt
        other = self.write('other.yaml', {'model_options': {'common': {'initial_prompt': 'NEW'}}})
        rows = config_transfer.import_review_rows(cm, config_transfer.read_import(other))
        config_transfer.apply_import(cm, rows)
        self.assertEqual(cm.global_value(PROMPT), 'NEW')
        self.assertIsNone(cm.config['model_options']['common']['initial_prompt'])

    def test_an_imported_override_becomes_an_override(self):
        cm = self.load({})
        other = self.write('other.yaml', {'model_overrides': {'breeze-turbo-r32': {
            'model_options': {'common': {'temperature': 0.3}}}}})
        rows = config_transfer.import_review_rows(cm, config_transfer.read_import(other))
        self.assertEqual([(r.model, r.path) for r in rows],
                         [(R32, 'model_options.common.temperature')])
        config_transfer.apply_import(cm, rows)
        self.assertEqual(cm.override_value(R32, ('model_options', 'common', 'temperature')), 0.3)

    def test_unticked_rows_are_not_applied(self):
        cm = self.load(LOCAL)
        other = self.write('other.yaml', {'misc': {'save_recordings': 99}})
        rows = config_transfer.import_review_rows(cm, config_transfer.read_import(other))
        for row in rows:
            row.checked = False
        config_transfer.apply_import(cm, rows)
        self.assertEqual(cm.config['misc']['save_recordings'], 30)

    def test_a_file_that_is_not_yaml_is_an_error_with_a_reason(self):
        bad = self.write('bad.yaml', ':\n  - [')
        with self.assertRaises(config_transfer.ImportError_) as caught:
            config_transfer.read_import(bad)
        self.assertTrue(str(caught.exception))

    def test_a_newer_file_is_refused(self):
        newer = self.write('newer.yaml', {'schema_version': config_models.SCHEMA_VERSION + 1})
        with self.assertRaises(config_transfer.ImportError_):
            config_transfer.read_import(newer)


if __name__ == '__main__':
    unittest.main()
