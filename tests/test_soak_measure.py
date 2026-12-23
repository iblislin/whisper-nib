# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/soak finds what grows and nothing else (#268). The controls are leaks made on purpose, one for
each figure, and two that must not be reported: garbage that is freed, and a cache at its limit.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_soak_measure
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import json
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOAK = os.path.join(REPO, 'tools', 'soak')
sys.path.insert(0, SOAK)

import measure  # noqa: E402


def result(values, repeats=25, figure='objects'):
    readings = [{figure: value} for value in values]
    return measure.Result('x', repeats, 1.0, readings, [collections.Counter()] * len(values),
                          collections.Counter())


class WhatCountsAsGrowth(unittest.TestCase):
    def test_a_steady_rise_grows_by_its_slope(self):
        self.assertEqual(result(range(1000, 1120, 10)).growing(), {'objects': 40.0})

    def test_a_warm_up_that_ends_does_not_grow(self):
        self.assertEqual(result([100, 400, 700, 900, 1000, 1000, 1000, 1000, 1000, 1000]).growing(), {})

    def test_one_jump_does_not_grow(self):
        self.assertEqual(result([100] * 9 + [900] * 3).growing(), {})

    def test_noise_does_not_grow_and_noise_on_a_rise_does(self):
        noise = [7, -9, 3, 8, -5, 1, -8, 6, -2, 9, -7, 4]
        self.assertEqual(result([1000 + n for n in noise]).growing(), {})
        self.assertIn('objects', result([1000 + n + 20 * i for i, n in enumerate(noise)]).growing())

    def test_a_rise_below_what_a_reading_moves_does_not_count(self):
        # 2 KB a round: with few repeats that is a large rate, and still only the reading itself
        self.assertEqual(result(range(0, 24_000, 2_000), repeats=5, figure='native').growing(), {})
        self.assertIn('native', result(range(0, 96_000, 8_000), repeats=5, figure='native').growing())


@unittest.skipUnless(sys.platform.startswith('linux'), 'reads /proc and glibc')
class TheControls(unittest.TestCase):
    def test_every_leak_is_found_and_no_churn(self):
        self.assertIsNotNone(shutil.which(os.environ.get('CC', 'cc')),
                             'tools/soak builds its hooks with a C compiler')
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, SOAK, '--suite', 'controls', '--all', '--rounds', '12',
                                   '--jobs', '2', '--out', folder], capture_output=True, text=True,
                                  timeout=250, env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
            self.assertEqual(done.returncode, 0, done.stdout[-1500:] + done.stderr[-1500:])
            for name, (grows, _make) in measure.controls().items():
                with self.subTest(name):
                    with open(os.path.join(folder, name + '.json'), encoding='utf-8') as f:
                        found = set(json.load(f)['growing'])
                    if grows:
                        self.assertLessEqual(grows, found)
                    else:
                        self.assertEqual(found, set())


if __name__ == '__main__':
    unittest.main()
