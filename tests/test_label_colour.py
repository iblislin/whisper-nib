# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#349: the floating label has the colour of its state whenever it has settled.

The real label, driven through random states with a counted clock (fixtures/label_colour_drive.py): no
wrong colour, and each planted fault is found.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_colour
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import unittest

DRIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'label_colour_drive.py')
FAULTS = ('half_hover', 'half_morph', 'twice', 'old_picture', 'unnoticed_opacity')


class TheRealLabel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runs = {fault: subprocess.Popen(
                    [sys.executable, DRIVE, '--minutes', '6', '--fault', fault],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for fault in ('', *FAULTS)}
        cls.found = {}
        failed = []
        for fault, run in runs.items():
            try:
                out, err = run.communicate(timeout=250)
            except subprocess.TimeoutExpired:
                run.kill()
                out, err = run.communicate()
            if run.returncode:
                failed.append(f'{fault or "no fault"}: {run.returncode}\n{err[-2000:]}')
            else:
                cls.found[fault] = json.loads(out.splitlines()[-1])
        if failed:
            raise AssertionError('\n'.join(failed))

    def test_a_settled_label_has_the_colour_of_its_state(self):
        found = self.found['']
        self.assertGreater(found['looks'], 40)
        self.assertGreater(found['stalls'], 100)
        self.assertEqual(found['first'], [])

    def test_each_planted_fault_is_found(self):
        for fault in FAULTS:
            with self.subTest(fault=fault):
                # an unnoticed opacity: most changes of state paint the fill anew anyway, so only the
                # comparison of the whole picture is sure to see the part that was left
                kind = 'picture' if fault == 'unnoticed_opacity' else 'fill'
                self.assertIn(kind, self.found[fault]['kinds'])


if __name__ == '__main__':
    unittest.main()
