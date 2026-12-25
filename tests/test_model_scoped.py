# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 answer 1: the settings whose best value depends on the model carry `ui(model_scoped=True)`
(docs/model-settings-design.md section 4). Only portable settings that take effect without a
restart may be model-scoped: switching the model rebuilds the backend anyway.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_scoped
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_models  # noqa: E402

# (a sixth, `without_timestamps`, went with faster-whisper, #272)
THE_FIVE = [
    ('model_options', 'common', 'temperature'),
    ('model_options', 'common', 'initial_prompt'),
    ('model_options', 'common', 'hotwords'),
    ('model_options', 'whispercpp', 'suppress_nst'),
    ('model_options', 'local', 'condition_on_previous_text'),
]


class WhichSettings(unittest.TestCase):
    def test_exactly_the_ones_of_answer_one_in_schema_order(self):
        self.assertEqual(config_models.model_scoped_paths(), THE_FIVE)

    def test_not_yet_the_ones_left_open(self):
        for keys in [('model_options', 'local', 'vad_filter'),
                     ('model_options', 'common', 'language'),
                     ('post_processing', 'collapse_punctuation'),
                     ('post_processing', 'exclamation_to_period')]:
            self.assertNotIn(keys, config_models.model_scoped_paths())

    def test_every_one_is_portable(self):
        for keys in config_models.model_scoped_paths():
            self.assertEqual(config_models.field_meta(keys).get('portability'),
                             config_models.PORTABLE, keys)

    def test_every_one_applies_without_a_restart(self):
        for keys in config_models.model_scoped_paths():
            self.assertIn(config_models.field_meta(keys).get('apply'),
                          ('live', 'reload_backend'), keys)

    def test_is_model_scoped_takes_a_dotted_path_or_keys(self):
        self.assertTrue(config_models.is_model_scoped('model_options.common.initial_prompt'))
        self.assertTrue(config_models.is_model_scoped(('model_options', 'common', 'hotwords')))
        self.assertFalse(config_models.is_model_scoped('model_options.whispercpp.model_path'))
        self.assertFalse(config_models.is_model_scoped('no.such.setting'))


if __name__ == '__main__':
    unittest.main()
