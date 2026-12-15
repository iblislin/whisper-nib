# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_transcript_box.py (#131): delete the floating label, and let a worker
thread's garbage-collector pass free the Python side of its transcript box before Qt deletes the
box. Prints `survived` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/label_box_delete_probe.py <repo> <arm>

`arm`:
    app        the app's own code (RecIndicator's `_delete_later`)
    cpp_slot   `destroyed` connected straight to `box.deleteLater`, as before #131: this one dies
    cpp_kept   the same, but the box's wrapper is kept until the end (the control)
The test runs `app` only, so the suite leaves no core dump behind; run the others by hand.

Why it crashed (core 642844, 2026-12-15: in test_transcript_queue, right after
test_rec_indicator_progress had left its labels behind; the freed receiver carries the method cache
of a TranscriptBox that was never shown). The box has no parent, so its wrapper owns it. A
connection to `box.deleteLater` is made in C++ and leaves that ownership alone. A collector pass
frees the dead label and box on whichever thread it runs: on a worker, shiboken queues the box's
destructor for the main thread's next Python code, Qt's deferred deletion comes first, and the
queued destructor then runs on freed memory.
"""
import gc
import os
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo, arm = sys.argv[1:3]
sys.path.insert(0, os.path.join(repo, 'src'))
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='wwbox-probe')      # never a real profile

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter.ui import rec_indicator  # noqa: E402

FILLER = 300_000        # events Qt works through, without any Python code, before the box's deletion
app = QApplication([])
gc.disable()            # only the worker's own pass below
label = rec_indicator.RecIndicator(position_source=lambda: 'top', playful_source=lambda: False,
                                   transcript_font_source=lambda: 'label',
                                   transcript_typing_source=lambda: 0)
if arm != 'app':
    label.destroyed.disconnect()
    label.destroyed.connect(label.transcript_box().deleteLater)
kept = label.transcript_box() if arm == 'cpp_kept' else None
gone, collected = threading.Event(), threading.Event()


def collect():
    gone.wait(30)
    gc.collect()
    collected.set()


worker = threading.Thread(target=collect)
worker.start()
label.destroyed.connect(gone.set, Qt.DirectConnection)
sink = QObject()
label.deleteLater()
del label
for _ in range(FILLER):
    QCoreApplication.postEvent(sink, QEvent(QEvent.Type.User))
QTimer.singleShot(1500, app.quit)
app.exec()
worker.join()
assert collected.is_set() and gone.is_set(), 'the label was not deleted or nothing was collected'
app.processEvents()
print('survived', flush=True)
