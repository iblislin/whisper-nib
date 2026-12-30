# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/run_tests_parallel.py (issue #66): discovery, balancing, the summary, and the split
of the modules into shards (`--shard i/n`). The runner's end-to-end runs and its slow tests
are in test_run_tests_parallel_end_to_end.py, test_run_tests_parallel_modules.py and
test_run_tests_parallel_order_1/2/3.py (split on 2026-12-30 for their time).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_tests_parallel
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import run_tests_parallel as rtp  # noqa: E402
from run_tests_parallel_support import (  # noqa: E402
    ORDER_GROUPS,
    PAIRS,
    entry,
    write,
)


class DiscoverTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        ok = 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n'
        write(os.path.join(self.root, 'test_one.py'), ok)
        write(os.path.join(self.root, 'test_two.py'), ok)
        write(os.path.join(self.root, 'helper.py'), ok)                # not test*.py
        write(os.path.join(self.root, 'test-bad-name.py'), ok)         # not a module name
        write(os.path.join(self.root, 'pkg', '__init__.py'))
        write(os.path.join(self.root, 'pkg', 'test_inner.py'), ok)
        write(os.path.join(self.root, 'plain', 'test_hidden.py'), ok)  # not a package
        write(os.path.join(self.root, 'fixtures', 'test_data.txt'), 'x')

    def tearDown(self):
        self.dir.cleanup()

    def test_finds_what_unittest_discover_finds(self):
        suite = unittest.TestLoader().discover(self.root, top_level_dir=self.root)

        def ids(s):
            for t in s:
                yield from ids(t) if isinstance(t, unittest.TestSuite) else [t.id()]
        from_unittest = sorted({i.rsplit('.', 2)[0] for i in ids(suite)})
        for name in ('test_one', 'test_two', 'pkg.test_inner'):
            sys.modules.pop(name, None)
        self.assertEqual(rtp.discover_modules(self.root), from_unittest)
        self.assertEqual(from_unittest, ['pkg.test_inner', 'test_one', 'test_two'])


class TimingMarkerTest(unittest.TestCase):
    def test_only_a_module_level_false_marks_a_module(self):
        with tempfile.TemporaryDirectory() as d:
            cases = {
                'test_marked': 'import os\nPARALLEL_SAFE = False\n',
                'test_marked_comment': 'PARALLEL_SAFE=False  # timing\n',
                'test_true': 'PARALLEL_SAFE = True\n',
                'test_indented': 'class T:\n    PARALLEL_SAFE = False\n',
                'test_commented_out': '# PARALLEL_SAFE = False\n',
                'test_other_name': 'PARALLEL_SAFE_X = False\nNOT_PARALLEL_SAFE = False\n',
                'test_plain': 'import unittest\n',
            }
            for name, text in cases.items():
                write(os.path.join(d, name + '.py'), text)
            write(os.path.join(d, 'pkg', '__init__.py'))
            write(os.path.join(d, 'pkg', 'test_inner.py'), 'PARALLEL_SAFE = False\n')
            self.assertEqual(rtp.timing_modules(sorted(cases) + ['pkg.test_inner'], d),
                             ['test_marked', 'test_marked_comment', 'pkg.test_inner'])

    def test_marked_modules_leave_the_shards_and_run_one_each(self):
        weight = {'a': 5, 'b': 4, 'c': 3, 't1': 9, 't2': 1}
        shards, serial = rtp.plan_runs(sorted(weight), weight, 2, ['t2', 't1'])
        self.assertEqual(sorted(sum(shards, [])), ['a', 'b', 'c'])
        self.assertEqual(serial, [['t1'], ['t2']])

    def test_a_marker_outside_the_selection_is_ignored(self):
        shards, serial = rtp.plan_runs(['a'], {'a': 1}, 4, ['t1'])
        self.assertEqual((shards, serial), ([['a']], []))

    def test_only_marked_modules_means_no_parallel_phase(self):
        self.assertEqual(rtp.plan_runs(['t1'], {'t1': 1}, 4, ['t1']), ([], [['t1']]))

    def test_the_real_timing_modules_are_marked(self):
        modules = rtp.discover_modules()
        self.assertEqual(rtp.timing_modules(modules),
                         ['test_label_saving', 'test_numerals', 'test_opencc_cache', 'test_semantic_states',
                          'test_server_bench', 'test_stall_probe'])


class BalanceTest(unittest.TestCase):
    def test_recorded_duration_wins_and_size_is_scaled(self):
        w = rtp.weights(['a', 'b', 'c'], {'a': 10.0, 'b': 30.0},
                        {'a': 1000, 'b': 3000, 'c': 2000})
        self.assertEqual(w['a'], 10.0)
        self.assertEqual(w['b'], 30.0)
        self.assertAlmostEqual(w['c'], 20.0)    # 40 s / 4000 bytes, times 2000 bytes

    def test_without_any_durations_size_orders_the_modules(self):
        w = rtp.weights(['a', 'b'], {}, {'a': 2048, 'b': 1024})
        self.assertGreater(w['a'], w['b'])

    def test_longest_first_onto_the_least_loaded_shard(self):
        weight = {'a': 8, 'b': 7, 'c': 6, 'd': 5, 'e': 4}
        shards = rtp.shard(list(weight), weight, 2)
        self.assertEqual(shards, [['a', 'd', 'e'], ['b', 'c']])
        self.assertEqual(sorted(sum(shards, [])), sorted(weight))

    def test_never_more_shards_than_modules_and_none_empty(self):
        shards = rtp.shard(['a', 'b'], {'a': 1, 'b': 1}, 12)
        self.assertEqual(len(shards), 2)
        self.assertTrue(all(shards))

    def test_durations_file_merges_and_survives_garbage(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'durations.json')
            self.assertEqual(rtp.load_durations(path), {})
            write(path, 'not json')
            self.assertEqual(rtp.load_durations(path), {})
            rtp.save_durations({'a': 1.5, 'b': 2.0}, path)
            rtp.save_durations({'b': 3.0}, path)
            self.assertEqual(rtp.load_durations(path), {'a': 1.5, 'b': 3.0})


class SummaryTest(unittest.TestCase):
    def test_totals_and_failing_ids_with_their_module(self):
        results = [
            {'index': 1, 'modules': ['m1', 'm2'], 'seconds': 5.0, 'returncode': 0, 'log': 'l1',
             'report': {'modules': {'m1': entry(3, skipped=1), 'm2': entry(2)}}},
            {'index': 2, 'modules': ['m3'], 'seconds': 4.0, 'returncode': 1, 'log': 'l2',
             'report': {'modules': {'m3': entry(4, failures=['m3.T.test_x'],
                                                errors=['m3.T.test_y'])}}},
        ]
        s = rtp.summarize(results)
        self.assertEqual(s['totals']['run'], 9)
        self.assertEqual(s['totals']['failures'], 1)
        self.assertEqual(s['totals']['errors'], 1)
        self.assertEqual(s['totals']['skipped'], 1)
        self.assertEqual([(p['kind'], p['module'], p['id']) for p in s['problems']],
                         [('failure', 'm3', 'm3.T.test_x'), ('error', 'm3', 'm3.T.test_y')])
        self.assertFalse(s['ok'])
        text = rtp.format_summary(s, 9.0)
        self.assertIn('FAILURE: m3.T.test_x  (module m3, shard 2)', text)
        self.assertIn('Ran 9 tests', text)
        self.assertTrue(text.endswith('FAILED'))

    def test_all_green_is_ok(self):
        s = rtp.summarize([{'index': 1, 'modules': ['m1'], 'seconds': 1.0, 'returncode': 0,
                            'log': 'l', 'report': {'modules': {'m1': entry(2)}}}])
        self.assertTrue(s['ok'])
        self.assertTrue(rtp.format_summary(s, 1.0).endswith('OK'))

    def test_a_crashed_shard_reports_its_unfinished_modules(self):
        s = rtp.summarize([{'index': 3, 'modules': ['m1', 'm2'], 'seconds': 1.0,
                            'returncode': -11, 'log': 'shard-03.log',
                            'report': {'modules': {'m1': entry(2)}}}])
        self.assertFalse(s['ok'])
        self.assertEqual(s['missing'], [{'module': 'm2', 'shard': 3, 'log': 'shard-03.log'}])
        self.assertIn('NO RESULT: module m2', rtp.format_summary(s, 1.0))

    def test_a_nonzero_exit_with_every_test_green_still_fails(self):
        s = rtp.summarize([{'index': 1, 'modules': ['m1'], 'seconds': 1.0, 'returncode': 2,
                            'log': 'l', 'report': {'modules': {'m1': entry(1)}}}])
        self.assertFalse(s['ok'])

    def test_a_module_level_skip_is_counted_and_reported_with_its_reason(self):
        skipped = dict(entry(0, skipped=1), skip_reason='needs numpy')
        s = rtp.summarize([{'index': 2, 'modules': ['m1', 'm2'], 'seconds': 1.0,
                            'returncode': 0, 'log': 'l',
                            'report': {'modules': {'m1': entry(2), 'm2': skipped}}}])
        self.assertTrue(s['ok'])
        self.assertEqual(s['totals']['skipped'], 1)
        self.assertEqual(s['module_skips'],
                         [{'module': 'm2', 'shard': 2, 'reason': 'needs numpy'}])
        self.assertIn('SKIPPED MODULE: m2  (shard 2): needs numpy',
                      rtp.format_summary(s, 1.0))

    def test_each_skipped_test_is_named_with_its_reason_in_an_order_that_two_runs_share(self):
        skips = [{'id': 'm1.T.test_b', 'reason': 'needs a phone'}, {'id': 'm2.T.test_a', 'reason': 'needs a model'}]
        results = [{'index': i, 'modules': [skip['id'][:2]], 'seconds': 1.0, 'returncode': 0, 'log': 'l',
                    'report': {'modules': {skip['id'][:2]: dict(entry(1, skipped=1), skip_details=[skip])}}}
                   for i, skip in enumerate(skips, 1)]
        for order in (results, results[::-1]):
            self.assertIn('\nSKIPPED: m2.T.test_a: needs a model\nSKIPPED: m1.T.test_b: needs a phone\n',
                          rtp.format_summary(rtp.summarize(order), 1.0))


class ShardSplitTest(unittest.TestCase):
    """`--shard i/n` (#239): a deterministic split that covers every module exactly once."""

    MODULES = [f'test_m{i:02d}' for i in range(23)] + ['rewrite_specs.test_big']
    TIMING = ['test_m03', 'test_m17']

    def weight(self):
        return {m: float((7 * i) % 13 + 1) for i, m in enumerate(self.MODULES)}

    def selections(self, count, weight=None):
        weight = weight or self.weight()
        return ([rtp.select_shard(self.MODULES, self.TIMING, weight, i, count)
                 for i in range(1, count + 1)]
                + [rtp.select_shard(self.MODULES, self.TIMING, weight, rtp.TIMING_SHARD, None)])

    def test_every_module_is_in_exactly_one_selection(self):
        for count in (1, 2, 5, 6, 8):
            with self.subTest(count=count):
                flat = sum(self.selections(count), [])
                self.assertEqual(sorted(flat), sorted(self.MODULES))
                self.assertEqual(len(flat), len(set(flat)))

    def test_the_timing_modules_are_in_their_own_selection_only(self):
        *parallel, timing = self.selections(4)
        self.assertEqual(timing, sorted(self.TIMING))
        self.assertFalse(set(self.TIMING) & set(sum(parallel, [])))

    def test_the_split_is_the_same_every_time_whatever_the_input_order(self):
        weight = self.weight()
        first = self.selections(6, weight)
        self.MODULES = list(reversed(self.MODULES))
        self.assertEqual(self.selections(6, weight), first)

    def test_the_load_is_balanced_by_the_recorded_weights(self):
        weight = self.weight()
        loads = [sum(weight[m] for m in sel) for sel in self.selections(4)[:-1]]
        # longest first onto the lightest: the spread is below the heaviest single module
        self.assertLessEqual(max(loads) - min(loads), max(weight.values()))

    def test_more_jobs_than_modules_gives_empty_selections_not_a_shifted_split(self):
        weight = {'a': 3.0, 'b': 2.0}
        got = [rtp.select_shard(['a', 'b'], [], weight, i, 3) for i in (1, 2, 3)]
        self.assertEqual(got, [['a'], ['b'], []])

    def test_a_missing_duration_is_estimated_from_the_file_size(self):
        weight = rtp.weights(['a', 'b'], {'a': 10.0}, {'a': 100, 'b': 300})
        self.assertEqual(rtp.select_shard(['a', 'b'], [], weight, 1, 2), ['b'])

    def test_the_spec_is_parsed_strictly(self):
        self.assertEqual(rtp.parse_shard('3/6'), (3, 6))
        self.assertEqual(rtp.parse_shard('timing'), ('timing', None))
        for bad in ('0/6', '7/6', '3', '3/0', 'a/b', '3/6/9', '', ' 3/6', 'Timing'):
            with self.subTest(spec=bad):
                with self.assertRaises(ValueError):
                    rtp.parse_shard(bad)

    def test_the_committed_durations_name_modules_that_exist(self):
        durations = rtp.load_durations(rtp.SHARD_DURATIONS_FILE)
        self.assertTrue(durations, 'tools/test-durations.json is missing or empty')
        modules = set(rtp.discover_modules())
        # A few modules may be new since the snapshot (they are weighed by file size), but a
        # snapshot that names nothing real splits by file size alone.
        self.assertGreater(len(set(durations) & modules), len(modules) * 0.8)


class OrderGroupsTest(unittest.TestCase):
    """The three test_run_tests_parallel_order_N modules run each pair of PAIRS exactly once."""

    def test_the_order_modules_run_every_pair_once(self):
        # The groups name each index of PAIRS once: a missing or a doubled pair fails here.
        indexes = sorted(index for group in ORDER_GROUPS for index in group)
        self.assertEqual(indexes, list(range(len(PAIRS))))
        # Each module holds the test methods of its own group, under the names they had.
        for number, group in enumerate(ORDER_GROUPS, 1):
            module = importlib.import_module(f'test_run_tests_parallel_order_{number}')
            names = sorted(name for name in dir(module.OrderDependenceTest)
                           if name.startswith('test_pair_'))
            wanted = sorted(f'test_pair_{index:02d}_{PAIRS[index][0]}_then_{PAIRS[index][1]}'
                            for index in group)
            self.assertTrue(wanted, f'group {number} is empty')
            self.assertEqual(names, wanted, f'group {number}')


if __name__ == '__main__':
    unittest.main()
