# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The files for tests/test_prepared_touches_nothing.py (#409), made in a process of its own:

    python prepared_files_probe.py <repo> <folder>

`<folder>/words` gets corrections and a word file, `<folder>/transcripts` a recording that is still running and
one that is over. Prints their two ids as JSON, and is then killed in the middle of the first recording.

Why not in the test: a recording that is over is synced on a thread that nobody waits for (SessionWriter.close),
and that thread opens the sound for writing. Made in the test, it closed the file now and then after the test had
begun to watch it. When a process has ended, everything that it had open is closed.
"""
import json
import os
import signal
import sys


def make(folder):
    from whisperwriter import personal_dictionary
    from whisperwriter.transcripts import session_audio, store as tstore
    words = os.path.join(folder, 'words')
    os.makedirs(words)
    with open(os.path.join(words, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
        for n in range(6):
            f.write(json.dumps({'wav': f'{n}.wav', 'action': 'edit', 'draft': '用cloud寫',
                                'corrected': '用Claude寫', 'ts': '2026-12-01T12:00:00+00:00'}) + '\n')
        f.write('{"torn')
    dictionary = personal_dictionary.PersonalDictionary(
        os.path.join(words, 'personal-dictionary.json'), lambda: words)
    for n in range(12):
        dictionary.add(f'Word{n:02d}')
    dictionary.block('Blocked')

    store = tstore.TranscriptStore(os.path.join(folder, 'transcripts'))
    ids, writers = [], []
    for _ in range(2):
        ids.append(store.create_recording('Finch Player', 'm', 'whisper.cpp').id)
        writers.append(session_audio.SessionWriter(
            os.path.join(store.folder(ids[-1]), 'audio.wav'), 16000, 1, max_s=None))
        writers[-1].append(b'\x01\x00' * 16000)
    writers[1].close()
    store.set_audio(ids[1], 'audio.wav', 1.0)
    store.set_status(ids[1], tstore.DONE)
    print(json.dumps(ids), flush=True)
    os.kill(os.getpid(), signal.SIGKILL)        # the first one has no length in its header


if __name__ == '__main__':
    sys.path.insert(0, os.path.join(sys.argv[1], 'src'))
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication([])
    make(sys.argv[2])
