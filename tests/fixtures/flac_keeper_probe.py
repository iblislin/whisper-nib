# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_recording_files.py: delete a FlacKeeper while its worker reports, many
times on one CPU, as tests/fixtures/worker_emit_probe.py does for the other workers (#117). Prints
`survived <iterations>` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/flac_keeper_probe.py <repo> <iterations>
"""
import os
import sys
import threading
from types import SimpleNamespace

repo, iterations = sys.argv[1], int(sys.argv[2])
sys.path.insert(0, os.path.join(repo, 'src'))
os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal  # noqa: E402

from whisperwriter.transcripts import recording_files  # noqa: E402

app = QCoreApplication([])
converted = threading.Event()


class Store(QObject):
    listChanged = Signal()
    transcriptChanged = Signal(str)

    def head(self, _tid):
        return SimpleNamespace(audio='audio.wav', audio_removed=False, status='done', source_path='x',
                               duration_s=1.0)

    def set_audio(self, *_args):
        pass


recording_files.session_audio.to_flac = lambda *_args, **_kwargs: converted.set()
recording_files.priority.lower_current_thread = lambda: None
store = Store()
for _ in range(iterations):
    converted.clear()
    keeper = recording_files.FlacKeeper(store)
    keeper.keep('1')
    thread = keeper._current.thread
    converted.wait(5)               # the worker is now on its way to the delivery
    keeper.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    thread.join(5)
print(f'survived {iterations}', flush=True)
