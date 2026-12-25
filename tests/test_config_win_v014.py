# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.8 item 6: a 0.1.x configuration upgrades cleanly.

tests/fixtures/config_win_v0.1.4.windows.yaml is this fork's own `config.zh-TW.windows.yaml` as the
`win-v0.1.4` release shipped it (`git show win-v0.1.4:config.zh-TW.windows.yaml`). The YAML values are
identical to the release (parsed with yaml.safe_load, the two files compare equal); only the comments
were edited, to remove internal information, so the file is not byte-identical. Nothing in this
test asserts byte identity: it copies the fixture and checks how the loader migrates its values.
It has no `schema_version`, so it is version 1 and runs every step of the chain up to the latest version.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_config_win_v014.py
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
from pydantic import BaseModel

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_models  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

FIXTURE = os.path.join(REPO, 'tests', 'fixtures', 'config_win_v0.1.4.windows.yaml')
LIST_SETTINGS = ('model_options.common.hotwords', 'recording_options.activation_key',
                 'post_processing.replacements', 'post_processing.opencc_keep')


def unknown_keys(model, trail=()):
    """The dotted paths of every key under a validated model that no model declares."""
    found = [trail + (key,) for key in (model.model_extra or {})]
    for name in type(model).model_fields:
        value = getattr(model, name)
        if isinstance(value, BaseModel):
            found += unknown_keys(value, trail + (name,))
    return found


class Win014Upgrade(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)
        with open(FIXTURE, encoding='utf-8') as f:
            self.original = yaml.safe_load(f)
        path = os.path.join(tmp, 'config.yaml')
        shutil.copyfile(FIXTURE, path)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        with mock.patch('builtins.print'):
            cm.load_user_config(path)
        self.cm = cm

    def test_the_fixture_is_a_version_1_file_with_the_old_keys(self):
        # the control for everything below: the file really has what the steps convert
        self.assertNotIn('schema_version', self.original)
        misc = self.original['misc']
        self.assertIn('hide_status_window', misc)
        self.assertIn('recording_indicator', misc)
        self.assertNotIn('status_indicator', misc)
        for path in LIST_SETTINGS:
            section, *rest = path.split('.')
            node = self.original[section]
            for key in rest:
                node = node[key]
            self.assertIsInstance(node, str, path)
        self.assertGreater(len(self.original['model_options']['common']['hotwords']), 100)

    def test_it_is_version_1_and_the_chain_ends_at_the_latest_version(self):
        self.assertEqual(self.cm.file_version, 1)
        self.assertEqual(config_models.SCHEMA_VERSION, 9)
        self.assertFalse(self.cm.read_only)
        self.assertEqual(self.cm.pending_questions, [])

    def test_the_prompt_text_of_that_release_goes(self):       # #315
        self.assertTrue(self.original['model_options']['common']['initial_prompt'])      # control
        self.assertIsNone(self.cm.config['model_options']['common']['initial_prompt'])

    def test_no_problem_is_reported(self):
        self.assertEqual(self.cm.problems, [])
        self.assertEqual(config_models.problems(self.cm.config), [])

    def test_the_two_status_switches_became_status_indicator(self):
        misc = self.cm.config['misc']
        self.assertNotIn('hide_status_window', misc)
        self.assertNotIn('recording_indicator', misc)
        # upgrade_1_to_2: an explicitly stored recording_indicator wins over hide_status_window
        self.assertIs(self.original['misc']['recording_indicator'], True)
        self.assertIs(misc['status_indicator'], True)

    def test_the_four_list_settings_are_lists_with_the_same_items(self):
        for path in LIST_SETTINGS:
            section, *rest = path.split('.')
            old, new = self.original[section], self.cm.config[section]
            for key in rest:
                old, new = old[key], new[key]
            self.assertIsInstance(new, list, path)
            self.assertEqual(new, config_models.comma_items(old), path)
            self.assertTrue(new, path)
        self.assertEqual(self.cm.config['recording_options']['activation_key'], ['ctrl_right'])
        self.assertIn('Claude Code', self.cm.config['model_options']['common']['hotwords'])

    def test_no_key_is_left_that_the_models_do_not_know(self):
        model = config_models.Config(**self.cm.config)
        self.assertEqual(unknown_keys(model), [])
        # control: the walk does see an unknown key when there is one
        broken = {**self.cm.config, 'misc': {**self.cm.config['misc'], 'hide_status_window': True}}
        self.assertEqual(unknown_keys(config_models.Config(**broken)), [('misc', 'hide_status_window')])


if __name__ == '__main__':
    unittest.main()
