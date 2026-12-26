# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The decoder hook of #224 without a model: the gate, giving back, text against tokens (C++, run here when a
compiler is there), and the weight of a pair (Python)."""
import datetime
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'gpu-train'))

import evidence_weights as ew  # noqa: E402

FOLDER = os.path.join(REPO, 'tools', 'gpu-train', 'decoder_evidence')
COMPILER = shutil.which('g++') or shutil.which('c++')
TODAY = datetime.date(2026, 12, 26)


def day(ago):
    return TODAY - datetime.timedelta(days=ago)


class Hook(unittest.TestCase):
    @unittest.skipUnless(COMPILER, 'no C++ compiler')
    def test_the_cases_of_the_c_program(self):
        with tempfile.TemporaryDirectory() as folder:
            program = os.path.join(folder, 'evidence_hook_test')
            subprocess.run([COMPILER, '-O1', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            os.path.join(FOLDER, 'evidence_hook_test.cpp'), '-o', program], check=True)
            done = subprocess.run([program], capture_output=True, text=True, errors='replace')
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertRegex(done.stdout, r'\n2\d tests, 0 failed\n$')


class Weights(unittest.TestCase):
    def weight(self, *events):
        return ew.weight([ew.Event(day(ago), good) for ago, good in events], TODAY)

    def test_the_figures_of_the_rule(self):
        self.assertAlmostEqual(self.weight((0, True)), 0.1333, places=4)        # 2/5 * 1/3
        self.assertAlmostEqual(self.weight(*[(0, True)] * 3), 0.3429, places=4)
        self.assertAlmostEqual(self.weight(*[(0, True)] * 10), 0.6548, places=4)

    def test_an_event_fades_with_the_root_of_its_age(self):
        # 3 days: S+ = 4^-0.5 = 0.5, p = 1.5/4.5, n = 1
        self.assertAlmostEqual(self.weight((3, True)), 1.5 / 4.5 / 3)

    def test_an_event_against(self):
        # S+ = 1, S- = 1: p = 2/6, n = 2
        self.assertAlmostEqual(self.weight((0, True), (0, False)), 2 / 6 / 2)

    def test_no_pair_without_an_event_for_it(self):
        self.assertEqual(self.weight((0, False)), 0)
        self.assertEqual(self.weight(), 0)

    def test_long_term_is_three_days_and_one_in_four(self):
        three = [ew.Event(day(ago), True) for ago in (102, 101, 100)]
        # it holds from day 100 on: the ages stay 2, 1 and 0
        s = 3 ** -0.5 + 2 ** -0.5 + 1
        self.assertAlmostEqual(ew.weight(three, TODAY), (s + 1) / (s + 4) * 3 / 5)
        same_day = [ew.Event(day(100), True)] * 3
        s = 3 * 101 ** -0.5
        self.assertAlmostEqual(ew.weight(same_day, TODAY), (s + 1) / (s + 4) * 3 / 5)
        # one against three: more than one for four
        s, against = sum((a + 1) ** -0.5 for a in (102, 101, 100)), 91 ** -0.5
        self.assertAlmostEqual(ew.weight(three + [ew.Event(day(90), False)], TODAY),
                               (s + 1) / (s + against + 4) * 4 / 6)

    def test_an_event_after_the_long_term_began_has_no_age(self):
        four = [ew.Event(day(ago), True) for ago in (102, 101, 100, 50)]
        s = 3 ** -0.5 + 2 ** -0.5 + 2
        self.assertAlmostEqual(ew.weight(four, TODAY), (s + 1) / (s + 4) * 4 / 6)

    def test_a_later_event_is_not_known(self):
        self.assertEqual(self.weight((-1, True)), 0)

    def test_the_evidence_of_a_job(self):
        got = ew.evidence([('不屬', '部署', day(0), True), ('不屬', '部署', day(0), True), ('甲', '乙', day(0), False)], TODAY)
        self.assertEqual([(p['from'], p['to']) for p in got], [('不屬', '部署')])
        self.assertAlmostEqual(got[0]['weight'], 3 / 6 * 2 / 4)


if __name__ == '__main__':
    unittest.main()
