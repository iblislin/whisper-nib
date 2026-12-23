# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tests/wait_support.py: a machine that stalls does not use up the limit of a wait, and a wait whose
answer never comes still ends, with its own message.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_wait_support
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import signal
import subprocess
import time
import unittest
from unittest import mock

import wait_support

TESTS = os.path.dirname(os.path.abspath(__file__))
STOPPED_S = 3.5             # longer than the limit of 3 s in CHILD
# A worker that needs some turns of its own before the answer is there, as a process that got no CPU
# has it: the answer is NOT there at the first look after the stall.
CHILD = '''
import os, signal, sys, threading, time, unittest
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
from wait_support import assert_within
turns = []
def work():
    for turn in range(20):
        if turn == 5:
            os.kill(os.getpid(), signal.SIGSTOP)        # the whole process, inside the wait
        time.sleep(0.01)
        turns.append(1)
threading.Thread(target=work, daemon=True).start()
began = time.monotonic()
try:
    assert_within(unittest.TestCase(), lambda: len(turns) == 20, 'the answer', timeout_s=3.0)
except AssertionError as error:
    print(error)
else:
    print(f'came true after {time.monotonic() - began:.1f}')
'''


class FakeTime:
    """time.monotonic() that only a pump moves, `step_s` for each step."""

    def __init__(self, step_s):
        self.now, self.step_s = 50.0, step_s

    def monotonic(self):
        return self.now

    def pump(self, _ms):
        self.now += self.step_s


class AStalledMachine(unittest.TestCase):
    @unittest.skipIf(sys.platform == 'win32', 'SIGSTOP')
    def test_a_process_that_was_stopped_longer_than_the_limit(self):
        child = subprocess.Popen([sys.executable, '-c', CHILD, TESTS], stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        _pid, status = os.waitpid(child.pid, os.WUNTRACED)
        self.assertTrue(os.WIFSTOPPED(status))
        time.sleep(STOPPED_S)
        child.send_signal(signal.SIGCONT)
        said = child.stdout.readline()
        self.assertRegex(said, r'^came true after \d')
        self.assertGreater(float(said.split()[-1]), STOPPED_S, 'control: it was stopped inside the wait')

    def wait(self, step_s, answer_after, timeout_s=20.0):
        """(what wait_for returns, steps, real seconds) of a wait whose every step takes `step_s`."""
        fake, steps = FakeTime(step_s), []

        def pump(ms):
            steps.append(ms)
            fake.pump(ms)
        with mock.patch.object(wait_support, 'time', fake):
            came = wait_support.wait_for(lambda: len(steps) >= answer_after, timeout_s, pump=pump)
        return came, len(steps), fake.now - 50.0

    def test_one_step_counts_as_one_second_at_most(self):
        self.assertEqual(self.wait(0.5, 10 ** 9), (False, 40, 20.0))        # a normal step: all of it
        self.assertEqual(self.wait(4.0, 10 ** 9), (False, 20, 80.0))        # 4 s: 1 s
        self.assertEqual(self.wait(4.0, 19), (True, 19, 76.0))

    def test_the_hard_end_is_five_times_the_limit_and_below_the_runners(self):
        self.assertEqual(self.wait(10.0, 10 ** 9), (False, 10, 100.0))
        self.assertEqual(self.wait(10.0, 10 ** 9, timeout_s=3.0), (False, 2, 20.0))
        self.assertEqual(self.wait(10.0, 10 ** 9, timeout_s=60.0), (False, 24, 240.0))
        sys.path.insert(0, os.path.join(os.path.dirname(TESTS), 'tools'))
        self.addCleanup(sys.path.remove, sys.path[0])
        import run_tests_parallel
        self.assertLess(wait_support.HARD_END_MAX_S, run_tests_parallel.TEST_LIMIT_S)

    def test_one_step_above_the_hard_end_leaves_one_more_second(self):
        def wait(steps_s, answer_after):
            fake, steps = FakeTime(0), []

            def pump(_ms):
                fake.now += steps_s[len(steps)] if len(steps) < len(steps_s) else 0.25
                steps.append(1)
            with mock.patch.object(wait_support, 'time', fake):
                came = wait_support.wait_for(lambda: len(steps) >= answer_after, 20.0, pump=pump)
            return came, len(steps)
        self.assertEqual(wait([120.0], 4), (True, 4))               # the answer needs 3 more turns
        self.assertEqual(wait([120.0], 10 ** 9), (False, 5))        # nothing comes: 4 x 0.25 s more
        self.assertEqual(wait([120.0, 120.0], 10 ** 9), (False, 2))  # it stalls again: the end
        self.assertEqual(wait([60.0, 60.0], 10 ** 9), (False, 2))   # control: no single step above it

    def test_a_limit_above_the_cap_is_kept(self):
        self.assertEqual(self.wait(0.5, 10 ** 9, timeout_s=250.0), (False, 500, 250.0))

    def test_the_last_look_comes_after_the_end(self):
        self.assertEqual(self.wait(10.0, 10), (True, 10, 100.0))


class NothingComes(unittest.TestCase):
    def fail_text(self, **kwargs):
        with self.assertRaises(AssertionError) as caught:
            wait_support.assert_within(unittest.TestCase(), lambda: False, 'the answer', **kwargs)
        return str(caught.exception)

    def test_on_an_idle_machine_it_ends_at_the_limit(self):
        began = time.monotonic()
        text = self.fail_text(timeout_s=1.5, pump=wait_support.sleep_pump)
        took = time.monotonic() - began
        self.assertGreaterEqual(took, 1.5)
        self.assertRegex(text, r'^waited [12]\.\d s of the limit of 1\.5 s \(\d+\.\d s in real time, hard end '
                               r'7\.5 s\) for the answer; it did not happen$')
        self.assertAlmostEqual(float(text.split('(')[1].split()[0]), took, delta=0.2)

    def test_when_every_step_stalls_it_ends_at_the_hard_end(self):
        fake = FakeTime(7.0)
        with mock.patch.object(wait_support, 'time', fake):
            text = self.fail_text(pump=fake.pump)
        self.assertEqual(text, 'waited 15.0 s of the limit of 20 s (105.0 s in real time, hard end 100 s) '
                               'for the answer; it did not happen')


if __name__ == '__main__':
    unittest.main()
