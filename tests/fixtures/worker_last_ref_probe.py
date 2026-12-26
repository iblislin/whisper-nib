# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_worker_relay.py (#131): drop widgets whose worker thread is still
reading, then change the application's style with the reads ending part-way through the change.
Prints `survived, <n> of <m> destroyed before the style change` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/worker_last_ref_probe.py <repo> <site> <arm>

`site` is `label_stats` (ui/label_stats.py) or `heatmap` (ui/activity_heatmap.py). `arm`:
    app        the app's own code: the worker holds no widget
    bound      `_work` is a bound method again, as it was before #131: this one dies
    bound_kept the same, but the GUI thread keeps its references until the end (the control: a
               widget somebody holds cannot die under the walk)
The test runs `app` only, so the suite leaves no core dump behind; run the others by hand.

Why it crashed (cores 1523562 and 417635, 2026-12-14 and 2026-12-15, the same test and the same
line: the stylesheet put back right after a LabelStats was dropped; the dead receiver is a QLabel
in the first and a LabelStats icon label in the second, which had the collector off): `executor.submit(self._work, ...)` makes the
worker hold the widget. The GUI thread drops its own last reference while the read runs, so the
widget lives on until the worker is done. shiboken does not destroy a QWidget on a thread other
than the main one: it queues the destruction with Py_AddPendingCall, and the main thread runs it
the next time it executes Python code. QApplication::setStyle walks a COPY of Qt's widget list
and calls Python on the way (any event filter or override), so the destruction runs inside the
walk and the rest of the copy points at freed widgets.

Here the first event of the walk ends the reads and waits until the workers let go, so the
destruction is due inside that walk every time, not once in hundreds of runs.
"""
import gc
import os
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo, site, arm = sys.argv[1:4]
sys.path.insert(0, os.path.join(repo, 'src'))
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='wwlastref-probe')   # never a real profile

from PySide6.QtCore import QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from whisperwriter.ui.widgets.widget_lists import set_style  # noqa: E402

COUNT = 10
app = QApplication([])
app.style()                         # the old style setStyle unpolishes and replaces
release = threading.Event()         # ends every read
let_go = []                         # one per worker: set once it dropped its work item
destroyed = []


class State(QObject):
    """What LabelStats needs of the shared CorrectionState."""
    labelChanged = Signal(str)
    historyChanged = Signal()
    labelsWritten = Signal()


def reader(started):
    def read():
        started.set()
        release.wait(30)
        return {}
    return read


def build_label_stats(read):
    from whisperwriter.ui import label_stats
    return label_stats.LabelStats(State(), read=read, debounce_ms=0)


def build_heatmap(read):
    from whisperwriter.ui import activity_heatmap
    heatmap = activity_heatmap.ActivityHeatmap()
    heatmap.set_source(read)
    heatmap.show()                  # showEvent -> refresh -> the worker reads
    return heatmap


def bind(cls):
    work = cls._work
    cls._work = lambda self, *args: work(*args)


def start():
    """One widget whose worker is inside its read."""
    started = threading.Event()
    owner = {'label_stats': build_label_stats, 'heatmap': build_heatmap}[site](reader(started))
    while not started.wait(0.01):
        app.processEvents()         # the debounce timer fires from the event loop
    owner.destroyed.connect(lambda *_: destroyed.append(1))
    done = threading.Event()
    owner._executor.submit(done.set)    # runs after the worker dropped the read's work item
    let_go.append(done)
    return owner


class Talker(QWidget):
    """A widget whose events run Python code, as every app widget with an override does."""

    def event(self, e):
        if e.type() == QEvent.StyleChange and not release.is_set():
            release.set()
            for done in let_go:
                done.wait(30)
        return super().event(e)


if arm != 'app':
    if site == 'label_stats':
        from whisperwriter.ui.label_stats import LabelStats as Site
    else:
        from whisperwriter.ui.activity_heatmap import ActivityHeatmap as Site
    bind(Site)

gc.disable()                        # the collector plays no part in this one, in any arm
talkers = [Talker() for _ in range(40)]
owners = [start() for _ in range(COUNT)]
if arm != 'bound_kept':
    owners.clear()
before = len(destroyed)
set_style(app, 'Fusion')
assert release.is_set(), 'the walk reached no Talker'
print(f'survived, {before} of {COUNT} destroyed before the style change', flush=True)
