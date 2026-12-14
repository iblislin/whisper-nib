# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_worker_relay.py (#117): build an object that reads on a worker
thread, let the worker start its read, and delete the object while the read is being delivered,
`iterations` times on one CPU. Prints `survived <iterations>` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/worker_emit_probe.py <repo> <site> <iterations>

`site` is `label_stats` (ui/label_stats.py, LabelStats._work) or `resource_sampler`
(ui/status_page.py, ResourceSampler._work). It is the same race as #116 (heatmap_emit_probe.py,
core 2602666): the worker used to deliver its result with `self.<signal>.emit(...)`, a signal of
the object the GUI thread deletes. PySide checks the sender is alive, releases the GIL and calls
QMetaObject::metacall on it; a GUI thread deleting the object in that gap leaves the worker on
freed memory. The fix emits from a `WorkerRelay` the worker keeps alive.

One CPU, because the window is a preemption right after a GIL release, which a free CPU almost
never gives. The process pins itself to the first CPU it may use.
"""
import os
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
site = sys.argv[2]
iterations = int(sys.argv[3])
sys.path.insert(0, os.path.join(repo, 'src'))
os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})   # threads started later inherit it

from PySide6.QtCore import QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
read = threading.Event()


def build_label_stats():
    from whisperwriter.ui import label_stats

    class State(QObject):
        labelChanged = Signal(str)
        historyChanged = Signal()

    def source():
        read.set()
        return {}       # an empty read is still delivered

    stats = label_stats.LabelStats(State(), read=source, debounce_ms=0)
    for _ in range(50):         # the debounce timer fires from the event loop
        app.processEvents()
        if read.wait(0.01):
            break
    return stats, stats._executor


def build_resource_sampler():
    from whisperwriter.ui import status_page

    class Meter:
        def sample(self):
            read.set()
            return 'a snapshot'

        def close(self):
            pass

    sampler = status_page.ResourceSampler(meter_factory=Meter)
    sampler.request()
    read.wait(5)
    return sampler, sampler._executor


BUILD = {'label_stats': build_label_stats, 'resource_sampler': build_resource_sampler}[site]

state = tempfile.mkdtemp(prefix='wwemit-probe')
os.environ['APPDATA'] = state       # nothing the sites write may land in a real profile
for _ in range(iterations):
    read.clear()
    owner, executor = BUILD()
    read.wait(5)                    # the worker is now on its way to the delivery
    owner.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    executor.shutdown(wait=True)       # the worker is done before the next round
print(f'survived {iterations}', flush=True)
