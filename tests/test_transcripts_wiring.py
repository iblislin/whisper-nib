# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「逐字稿」 page wired into the application (#14, plan Task 11; #80): its view built lazily, fed the
engine's state, progress on the tray, a notice when a job ends, and a question before an exit
that would stop one.

The host is a `WhisperWriterApp` made without `__init__` (as test_deferred_window does), with a
real TranscriptStore over a temp folder and the real view under the zh_TW translation; the
queue's jobs are never run (the queue itself is tested in test_transcripts_queue.py).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcripts_wiring -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QEventLoop, QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_app_window import dispose  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whispernib.ui.app_window import AppWindow  # noqa: E402
from whispernib.ui.export_toolbox import ExportToolbox  # noqa: E402
from test_theme import themed  # noqa: E402
from test_transcript_unsaved import REAL_OPEN, FullDisk  # noqa: E402
from whispernib import main  # noqa: E402
from whispernib import models  # noqa: E402
from whispernib.transcripts import (context_window, folders, live_session, recording_files,  # noqa: E402
                                     session_audio)
from whispernib.transcripts import store as tstore  # noqa: E402
from wait_support import assert_within, picture_at_rest  # noqa: E402


class FakeEngine:
    vendor = 'nvidia'


class HostCase(unittest.TestCase):
    """A host with the attributes the transcript wiring reads, a temp transcripts folder, and the
    theme the window needs."""

    def setUp(self):
        themed(self)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        patch = mock.patch.object(tstore, 'transcripts_dir',
                                  return_value=os.path.join(self.dir.name, 'transcripts'))
        patch.start()
        self.addCleanup(patch.stop)
        self.options = {'use_api': False, 'local': {'backend': 'whispercpp', 'device': 'auto'}}
        patch = mock.patch.object(main, '_model_options', lambda: self.options)
        patch.start()
        self.addCleanup(patch.stop)
        # a model is present unless a test says otherwise (the real check looks at the disk)
        patch = mock.patch.object(models, 'model_missing', return_value=False)
        patch.start()
        self.addCleanup(patch.stop)
        host = self.host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.app = APP
        host.local_model = FakeEngine()
        host._engine_loading = False
        host._backend_reloading = False
        host._engine_error = None
        host.tray = mock.MagicMock(name='tray')
        host.settings_window = None
        host.notify = mock.Mock(name='notify')
        self.addCleanup(self.close_window)

    def close_window(self):
        window = getattr(self.host, 'transcripts_view', None)
        if window is not None:
            window.hide()
            APP.processEvents()         # what an open transcript has put off for a moment
            window.deleteLater()
            # a store that could not save tries again a second later: in a test that comes after this
            # one, and it would tell the page that is gone
            self.host.transcripts_store._retry_timer.stop()

    def media_file(self, name='會議 錄影.mp4'):
        path = os.path.join(self.dir.name, name)
        with open(path, 'wb') as f:
            f.write(b'x' * 100)
        return path

    def new_transcript(self, name='會議 錄影.mp4'):
        self.host._ensure_transcripts_view()
        return self.host.transcripts_store.create(self.media_file(name), None, 'model.bin', 'whisper.cpp')


PROBE = textwrap.dedent('''
    import json, os, sys
    sys.path.insert(0, {tests!r})
    sys.path.insert(0, {src!r})
    import test_deferred_window as t

    def transcript_modules():
        return sorted(m for m in sys.modules
                      if m.startswith('whispernib.transcripts')
                      or m in ('whispernib.ui.transcripts_view',
                               'whispernib.ui.transcript_source',
                               'whispernib.ui.export_toolbox',
                               'whispernib.ui.drop_zone'))

    class Probe(t.Base):
        def test_probe(self):
            host = self.start(settle=False)
            host._transcripts_page_in_pieces = lambda: None     # the quiet moments after it (#409)
            at_init = transcript_modules()
            t.pump(lambda: not host._engine_loading)
            t.pump(lambda: host.correction_popup is not None)
            t.pump(lambda: 'whispernib.transcripts.priority' in sys.modules)   # media's own import (#79)
            print('PROBE ' + json.dumps({{'at_init': at_init, 'settled': transcript_modules()}}))

    import unittest
    unittest.main(argv=['x'], exit=False, verbosity=0)
''')


class Lazy(unittest.TestCase):
    """Nothing of the transcriber is imported while the program starts (startup-fast-paths.md)."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, '-I', '-c', PROBE.format(tests=os.path.join(REPO, 'tests'),
                                                          src=os.path.join(REPO, 'src'))],
                capture_output=True, text=True, timeout=300,
                env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'TMPDIR': tmp})
        line = next((ln for ln in result.stdout.splitlines() if ln.startswith('PROBE ')), None)
        cls.report = json.loads(line[len('PROBE '):]) if line else None
        cls.output = result.stdout + result.stderr

    def test_window_built_lazily_not_at_startup(self):
        self.assertIsNotNone(self.report, self.output)
        self.assertEqual(self.report['at_init'], [])

    def test_after_the_engine_is_ready_only_the_temp_sweep_has_been_loaded(self):
        # the sweep of leftover temp PCM files needs `media` (which imports the stdlib-only
        # `priority`, #79), and nothing else of the package
        self.assertIsNotNone(self.report, self.output)
        self.assertEqual(self.report['settled'], ['whispernib.transcripts',
                                                  'whispernib.transcripts.media',
                                                  'whispernib.transcripts.priority'])


class Building(HostCase):
    def test_the_view_is_built_on_first_use_and_only_once(self):
        self.assertFalse(hasattr(self.host, 'transcripts_view') and self.host.transcripts_view)
        window = self.host._ensure_transcripts_view()
        self.assertIs(self.host._ensure_transcripts_view(), window)
        self.assertIs(window.queue, self.host.transcripts_queue)
        self.assertIs(window.store, self.host.transcripts_store)

    def test_a_first_visit_that_fails_is_tried_again_at_the_next_one(self):
        """#472: the page stayed empty until the program was started again."""
        window = self.host.settings_window = mock.MagicMock(name='settings window')
        with mock.patch.object(tstore.TranscriptStore, 'list', side_effect=RecursionError('nested too deep')):
            with self.assertRaises(RecursionError):
                self.host._ensure_transcripts_view()
        window.set_transcripts_view.assert_not_called()
        view = self.host._ensure_transcripts_view()
        window.set_transcripts_view.assert_called_once_with(view)
        with mock.patch.object(view, 'refresh_lists') as refresh:
            self.host.transcripts_queue.jobFinished.emit('no transcript', 'cancelled')
        self.assertEqual(refresh.call_count, 1, 'each signal is heard once')

    def test_the_queue_is_given_the_running_engine(self):
        self.host._ensure_transcripts_view()
        self.assertIs(self.host.transcripts_queue._engine(), self.host.local_model)
        self.host.local_model = None
        self.assertIsNone(self.host.transcripts_queue._engine())

    def test_the_queue_reads_the_low_priority_setting_when_a_job_starts(self):
        self.host._ensure_transcripts_view()
        ask = self.host.transcripts_queue._low_priority
        with mock.patch.object(main.ConfigManager, 'get_config_value',
                               return_value=False) as get:
            self.assertIs(ask(), False)
        get.assert_called_once_with('misc', 'transcripts_low_priority')
        with mock.patch.object(main.ConfigManager, 'get_config_value', return_value=True):
            self.assertIs(ask(), True)

    def test_opening_brings_the_main_window_up_on_the_page_and_gives_it_the_view(self):
        window = self.host.settings_window = mock.MagicMock(name='settings window')
        self.host.open_transcripts_page()
        self.addCleanup(self.close_window)
        window.set_transcripts_view.assert_called_with(self.host.transcripts_view)
        window.show_transcripts.assert_called_once_with()

    def test_the_view_is_given_to_a_window_that_is_built_after_it(self):
        view = self.host._ensure_transcripts_view()
        window = mock.MagicMock(name='settings window')
        self.host.settings_window = window
        self.host.resource_sampler = mock.Mock()
        self.host.model_controller = mock.Mock()
        self.host.attach_window()
        window.set_transcripts_view.assert_called_once_with(view)

    def test_a_built_window_gets_the_view_as_it_is_made(self):
        window = self.host.settings_window = mock.MagicMock(name='settings window')
        view = self.host._ensure_transcripts_view()
        window.set_transcripts_view.assert_called_once_with(view)

    def test_new_transcripts_record_the_model_and_backend(self):
        with mock.patch.object(self.host, 'status_facts', return_value={'model': 'm.bin'}):
            self.assertEqual(self.host._transcripts_engine_info(), ('m.bin', 'whisper.cpp'))
        with mock.patch.object(self.host, 'status_facts', return_value={'model': None}):
            self.assertEqual(self.host._transcripts_engine_info()[0], '')


class Unavailable(HostCase):
    def test_unavailable_reasons(self):
        host = self.host
        self.assertIsNone(host._transcripts_unavailable())      # a running engine: nothing to say
        host.local_model = None
        self.assertEqual(host._transcripts_unavailable(), 'no_model')
        host._engine_error = RuntimeError('boom')
        self.assertEqual(host._transcripts_unavailable(), 'error')
        host._backend_reloading = True
        self.assertEqual(host._transcripts_unavailable(), 'reloading')
        host._backend_reloading, host._engine_error = False, None
        host._engine_loading = True
        self.assertEqual(host._transcripts_unavailable(), 'reloading')
        self.options['use_api'] = True
        self.assertEqual(host._transcripts_unavailable(), 'api')

    def test_api_mode_beats_every_other_reason(self):
        self.options['use_api'] = True
        self.host.local_model = None
        self.host._engine_error = RuntimeError('x')
        self.host._backend_reloading = True
        self.assertEqual(self.host._transcripts_unavailable(), 'api')


class EngineStatus(HostCase):
    def test_a_usable_engine_is_none(self):
        self.assertIsNone(self.host._transcripts_engine_status())

    def test_api_mode(self):
        self.options['use_api'] = True
        self.assertEqual(self.host._transcripts_engine_status(), 'api')

    def test_no_model(self):
        with mock.patch.object(models, 'model_missing', return_value=True):
            self.assertEqual(self.host._transcripts_engine_status(), 'no_model')

    def test_a_cpu_engine_is_ready_but_slow(self):
        self.host.local_model.vendor = 'cpu'
        self.assertEqual(self.host._transcripts_engine_status(), 'cpu')

    def test_an_engine_that_is_loading_is_not_a_blocker(self):
        self.host.local_model = None
        self.host._engine_loading = True
        self.assertIsNone(self.host._transcripts_engine_status())

    def test_refresh_follows_the_engine_without_building_the_view(self):
        main._refresh_transcripts_engine(self.host)     # no view yet: nothing to do, no error
        self.assertIsNone(getattr(self.host, 'transcripts_view', None))
        window = self.host._ensure_transcripts_view()
        with mock.patch.object(window, 'refresh_engine') as refresh:
            main._refresh_transcripts_engine(self.host)
        refresh.assert_called_once_with()

    def test_an_engine_rebuild_or_a_model_download_refreshes_the_window(self):
        window = self.host._ensure_transcripts_view()
        self.host._show_reloading = mock.Mock()
        self.host.reload_backend_if_pending = mock.Mock()
        self.host.attach_backend_notices = mock.Mock()
        self.host.refresh_model_review = mock.Mock()
        with mock.patch.object(window, 'refresh_engine') as refresh:
            self.host._engine_rebuilt(FakeEngine(), None)
            self.assertEqual(refresh.call_count, 1)
            with mock.patch.object(main.ConfigManager, 'get_config_value', return_value=True):
                self.host.on_model_installed('/nowhere/model.bin')      # API mode: no rebuild
            self.assertEqual(refresh.call_count, 2)


class Progress(HostCase):
    def test_tray_progress_follows_the_job(self):
        tid = self.new_transcript().id
        self.host.transcripts_queue.jobProgress.emit(tid, 30.0, 120.0)
        self.host.tray.set_extra_line.assert_called_with('逐字稿：會議 錄影.mp4 25%')

    def test_decoding_shows_a_phase_label_not_a_percentage(self):
        # the decode sweep 0..100 % is not the transcription's: the line names the phase instead
        # of counting to 100 twice
        tid = self.new_transcript().id
        self.host.transcripts_queue.phase = lambda: 'decoding'
        self.host.transcripts_queue.jobProgress.emit(tid, 90.0, 120.0)
        self.host.tray.set_extra_line.assert_called_with('逐字稿：會議 錄影.mp4（讀取音訊中）')
        self.host.transcripts_queue.phase = lambda: 'transcribing'
        self.host.transcripts_queue.jobProgress.emit(tid, 0.0, 120.0)
        self.host.tray.set_extra_line.assert_called_with('逐字稿：會議 錄影.mp4 0%')
        self.host.transcripts_queue.jobProgress.emit(tid, 30.0, 120.0)
        self.host.tray.set_extra_line.assert_called_with('逐字稿：會議 錄影.mp4 25%')

    def test_the_percent_is_clamped_and_a_zero_length_is_zero(self):
        tid = self.new_transcript().id
        self.host.transcripts_queue.jobProgress.emit(tid, 500.0, 120.0)
        self.host.tray.set_extra_line.assert_called_with('逐字稿：會議 錄影.mp4 100%')
        self.host.transcripts_queue.jobProgress.emit(tid, 0.0, 0.0)
        self.host.tray.set_extra_line.assert_called_with('逐字稿：會議 錄影.mp4 0%')

    def test_finish_takes_the_progress_line_away(self):
        tid = self.new_transcript().id
        self.host.transcripts_queue.jobProgress.emit(tid, 30.0, 120.0)
        self.host.transcripts_queue.jobFinished.emit(tid, 'done')
        self.host.tray.set_extra_line.assert_called_with(None)


class Finished(HostCase):
    def test_finish_notifies(self):
        tid = self.new_transcript().id
        self.host.transcripts_queue.jobFinished.emit(tid, 'done')
        self.host.notify.assert_called_once_with(main.TRAY_HINT_TITLE, '逐字稿完成：會議 錄影.mp4')

    def test_a_lost_engine_is_said_in_the_users_language(self):         # #271
        tid = self.new_transcript().id
        self.host.transcripts_store.set_status(tid, 'failed', 'engine_lost')
        self.host.transcripts_queue.jobFinished.emit(tid, 'failed')
        text = self.host.notify.call_args.args[1]
        self.assertIn('語音引擎', text)
        self.assertNotIn('engine_lost', text)

    def test_a_failure_says_why(self):
        tid = self.new_transcript().id
        self.host.transcripts_store.set_status(tid, 'failed', 'no_audio: the file has no audio stream')
        self.host.transcripts_queue.jobFinished.emit(tid, 'failed')
        self.host.notify.assert_called_once_with(
            main.TRAY_HINT_TITLE, '逐字稿失敗：會議 錄影.mp4（裡面沒有聲音，所以沒有內容可以轉寫。）')

    def test_a_cancel_or_an_exit_says_nothing(self):
        tid = self.new_transcript().id
        for status in ('cancelled', 'interrupted'):
            self.host.transcripts_queue.jobFinished.emit(tid, status)
        self.host.notify.assert_not_called()

    def test_a_deleted_transcript_does_not_break_the_slot(self):
        tid = self.new_transcript().id
        self.host.transcripts_store.delete([tid])
        self.host.transcripts_queue.jobFinished.emit(tid, 'done')
        self.host.notify.assert_not_called()


class FakeQueue(QObject):
    """What exit_app asks of the queue: active(), cancel_all(), and a signal when it moves."""
    queueChanged = Signal()

    def __init__(self, active, stops=True):
        super().__init__()
        self._active = active
        self._stops = stops
        self.cancel_all_calls = 0

    def active(self):
        return self._active

    def holds_an_update(self):
        return self._active and not self.only_waiting

    only_waiting = False    # all of it waits for an engine that does not come by itself

    def cancel_all(self):
        self.cancel_all_calls += 1
        if self._stops:
            def stopped():
                self._active = False
                self.queueChanged.emit()
            QTimer.singleShot(0, stopped)


class RecordingsFromBefore(HostCase):
    """#376: what a recording left behind is looked at when the page is built."""

    def recorded(self, status, sound=b'\x01\x00' * 16000):
        store = tstore.TranscriptStore(os.path.join(self.dir.name, 'transcripts'))
        tid = store.create_recording('Finch Player', 'm', 'whisper.cpp').id
        writer = session_audio.SessionWriter(os.path.join(store.folder(tid), 'audio.wav'), 16000, 1, max_s=None)
        writer.append(sound)
        if status == tstore.DONE:
            writer.close()
            store.set_audio(tid, 'audio.wav', 1.0)
            store.set_status(tid, status)
        else:                               # killed while it recorded: the header says no length
            writer._file.flush()
            self.addCleanup(writer.close)
        return tid

    def test_a_recording_that_was_killed_can_be_continued(self):
        tid = self.recorded(tstore.RECORDING)
        self.host._ensure_transcripts_view()
        transcript = self.host.transcripts_store.head(tid)
        self.assertEqual((transcript.status, transcript.duration_s), ('interrupted', 1.0))
        self.assertTrue(self.host.transcripts_view._can_continue(transcript))

    def test_a_finished_one_becomes_a_flac(self):
        tid = self.recorded(tstore.DONE)
        self.host._ensure_transcripts_view()
        store = self.host.transcripts_store
        self.addCleanup(self.host.transcripts_keeper.stop)
        assert_within(self, lambda: store.head(tid).audio == 'audio.flac', 'the FLAC')

    def test_the_queue_and_the_page_have_the_keeper(self):
        view = self.host._ensure_transcripts_view()
        keeper = self.host.transcripts_keeper
        self.assertIs(self.host.transcripts_queue._keeper, keeper)
        self.assertIs(view.keeper, keeper)
        self.assertFalse(self.host.program_recording.available(), 'nothing captures sound yet')

    def test_a_file_that_waited_for_an_engine_goes_on(self):
        store = tstore.TranscriptStore(os.path.join(self.dir.name, 'transcripts'))
        waited, stopped = (store.create(self.media_file(name), None, 'm', 'whisper.cpp').id
                           for name in ('a.mp4', 'b.mp4'))
        store.let_go_on(waited)
        with mock.patch.object(main, '_transcripts_low_priority', lambda: False):       # no configuration here
            self.host._ensure_transcripts_view()
        queue = self.host.transcripts_queue
        self.assertEqual((queue.current_id(), queue.queued_ids()), (waited, []))
        assert_within(self, lambda: not queue.active(), 'the end of the job (it is no real video)')
        self.assertEqual(self.host.transcripts_store.head(stopped).status, 'interrupted')

    def test_a_fault_there_does_not_cost_the_page(self):
        with mock.patch.object(recording_files, 'recover', side_effect=RuntimeError('boom')):
            self.assertIsNotNone(self.host._ensure_transcripts_view())


class PreparedInQuietMoments(RecordingsFromBefore):
    """#409: the idle queue makes the page and lays it out before anybody opens it. The tests of the class
    above run here once more, with the page prepared."""
    prepared = True

    def setUp(self):
        super().setUp()
        patched_config(self)
        window = self.window = self.host.settings_window = AppWindow()
        self.addCleanup(dispose, window)
        self.addCleanup(setattr, self.host, 'transcripts_view', None)      # (it dies with the window)
        self.addCleanup(self.close_window)
        window.transcriptsRequested.connect(self.host._ensure_transcripts_view)
        ensure = self.host._ensure_transcripts_view

        def prepared_first():
            if self.prepared and getattr(self.host, 'transcripts_view', None) is None:
                self.prepare()
            return ensure()
        self.host._ensure_transcripts_view = prepared_first

    def prepare(self, pieces=None):
        work = self.host._transcripts_page_in_pieces()
        for number, _ in enumerate(work, 1):
            if number == pieces:
                break
        return work

    def open(self):
        self.window.show()
        self.window.tabs.setCurrentIndex(self.window.transcripts_index)
        APP.processEvents()
        return self.host.transcripts_view

    def files(self):
        """{path: (bytes, time of the last change)} of the folders, whose own times show what came or went.
        It lists and then reads, so nothing else may be changing them meanwhile."""
        found = {}
        for folder, _folders, names in os.walk(self.dir.name):
            found[folder] = os.stat(folder).st_mtime_ns
            for name in names:
                path = os.path.join(folder, name)
                with open(path, 'rb') as f:
                    found[path] = f.read(), os.stat(path).st_mtime_ns
        return found

    def test_the_preparation_touches_no_file_and_the_first_opening_repairs(self):
        killed, done = self.recorded(tstore.RECORDING), self.recorded(tstore.DONE)
        before = self.files()
        self.assertGreater(len(before), 5)
        read = []
        with mock.patch.object(tstore.TranscriptStore, '_take_copies', side_effect=lambda: read.append(1)), \
                mock.patch.object(recording_files, 'recover') as recover, \
                mock.patch.object(recording_files.FlacKeeper, 'keep') as keep:
            self.prepare()
            APP.processEvents()
        self.assertEqual(self.files(), before)
        self.assertEqual((read, recover.call_count, keep.call_count), ([], 0, 0))
        self.open()                                     # the control: this is what changes them
        store = self.host.transcripts_store
        self.addCleanup(self.host.transcripts_keeper.stop)
        self.assertEqual(store.head(killed).status, 'interrupted')
        # the keeper removes audio.wav on its thread: the files are read when it has ended (#523)
        assert_within(self, lambda: store.head(done).audio == 'audio.flac', 'the FLAC')
        self.assertNotEqual(self.files(), before)

    def test_the_repair_comes_before_the_list_is_read(self):
        self.recorded(tstore.RECORDING)
        self.prepare()
        order, recover = [], recording_files.recover
        real = tstore.TranscriptStore.list
        with mock.patch.object(recording_files, 'recover',
                               side_effect=lambda store: (order.append('repair'), recover(store))[1]), \
                mock.patch.object(tstore.TranscriptStore, 'list',
                                  lambda store: (order.append('list'), real(store))[1]):
            view = self.open()
        self.assertEqual(order[0], 'repair')
        self.assertIn('list', order)
        self.assertEqual(view.past_table.row_count(), 1)

    def test_nobody_sees_the_prepared_page_before_it_is_opened(self):
        """The end of the program, an update and the sweep ask for these."""
        self.prepare()
        for name in ('transcripts_view', 'transcripts_store', 'transcripts_queue', 'transcripts_keeper',
                     'program_recording', 'capture_label'):
            self.assertIsNone(getattr(self.host, name, None), name)
        self.assertIsNone(self.window.transcripts_page.view)
        view = self.host._transcripts_parts['view']
        self.assertTrue(self.window.transcripts_page.isAncestorOf(view), 'the control: it is there')
        self.assertIs(self.open(), view)
        self.assertIs(self.host.transcripts_store, view.store)

    def test_what_came_after_the_preparation_is_in_the_list(self):
        self.prepare()
        self.recorded(tstore.DONE)
        with mock.patch.object(recording_files.FlacKeeper, 'keep'):
            view = self.open()
        self.assertEqual(view.past_table.row_count(), 1)
        self.assertFalse(view.past_table.isHidden())

    def test_an_engine_that_is_another_one_by_then(self):
        self.prepare()
        self.options['use_api'] = True
        view = self.open()
        self.assertFalse(view.requirement.isHidden())
        self.assertFalse(view.add_button.isEnabled())

    def test_a_click_in_the_middle_gets_the_whole_page(self):
        self.prepared = False
        self.recorded(tstore.RECORDING)
        for pieces in (1, 7, 12, 25):
            work = self.prepare(pieces)
            half = getattr(self.host, '_transcripts_parts', {}).get('view')
            if half is not None:        # what can come to it from outside at any time
                APP.sendEvent(half, QEvent(QEvent.Type.DevicePixelRatioChange))
                self.assertIsNone(self.window.transcripts_page.view)
            view = self.open()
            self.assertTrue(half is None or half is view, pieces)
            self.assertEqual(view.past_table.row_count(), 1, pieces)
            self.assertEqual(len(self.window.transcripts_page.findChildren(type(view))), 1, pieces)
            for _ in work:                  # the queue goes on, and finds nothing to do
                pass
            self.assertIs(self.host.transcripts_view, view)
            self.away()

    def away(self):
        """As after a new start."""
        self.close_window()
        for name in ('transcripts_view', '_transcripts_work', '_transcripts_parts'):
            self.host.__dict__.pop(name)
        page = self.window.transcripts_page
        page.layout().removeWidget(page.view)
        page.view = page._placed = None
        self.window.tabs.setCurrentIndex(0)
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_a_piece_that_fails_costs_nothing(self):
        self.prepared = False
        with mock.patch.object(ExportToolbox, '__init__', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.prepare()
        self.assertFalse(hasattr(self.host, '_transcripts_parts'))
        self.assertIsNotNone(self.open())
        self.assertEqual(self.window.transcripts_page.layout().count(), 1)

    def test_it_looks_like_a_page_that_was_not_prepared(self):
        self.prepared = False
        self.recorded(tstore.RECORDING)
        page = self.window.transcripts_page
        self.open()
        ordinary = picture_at_rest(self, page)
        self.assertFalse(ordinary.isNull())
        self.away()
        self.prepare()
        self.open()
        self.assertEqual(picture_at_rest(self, page), ordinary)

    def test_the_first_opening_makes_no_widget_but_the_rows(self):
        self.prepare()
        made = len(self.host._transcripts_parts['view'].findChildren(QWidget))
        self.assertGreater(made, 100)
        self.assertEqual(len(self.open().findChildren(QWidget)), made)


class WhileItRecords(HostCase):
    """#376: the small label and the tray follow the recording; the capture is an invented one."""

    def setUp(self):
        super().setUp()
        capture = mock.Mock(list_sources=lambda: [])
        patch = mock.patch('whispernib.app_capture.backend', return_value=capture)
        patch.start()
        self.addCleanup(patch.stop)
        self.host.rec_indicator = None
        self.host._transcripts_engine_info = lambda: ('model.bin', 'whisper.cpp')
        limit = mock.patch.object(main, '_longest_capture_s', return_value=None)
        limit.start()
        self.addCleanup(limit.stop)
        live = mock.patch.object(main, '_live_text', return_value=False)
        live.start()
        self.addCleanup(live.stop)
        self.host._ensure_transcripts_view()
        self.recording, self.label =self.host.program_recording, self.host.capture_label
        self.addCleanup(self.away)

    def away(self):
        self.recording.interrupt()
        self.recording.close()
        self.label.deleteLater()

    def test_the_label_and_the_tray(self):
        self.assertFalse(self.label.isVisible())
        self.recording.start(live_session.AudioSource('m', 'Islet Meeting', True))
        self.assertTrue(self.label.isVisible(), 'also with the status label switched off')
        self.host.tray.set_recording.assert_called_with('Islet Meeting')
        self.recording.interrupt()
        self.assertFalse(self.label.isVisible())
        self.host.tray.set_recording.assert_called_with(None)

    def test_the_longest_time_is_the_setting(self):
        self.assertIs(self.recording.limit_s, main._longest_capture_s)
        mock.patch.stopall()
        for hours, seconds in ((4, 14400.0), (1, 3600.0), (0, None)):
            with mock.patch.object(main.ConfigManager, 'get_config_value', return_value=hours) as get:
                self.assertEqual(main._longest_capture_s(), seconds)
            get.assert_called_once_with('misc', 'capture_max_hours')

    def test_live_text_gets_what_the_queue_has(self):       # #218
        self.assertIs(self.recording._live_text, main._live_text)
        live, queue = self.recording._live, self.host.transcripts_queue
        self.assertIs(live.engine(), self.host.local_model)
        self.assertEqual(live.unavailable, queue._unavailable)
        self.assertIs(live.keeper, self.host.transcripts_keeper)
        self.assertIs(live.low_priority, main._transcripts_low_priority)
        self.assertIsNone(live.gate, 'the one gate, as for the queue')
        self.host.local_model = None
        self.assertIsNone(live.engine())
        mock.patch.stopall()
        for value in (True, False):
            with mock.patch.object(main.ConfigManager, 'get_config_value', return_value=value) as get:
                self.assertIs(main._live_text(), value)
            get.assert_called_once_with('misc', 'capture_live_text')

    def test_the_window_is_that_of_the_model_in_use(self):  # #218
        """The file that runs, else the one that the engine was asked for, else the one of the settings."""
        window = self.recording._live.context_window
        asked = []
        with mock.patch.object(context_window, '_from_ggml', side_effect=lambda path: asked.append(path) or 30.0), \
                mock.patch.object(models, 'resolve_model', return_value=models.ModelChoice('set.bin', 'configured')):
            for engine in (SimpleNamespace(running_model='runs.bin', opts={'model_path': 'wanted.bin'}),
                           SimpleNamespace(running_model=None, opts={'model_path': 'wanted.bin'}), None):
                self.host.local_model = engine
                self.assertEqual(window(), 30.0)
        self.assertEqual(asked, ['runs.bin', 'wanted.bin', 'set.bin'])
        with mock.patch.object(models, 'resolve_model', return_value=models.NO_MODEL):
            with self.assertRaises(context_window.ContextWindowError):
                window()

    def test_an_end_that_nobody_asked_for_is_a_notice_that_opens_the_page(self):
        self.recording.start(live_session.AudioSource('m', 'Islet Meeting', True))
        tid = self.recording.tid()
        for reason in ('user', 'quit', 'deleted'):
            self.recording.ended.emit(tid, reason)
        self.host.notify.assert_not_called()
        self.host.transcripts_store.set_status(tid, tstore.INTERRUPTED)
        self.recording.ended.emit(tid, 'disk_full')
        (title, text, opens), _kwargs = self.host.notify.call_args
        self.assertEqual(title, '磁碟快滿了，錄製已經停止')
        self.assertIn('已經錄到的聲音會留著', text)
        self.assertEqual(opens, self.host.open_transcripts_page)
        self.recording.ended.emit('gone', 'disk_full')      # deleted meanwhile
        self.host.notify.assert_called_once()

    def test_the_text_of_a_recording_is_told_as_that_of_a_file(self):      # #218
        tid = self.new_transcript('Islet Meeting').id
        self.recording.textFinished.emit(tid, 'done')
        self.host.notify.assert_called_once_with(main.TRAY_HINT_TITLE, '逐字稿完成：Islet Meeting')
        self.host.transcripts_store.delete([tid])
        self.recording.textFinished.emit(tid, 'done')
        self.host.notify.assert_called_once()

    def test_a_click_opens_the_page(self):
        self.host._ensure_settings_window = mock.Mock(name='window')
        self.label.clicked.emit()
        self.host._ensure_settings_window.return_value.show_transcripts.assert_called_once_with()

    def test_the_status_label_comes_and_goes(self):
        with mock.patch.object(main.ConfigManager, 'get_config_value', return_value=True), \
                mock.patch.object(self.label, 'set_status_label') as told, \
                mock.patch.object(main, 'RecIndicator') as made:
            self.host.apply_status_indicator()
            told.assert_called_once_with(made.return_value)
        with mock.patch.object(main.ConfigManager, 'get_config_value', return_value=False), \
                mock.patch.object(self.label, 'set_status_label') as told:
            self.host.apply_status_indicator()
            told.assert_called_once_with(None)


class FakeRecording:
    """What the end of the program and an update ask of transcripts.program_recording."""

    def __init__(self, order=None):
        self.on, self.order = True, [] if order is None else order

    text = False        # live text of a recording that has ended is still made

    def recording(self):
        return self.on

    def holds_an_update(self):
        return self.text

    def interrupt(self):            # a second one does nothing, as in the real one
        if self.on:
            self.order.append('interrupt')
            self.on = self.text = False


class Exit(HostCase):
    def setUp(self):
        super().setUp()
        self.host.cleanup = mock.Mock(name='cleanup')
        patches = [mock.patch.object(main.QApplication, 'quit'),
                   mock.patch.object(main.QProcess, 'startDetached'),
                   mock.patch.object(main, 'Modal')]
        self.quit, self.start_detached, self.modal = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        self.queue = FakeQueue(active=True)
        self.host.transcripts_queue = self.queue
        self.host.transcripts_store = mock.Mock(name='store')
        self.host.transcripts_store.unsaved.return_value = []

    def test_exit_with_active_queue_asks(self):
        self.modal.confirm.return_value = True
        self.host.exit_app()
        self.modal.confirm.assert_called_once()
        args, kwargs = self.modal.confirm.call_args
        self.assertEqual(args[2], '逐字稿還在轉寫，要取消並結束嗎？')
        self.assertEqual((kwargs['yes'], kwargs['no']), ('取消轉寫並結束', '繼續轉寫'))
        self.assertEqual(self.queue.cancel_all_calls, 1)
        self.host.cleanup.assert_called_once_with()
        self.quit.assert_called_once_with()

    def test_exit_with_files_that_only_wait_for_an_engine_asks_nothing(self):    # #495
        self.queue.only_waiting = True
        self.host.exit_app()
        self.modal.confirm.assert_not_called()
        self.assertEqual(self.queue.cancel_all_calls, 1)    # still written as interrupted
        self.quit.assert_called_once_with()

    def record(self):
        self.recording = self.host.program_recording = FakeRecording()
        return self.recording

    def test_exit_while_a_sound_is_recorded_asks(self):         # #376
        self.queue._active = False
        self.record()
        self.modal.confirm.return_value = True
        self.host.exit_app()
        self.modal.confirm.assert_called_once()
        args, kwargs = self.modal.confirm.call_args
        self.assertEqual(args[1], '正在錄製')
        self.assertIn('「繼續」', args[2])
        self.assertEqual((kwargs['yes'], kwargs['no']), ('停止錄製並結束', '繼續錄製'))
        self.quit.assert_called_once_with()

    def test_the_recording_ends_last(self):
        """Nobody can get back the sound of a meeting that went on: after the last question, and after
        the queue has stopped, which may take seconds."""
        for leave in (self.host.exit_app, self.host.restart_app):
            with self.subTest(leave=leave.__name__):
                recording, order = self.record(), []
                self.queue._active = True
                self.modal.confirm.side_effect = lambda *_a, **_k: order.append(('asked', recording.on)) or True
                self.host.transcripts_store.unsaved.side_effect = lambda: order.append(
                    ('unsaved', recording.on)) or []
                self.host.cleanup.side_effect = lambda: order.append(('cleanup', recording.on))
                leave()
                self.assertEqual(order, [('asked', True), ('asked', True), ('unsaved', True), ('cleanup', True)],
                                 'cleanup() ends it')

    def test_to_go_on_recording_changes_nothing(self):
        self.record()
        self.modal.confirm.return_value = False
        for leave in (self.host.exit_app, self.host.restart_app):
            leave()
        self.assertEqual((self.recording.order, self.queue.cancel_all_calls), ([], 0))
        self.quit.assert_not_called()

    def test_with_a_transcript_too_nothing_ends_before_both_answers(self):
        self.record()
        answers = [True, False]
        self.modal.confirm.side_effect = lambda *_args, **_kwargs: answers.pop(0)
        self.host.exit_app()
        self.assertEqual((answers, self.recording.order, self.queue.cancel_all_calls), ([], [], 0))
        self.quit.assert_not_called()

    def ended_recording(self):
        """No sound is recorded; the text of the last recording is still made (#218)."""
        recording = self.record()
        recording.on, recording.text = False, True
        return recording

    def test_the_text_of_a_recording_that_has_ended_asks_the_question_of_the_queue(self):       # #218
        for in_queue in (False, True):          # one question, also with a file at work
            for leave in (self.host.exit_app, self.host.restart_app):
                with self.subTest(in_queue=in_queue, leave=leave.__name__):
                    self.queue._active = in_queue
                    recording = self.ended_recording()
                    self.modal.confirm.reset_mock()
                    self.modal.confirm.return_value = False
                    self.host.cleanup.reset_mock()
                    leave()
                    self.modal.confirm.assert_called_once()
                    args, kwargs = self.modal.confirm.call_args
                    self.assertEqual(args[2], '逐字稿還在轉寫，要取消並結束嗎？')
                    self.assertEqual((kwargs['yes'], kwargs['no']), ('取消轉寫並結束', '繼續轉寫'))
                    self.host.cleanup.assert_not_called()
                    self.modal.confirm.return_value = True
                    leave()
                    self.host.cleanup.assert_called_once_with()
                    self.assertEqual((recording.text, self.modal.confirm.call_count), (True, 2))

    def test_no_question_about_a_text_that_only_waits_for_an_engine(self):
        self.queue._active = False
        self.ended_recording().text = False
        self.host.exit_app()
        self.modal.confirm.assert_not_called()
        self.host.cleanup.assert_called_once_with()

    def test_a_no_to_a_later_question_leaves_that_text_running(self):       # #400
        self.queue._active = False
        self.modal.confirm.return_value = True
        for way in (self.host.exit_app, self.host.restart_app):
            for later in ('_confirm_settings_exit', '_confirm_unsaved_exit'):
                with self.subTest(way.__name__, no=later), \
                        mock.patch.object(self.host, later, lambda *_args: False):
                    recording = self.ended_recording()
                    way()
                    self.assertEqual((recording.text, recording.order), (True, []))
                    self.host.cleanup.assert_not_called()

    def test_a_recording_that_ends_under_its_question_is_not_asked_about_again(self):
        """Its program was closed meanwhile: its text is made now, and the user has just said "stop"."""
        self.queue._active = False
        recording = self.record()

        def ends(*_args, **_kwargs):
            recording.on, recording.text = False, True
            return True
        self.modal.confirm.side_effect = ends
        self.host.exit_app()
        self.modal.confirm.assert_called_once()
        self.host.cleanup.assert_called_once_with()

    def test_the_text_of_the_recording_before_has_its_question_beside_a_recording(self):
        self.queue._active = False
        self.record().text = True
        self.modal.confirm.return_value = True
        self.host.exit_app()
        self.assertEqual([call.args[1] for call in self.modal.confirm.call_args_list], ['正在錄製', '逐字稿轉寫中'])

    def test_the_file_of_a_recording_is_closed_however_the_program_ends(self):
        # an installer, the end of the session: nobody is asked, and the store is written afterwards
        recording = self.record()
        self.host.transcripts_store.flush.side_effect = lambda: recording.order.append('flush')
        main._save_open_text(self.host)
        self.assertEqual(recording.order, ['interrupt', 'flush'])

    def test_choosing_to_continue_changes_nothing(self):
        self.modal.confirm.return_value = False
        self.host.exit_app()
        self.assertEqual(self.queue.cancel_all_calls, 0)
        self.host.cleanup.assert_not_called()
        self.quit.assert_not_called()

    def test_a_no_to_a_later_question_leaves_the_transcript_running(self):
        """#400: the first yes stopped it, and "keep editing" in the settings then kept the program."""
        self.modal.confirm.return_value = True
        for way in (self.host.exit_app, self.host.restart_app):
            for later in ('_confirm_settings_exit', '_confirm_unsaved_exit'):
                with self.subTest(way.__name__, no=later), \
                        mock.patch.object(self.host, later, lambda *_args: False):
                    way()
                    self.assertEqual((self.queue.cancel_all_calls, self.queue.active()), (0, True))
                    self.host.cleanup.assert_not_called()
        self.host.exit_app()            # the control: with every yes it is stopped
        self.assertEqual((self.queue.cancel_all_calls, self.queue.active()), (1, False))

    def test_a_transcript_that_was_finished_under_the_questions_is_not_stopped(self):
        self.modal.confirm.return_value = True

        def meanwhile():
            self.queue._active = False
            return True
        self.host._confirm_settings_exit = meanwhile
        self.host.exit_app()
        self.assertEqual(self.queue.cancel_all_calls, 0)
        self.host.cleanup.assert_called_once_with()

    def test_an_idle_queue_exits_without_asking(self):
        self.queue._active = False
        self.host.exit_app()
        self.modal.confirm.assert_not_called()
        self.assertEqual(self.queue.cancel_all_calls, 0)
        self.host.cleanup.assert_called_once_with()
        self.quit.assert_called_once_with()

    def test_no_queue_built_exits_without_asking(self):
        del self.host.transcripts_queue
        self.host.exit_app()
        self.modal.confirm.assert_not_called()
        self.quit.assert_called_once_with()

    def test_restart_asks_the_same_question(self):
        self.modal.confirm.return_value = False
        self.host.restart_app()
        self.modal.confirm.assert_called_once()
        self.start_detached.assert_not_called()
        self.modal.confirm.return_value = True
        self.host.restart_app()
        self.assertEqual(self.queue.cancel_all_calls, 1)
        self.start_detached.assert_called_once()

    def test_the_job_is_waited_for_so_the_transcript_is_written_as_interrupted(self):
        order = []
        self.modal.confirm.return_value = True
        self.host.cleanup.side_effect = lambda: order.append(('cleanup', self.queue.active()))
        self.host.transcripts_store.flush.side_effect = lambda: order.append(('flush',))
        self.host.exit_app()
        self.assertEqual((order[0], order[-1]), (('flush',), ('cleanup', False)))

    def test_a_job_that_will_not_stop_does_not_hold_the_exit_forever(self):
        self.queue._stops = False
        self.modal.confirm.return_value = True
        with mock.patch.object(main, 'TRANSCRIPT_STOP_WAIT_S', 0.05):
            self.host.exit_app()
        self.host.cleanup.assert_called_once_with()
        self.quit.assert_called_once_with()

    def test_cleanup_writes_what_the_store_still_holds(self):
        # the real cleanup, on a host that has only the store
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.transcripts_store = mock.Mock(name='store')
        host.transcripts_store.unsaved.return_value = []
        host.key_listener = None
        host.input_simulator = None
        with mock.patch.object(main.single_instance, 'release'):
            host.cleanup()
        host.transcripts_store.flush.assert_called_once_with()
        host.transcripts_store.save_copies.assert_not_called()

    def test_cleanup_ends_the_conversion_of_a_sound_before_the_store_is_written(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        order = []
        host.transcripts_store = mock.Mock(name='store')
        host.transcripts_store.unsaved.return_value = []
        host.transcripts_store.flush.side_effect = lambda: order.append('flush')
        host.transcripts_keeper = mock.Mock(stop=lambda: order.append('keeper'))
        host.program_recording = FakeRecording(order)
        host.key_listener = host.input_simulator = None
        with mock.patch.object(main.single_instance, 'release'):
            host.cleanup()
        self.assertEqual(order, ['interrupt', 'keeper', 'flush'])


class ExitUnsaved(HostCase):
    """#351: the end of the program with a transcript that cannot be saved; the store is real."""

    def setUp(self):
        super().setUp()
        self.host.cleanup = mock.Mock(name='cleanup')
        for p in (mock.patch.object(main.QApplication, 'quit'),
                  mock.patch.object(main.QProcess, 'startDetached')):
            p.start()
            self.addCleanup(p.stop)
        self.root = os.path.join(self.dir.name, 'transcripts')
        self.asked = []
        self.answers = []
        modal = self.modal = mock.patch.object(main, 'Modal').start()
        self.addCleanup(mock.patch.stopall)
        modal.confirm.side_effect = lambda _parent, *said, **words: (
            self.asked.append((*said, words)), self.answers.pop(0))[1]
        modal.return_value.clicked_role.side_effect = lambda: self.answers.pop(0)
        view = self.host._ensure_transcripts_view()
        self.store = self.host.transcripts_store
        self.store._copy_places = [tstore.unsaved_copies.beside(self.root),
                                   tstore.unsaved_copies.Place(os.path.join(self.dir.name, 'temp', 'u'), False)]
        self.tid = self.new_transcript().id
        self.store.append_cues(self.tid, [tstore.TranscriptCue(0, 1, 'one')], 1.0)
        self.store.set_status(self.tid, tstore.DONE)
        view.open_transcript(self.tid)
        # before the view is deleted, which holds the GIL while its pool waits for a clip
        self.addCleanup(lambda: view.source is None or view.source.wait_for_clips())

    def disk(self, folder):
        return mock.patch('builtins.open', FullDisk(folder))

    def type(self, text):
        """Typed a moment ago: only the page has it."""
        source = self.host.transcripts_view.source
        source.drafts['0'] = text
        source.draftTyped.emit('0', text, None)

    def draft_at_the_next_start(self):
        return tstore.TranscriptStore(self.root).load(self.tid).drafts

    def test_nothing_unsaved_asks_nothing(self):
        self.type('typed')
        self.host.exit_app()
        self.host.cleanup.assert_called_once_with()
        self.assertEqual((self.asked, self.modal.call_count), ([], 0))
        self.assertEqual(self.draft_at_the_next_start(), {0: 'typed'})

    def test_a_copy_and_where_it_is(self):
        self.answers = [True]
        with self.disk(self.root):
            self.type('typed')
            self.host.exit_app()
        self.host.cleanup.assert_called_once_with()
        (title, text, words), = self.asked
        self.assertEqual(title, '有逐字稿還沒有存檔')
        self.assertIn('會議 錄影.mp4', text)
        self.assertIn(os.path.join(self.dir.name, 'transcripts-unsaved'), text)
        self.assertEqual((words['yes'], words['no']), ('結束', '取消'))
        self.assertEqual(self.draft_at_the_next_start(), {0: 'typed'})

    def test_to_stay_is_possible_and_the_copy_goes_with_the_next_save(self):
        self.answers = [False]
        with self.disk(self.root):
            self.type('typed')
            self.host.restart_app()
        self.assertEqual(self.asked[0][2]['yes'], '重新啟動')
        self.host.cleanup.assert_not_called()
        main.QProcess.startDetached.assert_not_called()
        self.assertEqual(self.store.unsaved(), [self.tid], 'it is tried again')
        self.assertTrue(self.store._retry_timer.isActive())
        self.store.retry()
        self.assertFalse(os.path.exists(os.path.join(self.dir.name, 'transcripts-unsaved')))

    def test_without_any_place_the_user_decides(self):
        for answer in ('cancel', None):         # None: Esc, or the session ended under the question
            with self.subTest(answer), self.disk(self.dir.name):
                self.type(f'typed {answer}')
                self.answers = [answer]
                self.host.exit_app()
                self.host.cleanup.assert_not_called()
        text = self.modal.call_args.args[1]
        self.assertIn('會議 錄影.mp4', text)
        self.assertIn('消失', text)
        actions = self.modal.return_value.add_action.call_args_list
        self.assertEqual([(c.args[0], c.kwargs) for c in actions[:3]],
                         [('放棄這些修改', {'variant': 'red'}), ('取消', {}), ('重試', {'primary': True})])
        self.assertEqual(self.asked, [])
        self.assertFalse(os.path.exists(os.path.join(self.dir.name, 'temp', 'u', f'{self.tid}.json')),
                         'the temporary folder is no promise')

    def test_to_stay_at_any_question_goes_on_recording(self):
        """#376: "yes" to the end of the recording, then "cancel" at the text that cannot be saved."""
        for leave in (self.host.exit_app, self.host.restart_app):
            for folder, answers in ((self.root, [True, False]),             # a copy was made
                                    (self.dir.name, [True, 'cancel']),      # there is no place for one
                                    (self.dir.name, [True, 'retry', None])):
                with self.subTest(leave=leave.__name__, answers=answers), self.disk(folder):
                    recording = self.host.program_recording = FakeRecording()
                    self.type(f'{leave.__name__} {answers}')
                    self.answers = list(answers)
                    leave()
                    self.assertEqual(self.answers, [], 'control: each question was asked')
                    self.assertEqual((recording.on, recording.order), (True, []))
                    self.host.cleanup.assert_not_called()

    def test_try_again_until_it_works(self):
        disk = self.disk(self.dir.name)
        disk.start()
        self.type('typed')

        def answer():
            if len(self.answers) == 1:
                disk.stop()             # the user has made room
            return self.answers.pop()
        self.answers = ['retry', 'retry']
        self.modal.return_value.clicked_role.side_effect = answer
        self.host.exit_app()
        self.host.cleanup.assert_called_once_with()
        self.assertEqual(self.modal.call_count, 2)
        self.assertEqual(self.draft_at_the_next_start(), {0: 'typed'})

    def test_the_changes_are_given_up(self):
        self.answers = ['discard']
        with self.disk(self.dir.name):
            self.type('typed')
            self.host.exit_app()
            self.host.cleanup.assert_called_once_with()
            self.assertEqual(self.store.unsaved(), [])
        with self.disk(self.root):                  # a place for a copy has come meanwhile
            main._save_open_text(self.host)         # what cleanup() does
        self.assertEqual(self.draft_at_the_next_start(), {})

    def test_changes_given_up_are_kept_when_the_program_stays(self):
        """#400: only the end of the program takes them, not a question before "keep editing"."""
        with self.disk(self.dir.name):
            self.type('typed')
            self.host._confirm_settings_exit = lambda: False
            for way in (self.host.exit_app, self.host.restart_app):
                self.answers = ['discard']
                way()
                self.assertEqual(self.store.unsaved(), [self.tid])
        self.host.cleanup.assert_not_called()
        # the next time there is a place for a copy: the "give up" of before does not count any more
        self.host._confirm_settings_exit = lambda: True
        self.answers = [True]
        with self.disk(self.root):
            self.host.exit_app()
            self.host.cleanup.assert_called_once_with()
            self.assertEqual(self.store.unsaved(), [self.tid])
        self.assertEqual(self.draft_at_the_next_start(), {0: 'typed'})

    def test_an_end_that_asks_nobody_uses_the_temporary_folder_too(self):
        real = FullDisk(self.dir.name)

        def only_temp(path, *args, **kwargs):
            return (REAL_OPEN if os.path.join('temp', 'u') in str(path) else real)(path, *args, **kwargs)
        with mock.patch('builtins.open', only_temp):
            self.type('typed')
            main._save_open_text(self.host)
        with open(os.path.join(self.dir.name, 'temp', 'u', f'{self.tid}.json'), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['drafts'], {'0': 'typed'})


class TempSweep(HostCase):
    def test_the_stale_temp_files_are_swept_once_the_first_engine_is_ready(self):
        from whispernib.transcripts import media
        done = threading.Event()
        calls = []

        def sweep(*args, **kwargs):
            calls.append(threading.current_thread() is threading.main_thread())
            done.set()
            return 0

        host = self.host
        host._engine_lock = threading.Lock()
        host._engine_ready_callbacks = []
        host._arriving_engine = None
        host._show_reloading = mock.Mock()
        host.refresh_model_review = mock.Mock()
        host.attach_backend_notices = mock.Mock()
        host.reload_backend_if_pending = mock.Mock()
        with mock.patch.object(media, 'sweep_stale_temp', sweep):
            host._engine_loaded(FakeEngine(), None)
            self.assertTrue(done.wait(5.0), 'the sweep never ran')
        self.assertEqual(calls, [False], 'ran once, on a worker thread')

    def test_open_deletions_are_finished_by_the_program_itself_only(self):            # #358
        rec = os.path.join(self.dir.name, 'recordings')
        root = os.path.join(self.dir.name, 'transcripts')
        wav, tid = '20261201-100000-001.wav', '1a2b-3c'
        host = self.host
        host._engine_lock = threading.Lock()
        host._arriving_engine = None
        for name in ('_show_reloading', 'refresh_model_review', 'attach_backend_notices',
                     'reload_backend_if_pending'):
            setattr(host, name, mock.Mock())
        host._gui_job_connected = False
        host._connect_gui_jobs()
        host.settings_window = window = mock.Mock(name='window')
        self.addCleanup(folders._looked.discard, root)
        for ours, page_was_first in ((False, False), (True, True), (True, False)):
            with self.subTest(ours, page_was_first=page_was_first):
                window.reset_mock()
                (folders._looked.add if page_was_first else folders._looked.discard)(root)
                os.makedirs(rec, exist_ok=True)
                os.makedirs(os.path.join(root, tid), exist_ok=True)
                for path, text in ((os.path.join(rec, 'index.tsv'), f'{wav}\t1.00\tsecret\n'),
                                   (os.path.join(root, tid, folders.FILE_NAME), 'secret')):
                    with open(path, 'w', encoding='utf-8') as f:
                        f.write(text)
                    os.utime(path, (1, 1))
                main.record_delete._begin_note(rec, wav, ())
                folders._mark(os.path.join(root, tid), tid, [])
                host._engine_ready_callbacks = []
                host.finishes_deletions = ours
                with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': rec}), \
                        mock.patch.object(folders, 'transcripts_dir', return_value=root):
                    host._engine_loaded(FakeEngine(), None)
                    for thread in threading.enumerate():
                        if thread.name == 'transcript-temp-sweep':
                            thread.join(20)
                APP.processEvents()
                with open(os.path.join(rec, 'index.tsv'), encoding='utf-8') as f:
                    self.assertEqual('secret' in f.read(), not ours)
                self.assertEqual(os.path.exists(os.path.join(root, tid)), not ours or page_was_first)
                self.assertEqual(window.correction_state.reload.call_count, int(ours))

    def test_a_failing_sweep_never_reaches_the_user(self):
        from whispernib.transcripts import media
        with mock.patch.object(media, 'sweep_stale_temp', side_effect=OSError('denied')):
            main._sweep_transcript_temp()      # logged, not raised


class Actions(HostCase):
    def test_the_two_messages_open_the_model_settings(self):
        window = mock.Mock(name='settings window')
        self.host.settings_window = window
        self.host._components_ready = False
        self.host._switch_transcripts_to_local()
        self.host._download_transcripts_model()
        self.assertEqual(window.show_model_settings.call_count, 2)


class Entry(HostCase):
    def test_the_tray_opens_the_page_and_the_first_visit_builds_the_view(self):
        with mock.patch.object(main, 'Tray') as tray_class:
            self.host.update_controller = None
            self.host.create_tray_icon()
        kwargs = tray_class.call_args.kwargs
        self.assertEqual(kwargs['on_transcripts'], self.host.open_transcripts_page)
        window = mock.MagicMock(name='settings window')
        self.host.settings_window = window
        self.host.connect_window()
        window.transcriptsRequested.connect.assert_called_once_with(
            self.host._ensure_transcripts_view)


if __name__ == '__main__':
    unittest.main()
