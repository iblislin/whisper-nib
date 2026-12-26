# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/isolated-x.sh: a run whose X servers no other run can reach. Its own control (--check) says whether
that is so on this computer; here also what it hands on.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_isolated_x
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, 'tools', 'isolated-x.sh')
CANNOT = 77


@unittest.skipUnless(sys.platform == 'linux', 'X11 is on Linux')
class IsolatedX(unittest.TestCase):
    def run_it(self, *args, **options):
        done = subprocess.run([TOOL, *args], capture_output=True, text=True, timeout=120, **options)
        if done.returncode == CANNOT:
            self.skipTest(done.stderr.strip())
        return done

    def test_its_own_control(self):
        done = self.run_it('--check')
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1:]), (0, ['apart']), done.stderr)
        self.assertIn('without a box: outside; from a box: unreachable', done.stdout)

    def test_the_command_has_its_folder_a_display_and_its_own_status(self):
        with tempfile.TemporaryDirectory() as folder:
            done = self.run_it('sh', '-c', 'echo "$DISPLAY" > written; exit 3', cwd=folder)
            self.assertEqual(done.returncode, 3, done.stderr)
            with open(os.path.join(folder, 'written'), encoding='utf-8') as f:
                self.assertRegex(f.read(), r'^:\d+$')

    def test_without_a_command_it_says_how(self):
        done = self.run_it()
        self.assertEqual(done.returncode, 2)
        self.assertIn('--check', done.stderr)


if __name__ == '__main__':
    unittest.main()
