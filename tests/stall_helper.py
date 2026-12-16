# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Run a command while its processes stall at random moments (#135): the way to find a test that
looks at a result after a fixed time.

    QT_QPA_PLATFORM=offscreen python tests/stall_helper.py --seed 1 -- \
        python tools/run_tests_parallel.py --modules test_tooltip_popup

At random moments the helper sends SIGSTOP to the command and EVERY process below it, waits 150
to 400 ms and sends SIGCONT, so every process of the run (the shards, a subprocess a test
started, a worker thread) stops at once, as it does when a loaded machine descheduled it or a
laptop went to sleep. Monotonic time goes on while they are stopped, which is the whole point: a
`QTest.qWait(150)` that ends during a stall is followed by an assertion that the program had no
chance to satisfy. A test that waits for its result with a limit (tests/wait_support.py)
survives; one that waits a fixed time and then looks does not.

The descendants are found through /proc, not through a process group: tools/run_tests_parallel.py
starts every shard in a session of its own, so a `killpg` on the command's group stopped the
runner and never a shard (the first version of this helper did exactly that, and 979 stalls
changed nothing). The summary line says how many processes were stopped at most; a number of
1 for a run with shards means the helper reached nothing.

Prints one summary line on stderr and exits with the command's status. Linux only (/proc,
SIGSTOP); a developer tool, not run by the suite.
"""
import argparse
import os
import random
import signal
import subprocess
import sys
import time

STALL_MIN_S = 0.150
STALL_MAX_S = 0.400


def children_map():
    """{parent pid: [child pids]} of every process now."""
    tree = {}
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            with open(f'/proc/{name}/stat', encoding='utf-8', errors='replace') as handle:
                stat = handle.read()
        except OSError:
            continue
        # "pid (comm) state ppid ...": comm may hold spaces and parentheses, so cut after the last ")"
        fields = stat[stat.rindex(')') + 2:].split()
        tree.setdefault(int(fields[1]), []).append(int(name))
    return tree


def family(root):
    """`root` and every process below it."""
    tree, found, todo = children_map(), [], [root]
    while todo:
        pid = todo.pop()
        found.append(pid)
        todo.extend(tree.get(pid, []))
    return found


def signal_all(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--seed', type=int, default=None, help='seed of the random moments')
    parser.add_argument('--gap-min', type=float, default=0.05, help='shortest run between two stalls (s)')
    parser.add_argument('--gap-max', type=float, default=0.8, help='longest run between two stalls (s)')
    parser.add_argument('command', nargs=argparse.REMAINDER, help='-- COMMAND ...')
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        parser.error('no command')
    rng = random.Random(args.seed)
    proc = subprocess.Popen(command)
    stalls, most = 0, 0
    stopped = []
    try:
        while proc.poll() is None:
            end = time.monotonic() + rng.uniform(args.gap_min, args.gap_max)
            while proc.poll() is None and time.monotonic() < end:
                time.sleep(0.005)
            if proc.poll() is not None:
                break
            stopped = family(proc.pid)
            signal_all(stopped, signal.SIGSTOP)
            most = max(most, len(stopped))
            time.sleep(rng.uniform(STALL_MIN_S, STALL_MAX_S))
            signal_all(stopped, signal.SIGCONT)
            stopped = []
            stalls += 1
    except BaseException:
        signal_all(stopped, signal.SIGCONT)
        raise
    print(f'stall_helper: {stalls} stalls, up to {most} processes stopped at once, '
          f'exit status {proc.returncode}', file=sys.stderr)
    return proc.returncode


if __name__ == '__main__':
    sys.exit(main())
