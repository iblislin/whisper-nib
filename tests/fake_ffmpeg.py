# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A stand-in for ffmpeg, for tests/test_transcript_media.py (the unit tests that must run on a
machine without FFmpeg).

Run it through a one-line launcher that adds `--fake-control <json file>` (the same scheme as
tests/fake_whisper_server.py). The JSON object picks the behaviour:

    record          path: append {"argv": [...]} as one JSON line at start
    stderr          str: written to stderr first (a probe's "Duration: ..." lines, an error)
    write_bytes     int: write this many bytes of a fixed pattern (byte i is i % 251) to the
                    output, which is the last argument; "pipe:1" means stdout
    write_from      path: copy this file's bytes to the output (the last argument; "pipe:1" is
                    stdout), for tests that need real-looking audio (the job pipeline's)
    progress_us     list: one `out_time_us=<value>` block per entry on stdout, in the format
                    of `-progress pipe:1` (the entry may be a string such as "N/A")
    progress_delay_s  float: sleep this long before each progress block
    hang            bool: after everything else, sleep until killed
    ignore_term     bool: ignore SIGTERM (so only a kill stops a hung run)
    pid_file        path: the process id is written here at start (tests check it is gone)
    exit            int: exit status (default 0)

Synthetic only: it never decodes anything.
"""
import json
import os
import signal
import sys
import time


def pattern(n):
    return bytes(i % 251 for i in range(n))


def main():
    argv = sys.argv[1:]
    control = {}
    if '--fake-control' in argv:
        i = argv.index('--fake-control')
        with open(argv[i + 1], encoding='utf-8') as f:
            control = json.load(f)
        del argv[i:i + 2]

    if control.get('record'):
        with open(control['record'], 'a', encoding='utf-8') as f:
            f.write(json.dumps({'argv': argv}, ensure_ascii=False) + '\n')
    if control.get('pid_file'):
        with open(control['pid_file'], 'w', encoding='utf-8') as f:
            f.write(str(os.getpid()))
    if control.get('ignore_term'):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if control.get('stderr'):
        sys.stderr.write(control['stderr'])
        sys.stderr.flush()

    count = control.get('write_bytes')
    if count:
        if argv and argv[-1] == 'pipe:1':
            sys.stdout.buffer.write(pattern(count))
            sys.stdout.buffer.flush()
        elif argv:
            with open(argv[-1], 'wb') as f:
                f.write(pattern(count))

    source = control.get('write_from')
    if source:
        with open(source, 'rb') as f:
            data = f.read()
        if argv and argv[-1] == 'pipe:1':
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        elif argv:
            with open(argv[-1], 'wb') as f:
                f.write(data)

    values = control.get('progress_us', [])
    for value in values:
        time.sleep(control.get('progress_delay_s', 0))
        sys.stdout.write(f'out_time_us={value}\nprogress=continue\n')
        sys.stdout.flush()
    if values:
        sys.stdout.write('progress=end\n')
        sys.stdout.flush()

    while control.get('hang'):
        time.sleep(0.05)
    return control.get('exit', 0)


if __name__ == '__main__':
    sys.exit(main())
