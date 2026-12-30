# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Helpers of the tests of tools/run_tests_parallel.py, shared by the modules
tests/test_run_tests_parallel*.py: write() for a file of a synthetic tree, entry() for a report
entry of a shard, HEAP_VARIABLES, and the order pairs of OrderDependenceChecks, which
test_run_tests_parallel_order_1/2/3 fill with their group. No test is in this file.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import run_tests_parallel as rtp  # noqa: E402


def write(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text))


# What a shard sets for glibc's heap (#268); a test of it starts from an environment without them.
HEAP_VARIABLES = ('MALLOC_PERTURB_', 'GLIBC_TUNABLES')


def entry(run, failures=(), errors=(), skipped=0):
    return {'seconds': 1.0, 'run': run, 'skipped': skipped, 'expected_failures': 0,
            'unexpected_successes': [],
            'failures': [{'id': i, 'traceback': 'tb ' + i} for i in failures],
            'errors': [{'id': i, 'traceback': 'tb ' + i} for i in errors]}


# The pairs of OrderDependenceTest: two test modules that must give the same result after each other
# in one shard process as each does alone. The name of a pair's test carries its index here.
PAIRS = (
    # Fit built a toaster and left it shown; test_max_duration's first `processEvents`
    # painted it, which froze fomantic-qt's em before the form's theme could configure it
    ('test_error_toast', 'test_max_duration'),
    # test_transcript_job made a QCoreApplication, the process's only application, and
    # test_status_preview's first widget aborted the shard ("Cannot create a QWidget
    # without QApplication", exit -6)
    ('test_transcript_job', 'test_status_preview'),
    # test_appimage leaves the program's theme on the application (#149)
    ('test_appimage', 'test_widgets_buttons'),
    ('test_appimage', 'test_set_style_gc'),
    # the other two modules that used to make a QCoreApplication
    ('test_transcript_queue', 'test_status_preview'),
    ('test_transcript_store', 'test_status_preview'),
    # test_settings_rc4d left settings windows that were only deleteLater()'d; their live
    # timers made test_debug_trace count a second stall for the one block it makes
    ('test_settings_rc4d', 'test_debug_trace'),
    # test_reload_overlay's failed reloads made the host show an ErrorToaster that nobody
    # hid; test_rec_indicator's first QTest.qWait painted it and froze fomantic-qt's em
    ('test_reload_overlay', 'test_rec_indicator'),
)

# The indexes in PAIRS, by group: each group is one module, test_run_tests_parallel_order_N.
# Group 3 is pair 6 alone: that one test takes about 266 s on the workstation (2026-12-30), so
# no other pair shares its time.
ORDER_GROUPS = ((7, 5, 2, 3), (1, 4, 0), (6,))


class OrderDependenceChecks:
    """The methods of OrderDependenceTest, for a unittest.TestCase to mix in. Each pair is one
    `--worker` process in the shard's own isolated HOME, modules in the order given (the parent's
    longest-first balancing would otherwise decide). The test methods come from add_pair_tests()."""

    def run_pair(self, first, second):
        with tempfile.TemporaryDirectory() as d:
            env = rtp.isolated_env(os.environ, os.path.join(d, 'shard'))
            result = os.path.join(d, 'result.json')
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'run_tests_parallel.py'),
                 '--worker', '--result', result, '--', first, second],
                cwd=REPO, env=env, capture_output=True, text=True, timeout=600)
            try:
                with open(result, encoding='utf-8') as handle:
                    report = json.load(handle)
            except (OSError, ValueError):
                report = None
            return proc, report

    def check_pair(self, first, second):
        try:
            import PySide6  # noqa: F401
            import fomantic_qt  # noqa: F401
        except ImportError:
            self.skipTest('PySide6 / fomantic_qt are not installed in this interpreter')
        proc, report = self.run_pair(first, second)
        self.assertIsNotNone(report, f'no result; exit {proc.returncode}\n'
                             + proc.stderr[-3000:])
        # control: both modules really ran, so "no failures" is not an empty read
        self.assertTrue(report.get('complete'), proc.stderr[-3000:])
        self.assertEqual(list(report['modules']), [first, second])
        for name in (first, second):
            entry = report['modules'][name]
            self.assertGreater(entry['run'], 0, name)
            self.assertEqual(
                (entry['failures'], entry['errors']), ([], []),
                f'{name} after {first}: ' + '\n'.join(
                    item['traceback'] for item in entry['failures'] + entry['errors']))
        self.assertEqual(proc.returncode, 0, proc.stderr[-3000:])


def _pair_test(first, second):
    """A test method for one pair; a factory, so each method keeps its own pair."""
    def test(self):
        self.check_pair(first, second)
    return test


def add_pair_tests(cls, indexes):
    """Give cls one test method per pair of PAIRS whose index is in indexes, named as before the
    split: test_pair_NN_<first>_then_<second>, NN being the index in PAIRS. One test per pair, so
    the runner's per-test limit (WW_TEST_LIMIT_S, #194) applies to each pair on its own."""
    for index, (first, second) in enumerate(PAIRS):
        if index in indexes:
            setattr(cls, f'test_pair_{index:02d}_{first}_then_{second}', _pair_test(first, second))
    return cls
