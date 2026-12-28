# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#224: a change of one hotword or replacement on the 「詞庫」 page is stored at once and touches nothing
else (whispernib.word_lists over ConfigManager.change_list): not the unsaved changes of other
settings, not what someone else wrote into the file, not a profile's list.

Run: python -m unittest tests.test_word_lists
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import stat
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from test_model_overrides import HOTWORDS, R32, WITH_R32, Case as ConfigCase, at, deep # noqa: E402
from whispernib import config_models, utils, word_lists as wl  # noqa: E402
from whispernib import personal_dictionary as pd  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

RULES = wl.REPLACEMENTS


def hotwords(*words):
    return {'model_options': {'common': {'hotwords': list(words)}}}


def rules(*items):
    return {'post_processing': {'replacements': list(items)}}


def own(*words, model=R32):
    return {'model_overrides': {model: hotwords(*words)}}


class Case(ConfigCase):
    def start(self, *data, profile=''):
        self.data = deep(WITH_R32,{'schema_version': config_models.SCHEMA_VERSION},
                         hotwords('Kafka', 'Redis', 'Vim'), rules('a => b', 'c => d'), *data)
        return self.load(self.data, profile)

    def outside(self, *data):
        """Someone else writes the file."""
        self.data = deep(self.data, *data)
        self.write(self.data)

    def words(self):
        """The hotwords in the file and in force."""
        return at(self.saved(), HOTWORDS), ConfigManager.get_config_value(*HOTWORDS)

    def assertWords(self, *words):
        self.assertEqual(self.words(), (list(words), list(words)))

    def tell(self, word, cap=1000):
        """One token per character, so the arithmetic can be read."""
        return wl.tell(word, len, cap)

    def bytes(self):
        with open(self.path(), 'rb') as f:
            return f.read()


class NeverToldAndExcluded(Case):
    """#447: the 「詞庫」 page changes the hotwords at the click and the dictionary on its worker, later,
    in the order of the clicks. In every such order no word is left both told and excluded."""
    WORD = 'Nginx'

    def tell_it(self):
        self.tell(self.WORD)
        return lambda: self.dictionary.include_excluded(self.WORD)

    def exclude_it(self):
        wl.take_out(self.WORD)
        return lambda: self.dictionary.block(self.WORD)

    def delete_it(self):
        wl.take_out(self.WORD)
        return lambda: self.dictionary.restore(self.WORD)

    def respell_it(self):
        wl.respell(self.WORD.upper(), len, 1000)
        return lambda: self.dictionary.add(self.WORD.upper())

    def test_both_orders_of_two_changes(self):
        for first, second in (('tell', 'exclude'), ('exclude', 'tell'), ('delete', 'tell'),
                              ('tell', 'delete'), ('respell', 'exclude'), ('exclude', 'respell')):
            for before in ('told', 'excluded', 'unknown'):
                # the worker runs the first job before the second click, or after it
                for at_once in (True, False):
                    with self.subTest(first=first, second=second, before=before, at_once=at_once):
                        self.one(first, second, before, at_once)

    def one(self, first, second, before, at_once):
        self.start()
        path = self.path('words-447.json')
        if os.path.exists(path):
            os.remove(path)
        self.dictionary = pd.PersonalDictionary(
            path, lambda: self.tmp,
            vocabulary=lambda: ConfigManager.get_config_value(*HOTWORDS))
        if before == 'told':
            self.tell(self.WORD)
        elif before == 'excluded':
            self.dictionary.block(self.WORD)
        jobs = [getattr(self, f'{first}_it')()]
        if at_once:
            jobs.pop()()
        jobs.append(getattr(self, f'{second}_it')())
        for job in jobs:
            job()
        excluded = any(h.state == pd.BLOCKED for h in self.dictionary.hands.read())
        self.assertFalse(wl.told(self.WORD) and excluded)
        if second == 'tell':
            self.assertEqual((wl.told(self.WORD), excluded), (True, False))
        if second == 'exclude':
            self.assertEqual((wl.told(self.WORD), excluded), (False, True))

    def test_a_word_that_is_not_excluded_is_not_written(self):
        self.start()
        self.dictionary = pd.PersonalDictionary(self.path('words-447.json'), lambda: self.tmp)
        self.assertIsNone(self.dictionary.include_excluded(self.WORD))
        self.assertFalse(os.path.exists(self.path('words-447.json')))


class OneWord(Case):
    def test_a_new_word_goes_to_the_end(self):
        self.start()
        self.assertTrue(self.tell(' Docker '))
        self.assertWords('Kafka', 'Redis', 'Vim', 'Docker')
        self.assertTrue(wl.told('docker'))

    def test_a_word_that_is_there_changes_nothing(self):
        self.start()
        before = self.bytes()
        self.assertFalse(self.tell('kafka'))
        self.assertEqual(self.bytes(), before)

    def test_taken_out_and_put_back_at_its_place(self):
        self.start()
        taken = wl.take_out('REDIS')
        self.assertWords('Kafka', 'Vim')
        self.assertFalse(wl.told('Redis'))
        wl.put_back(taken)
        self.assertWords('Kafka', 'Redis', 'Vim')

    def test_every_spelling_of_the_word_goes_and_comes_back(self):
        self.start(hotwords('vim', 'Kafka', 'Vim', 'Redis'))
        taken = wl.take_out('VIM')
        self.assertWords('Kafka', 'Redis')
        wl.put_back(taken)
        self.assertWords('vim', 'Kafka', 'Vim', 'Redis')

    def test_a_word_that_was_not_there_leaves_the_file_alone(self):
        self.start()
        before = self.bytes()
        wl.put_back(wl.take_out('Docker'))
        self.assertEqual(self.bytes(), before)

    def test_undo_after_someone_else_put_the_word_back(self):
        self.start()
        taken = wl.take_out('Redis')
        self.outside(hotwords('Vim', 'redis'))
        wl.put_back(taken)
        self.assertWords('Vim', 'redis')

    def test_undo_in_a_list_that_became_shorter(self):
        self.start()
        taken = wl.take_out('Vim')
        self.outside(hotwords())
        wl.put_back(taken)
        self.assertWords('Vim')

    def test_the_limit(self):
        self.start()
        room = len('Kafka, Redis, Vim, abc')
        before = self.bytes()
        with self.assertRaises(wl.NoRoomError) as caught:
            self.tell('abcd', room)
        self.assertEqual((caught.exception.needed, caught.exception.cap), (room + 1, room))
        self.assertEqual(self.bytes(), before)
        self.assertTrue(self.tell('abc', room))

    def test_a_list_that_is_too_long_can_still_become_shorter(self):
        self.start()
        with self.assertRaises(wl.NoRoomError):
            self.tell('x', 3)
        wl.take_out('Kafka')
        self.assertWords('Redis', 'Vim')


class NothingElse(Case):
    def test_an_unsaved_setting_stays_unsaved(self):
        cm = self.start()
        cm.set_config_value('en', 'model_options', 'common', 'language')
        cm.set_config_value(['x => y'], *RULES)
        self.tell('Docker')
        saved = self.saved()
        self.assertNotEqual(at(saved, ('model_options', 'common', 'language')), 'en')
        self.assertEqual(at(saved, RULES), ['a => b', 'c => d'])
        self.assertEqual(at(cm.config, ('model_options', 'common', 'language')), 'en')
        cm.save_config()                # and the next save still has them
        self.assertEqual(at(self.saved(), ('model_options', 'common', 'language')), 'en')
        self.assertEqual(at(self.saved(), RULES), ['x => y'])

    def test_what_someone_else_wrote_stays(self):
        self.start()
        self.outside(hotwords('Nginx', 'Kafka'), rules('e => f'), {'misc': {'print_to_terminal': False}})
        self.tell('Docker')
        self.assertWords('Nginx', 'Kafka', 'Docker')
        self.assertEqual(self.saved(), deep(self.data, hotwords('Nginx', 'Kafka', 'Docker')))
        self.assertEqual(ConfigManager.get_config_value(*RULES), ['e => f'])

    def test_the_models_own_list_is_the_one_that_changes(self):
        for name in (R32, 'breeze-turbo-r32'):      # also under its name from before #42
            with self.subTest(name):
                self.start(own('Emacs', model=name))
                self.tell('Docker')
                saved = self.saved()
                self.assertEqual(saved['model_overrides'], own('Emacs', 'Docker', model=name)['model_overrides'])
                self.assertEqual(at(saved, HOTWORDS), ['Kafka', 'Redis', 'Vim'])
                self.assertEqual(ConfigManager.get_config_value(*HOTWORDS), ['Emacs', 'Docker'])

    def test_a_save_afterwards_keeps_the_change_and_later_outside_ones(self):
        cm = self.start()
        self.tell('Docker')
        self.assertEqual(cm.save_config(), [])
        self.assertWords('Kafka', 'Redis', 'Vim', 'Docker')
        self.tell('Nginx')
        self.data = self.saved()
        self.outside(hotwords('Nginx'))
        cm.save_config()
        self.assertWords('Nginx')

    def test_a_profiles_list_is_locked_and_its_words_stay_out_of_the_file(self):
        self.write(deep(hotwords('Work'), rules('w => k')), 'profiles/work.yaml')
        self.start(profile='work')
        before = self.bytes()
        for change in (lambda: self.tell('Docker'), lambda: wl.take_out('Work'),
                       lambda: wl.change_rules(['w => k'], [])):
            with self.assertRaises(utils.ProfileListError) as caught:
                change()
            self.assertEqual(caught.exception.args, ('work',))
        self.assertEqual(self.bytes(), before)
        self.assertTrue(wl.told('Work'))


class TheFile(Case):
    def test_a_newer_file_is_not_written(self):
        self.start()
        self.outside({'schema_version': config_models.SCHEMA_VERSION + 1})
        before = self.bytes()
        with self.assertRaises(utils.ConfigReadOnlyError):
            self.tell('Docker')
        self.assertEqual(self.bytes(), before)
        self.assertFalse(wl.told('Docker'))
        self.outside(hotwords('Nginx'))
        self.assertEqual(ConfigManager.follow_lists(), [])

    def test_a_file_someone_is_editing_is_not_overwritten(self):
        self.start()
        for broken in ('schema_version: 6\na: [\n', '- a list\n'):
            self.write(broken)
            with self.assertRaises(utils.ConfigUnreadableError):
                self.tell('Docker')
            self.assertEqual(self.bytes().decode(), broken)

    def test_an_older_file_is_upgraded_with_its_backup(self):
        self.load(deep(WITH_R32,hotwords('Kafka')))
        self.tell('Docker')
        self.assertWords('Kafka', 'Docker')
        self.assertEqual(self.saved()['schema_version'], config_models.SCHEMA_VERSION)
        self.assertTrue(os.path.exists(self.path('config.yaml.v1.bak')))

    def test_the_first_file(self):
        self.start()
        os.remove(self.path())
        self.tell('Docker')
        self.assertWords('Kafka', 'Redis', 'Vim', 'Docker')

    def test_a_failed_write_changes_nothing(self):
        self.start()
        before = self.bytes()
        with mock.patch.object(utils.os, 'replace', side_effect=OSError('disk full')), \
                self.assertRaises(OSError):
            self.tell('Docker')
        self.assertEqual(self.bytes(), before)
        self.assertFalse(wl.told('Docker'))
        self.assertEqual(sorted(os.listdir(self.tmp)), ['config.yaml', 'profiles'])

    @unittest.skipIf(os.name == 'nt', 'POSIX modes and links')
    def test_the_mode_and_a_link_stay(self):
        self.start()
        real = self.path('real.yaml')
        os.rename(self.path(), real)
        os.chmod(real, 0o640)
        os.symlink(real, self.path())
        self.tell('Docker')
        self.assertTrue(os.path.islink(self.path()))
        self.assertEqual(stat.S_IMODE(os.stat(real).st_mode), 0o640)
        self.assertWords('Kafka', 'Redis', 'Vim', 'Docker')

    def test_following_the_file_writes_nothing(self):
        cm = self.start()
        self.assertEqual(cm.follow_lists(), [])
        self.outside(hotwords('Nginx'))
        before = self.bytes()
        self.assertEqual(cm.follow_lists(), [HOTWORDS])
        self.assertEqual(cm.follow_lists(), [])
        self.assertEqual(self.bytes(), before)
        self.assertWords('Nginx')
        self.outside(hotwords('Nginx', 'Docker'))       # and again, and a model's own list
        self.assertEqual(cm.follow_lists(), [HOTWORDS])
        self.assertWords('Nginx', 'Docker')
        for data in (own('Emacs'), own('Emacs', 'Vim')):
            self.outside(data)
            self.assertEqual(cm.follow_lists(), [HOTWORDS])
            self.assertEqual(cm.get_config_value(*HOTWORDS), at(data['model_overrides'][R32], HOTWORDS))
        for _ in range(2):              # it goes, comes and goes
            del self.data['model_overrides']
            self.write(self.data)
            self.assertEqual(cm.follow_lists(), [HOTWORDS])
            self.assertWords('Nginx', 'Docker')
            self.outside(own('Emacs'))
            self.assertEqual(cm.follow_lists(), [HOTWORDS])
        del self.data['model_overrides']
        self.write(self.data)
        cm.follow_lists()
        cm.set_config_value(['Mine'], *HOTWORDS)        # a later change here is one, not the file's
        cm.save_config()
        self.assertWords('Mine')


class Rules(Case):
    def stored(self):
        self.assertEqual(at(self.saved(), RULES), ConfigManager.get_config_value(*RULES))
        return at(self.saved(), RULES)

    def test_a_change_and_its_undo(self):
        self.start()
        shown, wanted = ['a => b', 'c => d'], ['c => d', 'a => x', 'e => f']
        self.assertEqual(wl.change_rules(shown, wanted), wanted)
        self.assertEqual(self.stored(), wanted)
        wl.change_rules(wanted, shown)
        self.assertEqual(self.stored(), shown)

    def test_a_rule_someone_else_added_or_removed(self):
        self.start()
        self.outside(rules('c => d', 'o => p'))         # they removed a => b and added o => p
        wl.change_rules(['a => b', 'c => d'], ['a => b', 'e => f'])     # the user: c => d for e => f
        self.assertEqual(self.stored(), ['o => p', 'e => f'])
        wl.change_rules([], ['o => p', 'x => y'])       # a rule they added already is added once
        self.assertEqual(self.stored(), ['o => p', 'e => f', 'x => y'])

    def test_the_rules_check_holds(self):
        self.start()
        with self.assertRaises(ValueError):
            wl.change_rules(['a => b', 'c => d'], ['no arrow'])
        self.assertEqual(self.stored(), ['a => b', 'c => d'])

    def test_only_these_lists(self):
        self.start()
        with self.assertRaises(ValueError):
            ConfigManager.change_list(('post_processing', 'opencc_keep'), list)


if __name__ == '__main__':
    unittest.main()
