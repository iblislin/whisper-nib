# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child processes of tests/test_recording_files.py (#216). POSIX only.

    python recording_kill_probe.py kill <repo> <base> <seed> <rounds>

For each round a fork records synthetic sound into the store `<base>/<round>/transcripts`, one short
recording after another, each with every step of a real one (write, close, set_audio, to_flac,
set_audio), until it is killed with SIGKILL at a random moment. `<base>/<round>/ack` holds the number of
the recording and of its frames that the writer had accepted. Prints one exit signal per round.

    python recording_kill_probe.py recover <repo> <base>

Runs recover() on every round's store, twice, each time with a new store: prints the answers as JSON.

The recording number i of round r is `source(r, i)`, and its name in the store is str(i).
"""
import itertools
import json
import mmap
import os
import random
import signal
import struct
import sys
import time

os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')      # no other thread at the fork

import numpy as np  # noqa: E402

RATE, CHANNELS = 48000, 2
FRAMES = 48000
ACK = struct.Struct('<qq')
CUE_FRAMES = 4800


def source(round_, number):
    rng = np.random.default_rng([round_, number])
    return rng.integers(-3000, 3000, (FRAMES, CHANNELS)).astype('<i2')


def record(folder, round_, seed):
    from PySide6.QtCore import QCoreApplication
    from whisperwriter.transcripts import session_audio, store

    app = QCoreApplication([])
    store.RECORDING_SAVE_INTERVAL_S = 0.01      # the kill must meet writes of the transcript too
    transcripts = store.TranscriptStore(os.path.join(folder, 'transcripts'))
    rng = random.Random(f'{seed} {round_}')
    with open(os.path.join(folder, 'ack'), 'r+b') as file:
        ack = mmap.mmap(file.fileno(), ACK.size)

    def acknowledge(number, frames):
        # Not pack_into: it clears the buffer first, and a kill in between leaves zeros.
        ack[:] = ACK.pack(number, frames)
    for number in itertools.count():
        pcm = source(round_, number)[:rng.randrange(CUE_FRAMES, FRAMES)].tobytes()
        tid = transcripts.create_recording(str(number), 'model', 'whisper.cpp').id
        wav = os.path.join(transcripts.folder(tid), 'audio.wav')
        writer = session_audio.SessionWriter(wav, RATE, CHANNELS, max_s=3600, sync_every_s=0.02,
                                             min_free_bytes=0)
        acknowledge(number, 0)
        transcripts.set_audio(tid, 'audio.wav', None)
        at = 0
        while at < len(pcm):
            size = rng.randrange(1, 300)        # also in the middle of a frame
            writer.append(pcm[at:at + size])
            acknowledge(number, writer.frames)
            at += size
            count = len(transcripts.load(tid).cues)
            if writer.frames >= (count + 1) * CUE_FRAMES:
                span = (count * CUE_FRAMES / RATE, (count + 1) * CUE_FRAMES / RATE)
                transcripts.append_cues(tid, [store.TranscriptCue(*span, f'line {count}')], span[1],
                                        sentence=span)
        writer.close()
        transcripts.set_audio(tid, 'audio.wav', writer.seconds)
        transcripts.set_status(tid, store.DONE)
        session_audio.to_flac(wav)
        transcripts.set_audio(tid, 'audio.flac', writer.seconds)
    return app


def kill(base, seed, rounds):
    # everything is imported once, here: a kill then costs a fork
    from PySide6 import QtCore  # noqa: F401
    from whisperwriter.transcripts import session_audio, store  # noqa: F401
    rng = random.Random(seed)
    signals = []
    for round_ in range(rounds):
        folder = os.path.join(base, str(round_))
        os.mkdir(folder)
        ack = os.path.join(folder, 'ack')
        with open(ack, 'wb') as file:
            file.write(ACK.pack(-1, 0))
        child = os.fork()
        if not child:
            try:
                record(folder, round_, seed)
            finally:                            # only a fault gets here
                sys.excepthook(*sys.exc_info())
                os._exit(3)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:      # the first recording has begun
            with open(ack, 'rb') as file:
                if ACK.unpack(file.read())[0] >= 0:
                    break
            time.sleep(0.001)
        time.sleep(rng.uniform(0, 0.25))
        os.kill(child, signal.SIGKILL)
        signals.append(-os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
    print(json.dumps(signals))


def recover(base):
    from PySide6.QtCore import QCoreApplication
    from whisperwriter.transcripts import recording_files, store
    app = QCoreApplication([])
    answers = {}
    for round_ in sorted(os.listdir(base), key=int):
        root = os.path.join(base, round_, 'transcripts')
        answers[round_] = [recording_files.recover(store.TranscriptStore(root)) for _ in range(2)]
    print('ANSWERS ' + json.dumps(answers))
    return app


if __name__ == '__main__':
    command, repo, base_ = sys.argv[1:4]
    sys.path.insert(0, os.path.join(repo, 'src'))
    if command == 'kill':
        kill(base_, int(sys.argv[4]), int(sys.argv[5]))
    else:
        recover(base_)
