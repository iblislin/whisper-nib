# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_transcript_source_clip.py (#118): build a `TranscriptSource`, start a
clip job, and delete the source the way `TranscriptsView._close_review` does (`close()`, then
`deleteLater()`, then the deferred delete and an event pass) while the job is still on its pool
thread, `iterations` times on one CPU. Prints `survived <iterations> delivered <n>` (n is how many answers reached a callback: none
once the source is closed) and
exits 0, or dies of a signal (SIGSEGV) or hangs.

    python -I tests/fixtures/clip_source_probe.py <repo> <mode> <iterations>

`mode` is `loader` (the decode is a Python `clip_loader`, so the window is only the emit) or
`ffmpeg` (the decode runs tests/fake_ffmpeg.py through `media.decode_clip`, as in the app).

It is the shape of #116 / #117 (worker_emit_probe.py): the job used to emit on a QObject the GUI
thread deletes. One CPU, because the window is a preemption right after a GIL release, which a
free CPU almost never gives. The process pins itself to the first CPU it may use.

In `loader` mode the pool thread is held in the decode (it has set `decoding`) while the GUI
thread closes and deletes the source, so the job's emit and the source's destruction race; the
destructor of the source's QThreadPool waits for the job (Qt deletes the children of a QObject in
the order they were created, and the pool is created before the relay).
"""
import os
import shutil
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
mode = sys.argv[2]
iterations = int(sys.argv[3])
sys.path.insert(0, os.path.join(repo, 'src'))
sys.path.insert(0, os.path.join(repo, 'tests'))
os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})   # threads started later inherit it

from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import transcript_job_support as support  # noqa: E402
from whisperwriter.transcripts.store import TranscriptCue, TranscriptStore  # noqa: E402
from whisperwriter.ui.transcript_source import TranscriptSource  # noqa: E402

app = QApplication([])
state = tempfile.mkdtemp(prefix='wwclip-probe')
os.environ['APPDATA'] = state       # nothing the store writes may land in a real profile
store = TranscriptStore(root=os.path.join(state, 'transcripts'))
media_path = os.path.join(state, 'talk.mp4')
with open(media_path, 'wb') as f:
    f.write(b'x' * 1000)
record = store.create(media_path, 10.0, 'model.bin', 'whisper.cpp')
store.append_cues(record.id, [TranscriptCue(1.0 + 3 * i, 2.5 + 3 * i, f'cue {i}')
                              for i in range(3)], 0.0)
fake = support.FakeFfmpegDir(state).make(pcm=support.tone_pcm(), duration_s=10.0)

decoding = threading.Event()
answers = []
parent = QObject()      # `TranscriptsView` is the parent of the source in the app


def loader(path, start_s, duration_s):
    decoding.set()
    return b'\0\0' * 1600


kwargs = {'clip_loader': loader} if mode == 'loader' else {'ffmpeg': fake}
for _ in range(iterations):
    decoding.clear()
    source = TranscriptSource(store, record.id, parent=parent, **kwargs)
    source.load_audio('1', lambda key, data, message: answers.append(key))
    if mode == 'loader':
        decoding.wait(5)        # the pool thread is in the decode, about to emit
    source.close()
    source.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()         # the source (and its pool, whose destructor waits) are gone
print(f'survived {iterations} delivered {len(answers)}', flush=True)
shutil.rmtree(state, ignore_errors=True)
