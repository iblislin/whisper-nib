# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#251: at the settings window's narrowest, in Chinese and English and at 100, 125 and 150 %, both
model lists keep every button whole and the line under the table below it, in every row state and
after every change of state. What is measured is in fixtures/model_list_geometry_probe.py.

Needs fomantic-qt 0.15.0 (its #58: a table is laid out again when a cell changes its size).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \\
          tests.test_model_list_geometry
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(REPO, 'tests', 'fixtures', 'model_list_geometry_probe.py')
RUNS = [(language, scale) for language in ('zh_TW', 'en') for scale in ('1.0', '1.25', '1.5')]


class EveryState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runs = {(language, scale): subprocess.Popen(
            [sys.executable, PROBE, REPO, language], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, env=dict(os.environ, QT_SCALE_FACTOR=scale))
            for language, scale in RUNS}
        cls.results = {}
        try:
            for name, run in runs.items():
                out, err = run.communicate(timeout=280)
                lines = [line for line in out.splitlines() if line.startswith('{')]
                if run.returncode or not lines:
                    raise AssertionError(f'the probe failed at {name}:\n{out[-2000:]}\n{err[-4000:]}')
                cls.results[name] = json.loads(lines[-1])
        finally:
            for run in runs.values():
                if run.poll() is None:
                    run.kill()
                    run.communicate()

    def test_every_state_was_walked(self):
        for name, result in self.results.items():
            with self.subTest(run=name):
                self.assertEqual(set(result), {'whispercpp', 'ctranslate2'})
                for steps in result.values():
                    self.assertLessEqual({'downloading', 'waiting', 'checking', 'downloaded',
                                          'failed', 'deleted'}, set(steps))

    def test_no_control_is_cut_and_nothing_lies_over_anything(self):
        for name, result in self.results.items():
            with self.subTest(run=name):
                wrong = [f'{kind}, {step}: {fault}' for kind, steps in result.items()
                         for step, faults in steps.items() for fault in faults]
                self.assertEqual(wrong, [])


if __name__ == '__main__':
    unittest.main()
