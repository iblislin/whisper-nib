# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#62: a model that fails to load is verified and reported, never replaced -- the app side.

- main.py: a failed first load or rebuild is diagnosed on a worker thread (model_check); the
  notice and the 「狀態」 page say which file is corrupt; nothing switches model or writes the
  configuration by itself; the status page offers 「重新下載這個模型」 and 「開啟設定」;
- update_ui.ModelController.redownload replaces the failing file in place (.part, then rename).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_failure

Temp directories only; the GitHub side is test_models.FakeModelsRelease on 127.0.0.1; the engine
failure is a raised error, no whisper-server is started.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import main  # noqa: E402
from whispernib import model_check  # noqa: E402
from whispernib import models  # noqa: E402
from whispernib import update_ui  # noqa: E402
from whispernib import updater  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402
from test_models import Q8, SENTINEL, FakeModelsRelease  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402

ERROR = RuntimeError('whisper-server exited with code 3221226505 while loading the model')


def pump(until, limit=800):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Scene(unittest.TestCase):
    """A models folder in a temp dir, the fake release, a client for it."""

    def setUp(self):
        self.gh = FakeModelsRelease()
        self.addCleanup(self.gh.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.dir = os.path.join(self.root, 'models')
        os.makedirs(self.dir)
        self.client = updater.Updater(SENTINEL, '0.2.1', 'app', log=lambda m: None,
                                      api_base=self.gh.base)
        out = io.StringIO()
        self.out = out
        redirect = contextlib.redirect_stdout(out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        patch = mock.patch.object(models, 'model_dirs', lambda environ=None: [self.dir])
        patch.start()
        self.addCleanup(patch.stop)
        self.cache = models.DigestCache()
        patch = mock.patch.object(models, 'DIGESTS', self.cache)
        patch.start()
        self.addCleanup(patch.stop)
        # #233: nothing stored by an earlier test is reused
        patch = mock.patch.object(models, 'RELEASE_CACHE', models.ResponseCache())
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, name, data, folder=None):
        path = os.path.join(folder or self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        return path


class FakeRunner:
    """host._run_off_gui without a thread: remembers the work, runs it on demand."""

    def __init__(self):
        self.jobs = []

    def __call__(self, work, done):
        self.jobs.append((work, done))

    def run_all(self):
        jobs, self.jobs = self.jobs, []
        for work, done in jobs:
            result, error = None, None
            try:
                result = work()
            except Exception as exc:    # noqa: BLE001
                error = exc
            done(result, error)


class HostScene(Scene):
    """main.py's host with a fake worker, and a configuration of the whisper.cpp engine."""

    def setUp(self):
        super().setUp()
        self.cm = patched_config(self)
        options = self.cm.config['model_options']
        options['use_api'] = False
        options['local']['backend'] = 'whispercpp'
        self.options = options
        self.host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(self.host)
        self.notes = []
        self.host.notify = lambda title, text: self.notes.append(text)
        self.host.update_tray_status = mock.Mock()
        self.host.tray = mock.Mock()
        self.host.settings_window = mock.MagicMock()
        self.host.attach_backend_notices = mock.Mock()
        self.host.refresh_model_review = mock.Mock()
        self.host.reload_backend_if_pending = mock.Mock()
        self.host._engine_loading = True
        self.host._engine_ready_callbacks = []
        self.host._engine_lock = threading.Lock()
        self.host.update_controller = None
        self.runner = FakeRunner()
        self.host._run_off_gui = self.runner
        patch = mock.patch.object(updater, 'client_from_environment',
                                  lambda *a, **k: (self.client, 'enabled'))
        patch.start()
        self.addCleanup(patch.stop)
        there = mock.patch.object(main.shipped_files, 'missing', return_value=[])
        there.start()                   # whisper-server, wherever this runs
        self.addCleanup(there.stop)

    def configure(self, path):
        self.options['whispercpp']['model_path'] = path
        self.config_before = repr(self.cm.config)


class FailedLoad(HostScene):
    """main.py: the engine did not load; the file is verified; the user is told, nothing else."""

    def load_fails(self):
        self.host._engine_loaded(None, ERROR)
        self.runner.run_all()

    def test_a_truncated_model_is_reported_as_corrupt_after_the_first_notice(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.host._engine_loaded(None, ERROR)
        first = list(self.notes)
        self.assertEqual(len(first), 1, 'the immediate notice is the engine failure, as before')
        self.assertIn('3221226505', first[0])
        self.runner.run_all()
        self.assertEqual(self.notes[1], f'模型檔 {Q8} 已損毀（檢查碼不符）')

    def test_the_check_runs_on_the_worker_not_the_gui_thread(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        seen = []
        real = model_check.diagnose

        def spy(*a, **kw):
            seen.append(threading.get_ident())
            return real(*a, **kw)

        self.host._engine_loaded(None, ERROR)
        self.assertEqual(len(self.runner.jobs), 1)
        with mock.patch.object(model_check, 'diagnose', spy):
            work, done = self.runner.jobs[0]
            thread = threading.Thread(target=lambda: seen.append(('result', work())))
            thread.start()
            thread.join()
        self.assertNotEqual(seen[0], threading.get_ident())

    def test_the_status_facts_carry_the_text_and_the_actions(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.load_fails()
        failure = self.host.status_facts()['engine_failure']
        self.assertEqual(failure['text'], f'模型檔 {Q8} 已損毀（檢查碼不符）')
        self.assertTrue(failure['redownload'])

    def test_before_the_check_finishes_the_status_page_shows_the_error_text(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.host._engine_loaded(None, ERROR)
        failure = self.host.status_facts()['engine_failure']
        self.assertIn('3221226505', failure['text'])
        self.assertFalse(failure['redownload'])

    def test_an_intact_file_reports_the_load_error_and_offers_no_download(self):
        path = self.write(Q8, self.gh.model)
        self.configure(path)
        self.load_fails()
        failure = self.host.status_facts()['engine_failure']
        self.assertTrue(failure['text'].startswith(f'無法載入 {Q8}：'))
        self.assertFalse(failure['redownload'])

    def test_a_model_outside_the_catalogue_is_not_hashed_and_adds_no_second_notice(self):
        path = self.write('ggml-my-own.bin', b'Z' * 321)
        self.configure(path)
        calls = []
        self.cache._hasher = lambda p, c: calls.append(p)
        self.load_fails()
        self.assertEqual(calls, [])
        self.assertEqual(len(self.notes), 1)
        failure = self.host.status_facts()['engine_failure']
        self.assertIn('3221226505', failure['text'])
        self.assertFalse(failure['redownload'])

    def test_no_token_means_cannot_verify_and_the_download_is_still_offered(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        with mock.patch.object(updater, 'client_from_environment',
                               lambda *a, **k: (None, 'update token absent')):
            self.load_fails()
        failure = self.host.status_facts()['engine_failure']
        self.assertIn('無法驗證', failure['text'])
        self.assertTrue(failure['redownload'])

    def test_nothing_is_switched_or_written(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.host.reload_backend = mock.Mock()
        with mock.patch.object(main.ConfigManager, 'save_config') as save:
            self.load_fails()
        save.assert_not_called()
        self.host.reload_backend.assert_not_called()
        self.assertEqual(repr(self.cm.config), self.config_before)
        self.assertEqual(self.options['whispercpp']['model_path'], path)

    def test_a_good_rebuild_clears_the_failure(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.load_fails()
        self.host._backend_reloading = True
        self.host._show_reloading = mock.Mock()
        self.host._engine_rebuilt('ENGINE', None)
        self.assertIsNone(self.host.status_facts().get('engine_failure'))

    def test_a_failed_rebuild_is_diagnosed_too(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.host._backend_reloading = True
        self.host._show_reloading = mock.Mock()
        self.host._engine_rebuilt(None, ERROR)
        self.runner.run_all()
        self.assertEqual(self.notes[-1], f'模型檔 {Q8} 已損毀（檢查碼不符）')

    def test_a_check_that_comes_back_after_a_rebuild_started_is_dropped(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.host._engine_loaded(None, ERROR)
        self.host._engine_error = None          # a rebuild succeeded meanwhile
        self.runner.run_all()
        self.assertEqual(len(self.notes), 1)
        self.assertIsNone(self.host.status_facts().get('engine_failure'))

    def test_api_mode_is_not_checked(self):
        self.options['use_api'] = True
        self.host._engine_loaded(None, ERROR)
        self.assertEqual(self.runner.jobs, [])

    def test_the_redownload_action_asks_the_controller_for_the_failing_file(self):
        path = self.write(Q8, self.gh.model[:1000])
        self.configure(path)
        self.load_fails()
        self.host.model_controller = mock.Mock()
        self.host.settings_window = mock.Mock()
        self.host.redownload_failed_model()
        self.host.model_controller.redownload.assert_called_once_with('q8_0', path)
        # 0.2.1 #65: the progress is the model list's row, so the window opens there
        self.host.settings_window.show_model_settings.assert_called_once_with()

    def test_the_redownload_action_without_a_diagnosis_does_nothing(self):
        self.host.model_controller = mock.Mock()
        self.host.redownload_failed_model()
        self.host.model_controller.redownload.assert_not_called()


class NotTheFile(HostScene):
    """#517: the failure has a cause of its own. Nobody looks at the file or asks the release."""

    def errors(self):
        return (wcpp.ServerNotOurs(), wcpp.PortsHeld(), wcpp.PortsLost(), wcpp.NotStarted('no such program'))

    def assertOnlyTheFirstMessage(self, error):
        self.runner.run_all()
        text = f'無法載入轉寫引擎：{error}'
        self.assertEqual(self.notes, [text])
        self.assertEqual(self.gh.seen, [], 'no question to the release')
        self.assertEqual(self.host.status_facts()['engine_failure'], {'text': text, 'redownload': False})

    def test_one_message_and_it_stays(self):
        # (this file IS damaged: even so it is not what failed)
        self.configure(self.write(Q8, self.gh.model[:1000]))
        for error in self.errors():
            with self.subTest(type(error).__name__):
                self.notes.clear()
                self.host._engine_loaded(None, error)
                self.assertOnlyTheFirstMessage(error)

    def test_after_a_rebuild_too(self):
        self.configure(self.write(Q8, self.gh.model))
        self.host._show_reloading = mock.Mock()
        self.host._engine_loading = False
        error = wcpp.ServerNotOurs()
        self.host._engine_rebuilt(None, error)
        self.assertOnlyTheFirstMessage(error)

    def test_beside_an_engine_that_runs(self):
        good = self.write('ggml-other-f16.bin', b'good')
        bad = self.write(Q8, self.gh.model[:1000])
        self.configure(good)
        engine = mock.Mock(spec=['opts', 'running_model', 'failed_model', 'preview'],
                           opts={'model_path': bad, 'selected_model': good}, running_model=good,
                           failed_model=(bad, wcpp.PortsLost()), preview=None)
        self.host._engine_loaded(engine, None)
        self.runner.run_all()
        self.assertEqual((self.notes, self.gh.seen, self.host.status_facts()['engine_failure']), ([], [], None))


class TheFileAfterAll(HostScene):
    """The control of NotTheFile: a server that died while it loaded the model still leads to the check."""

    def after(self, path):
        self.configure(path)
        self.host._engine_loaded(None, wcpp.ServerDied('whisper-server exited with code 3'))
        self.assertEqual(len(self.runner.jobs), 1)
        self.runner.run_all()
        return self.host.status_facts()['engine_failure']

    def test_a_damaged_file(self):
        self.assertEqual(self.after(self.write(Q8, self.gh.model[:1000])),
                         {'text': f'模型檔 {Q8} 已損毀（檢查碼不符）', 'redownload': True})
        self.assertEqual(len(self.notes), 2)

    def test_the_file_of_another_version(self):
        # whole, and of the same size: only its checksum is not the release's
        self.assertEqual(self.after(self.write(Q8, b'R' * len(self.gh.model))),
                         {'text': f'模型檔 {Q8} 已損毀（檢查碼不符）', 'redownload': True})
        self.assertEqual(len(self.notes), 2)

    def test_a_file_that_is_missing_when_the_check_comes(self):
        path = self.write(Q8, self.gh.model)
        self.configure(path)
        self.host._engine_loaded(None, wcpp.ServerDied('whisper-server exited with code 3'))
        self.assertEqual(len(self.runner.jobs), 1)
        os.unlink(path)
        self.runner.run_all()
        self.assertEqual(self.host._engine_diagnosis.kind, model_check.OTHER)
        self.assertEqual(len(self.notes), 1)
        self.assertFalse(self.host.status_facts()['engine_failure']['redownload'])


class DamagedFileBesideAGoodOne(HostScene):
    """#208: the live preview's q8_0 file does not load and the engine runs the selected f16: the
    check is about the q8_0 file, and dictation goes on."""
    F16 = Q8.replace('q8_0', 'f16')

    def setUp(self):
        super().setUp()
        self.good = self.write(self.F16, b'good')
        self.bad = self.write(Q8, self.gh.model[:1000])
        self.configure(self.good)
        self.engine = mock.Mock(spec=['opts', 'running_model', 'failed_model', 'preview'],
                                opts={'model_path': self.bad, 'selected_model': self.good},
                                running_model=self.good, failed_model=(self.bad, ERROR), preview=None)

    def loads(self, engine):
        self.host._engine_loaded(engine, None)
        self.runner.run_all()

    def failure(self):
        return self.host.status_facts()['engine_failure']

    def test_the_damaged_file_is_named_and_offered_again(self):
        self.host._engine_loaded(self.engine, None)
        self.assertEqual((self.notes, self.failure()), ([], None), 'nothing before it is checked')
        self.runner.run_all()
        text = f'模型檔 {Q8} 已損毀（檢查碼不符）'
        self.assertEqual(self.notes, [text])
        self.assertEqual(self.failure(), {'text': text, 'redownload': True})
        self.host.model_controller = mock.Mock()
        self.host.redownload_failed_model()
        self.host.model_controller.redownload.assert_called_once_with('q8_0', self.bad)

    def test_a_rebuild_checks_it_too_and_a_good_one_clears_it(self):
        self.host._show_reloading = mock.Mock()
        self.host._engine_loading = False
        self.host._engine_rebuilt(self.engine, None)
        self.runner.run_all()
        self.assertTrue(self.failure()['redownload'])
        self.engine.failed_model = None
        self.host._engine_rebuilt(self.engine, None)
        self.assertEqual((self.runner.jobs, self.failure()), ([], None))

    def test_the_new_file_starts_the_engine_again(self):
        self.cm.config['misc']['whisper_stream_preview'] = True
        self.loads(self.engine)
        self.host.reload_backend = mock.Mock()
        self.host.on_model_installed(self.bad)
        self.host.reload_backend.assert_called_once_with()

    def test_a_file_that_vanished_says_nothing(self):
        os.unlink(self.bad)
        self.loads(self.engine)
        self.assertEqual((self.notes, self.failure()), ([], None))


class Redownload(Scene):
    """update_ui.ModelController.redownload: replace the failing file in place."""

    def setUp(self):
        super().setUp()
        self.notes, self.installed = [], []
        self.ctl = update_ui.ModelController(
            lambda: (self.client, 'enabled'), lambda t, m: self.notes.append(m),
            self.installed.append, models_dir=lambda: self.dir)
        self.addCleanup(self.ctl.shutdown)

    def test_the_failing_file_is_replaced_under_its_own_name_and_folder(self):
        elsewhere = os.path.join(self.root, 'my models')
        path = self.write('ggml-copy.bin', b'X' * 40, folder=elsewhere)
        self.ctl.redownload('q8_0', path)
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.installed, [path])
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), self.gh.model)
        self.assertEqual(os.listdir(elsewhere), ['ggml-copy.bin'], 'no .part, no second copy')
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_download_that_fails_leaves_the_corrupt_file_untouched(self):
        self.gh.sums = f'{"0" * 64}  {Q8}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)
        path = self.write(Q8, b'X' * 40)
        self.ctl.redownload('q8_0', path)
        self.assertTrue(pump(lambda: any('下載失敗' in n for n in self.notes)))
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'X' * 40)
        self.assertEqual(os.listdir(self.dir), [Q8])
        self.assertEqual(self.installed, [])

    def test_an_unrelated_part_file_in_that_folder_is_not_swept(self):
        path = self.write(Q8, b'X' * 40)
        other = self.write('someone-elses.part', b'keep me')
        self.ctl.redownload('q8_0', path)
        self.assertTrue(pump(lambda: self.installed))
        self.assertTrue(os.path.exists(other))

    def test_a_build_without_the_token_says_so(self):
        ctl = update_ui.ModelController(
            lambda: (None, 'update token absent'), lambda t, m: self.notes.append(m),
            self.installed.append, models_dir=lambda: self.dir)
        ctl.redownload('q8_0', os.path.join(self.dir, Q8))
        self.assertIn('update token absent', self.notes[-1])
        self.assertEqual(self.installed, [])

    def test_a_release_that_cannot_be_listed_says_so(self):
        self.gh.tag_status = 401
        self.ctl.redownload('q8_0', os.path.join(self.dir, Q8))
        self.assertTrue(pump(lambda: self.notes))
        self.assertIn('401', self.notes[-1])
        self.assertNotIn(SENTINEL, ' '.join(self.notes))

    def test_the_replaced_file_is_verified_good_afterwards(self):
        path = self.write(Q8, self.gh.model[:900])
        self.ctl.redownload('q8_0', path)
        self.assertTrue(pump(lambda: self.installed))
        found = model_check.diagnose(path, ERROR, lambda: (self.client, 'enabled'),
                                     cache=models.DigestCache())
        self.assertEqual(found.kind, model_check.LOAD_FAILED)


class StatusPageNotice(unittest.TestCase):
    """ui.status_page / ui.app_window: the failed-engine notice and its two actions."""

    def setUp(self):
        from test_app_window import build
        self.window = build(self)
        self.page = self.window.status_page

    def show(self, failure):
        self.page.set_facts_provider(lambda: {'engine_failure': failure})
        self.page.refresh_facts()

    def test_no_failure_no_notice(self):
        self.show(None)
        self.assertTrue(self.page.failure_message.isHidden())

    def test_the_text_and_both_actions_are_shown(self):
        self.show({'text': f'模型檔 {Q8} 已損毀（檢查碼不符）', 'redownload': True})
        self.assertFalse(self.page.failure_message.isHidden())
        self.assertEqual(self.page.failure_message.text(), f'模型檔 {Q8} 已損毀（檢查碼不符）')
        self.assertEqual(self.page.redownload_button.text(), '重新下載這個模型')
        self.assertFalse(self.page.redownload_button.isHidden())
        self.assertEqual(self.page.failure_settings_button.text(), '開啟設定')

    def test_an_error_text_is_shown_as_text_not_markup(self):
        self.show({'text': 'failed: <b>x</b>', 'redownload': False})
        self.assertFalse(self.page.failure_message.is_rich())
        [label] = self.page.failure_message.findChildren(QLabel)
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', label.text())

    def test_a_model_that_is_not_the_catalogues_has_no_download_action(self):
        self.show({'text': 'x', 'redownload': False})
        self.assertTrue(self.page.redownload_button.isHidden())
        self.assertFalse(self.page.failure_settings_button.isHidden())

    def test_the_notice_goes_away_when_the_failure_does(self):
        self.show({'text': 'x', 'redownload': True})
        self.show(None)
        self.assertTrue(self.page.failure_message.isHidden())

    def test_the_download_action_reaches_the_window_signal(self):
        seen = []
        self.window.redownloadModelRequested.connect(lambda: seen.append(1))
        self.show({'text': 'x', 'redownload': True})
        self.page.redownload_button.click()
        self.assertEqual(seen, [1])

    def test_open_settings_switches_to_the_model_tab(self):
        self.show({'text': 'x', 'redownload': False})
        self.page.failure_settings_button.click()
        self.assertEqual(self.window.tabs.currentIndex(),
                         self.window.tabs.indexOf(self.window.tab_pages['model_options']))

    def test_the_host_listens_for_the_download_action(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = mock.MagicMock()
        host.connect_window()
        host.settings_window.redownloadModelRequested.connect.assert_called_once_with(
            host.redownload_failed_model)


if __name__ == '__main__':
    unittest.main()
