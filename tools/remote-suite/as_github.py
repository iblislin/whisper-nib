#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The jobs of .github/workflows/tests.yml on one machine: `tools/remote_suite.sh --as-github`.

    as_github.py --log-dir DIR              # every job, then the workflow's own check of the results
    as_github.py --log-dir DIR 4 timing     # these jobs only

Twice in two days a test was red on GitHub only (2026-12-27): one after another module of its process, one
with other fonts. The number of jobs, the processes of a job and the X server's arguments are read from the
workflow, and `run_tests_parallel.py --shard` makes the groups there and here, so the same modules share a
process in the same order. Each job gets as many processors as it has processes, as there. The fonts
are the image's (AS_GITHUB in the Dockerfile).
"""
import argparse
import os
import queue
import re
import subprocess
import sys
import threading

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'tests.yml')
RUNNER = os.path.join(REPO, 'tools', 'run_tests_parallel.py')
TIMING = 'timing'


def settings(text):
    """(jobs of the matrix, processes of one, arguments of Xvfb) from the workflow's text. An error when one is
    not there: a guess would run other groups than GitHub without a word."""
    found = []
    for what, pattern in (('SHARDS', r"^  SHARDS: '(\d+)'"),
                          ('--jobs of the shard job', r'--shard "\$\{\{ matrix\.shard \}\}/\$SHARDS" --jobs (\d+)'),
                          ('XVFB_ARGS', r"^  XVFB_ARGS: '([^']+)'")):
        match = re.search(pattern, text, re.MULTILINE)
        if match is None:
            raise ValueError(f'{what} not found in the workflow: tools/remote-suite/as_github.py has to follow it')
        found.append(match.group(1))
    return int(found[0]), int(found[1]), found[2]


def command(job, shards, processes, xvfb, log_dir):
    """What the workflow runs in `job` (a number, or `timing`). The X server gets a number of its own:
    `xvfb-run -a` looks for a free one, and two that look at once find the same."""
    number = 99 + (0 if job == TIMING else int(job))
    which = ['--shard', TIMING] if job == TIMING else ['--shard', f'{job}/{shards}', '--jobs', str(processes)]
    return ['xvfb-run', '-n', str(number), '-s', xvfb, sys.executable, RUNNER, *which,
            '--log-dir', os.path.join(log_dir, f'test-logs-{job}')]


def lanes(cores, size):
    """`cores` in blocks of `size`; what is left over is not used. Fewer than one block: all of them."""
    return [cores[i:i + size] for i in range(0, len(cores) - size + 1, size)] or [cores]


def run(job, cores, line):
    process = subprocess.Popen(['taskset', '-c', ','.join(map(str, cores)), *line], cwd=REPO, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for text in process.stdout:
        print(f'[job {job}] {text}', end='', flush=True)
    return process.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n', maxsplit=1)[0])
    parser.add_argument('--log-dir', required=True)
    parser.add_argument('jobs', nargs='*', metavar='JOB', help='a number of the matrix, or `timing` (default: all)')
    args = parser.parse_args(argv)
    with open(WORKFLOW, encoding='utf-8') as handle:
        shards, processes, xvfb = settings(handle.read())
    every = [str(i) for i in range(1, shards + 1)] + [TIMING]
    unknown = [job for job in args.jobs if job not in every]
    if unknown:
        parser.error(f'no such job: {" ".join(unknown)} (there are {" ".join(every)})')
    wanted = [job for job in every if not args.jobs or job in args.jobs]
    blocks = lanes(sorted(os.sched_getaffinity(0)), processes)
    print(f'as GitHub: jobs {" ".join(wanted)}; {shards} in the matrix, {processes} processes each, '
          f'{len(blocks)} at a time', flush=True)
    codes, waiting = {}, queue.SimpleQueue()

    def work(cores):
        while True:
            try:
                job = waiting.get_nowait()
            except queue.Empty:
                return
            codes[job] = run(job, cores, command(job, shards, processes, xvfb, args.log_dir))

    for job in wanted:
        if job != TIMING:
            waiting.put(job)
    threads = [threading.Thread(target=work, args=(cores,)) for cores in blocks]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if TIMING in wanted:                # it measures time: alone, as on a machine of its own
        codes[TIMING] = run(TIMING, blocks[0], command(TIMING, shards, processes, xvfb, args.log_dir))
    red = [job for job in wanted if codes.get(job) != 0]
    good = not red
    if wanted == every:
        good = subprocess.run([sys.executable, RUNNER, '--verify', args.log_dir, '--expect-artifacts',
                               str(shards + 1)], cwd=REPO, check=False).returncode == 0 and good
    print(f'jobs that failed: {" ".join(red) or "none"}', flush=True)
    print('OK' if good else 'FAILED', flush=True)
    return 0 if good else 1


if __name__ == '__main__':
    sys.exit(main())
