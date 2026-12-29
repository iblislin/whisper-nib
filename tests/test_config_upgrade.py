# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.7 item 1: the versioned configuration schema -- the chain of one-function-per-step upgrades
(`upgrade_N_to_N+1(config, ask)`), the declarative questions a step may ask, and the portability
class every setting carries.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_config_upgrade
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import copy
import os
import re
import sys
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import config_models  # noqa: E402
from whispernib import config_upgrade  # noqa: E402
from whispernib import models  # noqa: E402
from whispernib.config_upgrade import Option, Question  # noqa: E402


def fake_asking_step(config, ask):
    """A step that needs the user: where the old `speed` goes. Appended after the real steps
    in the tests (its question id keeps the name it had when it was the 4 -> 5 step)."""
    choice = ask(Question(
        id='v5.speed', title='Speed', explanation='Where does the old speed go?',
        options=(Option('fast', 'Fast'), Option('slow', 'Slow')), default='slow'))
    config['speed_mode'] = choice
    config.pop('speed', None)


REAL_STEPS = config_upgrade.STEPS


def fake_silent_step(config, ask):
    config['touched_by_v6'] = True


class TheRegistry(unittest.TestCase):
    def test_the_version_constant_is_the_number_of_steps_plus_one(self):
        self.assertEqual(config_models.SCHEMA_VERSION, len(config_upgrade.STEPS) + 1)

    def test_steps_are_named_for_their_position(self):
        for index, step in enumerate(config_upgrade.STEPS, start=1):
            self.assertEqual(step.__name__, f'upgrade_{index}_to_{index + 1}')

    def test_today_nine_steps_carry_the_migrations_in_historical_order(self):
        self.assertEqual([s.__name__ for s in config_upgrade.STEPS],
                         ['upgrade_1_to_2', 'upgrade_2_to_3', 'upgrade_3_to_4', 'upgrade_4_to_5',
                          'upgrade_5_to_6', 'upgrade_6_to_7', 'upgrade_7_to_8', 'upgrade_8_to_9',
                          'upgrade_9_to_10'])
        self.assertEqual(config_models.SCHEMA_VERSION, 10)

    def test_no_released_step_asks_anything(self):
        for step in config_upgrade.STEPS:
            asked = []
            step({}, asked.append)
            self.assertEqual(asked, [], step.__name__)

    def test_question_ids_name_their_step(self):
        # the convention the fake step follows: 'v<target version>.<name>'
        self.assertTrue(re.fullmatch(r'v\d+\.[a-z_]+', fake_asking_step_question().id))


def fake_asking_step_question():
    seen = []
    fake_asking_step({}, lambda q: seen.append(q) or q.default)
    return seen[0]


class StoredVersion(unittest.TestCase):
    def test_a_file_without_the_key_is_version_one(self):
        self.assertEqual(config_upgrade.stored_version({'misc': {}}), 1)

    def test_an_integer_is_taken(self):
        self.assertEqual(config_upgrade.stored_version({'schema_version': 3}), 3)

    def test_a_value_that_is_not_a_positive_integer_counts_as_version_one(self):
        for bad in (0, -2, 'two', 2.5, True, None, [3]):
            with self.subTest(bad=bad):
                self.assertEqual(config_upgrade.stored_version({'schema_version': bad}), 1)


class StepOneToTwo(unittest.TestCase):
    """rc.5: misc.hide_status_window and misc.recording_indicator became misc.status_indicator."""

    def run_step(self, misc):
        config = {'misc': dict(misc)}
        config_upgrade.upgrade_1_to_2(config, config_upgrade.refuse_to_ask)
        return config['misc']

    def test_hidden_status_window_becomes_an_off_indicator(self):
        self.assertEqual(self.run_step({'hide_status_window': True}), {'status_indicator': False})

    def test_a_shown_status_window_becomes_an_on_indicator(self):
        self.assertEqual(self.run_step({'hide_status_window': False}), {'status_indicator': True})

    def test_a_stored_recording_indicator_beats_the_hidden_flag(self):
        self.assertEqual(self.run_step({'recording_indicator': True, 'hide_status_window': True}),
                         {'status_indicator': True})

    def test_a_stored_status_indicator_is_the_newest_word_and_wins(self):
        self.assertEqual(self.run_step({'status_indicator': False, 'recording_indicator': True,
                                        'hide_status_window': False}),
                         {'status_indicator': False})

    def test_nothing_stored_stays_nothing(self):
        self.assertEqual(self.run_step({'save_recordings': 3}), {'save_recordings': 3})

    def test_a_config_without_misc_is_untouched(self):
        config = {'recording_options': {'recording_mode': 'continuous'}}
        before = copy.deepcopy(config)
        config_upgrade.upgrade_1_to_2(config, config_upgrade.refuse_to_ask)
        self.assertEqual(config, before)


class StepTwoToThree(unittest.TestCase):
    """rc.6 item 6: model_options.whispercpp.use_gpu (a bool) became `device`."""

    def run_step(self, whispercpp):
        config = {'model_options': {'whispercpp': dict(whispercpp)}}
        config_upgrade.upgrade_2_to_3(config, config_upgrade.refuse_to_ask)
        return config['model_options']['whispercpp']

    def test_true_is_gpu_and_false_is_cpu(self):
        self.assertEqual(self.run_step({'use_gpu': True}), {'device': 'gpu'})
        self.assertEqual(self.run_step({'use_gpu': False}), {'device': 'cpu'})

    def test_a_stored_device_wins_and_the_old_key_goes(self):
        self.assertEqual(self.run_step({'use_gpu': False, 'device': 'gpu'}), {'device': 'gpu'})

    def test_a_value_that_is_not_a_bool_is_dropped_without_guessing(self):
        self.assertEqual(self.run_step({'use_gpu': 'maybe'}), {})

    def test_other_keys_and_a_missing_section_are_left_alone(self):
        self.assertEqual(self.run_step({'threads': 8}), {'threads': 8})
        config = {'misc': {'save_recordings': 3}}
        config_upgrade.upgrade_2_to_3(config, config_upgrade.refuse_to_ask)
        self.assertEqual(config, {'misc': {'save_recordings': 3}})


class TheChain(unittest.TestCase):
    OLD = {'misc': {'hide_status_window': True},
           'model_options': {'whispercpp': {'use_gpu': True}}}

    def test_a_version_one_file_runs_every_step_in_order(self):
        config = copy.deepcopy(self.OLD)
        outcome = config_upgrade.upgrade(config)
        self.assertEqual((outcome.from_version, outcome.to_version), (1, 10))
        self.assertEqual(config, {'misc': {'status_indicator': False},
                                  'model_options': {'whispercpp': {'device': 'gpu'}}})

    def test_the_steps_run_in_historical_order(self):
        order = []
        steps = tuple(self.recording(order, f'step{n}') for n in (1, 2, 3))
        with mock.patch.object(config_upgrade, 'STEPS', steps), \
                mock.patch.object(config_models, 'SCHEMA_VERSION', 4):
            config_upgrade.upgrade({})
        self.assertEqual(order, ['step1', 'step2', 'step3'])

    def test_a_version_two_file_skips_the_first_step(self):
        order = []
        steps = tuple(self.recording(order, f'step{n}') for n in (1, 2, 3))
        with mock.patch.object(config_upgrade, 'STEPS', steps), \
                mock.patch.object(config_models, 'SCHEMA_VERSION', 4):
            outcome = config_upgrade.upgrade({'schema_version': 2})
        self.assertEqual(order, ['step2', 'step3'])
        self.assertEqual(outcome.from_version, 2)

    @staticmethod
    def recording(order, name):
        def step(config, ask):
            order.append(name)
        return step

    def test_a_file_at_the_current_version_runs_nothing(self):
        config = {'schema_version': config_models.SCHEMA_VERSION, 'misc': {'hide_status_window': True}}
        outcome = config_upgrade.upgrade(config)
        self.assertEqual(outcome.from_version, outcome.to_version)
        self.assertEqual(config, {'misc': {'hide_status_window': True}})   # untouched but the key

    def test_the_version_key_leaves_the_dict(self):
        config = {'schema_version': 3}
        config_upgrade.upgrade(config)
        self.assertNotIn('schema_version', config)

    def test_a_missing_step_is_loud(self):
        with mock.patch.object(config_models, 'SCHEMA_VERSION', len(config_upgrade.STEPS) + 2):
            with self.assertRaises(RuntimeError):
                config_upgrade.upgrade({})

    def test_a_non_dict_is_returned_as_it_is(self):
        outcome = config_upgrade.upgrade(None)
        self.assertEqual(outcome.from_version, outcome.to_version)

    def test_running_the_chain_twice_changes_nothing_more(self):
        config = copy.deepcopy(self.OLD)
        config_upgrade.upgrade(config)
        once = copy.deepcopy(config)
        config_upgrade.upgrade(config)
        self.assertEqual(config, once)

    def test_migrate_stored_is_the_whole_chain_with_the_defaults(self):
        config = copy.deepcopy(self.OLD)
        config_models.migrate_stored(config)
        self.assertEqual(config, {'misc': {'status_indicator': False},
                                  'model_options': {'whispercpp': {'device': 'gpu'}}})


class TheFourToFiveStep(unittest.TestCase):
    """#13 answer 12: version 5 adds the top-level keys model_overrides and model_reviews. The
    step changes no content (no value moves, no recommendation is applied): its only job is that
    a version-4 program sees the file as newer and leaves it alone."""

    FILE = {'model_options': {'common': {'initial_prompt': 'x', 'hotwords': ['a', 'b']},
                              'local': {'model_path': '/m/breeze-turbo-r32'}},
            'misc': {'save_recordings': 3},
            'model_overrides': {'whisper-turbo-zhtw-r3.2': {
                'model_options': {'common': {'initial_prompt': None}}}}}

    def test_it_changes_nothing(self):
        config = copy.deepcopy(self.FILE)
        config_upgrade.upgrade_4_to_5(config, config_upgrade.refuse_to_ask)
        self.assertEqual(config, self.FILE)

    def test_it_changes_nothing_the_second_time_either(self):
        config = copy.deepcopy(self.FILE)
        config_upgrade.upgrade_4_to_5(config, config_upgrade.refuse_to_ask)
        config_upgrade.upgrade_4_to_5(config, config_upgrade.refuse_to_ask)
        self.assertEqual(config, self.FILE)

    def test_a_version_four_file_reaches_five_unchanged(self):
        config = dict(copy.deepcopy(self.FILE), schema_version=4)
        with mock.patch.object(config_models, 'SCHEMA_VERSION', 5):
            outcome = config_upgrade.upgrade(config)
        self.assertEqual((outcome.from_version, outcome.to_version), (4, 5))
        self.assertEqual(config, self.FILE)

    def test_a_version_four_program_sees_a_version_five_file_as_newer(self):
        with mock.patch.object(config_upgrade, 'STEPS', REAL_STEPS[:3]), \
                mock.patch.object(config_models, 'SCHEMA_VERSION', 4):
            config = dict(copy.deepcopy(self.FILE), schema_version=5)
            outcome = config_upgrade.upgrade(config)
        self.assertTrue(outcome.newer)
        self.assertEqual(config, self.FILE)


class TheFiveToSixStep(unittest.TestCase):
    """#235: the live preview is on by default, and an existing file gets it on, once."""

    def upgraded(self, config):
        config_upgrade.upgrade(config)
        return config

    def test_a_stored_off_of_an_older_file_becomes_the_default(self):
        for version in (1, 5):
            config = {'schema_version': version,
                      'misc': {'whisper_stream_preview': False, 'save_recordings': 3}}
            self.assertEqual(self.upgraded(config), {'misc': {'save_recordings': 3}})
        self.assertIs(config_models.Config().misc.whisper_stream_preview, True)

    def test_off_in_a_version_six_file_is_the_users_word(self):
        config = {'schema_version': 6, 'misc': {'whisper_stream_preview': False}}
        self.assertEqual(self.upgraded(config), {'misc': {'whisper_stream_preview': False}})

    def test_on_and_anything_else_are_left_alone(self):
        for misc in ({'whisper_stream_preview': True}, {'save_recordings': 3}, {}, None, 'broken'):
            self.assertEqual(self.upgraded({'schema_version': 5, 'misc': misc}), {'misc': misc})
        self.assertEqual(self.upgraded({'schema_version': 5}), {})


class TheSixToSevenStep(unittest.TestCase):
    """#272: the threads are automatic by default, and a stored 4 is dropped once."""

    def upgraded(self, version, whispercpp):
        config = {'schema_version': version, 'model_options': {'whispercpp': dict(whispercpp)}}
        config_upgrade.upgrade(config)
        return config['model_options']['whispercpp']

    def test_a_stored_4_of_an_older_file_goes(self):
        for version in (1, 6):
            self.assertEqual(self.upgraded(version, {'threads': 4, 'extra_args': '-nfa'}),
                             {'extra_args': '-nfa'})
        self.assertIsNone(config_models.Config().model_options.whispercpp.threads)

    def test_any_other_value_stays(self):
        for stored in ({'threads': 6}, {'threads': 2}, {'threads': None}, {}):
            self.assertEqual(self.upgraded(6, stored), stored)

    def test_a_4_in_a_version_seven_file_is_the_users_word(self):
        self.assertEqual(self.upgraded(7, {'threads': 4}), {'threads': 4})

    def test_a_missing_or_broken_section_is_left_alone(self):
        for options in ({}, {'whispercpp': None}, {'whispercpp': 'broken'}, None):
            config = {'schema_version': 6, 'model_options': options}
            config_upgrade.upgrade(config)
            self.assertEqual(config, {'model_options': options})


class TheSevenToEightStep(unittest.TestCase):
    """#315: a prompt text that we shipped is cleared once; a text of the user's never is."""

    # written out here, as `git log -p -- config.zh-TW.yaml config.zh-TW.windows.yaml` has them
    SHIPPED = {
        '2026-08-03': '以下是繁體中文的口述紀錄,內容中英夾雜。範例:我剛把 Kafka 的 consumer group 重設,然後在 GitLab '
                      '開了一個 MR,請幫我看 pipeline 有沒有過。',
        '2026-09-14': '以下是繁體中文的口述紀錄,內容中英夾雜。範例:我剛把 Kafka 的 consumer group 重設,然後用 glab 在 '
                      'GitLab 開了一個 MR,請幫我看 pipeline 有沒有過。我請 Claude Code 讀 CLAUDE.md 裡的規則,Claude '
                      '回完我就 commit。',
        '2026-09-14, later': '以下是繁體中文的口述紀錄,內容中英夾雜。範例:我剛把 Kafka 的 consumer group 重設,然後用 '
                             'glab 在 GitLab 開了一個 MR,請幫我看 pipeline 有沒有過。我請 Claude Code 讀 CLAUDE.md '
                             '裡的規則,Claude 回完我就 commit。我的工作站是 Arch Linux,機器上跑 Ubuntu 跟 '
                             'Debian,另外還有 Fedora、Alpine 跟 Rocky Linux 的容器。',
        '2026-12-08': '以下是繁體中文的口述紀錄，內容中英夾雜。範例：我把會議資料放在 Google Drive，下午再用 email '
                      '寄給大家，順便確認一下 Wi-Fi 密碼。',
    }

    def upgraded(self, prompt, version=7, **more):
        config = {'schema_version': version,
                  'model_options': {'common': {'language': 'zh', 'initial_prompt': prompt}}, **more}
        config_upgrade.upgrade(config)
        return config

    def test_the_step_knows_every_shipped_text(self):
        self.assertEqual(sorted(config_upgrade.SHIPPED_INITIAL_PROMPTS), sorted(self.SHIPPED.values()))

    def test_each_shipped_text_goes(self):
        for when, text in self.SHIPPED.items():
            for version in (1, 7):
                with self.subTest(shipped=when, version=version):
                    self.assertEqual(self.upgraded(text, version),
                                     {'model_options': {'common': {'language': 'zh'}}})
        self.assertIsNone(config_models.Config().model_options.common.initial_prompt)

    def test_one_other_character_makes_it_the_users(self):
        for when, text in self.SHIPPED.items():
            for mine in (text[:-1], text + ' ', '\n' + text, text.replace('口述', '會議'), text + '你好。'):
                with self.subTest(shipped=when, mine=mine[-6:]):
                    self.assertEqual(self.upgraded(mine)['model_options']['common']['initial_prompt'], mine)

    def test_anything_else_stays(self):
        for mine in ('以下是會議紀錄。', '', None, 5):
            self.assertEqual(self.upgraded(mine)['model_options']['common'],
                             {'language': 'zh', 'initial_prompt': mine})

    def test_a_shipped_text_in_a_version_eight_file_is_the_users_word(self):
        text = self.SHIPPED['2026-12-08']
        self.assertEqual(self.upgraded(text, 8)['model_options']['common']['initial_prompt'], text)

    def test_the_shipped_configurations_have_none(self):
        for name in ('config.zh-TW.yaml', 'config.zh-TW.windows.yaml'):
            with open(os.path.join(REPO, name), encoding='utf-8') as f:
                config = yaml.safe_load(f)
            self.assertEqual(config['schema_version'], config_models.SCHEMA_VERSION, name)
            self.assertIn('initial_prompt', config['model_options']['common'], name)
            self.assertIsNone(config['model_options']['common']['initial_prompt'], name)

    def test_a_models_own_value_goes_too(self):
        shipped = self.SHIPPED['2026-12-08']

        def after(shared, own):
            config = self.upgraded(shared, model_overrides={
                'a-model': {'model_options': {'common': {'initial_prompt': own, 'temperature': 0.2}}}})
            return config['model_overrides']['a-model']['model_options']['common']
        self.assertEqual(after(shipped, shipped), {'temperature': 0.2})
        self.assertEqual(after(None, shipped), {'temperature': 0.2})
        # nothing must not turn into the shared text
        self.assertEqual(after('我的會議', shipped), {'initial_prompt': None, 'temperature': 0.2})
        self.assertEqual(after(shipped, '我的會議'), {'initial_prompt': '我的會議', 'temperature': 0.2})

    def test_a_missing_or_broken_section_is_left_alone(self):
        for rest in ({}, {'model_options': None}, {'model_options': {'common': 'broken'}},
                     {'model_overrides': None}, {'model_overrides': {'x': None, 'y': {'model_options': []}}}):
            config = dict(copy.deepcopy(rest), schema_version=7)
            config_upgrade.upgrade(config)
            self.assertEqual(config, rest)


class OneEngine(unittest.TestCase):
    """8 -> 9 (#272): faster-whisper is gone. Synthetic files, as the program saves them (every
    setting) and as people write them (some)."""

    def saved(self, backend, **local):
        """What 0.4 saves: also the settings of the engine that is not in use, at their defaults."""
        return {'schema_version': 8, 'model_options': {
            'use_api': False,
            'local': {'model': 'base', 'model_path': None, 'device': 'auto', 'compute_type': 'default',
                      'condition_on_previous_text': False, 'vad_filter': True,
                      'without_timestamps': True, 'backend': backend, **local},
            'whispercpp': {'server_path': None, 'model_path': None, 'vad_model_path': None,
                           'device': 'gpu', 'threads': None}}}

    def upgraded(self, config):
        config = copy.deepcopy(config)
        config_upgrade.upgrade(config)
        return config['model_options']

    def valid(self, options):
        self.assertEqual(config_models.problems({'model_options': options}), [])

    def test_the_settings_of_the_old_engine_go_and_the_shared_ones_stay(self):
        got = self.upgraded(self.saved('ctranslate2', model_path='/m/ct2/x', device='cuda'))
        self.assertEqual(got['local'], {'condition_on_previous_text': False, 'vad_filter': True})
        self.assertEqual(got['whispercpp']['device'], 'gpu')
        self.valid(got)

    def test_the_processor_stays_the_processor(self):
        got = self.upgraded(self.saved('ctranslate2', device='cpu'))
        self.assertEqual(got['whispercpp']['device'], 'cpu')
        self.assertEqual(self.upgraded({'schema_version': 8, 'model_options': {
            'local': {'device': 'cpu'}}}), {'local': {}, 'whispercpp': {'device': 'cpu'}})

    def test_the_vad_filter_keeps_working(self):
        """The saved null belonged to the engine that was not in use."""
        got = self.upgraded(self.saved('ctranslate2'))
        self.assertNotIn('vad_model_path', got['whispercpp'])
        self.assertEqual(config_models.Config().model_options.whispercpp.vad_model_path,
                         'models/' + models.VAD_FILE)
        mine = self.saved('ctranslate2')
        mine['model_options']['whispercpp']['vad_model_path'] = '/my/vad.bin'
        self.assertEqual(self.upgraded(mine)['whispercpp']['vad_model_path'], '/my/vad.bin')

    def test_who_had_whisper_cpp_changes_nothing_but_the_left_overs(self):
        before = self.saved('whispercpp', device='cpu')
        got = self.upgraded(before)
        self.assertEqual(got['whispercpp'], before['model_options']['whispercpp'])  # null VAD: chosen
        self.assertEqual(got['local'], {'condition_on_previous_text': False, 'vad_filter': True,
                                        'backend': 'whispercpp'})
        self.valid(got)

    def test_a_profile_that_only_names_a_ct2_model_selects_nothing(self):
        self.assertEqual(self.upgraded({'model_options': {'local': {'model_path': 'models/x-ct2'}}}),
                         {'local': {}})

    def test_a_models_own_values(self):
        config = dict(self.saved('ctranslate2'), model_overrides={'x': {'model_options': {
            'local': {'without_timestamps': True, 'condition_on_previous_text': True}}}})
        config_upgrade.upgrade(config)
        self.assertEqual(config['model_overrides']['x']['model_options'],
                         {'local': {'condition_on_previous_text': True}})

    def test_which_engine_a_file_runs(self):
        for local, old in (({'backend': 'ctranslate2'}, True), ({'model': 'small'}, True),
                           ({'backend': 'whispercpp', 'model': 'small'}, False),
                           ({'vad_filter': True}, False), ({}, False), (None, False)):
            with self.subTest(local=local):
                config = {'model_options': {'local': local}}
                self.assertEqual(config_upgrade.selects_faster_whisper(config), old)

    def test_a_missing_or_broken_section_is_left_alone(self):
        for rest in ({}, {'model_options': None}, {'model_options': {'local': 'broken'}},
                     {'model_overrides': None}, {'model_overrides': {'x': None}},
                     {'model_options': {'local': {'backend': None}, 'whispercpp': None}}):
            config = dict(copy.deepcopy(rest), schema_version=8)
            config_upgrade.upgrade(config)
            self.assertEqual(config, rest)


class NoExportedWords(unittest.TestCase):
    """9 -> 10 (#439, #521): the two settings for a file that an input method exported are gone."""

    def test_the_two_go_and_all_else_stays(self):
        for direct in (True, False):
            for old in ({'bopomofo_words': True, 'bopomofo_export': 'C:\\words.txt'}, {'bopomofo_words': False},
                        {'bopomofo_export': None}, {}):
                rest = {'misc': {'bopomofo_direct': direct, 'input_method_words': True}, 'updates': {'channel': 'beta'}}
                config = copy.deepcopy(rest)
                config['misc'].update(old)
                config['schema_version'] = 9
                config_upgrade.upgrade(config)
                self.assertEqual(config, rest)

    def test_a_missing_or_broken_section_is_left_alone(self):
        for rest in ({}, {'misc': None}, {'misc': 'broken'}):
            config = dict(copy.deepcopy(rest), schema_version=9)
            config_upgrade.upgrade(config)
            self.assertEqual(config, rest)


class FakeStepsThatAsk(unittest.TestCase):
    """The mechanism, proven with steps this test defines: nothing real asks yet."""

    def setUp(self):
        steps = config_upgrade.STEPS + (fake_asking_step, fake_silent_step)
        for target, name, value in ((config_upgrade, 'STEPS', steps),
                                    (config_models, 'SCHEMA_VERSION', len(steps) + 1)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_question_is_collected_with_its_default(self):
        outcome = config_upgrade.upgrade({'speed': 'x'})
        self.assertEqual([q.id for q in outcome.questions], ['v5.speed'])
        question = outcome.questions[0]
        self.assertEqual((question.title, question.default), ('Speed', 'slow'))
        self.assertEqual([o.value for o in question.options], ['fast', 'slow'])

    def test_without_an_answer_the_default_is_applied(self):
        config = {'speed': 'x'}
        config_upgrade.upgrade(config)
        self.assertEqual(config['speed_mode'], 'slow')
        self.assertNotIn('speed', config)

    def test_an_answer_is_applied(self):
        config = {}
        config_upgrade.upgrade(config, answers={'v5.speed': 'fast'})
        self.assertEqual(config['speed_mode'], 'fast')

    def test_an_answer_that_is_not_an_option_falls_back_to_the_default(self):
        config = {}
        config_upgrade.upgrade(config, answers={'v5.speed': 'ludicrous'})
        self.assertEqual(config['speed_mode'], 'slow')

    def test_steps_after_the_asking_one_still_run(self):
        config = {}
        config_upgrade.upgrade(config)
        self.assertTrue(config['touched_by_v6'])

    def test_a_file_already_past_the_asking_step_is_not_asked(self):
        config = {'schema_version': len(REAL_STEPS) + 2}   # the asking step's target
        outcome = config_upgrade.upgrade(config)
        self.assertEqual(outcome.questions, ())
        self.assertNotIn('speed_mode', config)
        self.assertTrue(config['touched_by_v6'])

    def test_pending_questions_are_the_ones_without_an_answer(self):
        config = {}
        outcome = config_upgrade.upgrade(config, answers={})
        self.assertEqual(config_upgrade.unanswered(outcome, {}), list(outcome.questions))
        self.assertEqual(config_upgrade.unanswered(outcome, {'v5.speed': 'fast'}), [])

    def test_the_questions_do_not_touch_the_caller_beyond_the_dict(self):
        # a dry run for planning must not change the real dict
        config = {'speed': 'x'}
        before = copy.deepcopy(config)
        questions = config_upgrade.plan(config)
        self.assertEqual(config, before)
        self.assertEqual([q.id for q in questions], ['v5.speed'])

    def test_a_newer_file_is_not_upgraded_and_asks_nothing(self):
        config = {'schema_version': config_models.SCHEMA_VERSION + 1, 'speed': 'x'}
        outcome = config_upgrade.upgrade(config)
        self.assertTrue(outcome.newer)
        self.assertEqual(outcome.questions, ())
        self.assertEqual(config, {'speed': 'x'})


class TheQuestionIsDeclarative(unittest.TestCase):
    def test_the_default_must_be_one_of_the_options(self):
        with self.assertRaises(ValueError):
            Question(id='v9.x', title='t', explanation='e',
                     options=(Option('a', 'A'),), default='b')

    def test_there_must_be_two_or_more_options(self):
        with self.assertRaises(ValueError):
            Question(id='v9.x', title='t', explanation='e',
                     options=(Option('a', 'A'),), default='a')

    def test_a_question_is_hashable_data(self):
        q = Question(id='v9.x', title='t', explanation='e',
                     options=(Option('a', 'A'), Option('b', 'B')), default='a')
        self.assertEqual(q.values(), ('a', 'b'))
        hash(q)


class EveryFieldHasAPortabilityClass(unittest.TestCase):
    """rc.7 item 1: portable (ordinary preferences) | machine (tied to this computer) | secret."""

    def test_the_classes_are_the_three_named(self):
        self.assertEqual(set(config_models.PORTABILITY_CLASSES), {'portable', 'machine', 'secret'})

    def test_every_setting_declares_one(self):
        missing = [('.'.join(keys), config_models.field_meta(keys).get('portability'))
                   for keys in config_models.setting_paths()
                   if config_models.field_meta(keys).get('portability')
                   not in config_models.PORTABILITY_CLASSES]
        self.assertEqual(missing, [], 'settings without a valid portability class')

    def test_the_control_finds_something(self):
        # a failed control would make the test above vacuous
        self.assertGreater(len(list(config_models.setting_paths())), 40)

    def test_the_api_key_and_only_secrets_are_secret(self):
        secrets = [('.'.join(k)) for k in config_models.setting_paths()
                   if config_models.field_meta(k).get('portability') == 'secret']
        self.assertEqual(secrets, ['model_options.api.api_key'])
        # and the metadata that already says "password echo" agrees with the class
        echoed = ['.'.join(k) for k in config_models.setting_paths()
                  if config_models.field_meta(k).get('secret')]
        self.assertEqual(echoed, secrets)

    def test_folders_paths_devices_and_backends_are_machine(self):
        for keys in config_models.setting_paths():
            meta = config_models.field_meta(keys)
            if meta.get('path') or meta.get('options_from') == 'sound_devices' \
                    or meta.get('env') or meta.get('platforms') == ['linux']:
                self.assertEqual(meta['portability'], 'machine', '.'.join(keys))

    def test_a_field_without_a_class_would_fail_the_check(self):
        # the test's own mutation check: a model with a field lacking the class is reported
        class Broken(config_models.Section):
            plain: int = config_models.Field(1, json_schema_extra=config_models.ui(apply='live'))
        names = config_models.settings_without_portability(Broken)
        self.assertEqual(names, [('plain',)])


if __name__ == '__main__':
    unittest.main()
