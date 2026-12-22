# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#69: the 'tray shown' start-up line names the slow steps between 'Qt ready' and the tray.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_startup_steps
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter.main import StartupSteps  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class StartupStepsSpec(unittest.TestCase):
    def test_slow_steps_are_listed_slowest_first(self):
        clock = FakeClock()
        steps = StartupSteps(clock=clock)
        clock.now += 1.8
        steps.mark('settings window')
        clock.now += 0.01
        steps.mark('workers')
        clock.now += 0.4
        steps.mark('key listener')
        self.assertEqual(steps.detail(), ' (settings window 1.80 s, key listener 0.40 s)')

    def test_each_step_counts_from_the_previous_mark(self):
        clock = FakeClock()
        steps = StartupSteps(clock=clock)
        clock.now += 0.5
        steps.mark('a')
        clock.now += 0.2
        steps.mark('b')
        self.assertEqual([round(s, 3) for _, s in steps.steps], [0.5, 0.2])

    def test_nothing_slow_adds_nothing(self):
        clock = FakeClock()
        steps = StartupSteps(clock=clock)
        clock.now += 0.01
        steps.mark('a')
        self.assertEqual(steps.detail(), '')


if __name__ == '__main__':
    unittest.main()
