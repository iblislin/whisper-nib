# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A line that a test looks for is not joined with one of another thread (whole_lines.py, #524).

The bad order is made to happen each time: whoever has written a piece without the end of its line lets
the other thread print a whole line before it goes on.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import unittest

import whole_lines  # noqa: E402

PROGRAM = '''
import sys, threading
real, first, other_done = sys.stdout, threading.Event(), threading.Event()

class Out:
    def write(self, text):
        real.write(text)
        real.flush()
        if threading.current_thread() is threading.main_thread() and not first.is_set():
            first.set()                 # the other thread's turn: in the middle of a line, or after it
            other_done.wait(60)
    def flush(self):
        real.flush()

def other():
    first.wait(60)
    print('a clip could not be read', 7, sep=': ')
    other_done.set()

sys.stdout = Out()
thread = threading.Thread(target=other)
thread.start()
print('SIGTERM: ending')
thread.join()
print('no end', end='')
print(' of a line', flush=True)
print('to the other stream', file=sys.stderr)
'''


class WholeLines(unittest.TestCase):
    def run_program(self, source):
        done = subprocess.run([sys.executable, '-c', source], capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, PYTHONUNBUFFERED='1'))
        self.assertEqual((done.returncode, done.stderr), (0, 'to the other stream\n'))
        return done.stdout.splitlines()

    def test_the_line_is_whole_when_another_thread_prints_in_between(self):
        self.assertEqual(self.run_program(whole_lines.SOURCE + PROGRAM),
                         ['SIGTERM: ending', 'a clip could not be read: 7', 'no end of a line'])

    def test_without_it_the_two_lines_are_joined(self):
        # the control: this program does make the bad order
        self.assertEqual(self.run_program(PROGRAM),
                         ['SIGTERM: endinga clip could not be read: 7', '', 'no end of a line'])


if __name__ == '__main__':
    unittest.main()
