# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#373: a worker that computes in Python beside a window rests now and then (whisperwriter.lock_rests), and every
reading of the user's own words and corrections for the list of candidates does so.

The clock and the sleep are the test's own: how long a window waits is measured, not tested. Every text here is
made up.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_lock_rests
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import learned_corrections as lc  # noqa: E402
from whisperwriter import lock_rests  # noqa: E402
from whisperwriter import personal_dictionary as pd  # noqa: E402
from whisperwriter.lock_rests import CALM, URGENT, beside_a_window, with_rests  # noqa: E402
from whisperwriter.own_terms import OwnTerms  # noqa: E402
from whisperwriter.terms import Term  # noqa: E402

ROWS = 300


class Clock:
    """Each look at the clock is `step` seconds later; a sleep is only noted."""

    def __init__(self, step=0.0005):
        self.now, self.step, self.slept = 0.0, step, []

    def perf_counter(self):
        self.now += self.step
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)


class Case(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        patch = mock.patch.object(lock_rests, 'time', self.clock)
        patch.start()
        self.addCleanup(patch.stop)


class Rests(Case):
    def test_outside_nothing_is_wrapped(self):
        items = [1, 2, 3]
        self.assertIs(with_rests(items), items)

    def test_inside_all_items_come_and_it_sleeps(self):
        with beside_a_window():
            self.assertEqual(list(with_rests(range(100), every=1)), list(range(100)))
        self.assertGreater(len(self.clock.slept), 10)
        self.assertEqual(set(self.clock.slept), {URGENT[1]})

    def test_it_rests_more_while_nobody_waits(self):
        asked = []
        with beside_a_window(urgent=lambda: bool(asked)):
            list(with_rests(range(40), every=1))
            calm = list(self.clock.slept)
            asked.append(1)
            self.clock.slept.clear()
            list(with_rests(range(40), every=1))
        self.assertEqual((set(calm), set(self.clock.slept)), ({CALM[1]}, {URGENT[1]}))
        self.assertGreater(CALM[1], CALM[0], 'the window has the lock for more than half of the time')
        self.assertGreater(CALM[1] / CALM[0], URGENT[1] / URGENT[0])

    def test_it_is_this_thread_alone_and_ends_with_the_block(self):
        with beside_a_window():
            seen = []
            items = [1]
            thread = threading.Thread(target=lambda: seen.append(with_rests(items) is items))
            thread.start()
            thread.join(10)
            self.assertEqual(seen, [True])
            try:
                with beside_a_window():
                    raise ValueError
            except ValueError:
                pass
            self.assertIsNot(with_rests(items), items, 'the outer block goes on')
        self.assertIs(with_rests(items), items)


class TheUsersWords(Case):
    """Each step of the reading rests, and says the same as without."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = self._tmp.name
        with open(os.path.join(self.folder, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            for n in range(ROWS):
                f.write(json.dumps({'wav': f'{n}.wav', 'action': 'edit', 'ts': f'2026-12-{n % 28 + 1:02}T10:00:00',
                                    'draft': f'我覺得問提{n % 9}不好', 'corrected': f'我覺得問題{n % 9}不好 Word{n % 40}'},
                                   ensure_ascii=False) + '\n')

    def both(self, read):
        """(what `read` gives without rests, what it gives beside a window, the rests)."""
        plain = read()
        self.assertEqual(self.clock.slept, [], 'control: no rest outside')
        with beside_a_window():
            beside = read()
        return plain, beside, len(self.clock.slept)

    def test_the_corrections_file(self):
        plain, beside, rests = self.both(lambda: lc.read_rows(self.folder))
        self.assertEqual((len(plain), plain), (ROWS, beside))
        self.assertGreater(rests, 3)

    def test_the_learned_corrections(self):
        rows = lc.read_rows(self.folder)
        plain, beside, rests = self.both(lambda: lc.Learned(rows).bonuses('問提', now=1.8e9))
        self.assertEqual(plain, beside)
        self.assertIn('問題', plain)
        self.assertGreater(rests, ROWS / 10)

    def test_the_personal_dictionary(self):
        texts = pd.correction_texts(self.folder)
        for cutter in (None, pd.text_words.WordCutter(hc.CompactLexicon(hc.shipped_lexicon_path()))):
            with self.subTest(cutter=cutter is not None):
                self.clock.slept.clear()
                plain, beside, rests = self.both(
                    lambda: pd.build(texts, vocabulary=[f'詞{n}' for n in range(50)], now=1.8e9, cutter=cutter))
                self.assertEqual(plain, beside)
                self.assertGreater(len(plain), 50)
                self.assertGreater(rests, ROWS / 10)
        cutter.lexicon.close()

    def test_the_sounds_of_the_terms(self):
        lexicon = hc.CompactLexicon(hc.shipped_lexicon_path())
        self.addCleanup(lexicon.close)
        terms = [Term('問題', 1.0, (), 'user')] * 500
        plain, beside, rests = self.both(lambda: OwnTerms(lexicon, terms).sounding_like(lexicon, '問提'))
        self.assertEqual([own.text for own in plain], ['問題'])
        self.assertEqual(plain, beside)
        self.assertGreater(rests, 3)


class TheWorkersUseIt(Case):
    """The jobs of the two pages run inside `beside_a_window`."""

    def setUp(self):
        super().setUp()
        from whisperwriter.ui import correction_panel
        self.panel = correction_panel
        self.addCleanup(self.panel._LISTS_WAITED_FOR.clear)

    def resting(self):
        """'calm', 'urgent' or None: how this thread rests now."""
        rests = getattr(lock_rests._here, 'rests', None)
        return None if rests is None else 'urgent' if rests._urgent() else 'calm'

    def engine(self):
        seen = self.seen = []
        outer = self

        class Engine:
            source = 'made up'
            lexicon = None

            def warm(self):
                seen.append(outer.resting())

            def suggest(self, *_args):
                seen.append(outer.resting())
                return []
        return Engine()

    def test_the_reading_ahead_is_calm_until_a_list_waits(self):
        engine = self.engine()
        self.panel.CorrectionPanel._warm_work(engine)
        self.panel._LISTS_WAITED_FOR.append(1)
        self.panel.CorrectionPanel._warm_work(engine)
        relay = mock.Mock()
        self.panel.CorrectionPanel._candidate_work(engine, '我', 0, 1, 1, relay)
        self.assertEqual(self.seen, ['calm', 'urgent', 'urgent'])
        self.assertEqual(self.panel._LISTS_WAITED_FOR, [], 'the list was made')
        relay.deliver.assert_called_once_with((1, [], '', 'made up'))
        self.assertIsNone(self.resting())

    def test_the_idle_queue_can_ask_for_it(self):
        engine, pool = self.engine(), mock.Mock()
        with mock.patch.object(self.panel, '_candidate_pool', lambda: pool), \
                mock.patch.object(self.panel, 'default_candidate_engine', lambda: engine):
            with mock.patch.object(self.panel, 'candidates_enabled', lambda: False):
                self.assertIsNone(self.panel.prepare_candidates())
            pool.submit.assert_not_called()
            with mock.patch.object(self.panel, 'candidates_enabled', lambda: True):
                self.assertIsNone(self.panel.prepare_candidates(), 'one piece: no generator')
        (function, *args), _ = pool.submit.call_args
        function(*args)
        self.assertEqual(self.seen, ['calm'])

    def test_the_dictionary_page(self):
        from whisperwriter.ui.dictionary_page import DictionaryPage
        seen, outer = [], self

        class Dictionary:
            problem = None

            def entries(self):
                seen.append(outer.resting())
                raise ValueError('enough')
        with self.assertLogs('dictionary_page'):
            DictionaryPage._work(1, Dictionary(), None, {'leading_space': False}, mock.Mock())
        self.assertEqual(seen, ['urgent'])


if __name__ == '__main__':
    unittest.main()
