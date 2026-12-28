# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
For a test that starts a program of its own and looks for LINES in what it printed (#524).

print() writes its text and the end of the line in two steps. With PYTHONUNBUFFERED each of them goes out
at once, and another thread can print between them: "decode_failedSIGTERM: ending" and an empty line. The
test then misses a line that was there, in about 4 % of the runs of tests/test_ended_from_outside.py.

    subprocess.run([sys.executable, '-c', whole_lines.SOURCE + PROGRAM, ...])

From then on each print() of the program is one write. No lock: a signal's handler prints too, on the
thread that may be in the middle of a print().
"""
SOURCE = '''
import builtins, sys
def _whole(*words, sep=' ', end='\\n', file=None, flush=False):
    out = sys.stdout if file is None else file
    if out is None:         # a windowed program: print() says nothing there either
        return
    out.write((' ' if sep is None else sep).join(map(str, words)) + ('\\n' if end is None else end))
    if flush:
        out.flush()
builtins.print = _whole
'''
