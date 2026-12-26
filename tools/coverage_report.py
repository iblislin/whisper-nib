#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which lines of the program no test runs (#378): joins what the tests recorded and writes the report.

    python tools/run_tests_parallel.py --coverage /tmp/cov/here        # record (all tests), and join
    python tools/coverage_report.py report /tmp/cov --out /tmp/cov-report

`run_tests_parallel.py --coverage DIR` gives each shard DIR/shard-NN and calls `join DIR` at its end: the
files of all processes become DIR/coverage.data, and DIR/processes.json says how many Python programs
started with the recording on and how many of them ended without writing (killed by a signal: their lines
are missing in the report). A shard that recorded nothing fails.

`report ROOT` joins every ROOT/<job>/coverage.data (of `<job>-attempt-<n>` the newest) and writes summary.md, coverage.json and html/ into
--out. It fails when a job is missing (--expect-jobs), when a job has no line of src/ or server/, and when
the control is wrong: tests/fixtures/coverage_control/control.py has lines that are known to be run and one
that is known not to be. --partial skips the control, for a run of a few modules.

A line that ran is not a line that was checked. There is no minimum on purpose, and nothing is sent anywhere.
"""
import argparse
import ast
import json
import os
import re
import shutil
import sqlite3
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))

from run_tests_parallel import newest_attempts  # noqa: E402
CONFIG = os.path.join(REPO, 'pyproject.toml')
CONTROL = os.path.join(REPO, 'tests', 'fixtures', 'coverage_control', 'control.py')
NEVER = 'never'         # the one function of the control that nobody calls
DATA, PROCESSES = 'coverage.data', 'processes.json'
FAILED = 'failed.json'              # written by run_tests_parallel.py: the ids of its red tests
PROCESS_LOG = 'processes.txt'      # written by coverage itself (COVERAGE_DEBUG=process)
MEASURED = ('src', 'server')


def new_coverage(data_file):
    import coverage
    os.environ['WN_COVERAGE_ROOT'] = REPO       # read by [tool.coverage] of pyproject.toml
    os.chdir(REPO)                              # its [tool.coverage.paths] are relative
    return coverage.Coverage(data_file=data_file, config_file=CONFIG)


def lines_run(path):
    """{file: number of lines that ran} of one data file."""
    from coverage import CoverageData
    data = CoverageData(basename=path)
    data.read()
    found = {name: len(data.lines(name) or ()) for name in data.measured_files()}
    data.close()
    return {name: count for name, count in found.items() if count}


def is_whole(path):
    """Whether a data file can be read to its end."""
    from coverage.exceptions import CoverageException
    if not os.path.getsize(path):       # (to coverage an empty file is a new one)
        return False
    try:
        lines_run(path)
    except (CoverageException, sqlite3.Error):
        return False
    return True


def started_processes(text):
    """[(pid, its command)] from coverage's log, in the order they started; a forked one is `fork of PID`."""
    found = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        new = re.match(r'New process: pid=(\d+),', line)
        if new:
            command = lines[index + 1] if index + 1 < len(lines) else ''
            found.append((int(new[1]), command.removeprefix('New process: cmd: ')))
            continue
        fork = re.match(r'New process: forked (\d+) -> (\d+)', line)
        if fork:
            found.append((int(fork[2]), f'fork of {fork[1]}'))
    return found


def read_shard(folder):
    """What one shard left: {'started', 'lost': [command, ...], 'problem': None or a text}."""
    try:
        with open(os.path.join(folder, PROCESS_LOG), encoding='utf-8', errors='replace') as handle:
            started = started_processes(handle.read())
    except OSError:
        started = []
    files = {}
    for name in os.listdir(folder):
        pid, path = re.search(r'\.pid(\d+)\.', name), os.path.join(folder, name)
        if pid and is_whole(path):
            files.setdefault(int(pid[1]), []).append(path)
        elif pid:               # killed while it wrote: lost like the ones that wrote nothing
            os.remove(path)
    lost, left = [], {pid: len(paths) for pid, paths in files.items()}
    for pid, command in started:        # a number is used again after some ten thousand processes
        if left.get(pid):
            left[pid] -= 1
        else:
            lost.append(command)
    problem = None
    if not started:
        problem = 'no process started with the recording on'
    elif not any(lines_run(path) for path in files.get(started[0][0], ())):     # the shard itself is the first
        problem = 'the shard itself recorded no line'
    return {'started': len(started), 'lost': lost, 'problem': problem}


def join(folder, expected=None):
    """Join the shards of one run in `folder`. Returns (text, ok)."""
    names = sorted(n for n in os.listdir(folder) if re.fullmatch(r'shard-\d+', n))
    shards = {name: read_shard(os.path.join(folder, name)) for name in names}
    text, ok = [], True
    for name, shard in shards.items():
        if shard['problem']:
            ok = False
            text.append(f"COVERAGE: {name}: {shard['problem']}")
    if not names or (expected is not None and len(names) != expected):
        ok = False
        text.append(f'COVERAGE: {len(names)} shards left data, expected {expected or "at least one"}')
    paths = [os.path.join(folder, name, item) for name in names for item in sorted(os.listdir(os.path.join(folder, name)))
             if re.search(r'\.pid\d+\.', item)]
    if paths:
        cov = new_coverage(os.path.join(folder, DATA))
        cov.combine(data_paths=paths, strict=True)
        cov.save()
    lost = {}
    for shard in shards.values():
        for command in shard['lost']:
            lost[command] = lost.get(command, 0) + 1
    started = sum(s['started'] for s in shards.values())
    with open(os.path.join(folder, PROCESSES), 'w', encoding='utf-8') as handle:
        json.dump({'shards': len(names), 'started': started, 'lost': sum(lost.values())}, handle)
    text.append(f'coverage: {len(names)} shards, {started} Python programs, {sum(lost.values())} of them ended '
                f'without writing what they ran')
    for command, count in sorted(lost.items(), key=lambda kv: (-kv[1], kv[0]))[:20]:
        text.append(f'  {count:4d}  {command[:150]}')
    for name in names:
        shutil.rmtree(os.path.join(folder, name))
    return '\n'.join(text), ok


def control_lines(path=CONTROL):
    """{function: the line of its return}."""
    with open(path, encoding='utf-8') as handle:
        tree = ast.parse(handle.read())
    return {f.name: f.body[-1].lineno for f in tree.body if isinstance(f, ast.FunctionDef)}


def check_control(data):
    """The functions of the control that the data shows wrongly, as texts."""
    ran = set()
    for name in data.measured_files():
        if name.replace(os.sep, '/').endswith('tests/fixtures/coverage_control/control.py'):
            ran |= set(data.lines(name) or ())
    wrong = []
    for function, line in control_lines().items():
        if function == NEVER and line in ran:
            wrong.append(f'{function} (line {line}) is shown as run, and nothing calls it')
        elif function != NEVER and line not in ran:
            wrong.append(f'{function} (line {line}) is shown as not run, and a test runs it')
    return wrong


def in_program(name):
    """Whether a measured file is one of the program's or the server's."""
    relative = os.path.relpath(name, REPO) if os.path.isabs(name) and name.startswith(REPO + os.sep) else name
    parts = relative.replace(os.sep, '/').split('/')
    return any(part in MEASURED for part in parts[:-1])


def report(root, out, expect_jobs=None, partial=False):
    """Join the jobs under `root` and write the report. Returns (text, ok)."""
    root, out = os.path.abspath(root), os.path.abspath(out)
    newest, earlier = newest_attempts(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    jobs = sorted(newest.values())
    text, ok = [], True

    def wrong(line):
        nonlocal ok
        ok = False
        text.append('COVERAGE: ' + line)

    paths, failed, started, lost = [], [], 0, 0
    for job in jobs:
        path = os.path.join(root, job, DATA)
        if not os.path.isfile(path):
            wrong(f'{job} has no data')
            continue
        paths.append(path)
        if not any(in_program(name) for name in lines_run(path)):
            wrong(f'{job} recorded no line of {" or ".join(m + "/" for m in MEASURED)}')
        with open(os.path.join(root, job, PROCESSES), encoding='utf-8') as handle:
            counts = json.load(handle)
        started, lost = started + counts['started'], lost + counts['lost']
        try:
            with open(os.path.join(root, job, FAILED), encoding='utf-8') as handle:
                failed += json.load(handle)
        except OSError:
            wrong(f'{job} does not say which tests failed')
    red_first = set()
    for job in earlier:             # "Re-run failed jobs" (#422): only the newest attempt is in the report
        try:
            with open(os.path.join(root, job, FAILED), encoding='utf-8') as handle:
                red_first |= set(json.load(handle)) - set(failed)
        except (OSError, ValueError):
            pass                    # the attempt was cut off
    if expect_jobs is not None and len(jobs) != expect_jobs:
        wrong(f'{len(jobs)} jobs, expected {expect_jobs}')
    if not paths:
        wrong('nothing to report')
        return '\n'.join(text), False
    os.makedirs(out, exist_ok=True)
    cov = new_coverage(os.path.join(out, DATA))
    cov.combine(data_paths=paths, strict=True, keep=True)
    cov.save()
    if partial:
        text.append('the control was not checked (--partial)')
    else:
        faults = check_control(cov.get_data())
        for fault in faults:
            wrong('control: ' + fault)
        if not faults:
            text.append('control: every line known to be run is shown as run, the one known not to be is not')
    text.append(f'{len(jobs)} jobs, {started} Python programs; {lost} ended without writing what they ran')
    # A red test does not stop the report (the job that ran it is red), but it is named in it.
    text.append(f'{len(failed)} tests failed; what they did not reach is missing here' if failed else 'no test failed')
    text += [f'FAILED: {name}' for name in sorted(failed)]
    text += [f'RED IN AN EARLIER ATTEMPT: {name}' for name in sorted(red_first)]
    absent = sorted(os.path.relpath(name, REPO) for name in cov.get_data().measured_files() if not os.path.isfile(name))
    if absent:                      # its lines cannot be told: said, and left out
        text.append(f'{len(absent)} recorded files are not in this checkout: {", ".join(absent[:5])}')
        cov.set_option('report:ignore_errors', True)
    cov.json_report(outfile=os.path.join(out, 'coverage.json'))
    cov.html_report(directory=os.path.join(out, 'html'), title='WhisperNib: lines that no test runs')
    with open(os.path.join(out, 'summary.md'), 'w', encoding='utf-8') as handle:
        handle.write('### Lines that no test runs\n\n')
        handle.write(''.join(f'- {line}\n' for line in text))
        handle.write('- A line that ran is not a line that was checked. Code for Windows runs here with '
                     'stand-ins, or not at all.\n\n')
        cov.report(file=handle, output_format='markdown', show_missing=True, sort='cover')
    return '\n'.join(text), ok


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0].strip())
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('join', help='join the shards of one run (run_tests_parallel.py calls it)')
    one.add_argument('folder')
    one.add_argument('--shards', type=int, help='how many there must be')
    two = commands.add_parser('report', help='join the jobs and write the report')
    two.add_argument('root', help='a directory with one sub-directory for each job')
    two.add_argument('--out', required=True)
    two.add_argument('--expect-jobs', type=int)
    two.add_argument('--partial', action='store_true', help='not the whole suite: do not check the control')
    args = parser.parse_args(argv)
    if args.command == 'join':
        text, ok = join(os.path.abspath(args.folder), args.shards)
    else:
        text, ok = report(args.root, args.out, args.expect_jobs, args.partial)
    print(text, flush=True)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
