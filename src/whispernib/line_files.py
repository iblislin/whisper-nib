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

Windows has another rule instead: a file that is open cannot be replaced. The program reads these files on
workers (#373), so who replaces one waits for its readers, and a new reader waits for it:

    with reading():                 # round the whole time that the file is open
        ...
    with replacing() as free:       # free: False when somebody still reads after READER_WAIT_S
        os.replace(new, path)

Both can be nested and used in each other on one thread, and where `LOCKS` is true they wait for nothing.
Who is about to do several things that belong together, such as a deletion, does not begin when it is not free.
"""
import contextlib
import os
import threading

try:
    import fcntl
except ImportError:         # Windows
    fcntl = None

LOCKS = fcntl is not None
ATTEMPTS = 5
# A window can wait here. A list that takes longer to read is on a drive that hangs.
READER_WAIT_S = 2.0

_gate = threading.Condition()
_readers, _replacers = [], []       # the threads, once for each `with`


def _others(threads):
    return any(thread is not threading.current_thread() for thread in threads)


@contextlib.contextmanager
def _in(mine, theirs):
    """Wait until no other thread is in `theirs`, then be in `mine`. Whether none was at the end of the wait."""
    me = threading.current_thread()
    with _gate:
        # who is in one of them already has waited, and the others may be waiting for this thread
        free = LOCKS or me in mine or me in theirs or not _others(theirs)
        if mine is _replacers:      # before the wait: no new reader comes meanwhile
            mine.append(me)
        if not free:
            free = _gate.wait_for(lambda: not _others(theirs), READER_WAIT_S)
        if mine is _readers:
            mine.append(me)
    try:
        yield free
    finally:
        with _gate:
            mine.remove(me)
            _gate.notify_all()


def reading():
    return _in(_readers, _replacers)


def replacing():
    return _in(_replacers, _readers)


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
