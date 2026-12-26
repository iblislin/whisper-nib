# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Saves an edit of a transcript in many processes, each killed at another step of the write (#351).

    python tests/fixtures/transcript_kill_probe.py <new folder> free|held

For step 1, 2, ... a process of its own (a fork, so POSIX only) makes an edit and ends with os._exit
right before its operation number <step>: no `except`, no `finally`, nothing flushed. A write of text
is two operations: after half of it, and after all of it. With `held`, transcript.json cannot be replaced,
as on Windows while another program has it open, and an earlier edit lies beside it. Then a new store,
as the next start makes it, says what the first line is. Prints [[step, line], ...], one for each kill.
Synthetic folders only (tests/test_transcript_unsaved.py).
"""
import builtins
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sandboxed  # noqa: E402,F401

from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter.transcripts import store  # noqa: E402

KILLED = 9
REAL_OPEN, REAL_REPLACE = builtins.open, os.replace


def new_store(folder):
    return store.TranscriptStore(os.path.join(folder, 'transcripts'))


def hold():
    def replace(src, dst):
        if dst.endswith('transcript.json'):
            raise PermissionError(13, 'Access is denied', dst)
        return REAL_REPLACE(src, dst)
    os.replace = replace


class Killer:
    def __init__(self, step):
        self.left = step

    def tick(self):
        self.left -= 1
        if not self.left:
            os._exit(KILLED)

    def guard(self, real):
        def call(*args, **kwargs):
            self.tick()
            return real(*args, **kwargs)
        return call

    def open(self, path, mode='r', *args, **kwargs):
        self.tick()
        f = REAL_OPEN(path, mode, *args, **kwargs)
        if 'w' not in mode:
            return f
        killer = self

        class Slow:
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                f.close()

            def write(self, text):
                f.write(text[:len(text) // 2])
                f.flush()
                killer.tick()
                f.write(text[len(text) // 2:])
                f.flush()
                killer.tick()
        return Slow()


def main(folder, held):
    app = QApplication.instance() or QApplication([])       # noqa: F841 -- held
    kills = []
    for step in range(1, 100):
        here = os.path.join(folder, str(step))
        os.makedirs(here)
        source = os.path.join(here, 'a.wav')
        REAL_OPEN(source, 'w').close()
        made = new_store(here)
        tid = made.create(source, 1.0, 'm', 'b').id
        made.append_cues(tid, [store.TranscriptCue(i, i + 1, f'line {i}') for i in range(50)], 1.0)
        made.set_status(tid, store.DONE)
        pid = os.fork()
        if not pid:
            if held == 'held':
                hold()
                made.set_edit(tid, 0, 'EDITED')
            killer = Killer(step)
            for name in ('replace', 'remove', 'makedirs'):
                setattr(os, name, killer.guard(getattr(os, name)))
            builtins.open = killer.open
            made.set_edit(tid, 0, 'EDITED too')
            os._exit(0)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        text = new_store(here).load(tid).cues[0].text
        kills.append([step, text])
        if code != KILLED:
            break
    print(json.dumps(kills))
    return code


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
