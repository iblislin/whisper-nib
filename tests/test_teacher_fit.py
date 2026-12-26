# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/teacher_fit.py (#223): word and situation that fit. The plan, the offers, the parse of the
teacher's answer, the guard against uniform situations, the run with the stand-in model, the pair
page and the scoring. No model and no real sentences are needed: the stand-in writes placeholder
text.

Run:  python -m unittest tests.test_teacher_fit
"""
import collections
import json
import math
import os
import re
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.dont_write_bytecode = True

import teacher_fit as tf  # noqa: E402
import teacher_pilot as tp  # noqa: E402
import teacher_sentences as ts  # noqa: E402

# Every Chinese sentence in this file is made up for the test (placeholders), never training text.

SIMP = {'这': '這'}


class Plan(unittest.TestCase):
    def setUp(self):
        self.plan = tf.make_plan(4, 2261)

    def test_four_draws_per_word_every_word_once_per_batch_of_fifty(self):
        self.assertEqual(len(self.plan), 200)
        self.assertEqual(set(collections.Counter(p['target'] for p in self.plan).values()), {4})
        for b in range(4):
            chunk = self.plan[b * 50:(b + 1) * 50]
            self.assertEqual(len({p['target'] for p in chunk}), 50)
            self.assertEqual({p['draw'] for p in chunk}, {b})

    def test_fixed_by_the_seed(self):
        self.assertEqual(self.plan, tf.make_plan(4, 2261))
        self.assertNotEqual(self.plan, tf.make_plan(4, 1))

    def test_old_prompt_is_the_rated_pilot_prompt(self):
        it = self.plan[0]
        user = tf.old_messages(it)[1]['content']
        self.assertEqual(user, ts.build_prompt(it['target'], it['partner'], it['old_situation'],
                                               it['register'], it['length_text'], 1,
                                               reading=it['reading']))

    def test_new_prompt_offers_numbered_situations_and_the_way_out(self):
        it = self.plan[0]
        offered = ts.SITUATIONS[:5]
        user = tf.new_messages(it, offered)[1]['content']
        for i, s in enumerate(offered):
            self.assertIn(f'{i + 1}. {s}', user)
        self.assertIn(tf.DECLINE, user)
        self.assertIn(f'「{it["target"]}」（讀音：{it["reading"]}）', user)
        self.assertIn(f'不要用到「{it["partner"]}」', user)
        self.assertNotIn('例如', user)  # no example sentence in the prompt

    def test_offers_are_new_distinct_and_cover_all_in_three(self):
        it = self.plan[0]
        seen = []
        for att in range(3):
            o = tf.draw_offers(it, att, {}, seen)
            self.assertEqual(len(set(o)), len(o))
            self.assertFalse(set(o) & set(seen))
            seen += o
        self.assertEqual(sorted(seen), sorted(ts.SITUATIONS))

    def test_a_low_weight_is_offered_less(self):
        s = ts.SITUATIONS[0]
        n_low = sum(s in tf.draw_offers(it, 0, {s: 0.25}, []) for it in tf.make_plan(20, 5))
        n_one = sum(s in tf.draw_offers(it, 0, {}, []) for it in tf.make_plan(20, 5))
        self.assertLess(n_low, n_one * 0.7)


class Parse(unittest.TestCase):
    def test_chosen(self):
        self.assertEqual(tf.parse_fit('情境：2\n佔位測試句甲乙。', 5), ('chosen', 1, '佔位測試句甲乙。'))
        self.assertEqual(tf.parse_fit('情境: 5。\n句子：佔位甲乙。', 5), ('chosen', 4, '佔位甲乙。'))

    def test_decline(self):
        self.assertEqual(tf.parse_fit(tf.DECLINE, 5)[0], 'decline')
        self.assertEqual(tf.parse_fit(f'「{tf.DECLINE}」。', 5)[0], 'decline')

    def test_unparsed(self):
        for c in ('', '佔位甲乙。', '情境：6\n佔位甲乙。', '情境：2', '情境：2\n甲。\n乙。',
                  '第二個\n佔位甲乙。'):
            with self.subTest(c=c):
                self.assertEqual(tf.parse_fit(c, 5)[0], 'unparsed')


class Guard(unittest.TestCase):
    def test_nothing_before_the_window_is_full(self):
        g = tf.SituationGuard()
        for _ in range(tf.WINDOW - 1):
            g.add(ts.SITUATIONS[0])
        self.assertIsNone(g.check())

    def test_uniform_choices_pass_and_keep_the_weights(self):
        g = tf.SituationGuard()
        for i in range(tf.WINDOW):
            g.add(ts.SITUATIONS[i % 14])
        self.assertFalse(g.check()['passed'])
        self.assertEqual(set(g.weights.values()), {1.0})

    def test_an_over_chosen_situation_is_offered_less_and_three_strikes_stop(self):
        g = tf.SituationGuard()
        fav = ts.SITUATIONS[3]

        def batch():
            for i in range(50):
                g.add(fav if i % 2 == 0 else ts.SITUATIONS[i % 14])
        for _ in range(4):
            batch()
        m = g.check()
        self.assertTrue(m['passed'])
        self.assertGreater(m['shares'][fav], tf.MAX_SHARE)
        self.assertLess(g.weights[fav], 1.0)
        self.assertGreaterEqual(g.weights[fav], tf.FLOOR)
        batch()
        g.check()
        batch()
        with self.assertRaises(tf.DiversityStop):
            g.check()

    def test_low_entropy_without_any_share_over_the_limit(self):
        g = tf.SituationGuard(max_share=0.5)
        for i in range(tf.WINDOW):
            g.add(ts.SITUATIONS[i % 3])
        m = g.check()
        self.assertTrue(m['passed'])
        self.assertLess(m['entropy'], tf.MIN_ENTROPY)
        self.assertEqual(sum(v < 1 for v in g.weights.values()), 3)

    def test_the_limits_are_beyond_chance(self):
        # The numbers in the docstring: uniform choice from 5 random offers of 14, windows of 200.
        import random
        rng = random.Random(3)
        alarms = 0
        for _ in range(300):
            g = tf.SituationGuard()
            for _ in range(tf.WINDOW):
                g.add(rng.choice(rng.sample(ts.SITUATIONS, 5)))
            alarms += g.check()['passed']
        self.assertLessEqual(alarms, 2)


class FakeRun(unittest.TestCase):
    """The dry run: the whole way with the stand-in, nothing sent anywhere."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, 'run')
        self.plan = tf.make_plan(4, 2261)

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_item_once_old_declines_drawn_again_and_resume(self):
        s = tf.run(self.plan, self.out, fake=True, workers=4,
                   guard=tf.SituationGuard(stop_after=99))
        old = tf.read_jsonl(os.path.join(self.out, 'raw-old.jsonl'))
        new = tf.read_jsonl(os.path.join(self.out, 'raw-new.jsonl'))
        self.assertEqual(sorted(r['id'] for r in old), sorted(p['id'] for p in self.plan))
        self.assertEqual(oct(os.stat(self.out).st_mode & 0o777), '0o700')
        by = collections.defaultdict(list)
        for r in new:
            by[r['id']].append(r)
        self.assertEqual(set(by), {p['id'] for p in self.plan})
        for pid, rs in by.items():
            rs.sort(key=lambda r: r['attempt'])
            self.assertLessEqual(len(rs), tf.MAX_ATTEMPTS)
            for a, b in zip(rs, rs[1:]):
                self.assertEqual(a['parse'], 'decline')
                self.assertFalse(set(a['offered']) & set(b['offered']))
        self.assertGreater(s['new'].get('decline', 0), 0)
        self.assertEqual(s['new']['requests'], len(new))
        # resume: nothing is sent again
        s2 = tf.run(self.plan, self.out, fake=True, workers=4,
                    guard=tf.SituationGuard(stop_after=99))
        self.assertEqual(len(tf.read_jsonl(os.path.join(self.out, 'raw-new.jsonl'))), len(new))
        self.assertEqual(len(tf.read_jsonl(os.path.join(self.out, 'raw-old.jsonl'))), len(old))
        self.assertEqual(s2['new'], s['new'])

    def test_the_guard_reacts_to_the_stand_in_favourite(self):
        s = tf.run(tf.make_plan(12, 7), self.out, fake=True, workers=4,
                   guard=tf.SituationGuard(stop_after=99))
        self.assertTrue(any(e['passed'] for e in s['events']))
        self.assertTrue(any(tf.FAKE_FAVOURITE in e['weights'] for e in s['events']))
        # and with the default it stops: exit code 3 at the command line
        out2 = os.path.join(self.tmp.name, 'run2')
        s2 = tf.run(tf.make_plan(12, 7), out2, fake=True, workers=4)
        self.assertEqual(s2['status'], 'diversity-stop')

    def test_pairs_page_and_key(self):
        tf.run(self.plan, self.out, fake=True, workers=4, guard=tf.SituationGuard(stop_after=99))
        old = {r['id']: r for r in tf.read_jsonl(os.path.join(self.out, 'raw-old.jsonl'))}
        new = {k: tf.as_record(r) for k, r in tf.new_outcomes(
            tf.read_jsonl(os.path.join(self.out, 'raw-new.jsonl'))).items()}
        of, nf = tp.evaluate(list(old.values()), SIMP), tp.evaluate(list(new.values()), SIMP)
        ids = [p['id'] for p in self.plan]
        pairs, eligible = tf.select_pairs(of, nf, ids, 150, 15, 2262)
        declined = sum(1 for r in new.values() if r['finish'] == 'no-sentence')
        self.assertEqual(eligible, 200 - declined)
        orig = [g for g in pairs if not g['repeat_of']]
        reps = [g for g in pairs if g['repeat_of']]
        self.assertEqual(len(orig), min(150, eligible))
        self.assertEqual(len(reps), 15)
        by = {g['gid']: g for g in pairs}
        pos = {g['gid']: k for k, g in enumerate(pairs)}
        for r in reps:
            o = by[r['repeat_of']]
            self.assertEqual(r['id'], o['id'])
            self.assertNotEqual(r['left'], o['left'])
            self.assertGreater(abs(pos[r['gid']] - pos[o['gid']]), 5)
        self.assertEqual(collections.Counter(g['session'] for g in pairs),
                         {1: (len(pairs) + 1) // 2, 2: len(pairs) // 2})
        plan_by_id = {p['id']: p for p in self.plan}
        data = tf.page_data(pairs, plan_by_id, old, new)
        blob = json.dumps(data, ensure_ascii=False)
        for word in ('"old"', '"new"', 'repeat_of', '"id"', 'situation'):
            self.assertNotIn(word, blob)
        page = tf.render_page(data)
        self.assertNotIn('http', page.replace('http-equiv', ''))
        self.assertEqual(page.count('</script>'), 2)
        key = tf.key_data(pairs, 2262, eligible)
        for d in data:
            k = key['pairs'][d['gid']]
            want_left = (tp.response_text(old[k['id']]) if k['left'] == 'old'
                         else new[k['id']]['content'])
            self.assertEqual(d['left'], want_left)

    def test_a_pair_is_shown_only_when_both_sides_pass_the_gate(self):
        ids = ['a', 'b', 'c', 'd']
        of = {'a': set(), 'b': {'mainland'}, 'c': set(), 'd': {'near-dup'}}
        nf = {'a': set(), 'b': set(), 'c': {'error'}, 'd': {'definition-tone'}}
        pairs, eligible = tf.select_pairs(of, nf, ids, 10, 0, 1)
        self.assertEqual(eligible, 2)  # d fails only checks outside the gate
        self.assertEqual(sorted(g['id'] for g in pairs), ['a', 'd'])

    def test_words_that_fit_nothing_are_listed_apart(self):
        recs = []
        for t, att in (('詩人', 0), ('詩人', 1), ('詩人', 2)):
            for d in range(2):
                recs.append({'id': f'{t}-f{d}', 'target': t, 'attempt': att, 'parse': 'decline',
                             'offered': []})
        recs.append({'id': '私人-f0', 'target': '私人', 'attempt': 0, 'parse': 'chosen',
                     'offered': []})
        self.assertEqual(tf.no_fit_words(recs, 4), ['詩人'])
        self.assertEqual(tf.no_fit_words(recs, 5), [])


class Score(unittest.TestCase):
    KEY = {'pairs': {
        'p001': {'id': 'a', 'left': 'old', 'repeat_of': None, 'session': 1},
        'p002': {'id': 'b', 'left': 'new', 'repeat_of': None, 'session': 1},
        'p003': {'id': 'c', 'left': 'new', 'repeat_of': None, 'session': 2},
        'p004': {'id': 'a', 'left': 'new', 'repeat_of': 'p001', 'session': 2},
    }}

    def test_sides_mapped_to_ways_and_repeats_compared_after_the_swap(self):
        ans = {'choices': {'p001': 'right', 'p002': 'left', 'p003': 'same', 'p004': 'left'},
               'ms': {'p001': 60000, 'p004': 30000}}
        out = tf.score(ans, self.KEY)
        self.assertEqual((out['new'], out['old'], out['same']), (2, 0, 1))
        self.assertEqual(out['repeats'], {'n': 1, 'identical': 1, 'share': 1.0})
        self.assertEqual(out['minutes_session_1'], 1.0)
        self.assertEqual(out['minutes_session_2'], 0.5)
        s1 = tf.score(ans, self.KEY, session=1)
        self.assertEqual((s1['pairs'], s1['new']), (2, 2))
        self.assertEqual(s1['verdict'], 'go on to session 2')
        s1b = tf.score({'choices': {'p001': 'left', 'p002': 'right'}}, self.KEY, session=1)
        self.assertEqual(s1b['verdict'], 'stop: new not ahead')

    def test_sign_test_and_threshold(self):
        self.assertAlmostEqual(tf.sign_test_p(5, 0), 1 / 32)
        self.assertAlmostEqual(tf.sign_test_p(0, 0), 1.0)
        self.assertAlmostEqual(tf.sign_test_p(3, 3), sum(math.comb(6, k) for k in range(3, 7)) / 64)
        # 60 of 91 decided pairs (P 0.65): the rule's planned case, must win
        self.assertLess(tf.sign_test_p(60, 31), tf.ALPHA)
        self.assertGreater(tf.sign_test_p(50, 41), tf.ALPHA)

    def test_wilson(self):
        lo, hi = tf.wilson(60, 91)
        self.assertTrue(lo < 60 / 91 < hi)
        self.assertGreater(lo, 0.5)


if __name__ == '__main__':
    unittest.main()
