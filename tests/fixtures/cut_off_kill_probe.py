# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Dictates in many processes, each killed at another operation on a file (#296).

    python tests/fixtures/cut_off_kill_probe.py <folder for the results> <single|segment|empty|fails|late>

`late`: not a dictation, but the text that a failed one gets later (transcribe_waiting) is killed. For step 1, 2, ... a process of its own (a fork, so POSIX only) dictates once into `<results>/<step>`. Right
before its operation number <step> on a file it ends with os._exit, as a kill or a power cut does. The first
one that gets to its end stops the probe; its folder is `<results>/whole`. Prints the number of kills. The
engine waits until the sound is on the disk, so the operations always come in the same order.
"""
import builtins
import itertools
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

import numpy as np  # noqa: E402

from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter import unfinished  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

KILLED = 9


def dictate_until(folder, kind, step):
    os.environ['WHISPER_RECORDINGS_DIR'] = folder
    ConfigManager.get_config_value = classmethod(
        lambda cls, *keys: 5 if keys == ('misc', 'save_recordings') else None)
    ConfigManager.console_print = staticmethod(lambda *_args: None)
    tr.post_process_transcription = lambda text: text
    count = 0

    def engine(*_args, **_kwargs):
        tr.finish_recordings(60)
        if kind == 'fails':
            raise RuntimeError('no engine')
        return '' if kind == 'empty' else 'text'
    tr.transcribe_local = engine

    def guard(real):
        def call(path, *args, **kwargs):
            nonlocal count
            if str(path).startswith(folder):
                count += 1
                if count == step:
                    os._exit(KILLED)
            return real(path, *args, **kwargs)
        return call
    def dictate(session=None):
        try:
            tr.transcribe(np.arange(1600, dtype=np.int16), session=session)
        except RuntimeError:
            pass
        tr.finish_recordings(60)
    segment = tr.SessionSegment('20261225-101112-000', 3)
    late = kind == 'late'
    if late:                # one that failed, between two others; what is killed is the text that it gets now
        dictate(segment._replace(number=2))
        kind = 'fails'
        dictate(segment)
        kind = 'single'
        dictate()
    for module, name in ((builtins, 'open'), (os, 'open'), (os, 'replace'), (os, 'remove'), (os, 'unlink')):
        setattr(module, name, guard(getattr(module, name)))
    if late:
        [wav] = unfinished.signs(folder)
        assert tr.transcribe_waiting(wav, lambda: None, lambda: False, lambda: False) == 'text'
    else:
        dictate(segment if kind == 'segment' else None)
    os._exit(0)


def main(results, kind):
    for step in itertools.count(1):
        folder = os.path.join(results, str(step))
        os.makedirs(folder)
        pid = os.fork()
        if not pid:
            try:
                dictate_until(folder, kind, step)
            finally:
                os._exit(1)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        if code != KILLED:
            os.rename(folder, os.path.join(results, 'whole'))
            print(step - 1)
            return code


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
