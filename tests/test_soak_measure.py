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


# In a process of its own: it fills caches and ends threads of the whole process.
LIMITED = '''
import json, os, sys, threading
sys.path.insert(0, sys.argv[1])
import measure
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication
app = QApplication([])
from fomantic_qt import _box

def now():
    return ({name: len(getattr(_box, name)) for name in measure.SHADOW_CACHES},
            len(os.listdir('/proc/self/task')))

for size in range(40, 44):
    shadow = _box.Shadow(0.0, 2.0, 3.0, 0.0, QColor(0, 0, 0, 40))
    _box.outer_shadow(size, 20, 4.0, shadow)
    _box.inset_shadow(size, 5, 4.0, shadow)         # smaller than a tile: rendered whole
    _box.inset_shadow(size, 100, 4.0, shadow)       # put together from a tile
pool = measure.gui_pool()
pool.waitForDone()
before = now()                                      # (after the first shadow: numpy starts threads too)
pool.setMaxThreadCount(4)
together = threading.Barrier(5)
for _ in range(4):
    pool.start(together.wait)
together.wait()
filled = now()
measure.Reader().read()
print(json.dumps([before, filled, now()]), flush=True)
os._exit(0)
'''


@unittest.skipUnless(sys.platform.startswith('linux'), 'reads /proc')
class WhatHasALimit(unittest.TestCase):
    def test_a_reading_is_without_the_shadow_images_and_the_paint_threads(self):
        """fomantic-qt #85: how many of them there are is a matter of the clock. An error here about a name:
        fomantic_qt._box calls a cache of shadows something else now, so nothing empties it."""
        done = subprocess.run([sys.executable, '-c', LIMITED, SOAK], capture_output=True, text=True,
                              timeout=100, env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        (_, threads), (filled, more), (emptied, after) = json.loads(done.stdout.splitlines()[-1])
        self.assertEqual(set(filled), set(measure.SHADOW_CACHES))
        self.assertTrue(all(filled.values()), f'the control: something in each cache: {filled}')
        self.assertEqual(more, threads + 4, 'the control: four threads more')
        self.assertEqual((set(emptied.values()), after), ({0}, threads))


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
