# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#117 (after #116): a worker thread hands its result to the GUI thread through a `WorkerRelay`
it keeps alive, never with a signal of the widget / QObject the GUI thread may be deleting. The
sites are the label statistics (ui/label_stats.py) and the resource sampler (ui/status_page.py);
the heatmap's own tests are in test_activity_heatmap.py (`Refresh`). The crash itself is
reproduced by tests/fixtures/worker_emit_probe.py in a child process.

#131: nor may the worker hold a widget at all (`TheWorkerHoldsNoWidget`, for both widgets that
read on a worker; tests/fixtures/worker_last_ref_probe.py).

Run: QT_QPA_PLATFORM=offscreen /home/iblis/venv/whisper-nib-314/bin/python tests/test_worker_relay.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, Qt, Signal, Slot  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import label_stats as ls  # noqa: E402
from whisperwriter.ui import status_page as sp  # noqa: E402
from whisperwriter.ui.widgets.worker_relay import WorkerRelay  # noqa: E402

# Rounds of build / read / delete in the probe: a few seconds; at 1000 rounds every run crashed
# before the fix (10 of 10 for both sites, 2026-12-14, PySide6 6.12, Python 3.14).
PROBE_ITERATIONS = 1000


def pump(until, limit=300):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


def dispose(obj):
    obj.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class State(QObject):
    """What LabelStats needs of the shared CorrectionState."""
    labelChanged = Signal(str)
    historyChanged = Signal()


class Receiver(QObject):
    def __init__(self):
        super().__init__()
        self.got = []

    @Slot(object)
    def take(self, value):
        self.got.append((value, threading.current_thread()))


class Relay(unittest.TestCase):
    def test_a_result_emitted_by_a_thread_arrives_on_the_gui_thread(self):
        relay, receiver = WorkerRelay(), Receiver()
        relay.ready.connect(receiver.take)
        worker = threading.Thread(target=lambda: relay.ready.emit('x'))
        worker.start()
        worker.join()
        self.assertTrue(pump(lambda: receiver.got))
        self.assertEqual(receiver.got, [('x', threading.main_thread())])

    def test_it_has_no_parent_so_its_owner_cannot_delete_it(self):
        self.assertIsNone(WorkerRelay().parent())

    def test_a_delivery_to_a_receiver_that_is_gone_is_dropped(self):
        relay, receiver = WorkerRelay(), Receiver()
        relay.ready.connect(receiver.take)
        worker = threading.Thread(target=lambda: relay.ready.emit('x'))
        worker.start()
        worker.join()                       # queued, not yet delivered
        dispose(receiver)
        for _ in range(5):
            APP.processEvents()


class SiteCase(unittest.TestCase):
    """A site's `_work` is wrapped so that an exception the pool would swallow shows."""

    def watch_work(self, cls):
        self.errors, self.finished = [], threading.Event()
        original = cls._work
        static = isinstance(vars(cls)['_work'], staticmethod)      # a widget's (#131)

        def wrapped(*args):
            try:
                original(*args)
            except BaseException as error:
                self.errors.append(error)
            finally:
                self.finished.set()
        patcher = mock.patch.object(cls, '_work', staticmethod(wrapped) if static else wrapped)
        patcher.start()
        self.addCleanup(patcher.stop)


class LabelStatsSite(SiteCase):
    def make(self, read):
        stats = ls.LabelStats(State(), read=read, debounce_ms=0)
        self.addCleanup(lambda: stats._executor.shutdown(wait=True))
        return stats

    def test_the_worker_never_emits_a_signal_of_the_widget(self):
        emitted_by = []
        self.watch_work(ls.LabelStats)
        stats = self.make(lambda: {})
        stats._relay.ready.connect(
            lambda result: emitted_by.append(threading.current_thread()), Qt.DirectConnection)
        stats._changed()
        self.assertTrue(pump(self.finished.is_set))
        self.assertEqual(self.errors, [])
        self.assertEqual(len(emitted_by), 1)
        self.assertNotEqual(emitted_by[0], threading.main_thread(), 'sent from the worker')
        self.assertIsNone(stats._relay.parent(), 'not deleted with the widget')
        self.assertFalse(hasattr(ls.LabelStats, 'loaded'), 'no signal of the widget is left')
        dispose(stats)

    def test_a_read_that_ends_after_the_widget_is_gone_is_dropped(self):
        release, started = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(5)
            return {}
        self.watch_work(ls.LabelStats)
        stats = self.make(slow)
        stats._changed()
        self.assertTrue(pump(started.is_set))
        dispose(stats)
        release.set()
        self.assertTrue(self.finished.wait(5), 'the worker finished the read')
        for _ in range(5):
            APP.processEvents()                 # no delivery to the deleted widget
        self.assertEqual(self.errors, [])


class ResourceSamplerSite(SiteCase):
    class Meter:
        def __init__(self, started=None, release=None):
            self.started, self.release = started, release

        def sample(self):
            if self.started is not None:
                self.started.set()
                self.release.wait(5)
            return 'a snapshot'

        def close(self):
            pass

    def make(self, meter):
        sampler = sp.ResourceSampler(meter_factory=lambda: meter)
        self.addCleanup(lambda: sampler._executor.shutdown(wait=True))
        return sampler

    def test_the_worker_never_emits_the_samplers_own_signal(self):
        emitted_by = []
        self.watch_work(sp.ResourceSampler)
        sampler = self.make(self.Meter())
        sampler._relay.ready.connect(
            lambda snapshot: emitted_by.append(threading.current_thread()), Qt.DirectConnection)
        got = []
        sampler.sampled.connect(got.append)
        sampler.request()
        self.assertTrue(pump(lambda: got), 'delivered as `sampled`')
        self.assertEqual(self.errors, [])
        self.assertEqual(got, ['a snapshot'])
        self.assertEqual(len(emitted_by), 1)
        self.assertNotEqual(emitted_by[0], threading.main_thread(), 'sent from the worker')
        self.assertIsNone(sampler._relay.parent(), 'not deleted with the sampler')
        dispose(sampler)

    def test_a_sample_that_ends_after_the_sampler_is_gone_is_dropped(self):
        started, release = threading.Event(), threading.Event()
        self.watch_work(sp.ResourceSampler)
        sampler = self.make(self.Meter(started, release))
        sampler.request()
        self.assertTrue(started.wait(5))
        dispose(sampler)
        release.set()
        self.assertTrue(self.finished.wait(5), 'the worker finished the sample')
        for _ in range(5):
            APP.processEvents()                 # no delivery to the deleted sampler
        self.assertEqual(self.errors, [])


class TheWorkerHoldsNoWidget(unittest.TestCase):
    """#131, cores 1523562 and 417635: SIGSEGV under QApplication::setStyle in test_ratio_bar's
    clean-up. The worker held the widget through the bound method it was given, so a widget the
    GUI thread had dropped lived until the read ended, and shiboken destroyed it from a pending
    call, in the middle of setStyle's walk over a copied widget list. A worker that holds no
    widget cannot decide when one dies: it is destroyed where the GUI thread drops it."""

    def run_probe(self, site):
        # Measured 2026-12-15 (PySide6 6.12.1, Python 3.14): before the fix (arm `bound`) every
        # run died, 30 of 30 per site; arm `app` and the control `bound_kept` 0 of 90 each. The
        # real test, 50 times in one process: 4 of 12 processes died before, 0 of 60 after.
        probe = os.path.join(REPO, 'tests', 'fixtures', 'worker_last_ref_probe.py')
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', probe, REPO, site, 'app'],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn('survived, 10 of 10 destroyed before the style change', done.stdout)

    def test_label_stats_dropped_during_a_read_are_destroyed_at_once(self):
        self.run_probe('label_stats')

    def test_a_heatmap_dropped_during_a_read_is_destroyed_at_once(self):
        self.run_probe('heatmap')


class Crash(unittest.TestCase):
    """#117 (after #116, core 2602666): SIGSEGV in QMetaObject::metacall on the worker thread.
    A child process deletes the object while its result is delivered, many times on one CPU (see
    tests/fixtures/worker_emit_probe.py). Before the fix 10 of 10 such runs of 1000 rounds
    crashed, for each site (2026-12-14, PySide6 6.12, Python 3.14); after it 0 of 10."""

    def run_probe(self, site):
        probe = os.path.join(REPO, 'tests', 'fixtures', 'worker_emit_probe.py')
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', probe, REPO, site,
                               str(PROBE_ITERATIONS)],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn(f'survived {PROBE_ITERATIONS}', done.stdout)

    def test_deleting_the_label_stats_while_a_read_is_delivered_never_crashes(self):
        self.run_probe('label_stats')

    def test_deleting_the_sampler_while_a_sample_is_delivered_never_crashes(self):
        self.run_probe('resource_sampler')

    def test_deleting_the_skill_buttons_while_a_read_is_delivered_never_crashes(self):
        self.run_probe('skill_buttons')         # #128: the installed skill is read on a thread


if __name__ == '__main__':
    unittest.main()
