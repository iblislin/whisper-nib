# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#224: the personal dictionary (whispernib.personal_dictionary): which words enter it from which
source, what age does, what the user's own hand does, and that its file loses nothing.

Every sentence is synthetic.

Run: python -m unittest tests.test_personal_dictionary
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import random
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import learned_corrections as lc  # noqa: E402
from whispernib import personal_dictionary as pd  # noqa: E402
from whispernib import training_exclusion  # noqa: E402
from whispernib.terms import TermSource  # noqa: E402

DAY = 86400.0
NOW = lc.timestamp('2026-12-01T00:00:00+00:00')


def said(text, days_ago=0.0):
    return pd.Text(NOW - days_ago * DAY, None, text)


def fixed(draft, text, days_ago=0.0):
    return pd.Text(NOW - days_ago * DAY, draft, text)


def often(word, first=10.0):
    """`word` in three texts over more than a day: just enough to enter the dictionary."""
    return [said(f'我用{word}寫', first - i) for i in range(3)]


def build(*args, **kwargs):
    return {e.text: e for e in pd.build(*args, now=NOW, **kwargs)}


class Sources(unittest.TestCase):
    def test_every_word_of_the_settings_is_an_entry(self):
        entries = build([], ['Kafka', '部署', 'pull request'])
        self.assertEqual(set(entries), {'Kafka', '部署', 'pull request'})
        self.assertEqual(entries['Kafka'].origins, ('settings',))
        self.assertEqual((entries['Kafka'].uses, entries['Kafka'].last_use), (0, None))

    def test_a_latin_word_enters_after_three_texts_over_a_day(self):
        self.assertIn('Redis', build(often('Redis')))
        self.assertEqual(build(often('Redis')[:2]), {})
        same_day = [said('我用Redis寫', 0.1 * i) for i in range(5)]
        self.assertEqual(build(same_day), {})
        entry = build(often('Redis'))['Redis']
        self.assertEqual((entry.origins, entry.uses, entry.corrections), (('text',), 3, 0))
        self.assertEqual(entry.last_use, NOW - 8 * DAY)

    def test_one_text_counts_once(self):
        self.assertEqual(build([said('Redis Redis Redis', 5), said('Redis', 1)]), {})

    def test_function_words_single_letters_and_numbers_are_no_words_of_a_person(self):
        for word in ('the', 'And', 'x', '2026', "don't"):
            self.assertEqual(build(often(word)), {}, word)

    def test_marks_inside_a_name_belong_to_it(self):
        for word in ('C++', 'C#', 'Node.js', 'x86-64', 'my_file'):
            self.assertEqual(list(build(often(word))), [word])

    def test_an_ordinary_han_word_is_no_entry(self):
        self.assertEqual(build([said('今天開會', d) for d in range(9)]), {})

    def test_what_the_user_corrected_to_enters_at_once(self):
        entry = build([fixed('用cloud寫', '用Claude寫')])['Claude']
        self.assertEqual((entry.origins, entry.uses, entry.corrections), (('correction',), 1, 1))

    def test_the_whole_term_enters_when_only_a_part_was_replaced(self):
        self.assertEqual(list(build([fixed('用node.gs寫', '用node.js寫')])), ['node.js'])

    def test_a_word_beside_the_correction_was_not_corrected(self):
        self.assertEqual(list(build([fixed('Redis 跟 cloud 都有', 'Redis 跟 Claude 都有')])),
                         ['Claude'])
        # the recogniser had the second "Redis" wrong, and knows the word all the same
        self.assertEqual(build([fixed('Redis 跟瑞迪斯', 'Redis 跟Redis')]), {})
        self.assertEqual(list(build([fixed('用cloud寫', '用Claude寫在Kafka')])), ['Claude'])

    def test_a_phrase_of_terms_is_one_entry(self):
        self.assertIn('pull request', build([fixed('開一個普瑞奎斯吧', '開一個pull request吧')]))

    def test_a_corrected_han_word_must_be_seen_again(self):
        once = fixed('把服務不屬好', '把服務部署好', 3)
        self.assertEqual(build([once]), {})
        self.assertEqual(build([once, said('部署完了')])['部署'].corrections, 1)

    def test_the_user_and_the_settings_are_named_before_the_evidence(self):
        texts = often('Redis') + [fixed('用瑞迪斯寫', '用Redis寫')]
        entry = build(texts, ['Redis'], [pd.Hand('Redis', 'added', (), NOW)])['Redis']
        self.assertEqual(entry.origins, ('user', 'settings', 'correction', 'text'))

    def test_a_word_inside_another_is_not_a_use_of_it(self):
        entries = build([said('Gitlab 很好'), said('git 很好'), said('用 git lab'),
                         said('two git labs')],
                        ['git', 'git lab'])
        self.assertEqual((entries['git'].uses, entries['git lab'].uses), (3, 1))


class Spelling(unittest.TestCase):
    def test_capitals_do_not_make_two_words(self):
        entries = build([said('gitlab', 5), said('GitLab', 4), said('GitLab', 1)])
        self.assertEqual([(e.text, e.uses) for e in entries.values()], [('GitLab', 3)])

    def test_the_strongest_origin_gives_the_spelling(self):
        texts = [said('gitlab', d) for d in range(5)]
        self.assertEqual(list(build(texts + [fixed('給他', 'GitLab')])), ['GitLab'])
        self.assertEqual(list(build(texts, ['Gitlab'])), ['Gitlab'])
        self.assertEqual(list(build(texts, ['Gitlab'], [pd.Hand('GITLAB', 'added', (), NOW)])),
                         ['GITLAB'])


class Age(unittest.TestCase):
    def test_age_changes_the_order(self):
        entries = pd.build(often('Newer', 5) + often('Older', 400), now=NOW)
        self.assertEqual([e.text for e in entries], ['Newer', 'Older'])

    def test_a_resting_project_keeps_its_words(self):
        old = build(often('Terraform', 900))
        self.assertIn('Terraform', old)
        self.assertGreater(old['Terraform'].weight, 0)

    def test_two_weeks_away_hardly_change_a_weight(self):
        here, away = (build(often('Redis', 10 + d))['Redis'].weight for d in (0, 14))
        self.assertLess(away, here)
        self.assertGreater(away, 0.93 * here)

    def test_a_correction_weighs_more_than_a_use(self):
        entries = pd.build([fixed('瑞迪斯', 'Redis')] + [said('Redis', 5)]
                           + [said('Kafka', d) for d in (0, 5, 5)], now=NOW)
        self.assertEqual([e.text for e in entries], ['Redis', 'Kafka'])

    def test_a_word_named_by_the_user_or_the_settings_weighs_more(self):
        entries = build(often('Redis') + often('Kafka') + often('Nginx'), ['Kafka'],
                        [pd.Hand('Nginx', 'added', (), NOW)])
        self.assertGreater(entries['Kafka'].weight, entries['Redis'].weight)
        self.assertEqual(entries['Kafka'].weight, entries['Nginx'].weight)

    def test_only_computed_entries_are_limited(self):
        texts = often('Light', 300) + often('Heavy', 5)
        with mock.patch.object(pd, 'MAX_COMPUTED', 1):
            entries = build(texts, ['Kafka', '部署'], [pd.Hand('Mine', 'added', (), NOW)])
        self.assertEqual(set(entries), {'Heavy', 'Kafka', '部署', 'Mine'})


class ByHand(unittest.TestCase):
    def test_an_added_word_needs_no_other_source_and_keeps_its_readings(self):
        entry = build([], (), [pd.Hand('Nginx', 'added', ('engine x',), NOW)])['Nginx']
        self.assertEqual((entry.origins, entry.readings, entry.blocked),
                         (('user',), ('engine x',), False))

    def test_a_blocked_word_stays_visible_as_blocked(self):
        entry = build(often('Redis'), (), [pd.Hand('redis', 'blocked', (), NOW)])['redis']
        self.assertTrue(entry.blocked)
        self.assertEqual(entry.uses, 3)
        alone = build([], (), [pd.Hand('Xyz', 'blocked', (), NOW)])['Xyz']
        self.assertEqual((alone.origins, alone.blocked), ((), True))

    def test_a_removed_line_of_rc_1_stays_excluded_whatever_comes_later(self):
        gone = pd.Hand('Redis', 'removed', (), NOW - 7 * DAY)
        entry = build(often('Redis') + often('Redis', 6), (), [gone])['Redis']
        self.assertEqual((entry.blocked, entry.outlived, entry.uses), (True, False, 6))
        alone = build([], (), [gone])['Redis']
        self.assertEqual((alone.blocked, alone.origins), (True, ()))

    def test_a_removed_word_that_the_vocabulary_holds_again_is_included(self):
        gone = pd.Hand('Redis', 'removed', (), NOW)
        entry = build(often('Redis'), ['Redis'], [gone])['Redis']
        self.assertEqual((entry.blocked, entry.outlived, entry.uses), (False, True, 3))
        self.assertIn('settings', entry.origins)
        blocked = build([], ['Redis'], [pd.Hand('Redis', 'blocked', (), NOW)])['Redis']
        self.assertEqual((blocked.blocked, blocked.outlived), (True, False))


class Rebuild(unittest.TestCase):
    def test_the_order_of_the_sources_does_not_matter(self):
        texts = (often('Redis') + often('Kafka') + often('kafka', 9)
                 + [fixed('用cloud寫', '用Claude寫'), fixed('用cloud寫', '用claude寫', 1)])
        first = pd.build(texts, ['A1', 'B2'], now=NOW)
        for seed in range(5):
            shuffled = texts[:]
            random.Random(seed).shuffle(shuffled)
            self.assertEqual(pd.build(shuffled, ['B2', 'A1'], now=NOW), first)


class File(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, 'data', 'personal-dictionary.json')
        self.file = pd.HandFile(self.path)

    def put(self, content):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(content)

    def content(self):
        with open(self.path, encoding='utf-8') as f:
            return f.read()

    def test_no_file_is_an_empty_dictionary(self):
        self.assertEqual(self.file.read(), ())

    def test_what_is_written_is_read_back(self):
        self.file.change(' 部署 ', 'added', ('bu shu',), now=NOW)
        self.file.change('Redis', 'blocked', now=NOW + 1)
        self.assertEqual(self.file.read(), (pd.Hand('部署', 'added', ('bu shu',), NOW),
                                            pd.Hand('Redis', 'blocked', (), NOW + 1)))
        self.assertEqual(json.loads(self.content())['format'], 1)

    def test_a_new_decision_replaces_the_old_one_whatever_the_capitals(self):
        self.file.change('Redis', 'added')
        self.file.change('redis', 'blocked')
        self.assertEqual([(h.text, h.state) for h in self.file.read()], [('redis', 'blocked')])

    def test_a_decision_taken_back_leaves_no_trace(self):
        self.file.change('Redis', 'removed')
        self.file.change('Kafka', 'added')
        self.file.change('REDIS', None)
        self.assertNotIn('redis', self.content().lower())
        self.assertIn('Kafka', self.content())
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.path))), [os.path.basename(self.path)])

    def test_a_newer_file_is_not_touched(self):
        newer = json.dumps({'format': 2, 'words': 'something else'})
        self.put(newer)
        for call in (self.file.read, lambda: self.file.change('Redis', 'added')):
            with self.assertRaises(pd.HandFileError) as caught:
                call()
            self.assertEqual(caught.exception.reason, 'newer')
        self.assertEqual(self.content(), newer)

    def test_an_unreadable_file_is_kept_aside(self):
        for broken in ('{"format": 1, "wor', '[]', '{"words": []}', '{"format": 1}'):
            self.put(broken)
            self.assertEqual(self.file.read(), ())
            self.file.change('Redis', 'added')
            self.assertEqual([h.text for h in self.file.read()], ['Redis'])
            with open(self.path + '.unreadable', encoding='utf-8') as f:
                self.assertEqual(f.read(), broken)

    def test_a_bad_row_costs_only_itself(self):
        good = {'text': 'Redis', 'state': 'added', 'readings': None, 'at': 'yesterday'}
        self.put(json.dumps({'format': 1, 'words': [
            3, {'text': 'x1', 'state': 'odd'}, {'text': 7, 'state': 'added'},
            {'text': ' ', 'state': 'added'}, good]}))
        self.assertEqual(self.file.read(), (pd.Hand('Redis', 'added', (), 0.0),))

    def test_a_failed_write_keeps_the_old_file_and_names_no_word(self):
        self.file.change('Kafka', 'added')
        before = self.content()
        said_words = io.StringIO()
        with mock.patch.object(pd.os, 'fsync', side_effect=OSError('disk full')), \
                contextlib.redirect_stdout(said_words), contextlib.redirect_stderr(said_words), \
                self.assertRaises(pd.HandFileError) as caught:
            self.file.change('Secretword', 'added')
        self.assertEqual(self.content(), before)
        self.assertNotIn('Secretword', repr(caught.exception) + said_words.getvalue())
        self.assertEqual(os.listdir(os.path.dirname(self.path)), [os.path.basename(self.path)])

    def test_two_programs_lose_no_word(self):
        writer = ('import sys; sys.path.insert(0, sys.argv[1])\n'
                  'from whispernib.personal_dictionary import HandFile\n'
                  'f = HandFile(sys.argv[2])\n'
                  'f.LOCK_MS = 50000\n'      # a loaded machine: not what is tested here
                  'for i in range(25): f.change(f"{sys.argv[3]}{i}", "added")\n')
        running = [subprocess.Popen([sys.executable, '-c', writer, os.path.join(REPO, 'src'),
                                     self.path, name]) for name in ('one', 'two', 'six')]
        self.assertEqual([p.wait(timeout=60) for p in running], [0, 0, 0])
        self.assertEqual({h.text for h in self.file.read()},
                         {f'{name}{i}' for name in ('one', 'two', 'six') for i in range(25)})

    def test_a_lock_held_by_another_program_is_said(self):
        from PySide6.QtCore import QLockFile
        os.makedirs(os.path.dirname(self.path))
        other = QLockFile(self.path + '.lock')
        self.assertTrue(other.tryLock(0))
        self.addCleanup(other.unlock)
        self.file.LOCK_MS = 0
        with self.assertRaises(pd.HandFileError) as caught:
            self.file.change('Redis', 'added')
        self.assertEqual(caught.exception.reason, 'busy')
        self.assertFalse(os.path.exists(self.path))


class FromTheFolders(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.recordings = os.path.join(self.root, 'recordings')
        self.transcripts = os.path.join(self.root, 'transcripts')
        os.makedirs(self.recordings)
        self.vocabulary = []
        self.dictionary = pd.PersonalDictionary(
            os.path.join(self.root, 'personal-dictionary.json'), lambda: self.recordings,
            lambda: self.transcripts, lambda: self.vocabulary)

    def rows(self, *rows):
        with open(os.path.join(self.recordings, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            for wav, action, draft, corrected in rows:
                f.write(json.dumps({'wav': wav, 'action': action, 'draft': draft,
                                    'corrected': corrected,
                                    'ts': '2026-12-01T00:00:00+00:00'}) + '\n')

    def transcript(self, name, *cues):
        os.makedirs(os.path.join(self.transcripts, name), exist_ok=True)
        with open(os.path.join(self.transcripts, name, 'transcript.json'), 'w',
                  encoding='utf-8') as f:
            json.dump({'format': 1, 'created': NOW, 'cues': [
                {'recognized': r, 'edited': e} for r, e in cues]}, f)

    def words(self):
        return {e.text for e in self.dictionary.entries()}

    def test_only_the_last_strong_label_of_a_record_counts(self):
        self.rows(('a.wav', 'edit', '用cloud寫', '用Clod寫'),
                  ('a.wav', 'edit', '用cloud寫', '用Claude寫'),
                  ('b.wav', 'weak', '用瑞迪斯寫', '用Redis寫'))
        self.vocabulary = ['Redis']
        self.assertEqual({e.text: e.uses for e in self.dictionary.entries()},
                         {'Claude': 1, 'Redis': 0})

    def test_an_excluded_or_deleted_record_is_forgotten(self):
        rows = [('a.wav', 'edit', '用cloud寫', '用Claude寫'),
                ('b.wav', 'edit', '用瑞迪斯寫', '用Redis寫')]
        self.rows(*rows)
        self.assertEqual(self.words(), {'Claude', 'Redis'})
        training_exclusion.set_excluded(self.recordings, 'a.wav')
        self.assertEqual(self.words(), {'Redis'})
        self.rows(rows[0])
        self.assertEqual(self.words(), set())

    def test_only_edited_transcript_lines_count(self):
        self.transcript('1', ('用cloud寫', '用Claude寫'), ('用Redis寫', None))
        self.assertEqual(self.words(), {'Claude'})
        self.transcript('1', ('用瑞迪斯寫', '用Redis寫'))
        self.assertEqual(self.words(), {'Redis'})
        with open(os.path.join(self.transcripts, '1', 'transcript.json'), 'w') as f:
            f.write('{')
        self.assertEqual(self.words(), set())

    def test_the_same_tuple_until_a_source_changes(self):
        self.rows(('a.wav', 'edit', '用cloud寫', '用Claude寫'))
        first = self.dictionary.entries()
        self.assertIs(self.dictionary.entries(), first)
        self.vocabulary = ['Kafka']
        self.assertEqual(self.words(), {'Claude', 'Kafka'})
        self.dictionary.add('Nginx')
        self.assertEqual(self.words(), {'Claude', 'Kafka', 'Nginx'})

    def test_block_restore_and_add_again(self):
        self.rows(('a.wav', 'edit', '用cloud寫', '用Claude寫'))

        def blocked():
            return [e.blocked for e in self.dictionary.entries()]
        self.dictionary.block('Claude')
        self.assertEqual(blocked(), [True])
        self.dictionary.restore('Claude')
        self.assertEqual(blocked(), [False])
        self.dictionary.block('Claude')
        self.dictionary.add('CLAUDE')       # the other way to include it again
        self.assertEqual([(e.text, e.blocked) for e in self.dictionary.entries()],
                         [('CLAUDE', False)])

    def test_a_removed_line_is_not_written_again(self):
        """0.4.0-rc.1's state: read as excluded, left alone by reading, and an undo writes what it
        meant."""
        self.dictionary.hands.change('Claude', 'removed', ('klod',), now=NOW)
        self.assertEqual(self.dictionary.blocked(), {'claude'})
        self.assertEqual([h.state for h in self.dictionary.hands.read()], ['removed'])
        for told, state in ((False, 'blocked'), (True, 'added')):
            with self.subTest(told=told):
                self.dictionary.hands.change('Claude', 'removed', ('klod',), now=NOW)
                self.vocabulary = ['Claude'] if told else []
                self.dictionary.undo('Claude', self.dictionary.add('Claude'))
                self.assertEqual(self.dictionary.hands.read(),
                                 (pd.Hand('Claude', state, ('klod',), NOW),))

    def test_the_terms_for_a_reader(self):
        """The interface of whispernib.terms, as #264 reads it."""
        self.rows(('a.wav', 'edit', '用cloud寫', '用Claude寫'))
        self.vocabulary = ['Kafka', 'Nginx']        # the strongest origin is the one given
        self.dictionary.add('Nginx', ('engine x',))
        self.dictionary.block('Redis')
        self.assertIsInstance(self.dictionary, TermSource)
        terms = self.dictionary.terms()
        self.assertEqual({t.text: (t.origin, t.readings) for t in terms},
                         {'Claude': ('correction', ()), 'Kafka': ('settings', ()),
                          'Nginx': ('user', ('engine x',))})
        self.assertEqual([t.weight for t in terms], sorted((t.weight for t in terms), reverse=True))
        self.assertGreater(terms[-1].weight, 0)
        self.assertEqual(self.dictionary.blocked(), {'redis'})
        self.assertIs(self.dictionary.terms(), terms)
        self.dictionary.block('KAFKA')          # each of the two looks at the sources itself
        self.assertEqual(self.dictionary.blocked(), {'redis', 'kafka'})
        self.dictionary.restore('Redis')
        self.dictionary.add('Vim')
        self.assertEqual({t.text for t in self.dictionary.terms()},
                         {'Claude', 'Nginx', 'Redis', 'Vim'})   # no source names Redis: it stays

    def test_undo_puts_back_exactly_what_there_was(self):
        self.rows(('a.wav', 'edit', '用cloud寫', '用Claude寫'))
        self.dictionary.hands.change('CLAUDE', 'added', ('klod',), now=NOW)
        before = self.dictionary.hands.read()
        for change in (self.dictionary.add, self.dictionary.block, self.dictionary.restore):
            self.dictionary.undo('claude', change('claude'))
            self.assertEqual(self.dictionary.hands.read(), before)
        self.dictionary.undo('Kafka', self.dictionary.add('Kafka'))
        self.assertEqual(self.dictionary.hands.read(), before)

    def test_unblocking_keeps_the_readings_the_user_typed(self):
        self.dictionary.add('Nginx', ('engine x',))
        self.dictionary.block('nginx')
        self.dictionary.restore('nginx')
        self.assertEqual([(h.state, h.readings) for h in self.dictionary.hands.read()],
                         [('added', ('engine x',))])

    def test_a_newer_file_is_said_and_the_other_sources_still_count(self):
        self.rows(('a.wav', 'edit', '用cloud寫', '用Claude寫'))
        with open(self.dictionary.hands.path, 'w') as f:
            json.dump({'format': 99}, f)
        self.assertEqual(self.words(), {'Claude'})
        self.assertEqual(self.dictionary.problem, 'newer')
        os.remove(self.dictionary.hands.path)
        self.dictionary.entries()
        self.assertIsNone(self.dictionary.problem)


class ForTheVocabulary(unittest.TestCase):
    TEXTS = ([fixed('瑞迪斯', 'Redis', d) for d in (1, 2, 3)]
             + [fixed('卡夫卡', 'Kafka', d) for d in (1, 2)]
             + [fixed('恩金克斯', 'Nginx')] + often('Docker'))

    def suggest(self, vocabulary=(), hands=(), cap=100):
        """One token per character, so the arithmetic can be read."""
        entries = pd.build(self.TEXTS, vocabulary, hands, NOW)
        found = pd.suggest_vocabulary(entries, vocabulary, len, cap)
        return [e.text for e in found.entries], found.tokens

    def test_the_words_the_recogniser_got_wrong_the_worst_first(self):
        # Nginx was corrected once and never seen again; Docker is always recognised
        self.assertEqual(self.suggest(), (['Redis', 'Kafka'], 0))

    def test_one_correction_is_enough_for_a_word_in_use(self):
        texts = [fixed('恩金克斯', 'Nginx')] + often('Nginx')[:2]
        found = pd.suggest_vocabulary(pd.build(texts, now=NOW), (), len, 100)
        self.assertEqual([e.text for e in found.entries], ['Nginx'])

    def test_not_what_the_setting_has_nor_what_is_blocked(self):
        self.assertEqual(self.suggest(['redis']), (['Kafka'], 5))
        self.assertEqual(self.suggest(hands=[pd.Hand('Redis', 'blocked', (), NOW)])[0], ['Kafka'])

    @staticmethod
    def candidates(number):
        return [pd.Entry(f'word{n:03d}', (pd.CORRECTION,), 3, 3, None, float(number - n), (), False)
                for n in range(number)]

    def test_no_whole_count_for_a_word_that_cannot_fit(self):
        """#489: one count of the whole list for each of many candidates stood the window still."""
        told = ['a' * 40, 'b' * 40]
        counted = []

        def count(text):
            counted.append(text)
            return len(text)
        found = pd.suggest_vocabulary(self.candidates(200), told, count, len(', '.join(told)) + 5)
        self.assertEqual(found.entries, ())
        self.assertLessEqual(sum(text.startswith(told[0]) for text in counted), 2)

    def test_it_stops_when_it_has_what_is_wanted(self):
        found = pd.suggest_vocabulary(self.candidates(30), (), len, 1000, wanted=8)
        self.assertEqual([e.text for e in found.entries], [f'word{n:03d}' for n in range(8)])
        self.assertEqual(len(pd.suggest_vocabulary(self.candidates(30), (), len, 1000).entries), 30)

    def test_together_they_stay_within_the_limit(self):
        self.assertEqual(self.suggest(['abc'], cap=len('abc, Redis, Kafka'))[0], ['Redis', 'Kafka'])
        self.assertEqual(self.suggest(['abc'], cap=len('abc, Redis, Kafka') - 1)[0], ['Redis'])
        self.assertEqual(self.suggest(['abc'], cap=2), ([], 3))


if __name__ == '__main__':
    unittest.main()
