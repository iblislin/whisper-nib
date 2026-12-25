# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one way to add lines to a file that is written line by line (#354): index.tsv, sessions.tsv,
the corrections, the exclusions, decode.jsonl, prompts.jsonl and the evaluation set.

A program that is killed, or a full disk, can leave the last line torn. The next line would be glued
to it, and every reader skips what it cannot parse: the next label was lost with the torn one.

Standard library only. The caller holds the lock of its file.
"""
import os


def append(path, text, fsync=False):
    """Append `text`, whole lines that end in '\\n', on a line of its own whatever the file ends
    with. All of it in one write, and nothing when UTF-8 cannot hold it. Raises OSError."""
    data = text.encode('utf-8')
    with open(path, 'ab+') as f:
        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b'\n':
                data = b'\n' + data
        f.write(data)
        if fsync:
            f.flush()
            os.fsync(f.fileno())
