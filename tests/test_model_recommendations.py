# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 answer 3: the recommendations ship with the app in src/whisperwriter/model_recommendations.yaml, keyed by
model id, one reason per entry. They are only an input of the review, never a layer of the
resolution (docs/model-settings-design.md sections 5 and 6).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_recommendations
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import model_recommendations  # noqa: E402
from whisperwriter.model_ids import ModelId  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'
PROMPT = 'model_options.common.initial_prompt'


class TheShippedFile(unittest.TestCase):
    def setUp(self):
        with open(model_recommendations.FILE, encoding='utf-8') as f:
            self.data = yaml.safe_load(f)

    def test_it_is_sound(self):
        self.assertEqual(model_recommendations.problems(self.data), [])

    def test_control_it_is_not_empty_and_carries_r32s_prompt(self):
        table = model_recommendations.load()
        self.assertIn(R32, table)
        self.assertIsNone(table[R32][PROMPT].value)
        self.assertTrue(table[R32][PROMPT].reason['zh_TW'])

    def test_the_pyinstaller_spec_ships_it(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'),
                  encoding='utf-8') as f:
            self.assertIn("'model_recommendations.yaml'", f.read())


class Problems(unittest.TestCase):
    GOOD_REASON = {'en': 'why', 'zh_TW': '理由'}

    def test_a_legacy_id_is_refused(self):
        found = model_recommendations.problems(
            {'breeze-turbo-r32': {PROMPT: {'value': None, 'reason': self.GOOD_REASON}}})
        self.assertTrue(found)

    def test_a_setting_that_is_not_model_scoped_is_refused(self):
        found = model_recommendations.problems(
            {R32: {'misc.save_recordings': {'value': 3, 'reason': self.GOOD_REASON}}})
        self.assertEqual(found[0][1], 'not a model-scoped setting')

    def test_a_value_the_setting_refuses_is_refused(self):
        found = model_recommendations.problems(
            {R32: {'model_options.common.temperature': {'value': 5, 'reason': self.GOOD_REASON}}})
        self.assertEqual(len(found), 1)

    def test_a_reason_in_both_languages_is_required(self):
        found = model_recommendations.problems({R32: {PROMPT: {'value': None, 'reason': {'en': 'x'}}}})
        self.assertEqual(found[0][1], 'needs a reason in en and zh_TW')

    def test_an_unsound_file_gives_no_recommendation(self):
        with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False, encoding='utf-8') as f:
            yaml.safe_dump({R32: {'misc.save_recordings': {'value': 3}}}, f)
        self.addCleanup(os.unlink, f.name)
        with mock.patch('sys.stdout'):
            self.assertEqual(model_recommendations.load(f.name), {})


class ForModel(unittest.TestCase):
    TABLE = {
        R32: {PROMPT: model_recommendations.Recommendation(('a',), 'family', {}, ''),
              'x': model_recommendations.Recommendation(('x',), 1, {}, '')},
        R32 + '-q8_0': {PROMPT: model_recommendations.Recommendation(('a',), 'variant', {}, '')},
    }

    def test_the_variant_wins_over_the_family(self):
        found = model_recommendations.for_model(ModelId(R32 + '-q8_0', R32), self.TABLE)
        self.assertEqual(found[PROMPT].value, 'variant')
        self.assertEqual(found['x'].value, 1)

    def test_an_unknown_or_no_model_has_none(self):
        self.assertEqual(model_recommendations.for_model(ModelId('base', 'base'), self.TABLE), {})
        self.assertEqual(model_recommendations.for_model(None, self.TABLE), {})

    def test_the_reason_follows_the_language(self):
        rec = model_recommendations.Recommendation(('a',), None, {'en': 'E', 'zh_TW': '中'}, '')
        self.assertEqual(model_recommendations.reason_text(rec, 'zh_TW'), '中')
        self.assertEqual(model_recommendations.reason_text(rec, 'en'), 'E')


if __name__ == '__main__':
    unittest.main()
