# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_activity_heatmap.py (#116): build the heatmap, let its worker
thread read, and delete the widget while the read is being delivered, `iterations` times on one
CPU. Prints `survived <iterations>` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/heatmap_emit_probe.py <repo> <iterations>

The race (core 2602666, 2026-12-14: SIGSEGV in QMetaObject::metacall under
PySide::SignalManager::emitSignal on the thread `heatmap_0`; the sender's d_ptr was read from a
freed heap chunk). The worker delivered its read with `self.loaded.emit(days)`, a signal of the
widget itself. PySide checks the sender is alive, then releases the GIL and calls
QMetaObject::metacall on it. A GUI thread deleting the widget is blocked on the GIL in the
wrapper's destructor; it takes the GIL right then, and if the worker is preempted before its
first instruction in metacall, the whole destruction runs and the worker reads freed memory.
Checking for deletion first cannot close this: the check passes. The fix emits from an object
the worker itself keeps alive.

Why one CPU: the window is a preemption right after a GIL release, which a free CPU almost never
gives (measured 2026-12-14 with 300 iterations: 0/10 runs crashed on 16 CPUs, about half on
one). The process pins itself to the first CPU it may use.
"""
import os
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
iterations = int(sys.argv[2])
sys.path.insert(0, os.path.join(repo, 'src'))
os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})   # threads started later inherit it

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from whisperwriter.ui import activity_heatmap as ah  # noqa: E402

state = tempfile.mkdtemp(prefix='wwheatmap-probe')
ah.ui_state.app_paths.ui_state_path = lambda *a, **k: os.path.join(state, 'ui-state.json')

read = threading.Event()


def source():
    read.set()
    return {}       # an empty read is still delivered


for _ in range(iterations):
    read.clear()
    heatmap = ah.ActivityHeatmap()
    heatmap.set_source(source)
    heatmap.show()                  # showEvent -> refresh -> the worker reads
    read.wait(5)                    # the worker is now on its way to the delivery
    heatmap.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
print(f'survived {iterations}', flush=True)
