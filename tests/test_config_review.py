# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 / #14: the rows of the shared 「檢視變更」 review (docs/model-settings-design.md section 7).

One row is one setting: base, current, proposed. Values are compared after validation, never as
text. A row whose proposal equals the current value is not shown; one the user never changed is
pre-ticked and folded into one summary line; one the user changed is laid out (unticked for a
model recommendation, ticked for an import, answer 5); a recommendation the user declined stays
away until the recommended value changes. The point of all this is the anti-mergemaster rule:
the usual number of laid-out rows is 0 to 2.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_config_review
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import copy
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
sys.path.insert(0, os.path.join(REPO, 'tests'))

from test_model_overrides import R32_FILE, as_configured  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib import config_review  # noqa: E402
from whispernib import config_transfer  # noqa: E402
import make_windows_default_config as mk  # noqa: E402
from whispernib import model_recommendations  # noqa: E402
from whispernib import models  # noqa: E402
from whispernib import utils  # noqa: E402
from whispernib.model_ids import ModelId  # noqa: E402
from whispernib.model_recommendations import Recommendation  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'
R32_ID = ModelId(R32 + '-q8_0', R32)
PROMPT = ('model_options', 'common', 'initial_prompt')
HOTWORDS = ('model_options', 'common', 'hotwords')
TEMPERATURE = ('model_options', 'common', 'temperature')
CONDITION = ('model_options', 'local', 'condition_on_previous_text')
BASE_PROMPT = '以下是繁體中文的口述紀錄。'
REASON = {'en': 'why', 'zh_TW': '理由'}


def rec(keys, value):
    return Recommendation(keys, value, REASON, '')


def recs(*pairs):
    return {'.'.join(keys): rec(keys, value) for keys, value in pairs}


DEFAULTS = config_models.Config().model_dump()


def model_rows(current, recommendations, shipped=(), reviews=None):
    return config_review.model_rows(
        R32_ID, recommendations, lambda keys: config_models.lookup(current, keys),
        DEFAULTS, shipped, reviews or {})


def with_values(**values):
    config = copy.deepcopy(DEFAULTS)
    for dotted, value in values.items():
        utils._set_at(config, tuple(dotted.split('__')), value)
    return config


class Comparing(unittest.TestCase):
    def test_hotwords_as_a_string_or_a_list_are_the_same(self):
        self.assertTrue(config_review.same(HOTWORDS, 'a, b,  c', ['a', 'b', 'c']))

    def test_hotwords_order_matters(self):
        # the budget keeps the head of the list: a different order is a different value
        self.assertFalse(config_review.same(HOTWORDS, ['b', 'a'], ['a', 'b']))

    def test_surrounding_blanks_do_not_count(self):
        self.assertTrue(config_review.same(PROMPT, '  x \n', 'x'))

    def test_an_empty_prompt_is_no_prompt(self):
        # answer 10
        self.assertTrue(config_review.same(PROMPT, '', None))
        self.assertTrue(config_review.same(PROMPT, '   ', None))

    def test_numbers_compare_as_numbers(self):
        self.assertTrue(config_review.same(TEMPERATURE, 0, 0.0))
        self.assertFalse(config_review.same(TEMPERATURE, 0.1, 0.0))


class TheModelReview(unittest.TestCase):
    def test_a_proposal_equal_to_the_current_value_is_not_listed(self):
        rows = model_rows(with_values(), recs((PROMPT, None)))
        self.assertEqual(rows, [])

    def test_an_untouched_value_is_pre_ticked_and_folded(self):
        rows = model_rows(with_values(model_options__common__temperature=0.0),
                          recs((TEMPERATURE, 0.2)))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].expanded, rows[0].checked), (False, True))

    def test_a_value_the_user_changed_is_laid_out_and_not_ticked(self):
        current = with_values(model_options__common__initial_prompt='我的會議紀錄')
        rows = model_rows(current, recs((PROMPT, None)))
        self.assertEqual((rows[0].expanded, rows[0].checked), (True, False))
        self.assertEqual((rows[0].base, rows[0].current, rows[0].proposed),
                         (None, '我的會議紀錄', None))

    def test_a_shipped_template_value_counts_as_untouched(self):
        # ucf: a value any shipped version had is "not changed by the user"
        current = with_values(model_options__common__initial_prompt=BASE_PROMPT)
        shipped = [with_values(model_options__common__initial_prompt=BASE_PROMPT)]
        rows = model_rows(current, recs((PROMPT, None)), shipped=shipped)
        self.assertEqual((rows[0].expanded, rows[0].checked), (False, True))

    def test_a_value_accepted_before_counts_as_untouched(self):
        current = with_values(model_options__common__temperature=0.2)
        reviews = {'accepted': {'model_options.common.temperature': 0.2}, 'declined': {}}
        rows = model_rows(current, recs((TEMPERATURE, 0.4)), reviews=reviews)
        self.assertEqual((rows[0].expanded, rows[0].checked), (False, True))
        self.assertEqual(rows[0].base, 0.2)

    def test_a_declined_recommendation_stays_away(self):
        current = with_values(model_options__common__initial_prompt='mine')
        reviews = {'accepted': {}, 'declined': {'model_options.common.initial_prompt': None}}
        self.assertEqual(model_rows(current, recs((PROMPT, None)), reviews=reviews), [])

    def test_a_declined_recommendation_returns_when_the_recommendation_changes(self):
        current = with_values(model_options__common__initial_prompt='mine')
        reviews = {'accepted': {}, 'declined': {'model_options.common.initial_prompt': None}}
        rows = model_rows(current, recs((PROMPT, 'short')), reviews=reviews)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].expanded)

    def test_a_declined_value_is_compared_as_a_value(self):
        current = with_values(model_options__common__initial_prompt='mine')
        reviews = {'accepted': {}, 'declined': {'model_options.common.initial_prompt': ''}}
        self.assertEqual(model_rows(current, recs((PROMPT, None)), reviews=reviews), [])

    def test_rows_carry_the_model_and_the_reason(self):
        rows = model_rows(with_values(), recs((TEMPERATURE, 0.2)))
        self.assertEqual(rows[0].model, R32)
        self.assertEqual(rows[0].reason, REASON)
        self.assertEqual(rows[0].path, 'model_options.common.temperature')

    def test_a_variant_recommendation_is_written_to_the_variant(self):
        table = {R32 + '-q8_0': recs((TEMPERATURE, 0.2))}
        rows = config_review.model_rows(
            R32_ID, model_recommendations.for_model(R32_ID, table),
            lambda keys: config_models.lookup(DEFAULTS, keys), DEFAULTS, (), {},
            table=table)
        self.assertEqual(rows[0].model, R32 + '-q8_0')

    def test_the_summary_counts(self):
        current = with_values(model_options__common__initial_prompt='mine')
        rows = model_rows(current, recs((PROMPT, None), (TEMPERATURE, 0.2), (CONDITION, False)))
        self.assertEqual(config_review.counts(rows), (2, 1))   # (folded, laid out)


class TheFreshWindowsInstall(unittest.TestCase):
    """Answer 7: the full MSI seeds its default config. r3.2 recommends no initial prompt, and since #315
    the seeded one is empty: there is nothing to review."""

    def test_nothing_to_review(self):
        seeded = mk.build_config()
        current = copy.deepcopy(DEFAULTS)
        utils._merge_into(current, {k: v for k, v in seeded.items() if k != 'schema_version'})
        rows = model_rows(current, model_recommendations.for_model(R32_ID),
                          shipped=[seeded])
        self.assertEqual(config_review.counts(rows), (0, 0))

    def test_control_a_user_edited_prompt_is_laid_out(self):
        seeded = mk.build_config()
        current = copy.deepcopy(DEFAULTS)
        utils._merge_into(current, {k: v for k, v in seeded.items() if k != 'schema_version'})
        current['model_options']['common']['initial_prompt'] = '我自己寫的 prompt'
        rows = model_rows(current, model_recommendations.for_model(R32_ID), shipped=[seeded])
        self.assertEqual(config_review.counts(rows), (0, 1))


class ApplyingAModelReview(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        path = os.path.join(self.tmp, 'config.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'model_options': {'local': {'backend': 'whispercpp'},
                                              'whispercpp': {'model_path': R32_FILE},
                                              'common': {'initial_prompt': 'mine'}}}, f)
        cm = self.cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        resolver = mock.patch.object(ConfigManager, 'model_resolver', staticmethod(as_configured))
        resolver.start()
        self.addCleanup(resolver.stop)
        with mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''}), mock.patch('sys.stdout'):
            cm.load_user_config(path)

    def rows(self):
        return config_review.rows_for_model(self.cm, recs((PROMPT, None), (TEMPERATURE, 0.2)),
                                            shipped=())

    def test_ticked_rows_become_overrides_and_are_remembered_as_accepted(self):
        rows = self.rows()
        self.assertEqual(config_review.counts(rows), (1, 1))
        config_review.apply_model_review(self.cm, rows)    # prompt laid out, unticked
        self.assertEqual(self.cm.override_value(R32, TEMPERATURE), 0.2)
        self.assertEqual(self.cm.config['model_options']['common']['temperature'], 0.2)
        self.assertEqual(self.cm.model_reviews[R32]['accepted'],
                         {'model_options.common.temperature': 0.2})

    def test_a_laid_out_row_left_unticked_is_declined_by_value(self):
        config_review.apply_model_review(self.cm, self.rows())
        self.assertEqual(self.cm.model_reviews[R32]['declined'],
                         {'model_options.common.initial_prompt': None})
        self.assertEqual(self.cm.config['model_options']['common']['initial_prompt'], 'mine')

    def test_after_applying_nothing_is_left_to_review(self):
        config_review.apply_model_review(self.cm, self.rows())
        self.assertEqual(self.rows(), [])

    def test_ticking_the_laid_out_row_applies_it(self):
        rows = self.rows()
        for row in rows:
            row.checked = True
        config_review.apply_model_review(self.cm, rows)
        self.assertIsNone(self.cm.config['model_options']['common']['initial_prompt'])
        self.assertEqual(self.cm.global_value(PROMPT), 'mine', 'never applied to all models')

    def test_later_records_nothing(self):
        before = copy.deepcopy(self.cm.model_reviews)
        self.rows()
        self.assertEqual(self.cm.model_reviews, before)
        self.assertEqual(self.cm.model_overrides, {})


class TheImportReview(unittest.TestCase):
    """The same rows for an imported file (#14): base = default, current = this computer's value,
    proposed = the file's. Answer 5: a value changed here is laid out AND ticked."""

    def rows(self, local, imported, local_overrides=None, imported_overrides=None):
        return config_review.import_rows(local, imported, DEFAULTS,
                                         local_overrides or {}, imported_overrides or {})

    def test_equal_values_give_no_row(self):
        self.assertEqual(self.rows(with_values(), with_values()), [])

    def test_a_local_value_still_at_the_default_is_folded_and_ticked(self):
        rows = self.rows(with_values(), with_values(misc__save_recordings=7))
        self.assertEqual([(r.path, r.expanded, r.checked) for r in rows],
                         [('misc.save_recordings', False, True)])

    def test_a_local_value_changed_here_is_laid_out_and_ticked(self):
        rows = self.rows(with_values(misc__save_recordings=3), with_values(misc__save_recordings=7))
        self.assertEqual((rows[0].expanded, rows[0].checked), (True, True))

    def test_machine_and_secret_settings_are_never_rows(self):
        imported = with_values(model_options__local__model_path='/elsewhere',
                               model_options__api__api_key='sk-should-not-be-read',
                               model_options__use_api=True)
        self.assertEqual(self.rows(with_values(), imported), [])

    def test_a_setting_absent_from_the_file_is_not_a_change(self):
        self.assertEqual(self.rows(with_values(misc__save_recordings=3), {'misc': {}}), [])

    def test_an_imported_override_is_a_row_of_its_model(self):
        rows = self.rows(with_values(), with_values(), {},
                         {R32: {PROMPT: None}})
        self.assertEqual([(r.model, r.path, r.expanded, r.checked) for r in rows],
                         [(R32, 'model_options.common.initial_prompt', False, True)])

    def test_an_imported_override_equal_to_the_local_one_gives_no_row(self):
        self.assertEqual(self.rows(with_values(), with_values(), {R32: {PROMPT: ''}},
                                   {R32: {PROMPT: None}}), [])


class AShippedValueIsNotAChange(unittest.TestCase):
    """#495: a new installation begins with a shipped file, which differs from the built-in defaults
    on purpose (test_shipped_differences.py). Such a value is no change of the user's."""

    SHIPPED = [{'post_processing': {'add_trailing_space': False}}]

    def row(self, current, proposed):
        rows = config_review.import_rows(
            with_values(post_processing__add_trailing_space=current),
            with_values(post_processing__add_trailing_space=proposed), DEFAULTS, {}, {}, self.SHIPPED)
        return [(r.path, r.base, r.expanded, r.checked) for r in rows]

    def test_the_shipped_value_is_folded_and_shown_as_the_base(self):
        self.assertEqual(self.row(False, True),
                         [('post_processing.add_trailing_space', False, False, True)])

    def test_the_built_in_default_is_not_a_change_either(self):
        self.assertEqual(self.row(True, False),
                         [('post_processing.add_trailing_space', False, False, True)])

    def test_a_value_that_is_neither_is_laid_out_beside_what_was_shipped(self):
        rows = config_review.import_rows(
            with_values(misc__save_recordings=3), with_values(misc__save_recordings=7), DEFAULTS,
            {}, {}, [{'misc': {'save_recordings': 500}}])
        self.assertEqual([(r.base, r.expanded) for r in rows], [(500, True)])

    def test_a_value_that_was_shipped_before_is_no_change_either(self):
        """「！」 → 「。」 was on in the file of every new installation until 0.5.0-rc.4."""
        def rows(current, proposed):
            return [(r.path, r.base, r.expanded) for r in config_review.import_rows(
                with_values(post_processing__exclamation_to_period=current),
                with_values(post_processing__exclamation_to_period=proposed), DEFAULTS, {}, {},
                config_review.shipped_configs())]
        self.assertEqual(rows(True, False), [('post_processing.exclamation_to_period', False, False)])

    def test_the_review_of_an_import_reads_the_shipped_files(self):
        """A new installation of the Linux AppImage or of the Windows installer: its file as built."""
        manager = mock.Mock(_overrides={})
        manager.file_data.return_value = {'post_processing': {'add_trailing_space': False}}
        prepared = config_review.prepare_import({'post_processing': {'add_trailing_space': True}})
        with mock.patch.object(config_review, 'shipped_configs', return_value=self.SHIPPED):
            rows = config_transfer.import_review_rows(manager, prepared)
        self.assertEqual([(r.path, r.expanded) for r in rows],
                         [('post_processing.add_trailing_space', False)])


class AntiMergemaster(unittest.TestCase):
    """Two files that differ only in comments, quoting, indentation, key order and the hotwords
    form give 0 rows; the reverse control, one real change, gives exactly 1."""

    A = """\
# a comment
schema_version: 5
model_options:
  common:
    initial_prompt: "以下是會議紀錄。"
    hotwords: "Kafka, GitLab,  Docker"
    temperature: 0.0
misc:
  save_recordings: 20
"""
    B = """\
misc: {save_recordings: 20}   # order, flow style
model_options:
    common:
        temperature: 0
        hotwords:
          - Kafka
          - GitLab
          - Docker
        initial_prompt: '以下是會議紀錄。  '
"""

    def parsed(self, text):
        data = yaml.safe_load(text)
        return config_review.prepare_import(data)

    def test_formatting_only_gives_zero_rows(self):
        local = self.parsed(self.A)
        imported = self.parsed(self.B)
        self.assertEqual(config_review.import_rows(local.values, imported.values, DEFAULTS,
                                                   {}, {}), [])

    def test_control_one_real_change_gives_one_row(self):
        local = self.parsed(self.A)
        imported = self.parsed(self.B.replace('save_recordings: 20', 'save_recordings: 21'))
        rows = config_review.import_rows(local.values, imported.values, DEFAULTS, {}, {})
        self.assertEqual([r.path for r in rows], ['misc.save_recordings'])


if __name__ == '__main__':
    unittest.main()
