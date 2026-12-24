# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Files that can hold what somebody said: only their owner may read them, also when the name was there before.

The mode given to open() counts for a NEW file only: an older file keeps its wider rights, and a symbolic link leads the
text somewhere else. Standard library only.
"""
import os
import stat
import tempfile


def write(path, text):
    """`text` into a new file (mode 600) that then takes the name `path`. A link of that name is replaced, not followed."""
    fd, new = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix='.private-')      # O_EXCL, mode 600
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(new, path)
    except BaseException:
        os.unlink(new)
        raise


def append(path):
    """`path` open for more text, a new file or the unfinished one of an earlier run. Mode 600 from here on; a link is refused."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.path.islink(path):
            raise OSError('not a plain file')
        if hasattr(os, 'fchmod'):
            os.fchmod(fd, 0o600)
        return os.fdopen(fd, 'a', encoding='utf-8')
    except BaseException:
        os.close(fd)
        raise
