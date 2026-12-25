# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Deletes a transcript in many processes, each killed at another operation on a file (#358).

    python tests/fixtures/transcript_deletion_kill_probe.py <folder> <id> <folder for the results>

<folder> has `transcripts` and `elsewhere` (a place of unsaved_copies). For step 1, 2, ... it is copied to
`<results>/<step>`, and a process of its own (a fork, so POSIX only) deletes the transcript there. Right
before its operation number <step> it ends with os._exit: no `except`, no `finally`, nothing flushed. The
first one that gets to its end stops the probe and is removed. Prints the number of kills. Synthetic folders
only (tests/test_transcript_deletion.py).
"""
import itertools
import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.transcripts import folders, unsaved_copies  # noqa: E402

KILLED = 9


def delete_until(folder, tid, step):
    count = 0

    def guard(real):
        def call(*args, **kwargs):
            nonlocal count
            count += 1
            if count == step:
                os._exit(KILLED)
            return real(*args, **kwargs)
        return call
    for name in ('open', 'utime', 'remove', 'unlink', 'rmdir'):
        setattr(os, name, guard(getattr(os, name)))
    folders.delete(os.path.join(folder, 'transcripts'), tid,
                   [unsaved_copies.Place(os.path.join(folder, 'elsewhere'), True)])
    os._exit(0)


def main(folder, tid, results):
    for step in itertools.count(1):
        copy = os.path.join(results, str(step))
        shutil.copytree(folder, copy)
        pid = os.fork()
        if not pid:
            delete_until(copy, tid, step)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        if code != KILLED:
            shutil.rmtree(copy)
            print(step - 1)
            return code


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
