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

#134: the same for every other worker of the program. tests/test_worker_scan.py reads src/ for
workers that do neither; here are their probes and what their owners' signals must keep doing.

Run: QT_QPA_PLATFORM=offscreen python tests/test_worker_relay.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import shutil
import subprocess
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, Qt, Signal, Slot  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import prompt_budget, result_thread, transcription_timing  # noqa: E402
from whispernib.ui import audio_export_job  # noqa: E402
from whispernib.ui import label_stats as ls  # noqa: E402
from whispernib.ui import preview_needs  # noqa: E402
from whispernib.ui import status_page as sp  # noqa: E402
from whispernib.ui import token_budget  # noqa: E402
from whispernib.ui.widgets import worker_relay  # noqa: E402
from whispernib.ui.widgets.worker_relay import WorkerRelay, reemit  # noqa: E402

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
    labelsWritten = Signal()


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


class Owner(QObject):
    """An object with signals of its own that only the GUI thread emits (#134)."""
    progress = Signal(int, int)
    finished = Signal(object)

    def __init__(self):
        super().__init__()
        self.got = []
        self.relay = WorkerRelay()
        self.relay.ready.connect(self.from_worker)
        here = Qt.DirectConnection          # runs on the thread that emits
        self.progress.connect(lambda *a: self.got.append((a, threading.current_thread())), here)
        self.finished.connect(lambda *a: self.got.append((a, threading.current_thread())), here)

    def from_worker(self, message):
        reemit(self, message)


class NamedSignals(unittest.TestCase):
    def test_the_owners_signals_come_in_order_and_from_the_gui_thread(self):
        owner = Owner()

        def work(relay):
            for done in range(50):
                relay.send('progress', done, 50)
            relay.send('finished', 'a path')
        worker = threading.Thread(target=work, args=(owner.relay,))
        worker.start()
        worker.join()
        self.assertEqual(owner.got, [], 'nothing is emitted on the worker')
        self.assertTrue(pump(lambda: len(owner.got) == 51))
        self.assertEqual([args for args, _ in owner.got],
                         [(done, 50) for done in range(50)] + [('a path',)])
        self.assertEqual({thread for _, thread in owner.got}, {threading.main_thread()})

    def test_a_worker_given_send_keeps_the_relay_alive(self):
        relay = WorkerRelay()
        gone = []
        relay.destroyed.connect(lambda *_: gone.append(1))
        send, emit = relay.send, relay.ready.emit
        del relay
        send('progress', 1, 2)
        self.assertEqual(gone, [])
        worker_relay._let_go()
        self.assertEqual(gone, [], 'the bound send holds it')
        del send
        self.assertEqual(gone, [], 'not freed by whoever lets go last (#151)')
        worker_relay._let_go()
        self.assertEqual(gone, [1], 'the control: the bound emit alone does not hold it')
        with self.assertRaises(RuntimeError):
            emit(None)


class AudioExportOrder(unittest.TestCase):
    """The job's signals as the 逐字稿 page gets them: every progress, then `finished`, all emitted
    on the GUI thread (#134)."""

    def run_job(self, work):
        job = audio_export_job.AudioExportJob(work, low_priority=False)
        got = []
        for name in ('progress', 'finished'):
            getattr(job, name).connect(
                lambda *a, name=name: got.append((name, a, threading.current_thread())),
                Qt.DirectConnection)
        job.start()
        self.assertTrue(pump(lambda: any(name == 'finished' for name, _a, _t in got)))
        self.assertEqual({thread for _n, _a, thread in got}, {threading.main_thread()})
        dispose(job)
        return [(name, args) for name, args, _thread in got]

    def test_progress_then_the_end(self):
        def work(on_progress, _cancelled):
            on_progress(0, 2)
            on_progress(2, 2)
            return ['a.wav']
        self.assertEqual(self.run_job(work), [
            ('progress', (0, 2)), ('progress', (2, 2)),
            ('finished', (audio_export_job.Outcome(audio_export_job.DONE, ['a.wav']),))])

    def test_a_failure_still_ends_it(self):
        error = OSError('no space left')

        def work(on_progress, _cancelled):
            on_progress(0, 2)
            raise error
        self.assertEqual(self.run_job(work), [
            ('progress', (0, 2)),
            ('finished', (audio_export_job.Outcome(audio_export_job.FAILED, [], error),))])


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
        # `sampled` can be delivered here before the worker has run its own direct slot
        self.assertTrue(pump(lambda: emitted_by), 'the direct slot ran')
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

    def dropped_during_work(self, build):
        """Whether what `build(work)` made is destroyed when the GUI thread drops it while
        `work()` is still running on its worker."""
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def work(*_args):
            started.set()
            release.wait(10)
            return []
        owner = build(work)
        self.assertTrue(started.wait(5))
        gone = []
        owner.destroyed.connect(lambda *_: gone.append(1))
        del owner
        gc.collect()                # the token budget and its window refer to each other
        self.assertFalse(release.is_set())
        return bool(gone)

    def test_a_sampler_dropped_during_a_sample_is_destroyed_at_once(self):      # #134
        def build(work):
            sampler = sp.ResourceSampler(
                meter_factory=lambda: mock.Mock(spec=['sample'], sample=work))
            sampler.request()
            return sampler
        self.assertTrue(self.dropped_during_work(build))

    def test_the_previews_message_dropped_while_it_looks_is_destroyed_at_once(self):   # #235
        class Window(QWidget):
            settings = {}

            @staticmethod
            def shown_value(_path):
                return None

        def build(work):
            window = Window()
            field = QWidget(window)
            QVBoxLayout(field)
            window.show()
            patcher = mock.patch.object(preview_needs.preview, 'need', work)
            patcher.start()
            self.addCleanup(patcher.stop)
            panel = preview_needs.PreviewNeeds(mock.Mock(window=window, field=field))
            panel.window_kept = window      # the panel alone is dropped with everything it holds
            panel.read()
            return panel
        self.assertTrue(self.dropped_during_work(build))

    def test_the_message_of_kept_copies_dropped_while_it_looks_is_destroyed_at_once(self):     # #369
        from whispernib.ui import kept_copies

        def build(work):
            patcher = mock.patch.object(kept_copies.unsaved_copies, 'kept', work)
            patcher.start()
            self.addCleanup(patcher.stop)
            message = kept_copies.KeptCopies([], lambda paths: None, lambda path: None)
            message.refresh()
            return message
        self.assertTrue(self.dropped_during_work(build))

    def test_the_history_dropped_while_it_is_read_is_destroyed_at_once(self):     # #373
        from whispernib.ui import correction_panel

        def build(work):
            patcher = mock.patch.multiple(correction_panel, _read_history=work, READ_WAIT_S=0)
            patcher.start()
            self.addCleanup(patcher.stop)
            state = correction_panel.CorrectionState()
            state.refresh()
            return state
        self.assertTrue(self.dropped_during_work(build))

    def test_the_download_of_a_missing_file_dropped_while_it_runs_is_destroyed_at_once(self):     # #534
        from whispernib.ui import candidate_files_message

        def build(work):
            patcher = mock.patch.object(candidate_files_message.candidate_files, 'fetch', work)
            patcher.start()
            self.addCleanup(patcher.stop)
            download = candidate_files_message.FilesDownload()
            download.start({'model'}, mock.Mock(faults=frozenset()))
            return download
        self.assertTrue(self.dropped_during_work(build))

    def test_the_message_about_missing_files_dies_while_the_download_goes_on(self):     # #534
        from whispernib.ui import candidate_files_message as cfm
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        engine = mock.Mock(faults=frozenset({'model'}))
        download = cfm.FilesDownload()
        self.addCleanup(download.deleteLater)
        with mock.patch.object(cfm.candidate_files, 'fetch', lambda *_: started.set() or release.wait(10)):
            message = cfm.FilesMessage(lambda: engine, download)
            message.act()
            self.assertTrue(started.wait(5))
            gone = []
            message.destroyed.connect(lambda *_: gone.append(1))
            dispose(message)
            self.assertEqual((gone, download.keys), ([1], {'model'}))
            release.set()
            self.assertTrue(pump(lambda: not download.keys), 'the end of the download')
        engine.reload.assert_called_once_with()

    def test_an_audio_export_dropped_while_it_runs_is_destroyed_at_once(self):  # #134
        self.assertTrue(self.dropped_during_work(
            lambda work: audio_export_job.AudioExportJob(work, low_priority=False).start()))

    def test_a_window_dropped_while_its_tokens_are_counted_is_destroyed_at_once(self):  # #134
        class Window(QWidget):
            settings = {}

        def build(work):
            window = Window()
            window.budget = token_budget.TokenBudget(window)
            with mock.patch.object(window.budget, 'snapshot', lambda: {
                    'texts': {'a': 'x'}, 'members': {'a': 'prompt'}, 'after': {}, 'features': None,
                    'model': {'use_api': True, 'base_url': '', 'api_model': '', 'model_path': None},
                    'leading_space': False, 'model_dir': None, 'model_name': None}):
                patcher = mock.patch.object(prompt_budget, 'tokenizer_for', work)
                patcher.start()
                self.addCleanup(patcher.stop)
                window.budget.start_count()
            return window
        self.assertTrue(self.dropped_during_work(build))


    def test_a_run_as_admin_block_dropped_during_its_read_is_destroyed_at_once(self):  # #159
        from whispernib.ui import run_as_admin_block

        class System:
            def is_admin_account(self):
                return work()

        def build(w):
            nonlocal work
            work = w
            block = run_as_admin_block.RunAsAdminBlock(
                r'C:\x\WhisperNib.exe', System(),
                winreg=mock.Mock(**{'OpenKey.side_effect': FileNotFoundError}),
                run=lambda *a, **k: mock.Mock(returncode=1))
            block.refresh()
            return block
        work = None
        self.assertTrue(self.dropped_during_work(build))


    def test_the_candidates_worker_is_given_no_qobject_but_its_relay(self):  # #242
        # A CorrectionPanel is not freed by dropping it even without a worker (the control below),
        # so `dropped_during_work` cannot judge it: the hand-off is checked instead.
        import gc as _gc
        from whispernib.ui import correction_panel as cpn

        class Engine:
            source = 'test'
            lexicon = ()        # loaded

            def suggest(self, *args):
                return []
        control = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False,
                                      shortcuts=False, candidates=False)
        gone = []
        control.destroyed.connect(lambda *_: gone.append(1))
        del control
        _gc.collect()
        self.assertFalse(gone, 'control: a dropped panel lives on by itself')
        panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False,
                                    candidates=Engine())
        self.addCleanup(panel.deleteLater)
        panel.edit.setPlainText('問提')
        pool = mock.Mock()
        with mock.patch.object(cpn, '_candidate_pool', lambda: pool):
            panel.ask_candidates()
        (function, *args), _kwargs = pool.submit.call_args
        self.assertIsInstance(function, type(lambda: None), 'a plain function, not a bound method')
        qobjects = [a for a in args if isinstance(a, QObject)]
        self.assertEqual(len(qobjects), 1)
        self.assertIsInstance(qobjects[0], WorkerRelay)
        self.assertIsNone(qobjects[0].parent())
        pool.reset_mock()
        with mock.patch.object(cpn, '_candidate_pool', lambda: pool):
            panel._warm_candidates()
        (function, *args), _kwargs = pool.submit.call_args
        self.assertIsInstance(function, type(lambda: None), 'a plain function, not a bound method')
        qobjects = [a for a in args if isinstance(a, QObject)]
        self.assertEqual([type(a) for a in qobjects], [WorkerRelay])
        self.assertIsNone(qobjects[0].parent())


class TheRecorderOutlivesItsCount(unittest.TestCase):
    """#134: the one worker that must HOLD what it emits on. The app drops a recorder when the
    next take starts; the thread that still counts the last take's tokens reports on it. The
    bound `timingSignal.emit` it used to get did not keep the recorder alive: the figures were
    lost, or the emit read freed memory (the `recorder_timing` probe)."""

    def test_a_recorder_dropped_while_its_tokens_are_counted_still_reports(self):
        counting, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def tokens(*_args):
            counting.set()
            release.wait(10)
            return 7
        for patcher in (mock.patch.object(transcription_timing, 'output_tokens', tokens),
                        mock.patch.object(result_thread, 'ConfigManager'),
                        mock.patch.object(result_thread, 'transcribe', lambda *_args: 'text'),
                        mock.patch.object(result_thread.ResultThread, '_record_take',
                                          lambda self: [])):
            patcher.start()
            self.addCleanup(patcher.stop)
        receiver, gone = Receiver(), []
        recorder = result_thread.ResultThread()
        recorder.timingSignal.connect(receiver.take)
        recorder.destroyed.connect(lambda *_: gone.append(1), Qt.DirectConnection)
        recorder.start()
        recorder.wait()
        self.assertTrue(counting.wait(5))
        del recorder
        self.assertEqual(gone, [], 'the counting thread holds it')
        release.set()
        transcription_timing.wait()
        self.assertTrue(pump(lambda: receiver.got))
        self.assertEqual([timing['tokens'] for timing, _ in receiver.got], [7])
        self.assertEqual(gone, [1], 'and lets go of it')

    def test_no_recorder_waits_for_the_garbage_collector(self):
        # #357: the recorder held its Waits, whose callback held the recorder
        gc.disable()
        self.addCleanup(gc.enable)
        with mock.patch.object(result_thread, 'ConfigManager'):
            for kind in (result_thread.ResultThread, result_thread.ContinuousRecorder):
                with self.subTest(kind.__name__):
                    recorder, gone, told = kind(), [], []
                    recorder.destroyed.connect(lambda *_, gone=gone: gone.append(1), Qt.DirectConnection)
                    recorder.longWaitSignal.connect(lambda told=told: told.append(1), Qt.DirectConnection)
                    recorder._waits.tell()
                    self.assertEqual(told, [1], 'control: a long wait is announced')
                    del recorder
                    self.assertEqual(gone, [1])


class Crash(unittest.TestCase):
    """#117 (after #116, core 2602666): SIGSEGV in QMetaObject::metacall on the worker thread.
    A child process deletes the object while its result is delivered, many times on one CPU (see
    tests/fixtures/worker_emit_probe.py). Before the fix 10 of 10 such runs of 1000 rounds
    crashed, for each site (2026-12-14, PySide6 6.12, Python 3.14); after it 0 of 10.

    The sites of #134, measured 2026-12-16 with PySide6 6.12.1: 10 of 10 runs of 1000 rounds
    crashed before for each of QUICK_SITES, every one tried within the first 20 rounds, and 0 of
    10 after. `recorder_timing` crashed in 4 of 10 runs of 1000 rounds and 10 of 10 of 4000;
    after, 0 of 10 of 4000."""

    QUICK_SITES = ('token_budget', 'api_account', 'update_check', 'update_download', 'model_list',
                   'audio_export', 'evalset_listen', 'transcript_queue')
    QUICK_ITERATIONS = 200

    def run_probe(self, site, iterations=PROBE_ITERATIONS):
        probe = os.path.join(REPO, 'tests', 'fixtures', 'worker_emit_probe.py')
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', probe, REPO, site,
                               str(iterations)],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn(f'survived {iterations}', done.stdout)
        self.assertNotIn('Traceback', done.stderr)

    def test_deleting_the_owner_while_its_worker_reports_never_crashes(self):
        for site in self.QUICK_SITES:
            with self.subTest(site=site):
                self.run_probe(site, self.QUICK_ITERATIONS)

    def test_dropping_a_recorder_while_its_tokens_are_counted_never_crashes(self):
        self.run_probe('recorder_timing', 4000)

    def test_deleting_the_label_stats_while_a_read_is_delivered_never_crashes(self):
        self.run_probe('label_stats')

    def test_deleting_the_sampler_while_a_sample_is_delivered_never_crashes(self):
        self.run_probe('resource_sampler')

    def test_deleting_the_skill_buttons_while_a_read_is_delivered_never_crashes(self):
        self.run_probe('skill_buttons')         # #128: the installed skill is read on a thread


class TheRelayDiesOnTheGuiThread(unittest.TestCase):
    """#151 (core 2838045): the worker held the last reference to its relay and freed it while the
    GUI thread freed the owner. The probe forces that; 2026-12-17, PySide6 6.12.1: 6 of 6 runs of
    200 rounds crashed before WorkerRelay kept its instances, 0 of 6 after."""

    def test_owner_and_relay_freed_at_once_on_two_threads_never_crash(self):
        probe = os.path.join(REPO, 'tests', 'fixtures', 'relay_last_reference_probe.py')
        done = subprocess.run([sys.executable, '-X', 'faulthandler', probe, '200'],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn('survived 200', done.stdout)

    def test_a_relay_nobody_uses_any_more_is_let_go_and_a_used_one_is_kept(self):
        worker_relay._let_go()
        before = len(worker_relay._held)
        used = [WorkerRelay() for _ in range(5)]
        for _ in range(50):
            WorkerRelay()
        worker_relay._let_go()
        self.assertEqual(len(worker_relay._held), before + 5)
        used.clear()
        worker_relay._let_go()
        self.assertEqual(len(worker_relay._held), before)


class TheProgramExitsWhileWorkersReport(unittest.TestCase):
    """#183 (core 1949791, test_keycap_fit's real-window child): SIGSEGV in QMetaObject::metacall on
    `Thread-1 (work)`, the token count of ui/token_budget.py, while the main thread was in
    PySide::destroyQCoreApplication at exit. PySide's clean-up destroys every QObject Python owns,
    a relay too, whatever holds it, while daemon workers still run. So the relay
    stops delivering before that clean-up (`worker_relay._close`, an atexit handler that runs first).

    tests/fixtures/exit_emit_probe.py exits with 8 workers emitting, pinned to one CPU. Measured
    2026-12-19 (PySide6 6.12.1, Python 3.14): before the fix 99 of 100 runs died with `send` and
    100 of 100 with `relay.ready.emit` (what `deliver` replaced); after it 0 of 100 with `send` and 0
    of 100 with `deliver`, while a raw `relay.ready.emit` still died in 99 of 100, which is why no
    worker may use it. Without the atexit registration 27 of 30 died again. The real test's child
    did not crash in 1000 runs before the fix (40 plain, 200 on 8 parallel, 160 pinned, 600 under
    tests/stall_helper.py): the count was still running at exit in 1 of 4 runs looked at, but its one
    emit must also meet the clean-up."""

    RUNS = 5

    def run_probe(self, how):
        probe = os.path.join(REPO, 'tests', 'fixtures', 'exit_emit_probe.py')
        command = [sys.executable, '-I', '-X', 'faulthandler', probe, '8', how]
        if hasattr(os, 'sched_getaffinity') and shutil.which('taskset'):
            # one CPU: the workers and the exit take turns (1 of 20 runs crashed unpinned)
            command = ['taskset', '-c', str(min(os.sched_getaffinity(0)))] + command
        for run in range(self.RUNS):
            done = subprocess.run(command, env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                                  capture_output=True, text=True, timeout=240)
            self.assertEqual(done.returncode, 0, (run, done.stderr[-3000:]))
            self.assertIn(f'exiting 8 {how}', done.stdout)

    def test_exiting_while_workers_send_never_crashes(self):
        self.run_probe('send')

    def test_exiting_while_workers_deliver_never_crashes(self):
        self.run_probe('deliver')

    def test_after_the_close_a_delivery_is_dropped(self):
        relay, receiver = WorkerRelay(), Receiver()
        relay.ready.connect(receiver.take)
        self.addCleanup(worker_relay._reopen_for_tests)
        worker_relay._close()
        relay.deliver('dropped')
        relay.send('progress', 1, 2)
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(receiver.got, [])
        worker_relay._reopen_for_tests()
        relay.deliver('control')
        self.assertTrue(pump(lambda: receiver.got), 'the control: an open relay delivers')

    def test_the_close_waits_for_a_delivery_in_progress(self):
        relay = WorkerRelay()
        inside, release, closed = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(worker_relay._reopen_for_tests)
        self.addCleanup(release.set)

        def slow(_value):                   # direct: runs inside the worker's emit
            inside.set()
            release.wait(10)
        relay.ready.connect(slow, Qt.DirectConnection)
        worker = threading.Thread(target=relay.deliver, args=('x',))
        worker.start()
        self.addCleanup(worker.join)
        self.assertTrue(inside.wait(5))
        closer = threading.Thread(target=lambda: (worker_relay._close(), closed.set()))
        closer.start()
        self.addCleanup(closer.join)
        self.assertFalse(closed.wait(0.3), 'the close returned while an emit was in progress')
        release.set()
        self.assertTrue(closed.wait(5), 'the close returns once the emit is over')

    def test_no_worker_emits_ready_itself(self):
        # every delivery goes through deliver() / send(), the two places the close can stop
        found, control = [], 0
        for folder, _dirs, files in os.walk(os.path.join(REPO, 'src', 'whispernib')):
            for name in files:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, os.path.join(REPO, 'src', 'whispernib'))
                with open(path, encoding='utf-8') as f:
                    for number, line in enumerate(f, 1):
                        if '.ready.emit(' not in line:
                            continue
                        if rel == os.path.join('ui', 'widgets', 'worker_relay.py'):
                            control += 1
                        else:
                            found.append(f'{rel}:{number}: {line.strip()}')
        self.assertGreater(control, 0, 'the control: the scan reads worker_relay.py')
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
