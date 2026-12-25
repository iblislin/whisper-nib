# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one way to add lines to a file that is written line by line (#354): index.tsv, sessions.tsv,
the corrections, the exclusions, decode.jsonl, prompts.jsonl and the evaluation set.

A program that is killed, or a full disk, can leave the last line torn. The next line would be glued
to it, and every reader skips what it cannot parse: the next label was lost with the torn one.

Standard library only. The caller holds the lock of its file inside this process. Between processes
`hold` does it (#358): bin/whisper-review appends a label while the program rewrites the same file for
a deletion. Not on Windows, where the program is alone with its files.
"""
import os

try:
    import fcntl
except ImportError:         # Windows
    fcntl = None

LOCKS = fcntl is not None
ATTEMPTS = 5


def hold(f, path):
    """Wait until no other process writes the open file `f` of `path`, and keep them waiting until `f`
    is closed. False when `path` is another file by now: the writer before us has replaced it."""
    if not LOCKS:
        return True
    try:
        fcntl.flock(f, fcntl.LOCK_EX)
    except OSError:         # a file system without locks
        return True
    try:
        return os.path.samestat(os.fstat(f.fileno()), os.stat(path))
    except FileNotFoundError:
        return False


def append(path, text, fsync=False):
    """Append `text`, whole lines that end in '\\n', on a line of its own whatever the file ends
    with. All of it in one write, and nothing when UTF-8 cannot hold it. Raises OSError."""
    data = text.encode('utf-8')
    for attempt in range(1, ATTEMPTS + 1):
        with open(path, 'ab+') as f:
            # the last time in any case: a file system can number a file anew at every look
            if not hold(f, path) and attempt < ATTEMPTS:
                continue
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b'\n':
                    data = b'\n' + data
            f.write(data)
            if fsync:
                f.flush()
                os.fsync(f.fileno())
            return
