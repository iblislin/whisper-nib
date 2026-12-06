# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 22, the UI side of the model download: 「下載模型」 lists the models release, the user
picks one, the Progress-in-Modal downloads it (cancel works), and after a verified download the
engine is rebuilt with no restart. Also: the updater's copy of the bundled model before it runs
the app-only MSI (UpdateController.before_install).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_model_download

The GitHub side is test_models.FakeModelsRelease on 127.0.0.1; the token is a fake string.
"""
import contextlib
import hashlib
import io
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import main  # noqa: E402
import models  # noqa: E402
import update_ui  # noqa: E402
import updater  # noqa: E402
from semantic_qt import Progress  # noqa: E402
from semantic_qt.progress import ERROR  # noqa: E402
from test_models import F16, Q8, SENTINEL, FakeModelsRelease  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402


def pump(until, limit=500):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Flow(unittest.TestCase):
    def setUp(self):
        self.gh = FakeModelsRelease()
        self.addCleanup(self.gh.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, 'models')
        self.notes, self.installed = [], []
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=lambda m: None,
                                      api_base=self.gh.base)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.ctl = update_ui.ModelController(
            lambda: (self.client, 'enabled'), lambda t, m: self.notes.append(m),
            self.installed.append, models_dir=lambda: self.dir)
        # environ for "already downloaded": the models dir of this test
        self.patch = mock.patch.object(models, 'models_dir', lambda environ=None: self.dir)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def open_list(self):
        self.ctl.open_dialog()
        self.assertTrue(pump(lambda: self.ctl.list_modal is not None and self.ctl.list_modal.rows))
        return self.ctl.list_modal

    def pick(self, key='q8_0'):
        modal = self.open_list()
        button = next(b for r, b in modal.rows if r.key == key)
        button.click()

    def files(self):
        return sorted(os.listdir(self.dir)) if os.path.isdir(self.dir) else []

    def test_nothing_is_requested_until_the_button_is_clicked(self):
        self.assertEqual(self.gh.seen, [])
        self.assertIsNone(self.ctl.list_modal)

    def test_the_dialog_lists_the_models_with_size_and_description(self):
        self.gh.release['assets'][0]['size'] = 833_000_000      # what the release really lists
        modal = self.open_list()
        self.assertEqual([r.file for r, _ in modal.rows], [Q8, F16])
        texts = ' '.join(l.text() for l in modal.findChildren(update_ui.QLabel))
        self.assertIn(Q8, texts)
        self.assertIn('833 MB', texts)
        self.assertIn('1.00 GB', texts)                    # f16 reports 10**9
        self.assertIn('建議使用', texts)
        self.assertIn('準確度較高', texts)
        self.assertEqual(self.files(), [], 'listing downloads nothing')
        self.assertEqual(self.gh.served, 0)

    def test_the_recommended_model_is_the_primary_button(self):
        from semantic_qt.stylesheet import PRIMARY_VARIANT, VARIANT
        modal = self.open_list()
        by_key = {r.key: b for r, b in modal.rows}
        self.assertEqual(by_key['q8_0'].property(VARIANT), PRIMARY_VARIANT)
        self.assertNotEqual(by_key['f16'].property(VARIANT), PRIMARY_VARIANT)
        self.assertEqual(by_key['q8_0'].text(), '下載')

    def test_a_model_already_there_says_so_and_offers_a_new_download(self):
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, F16), 'wb') as f:
            f.write(b'x')
        modal = self.open_list()
        by_key = {r.key: b for r, b in modal.rows}
        self.assertEqual(by_key['f16'].text(), '重新下載')
        texts = ' '.join(l.text() for l in modal.findChildren(update_ui.QLabel))
        self.assertIn('已下載', texts)

    def test_picking_a_model_downloads_verifies_and_hands_it_over(self):
        self.pick()
        self.assertIsNone(self.ctl.list_modal, 'the list gives way to the progress')
        self.assertIsNotNone(self.ctl.progress_modal)
        self.assertTrue(pump(lambda: self.installed))
        final = os.path.join(self.dir, Q8)
        self.assertEqual(self.installed, [final])
        with open(final, 'rb') as f:
            self.assertEqual(f.read(), self.gh.model)
        self.assertEqual(self.files(), [Q8])
        self.assertIsNone(self.ctl.progress_modal)
        self.assertFalse(self.ctl.downloading)
        self.assertIn(Q8, self.notes[-1])
        self.assertIn('已下載完成', self.notes[-1])

    def test_the_download_runs_off_the_gui_thread(self):
        seen = []
        real = models.download_model

        def spy(*a, **kw):
            seen.append(threading.get_ident())
            return real(*a, **kw)

        with mock.patch.object(models, 'download_model', spy):
            self.pick()
            self.assertTrue(pump(lambda: self.installed))
        self.assertNotEqual(seen[0], threading.get_ident())

    def test_the_progress_modal_shows_bytes(self):
        self.pick()
        modal = self.ctl.progress_modal
        self.ctl.on_download_progress(2 * 1024 * 1024, 4 * 1024 * 1024)
        progress = modal.findChild(Progress)
        self.assertEqual(progress.percent(), 50)
        self.assertEqual(progress.label_text(), '已下載 2.0 / 4.0 MB')
        pump(lambda: self.installed)

    def test_cancel_in_the_modal_leaves_no_file_and_does_not_reload(self):
        self.gh.model = b'Q' * (3 * updater.CHUNK)
        self.gh.release['assets'][0]['size'] = len(self.gh.model)
        self.gh.sums = f'{hashlib.sha256(self.gh.model).hexdigest()}  {Q8}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)
        self.pick()
        modal = self.ctl.progress_modal
        event = self.ctl.cancel_event
        cancel = next(b for b in modal.buttons() if b.text() == '取消')
        cancel.click()
        self.assertTrue(event.is_set())
        self.assertTrue(pump(lambda: not self.ctl.downloading))
        self.assertEqual(self.installed, [])
        self.assertEqual(self.files(), [])
        self.assertIsNone(self.ctl.progress_modal)
        self.assertIn('已取消下載', self.notes[-1])

    def test_a_failed_download_shows_the_reason_in_red_and_keeps_nothing(self):
        self.gh.close()
        self.gh = FakeModelsRelease(sums_ok=False)
        self.addCleanup(self.gh.close)
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=lambda m: None,
                                      api_base=self.gh.base)
        self.pick()
        modal = self.ctl.progress_modal
        self.assertTrue(pump(lambda: self.notes))
        progress = modal.findChild(Progress)
        self.assertEqual(progress.state(), ERROR)
        self.assertIn('SHA-256', progress.label_text())
        self.assertEqual([b.text() for b in modal.buttons()], ['關閉'])
        self.assertEqual(self.installed, [])
        self.assertEqual(self.files(), [])
        self.assertIn('下載失敗', self.notes[-1])
        self.assertNotIn(SENTINEL, self.out.getvalue() + ' '.join(self.notes) + progress.label_text())

    def test_a_failed_listing_says_why_and_offers_nothing(self):
        self.gh.tag_status = 401
        self.ctl.open_dialog()
        modal = self.ctl.list_modal
        self.assertTrue(pump(lambda: modal.message.isVisible() and '401' in modal.message.text()))
        self.assertEqual(modal.rows, [])
        self.assertNotIn(SENTINEL, modal.message.text())

    def test_a_build_without_the_token_says_so_and_where_to_put_a_model(self):
        ctl = update_ui.ModelController(lambda: (None, 'update token absent'),
                                        lambda t, m: None, lambda p: None,
                                        models_dir=lambda: self.dir)
        ctl.open_dialog()
        self.addCleanup(ctl._close_list)
        text = ctl.list_modal.message.text()
        self.assertIn('update token absent', text)
        self.assertIn(self.dir, text)
        self.assertEqual(ctl.list_modal.rows, [])
        self.assertEqual(self.gh.seen, [])

    def test_a_second_click_while_downloading_shows_the_running_one(self):
        self.gh.model = b'Q' * (3 * updater.CHUNK)
        self.gh.release['assets'][0]['size'] = len(self.gh.model)
        self.gh.sums = f'{hashlib.sha256(self.gh.model).hexdigest()}  {Q8}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)
        self.pick()
        modal = self.ctl.progress_modal
        self.ctl.open_dialog()
        self.assertIs(self.ctl.progress_modal, modal)
        self.assertIsNone(self.ctl.list_modal)
        self.assertTrue(pump(lambda: self.installed))


class AfterTheDownload(unittest.TestCase):
    """main.py: a model arrived -> the engine is rebuilt through the item 3 path, no restart."""

    def setUp(self):
        self.cm = patched_config(self)
        self.host = build_app(self)
        self.host.reload_backend = mock.Mock()
        self.cm.config['model_options']['use_api'] = False
        self.cm.config['model_options']['local']['backend'] = 'whispercpp'

    def test_a_new_model_rebuilds_the_engine(self):
        self.host.on_model_installed('/m/ggml-x.bin')
        self.host.reload_backend.assert_called_once_with()

    def test_api_mode_keeps_the_engine_as_it_is(self):
        self.cm.config['model_options']['use_api'] = True
        self.host.on_model_installed('/m/ggml-x.bin')
        self.host.reload_backend.assert_not_called()

    def test_the_window_button_opens_the_model_dialog(self):
        window = mock.MagicMock()
        host = build_app(self, window)
        window.downloadModelRequested.connect.assert_called_once_with(host.model_controller.open_dialog)

    def test_the_model_client_is_the_updaters_token_client(self):
        self.assertIs(self.host.model_controller.client_factory, updater.client_from_environment)

    def test_the_reload_picks_up_the_new_file_without_a_restart(self):
        # the whole chain: a rebuild on the worker thread builds an engine from the resolver
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, 'ggml-breeze-turbo-r32-q8_0.bin')
            with open(path, 'wb') as f:
                f.write(b'm')
            built = []
            host = build_app(self)
            host.local_model = None
            host.result_thread = None
            host.attach_backend_notices = mock.Mock()
            with mock.patch.object(main, 'create_local_model',
                                   side_effect=lambda: built.append(models.resolve_model(
                                       None, environ={'LOCALAPPDATA': t}).path) or object()), \
                    mock.patch.object(models, 'models_dir', lambda environ=None: t):
                host.on_model_installed(path)
                self.assertTrue(pump(lambda: built))
                self.assertTrue(pump(lambda: not host._backend_reloading))
            self.assertEqual(built, [path])


class BeforeTheUpgrade(unittest.TestCase):
    """The copy of the bundled model happens after the MSI is verified and before the helper
    runs it; a failed copy stops the update."""

    def make(self, before_install):
        self.notes, self.quits, self.order = [], [], []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        upd = SimpleNamespace(installed='0.2.0')
        upd.download = lambda update, dest, progress=None, cancel=None: (
            self.order.append('download') or '/x/WhisperWriter-zhTW-0.2.1-app.msi')
        ctl = update_ui.UpdateController(lambda t, m: self.notes.append(m), lambda: self.quits.append(1),
                                         auto_check=False, upd=upd, updates_dir=tmp.name,
                                         before_install=before_install)
        ctl.pending = SimpleNamespace(version='0.2.1', size=3, html_url='u',
                                      msi={'name': 'WhisperWriter-zhTW-0.2.1-app.msi'})
        return ctl

    def run_update(self, ctl):
        with mock.patch.object(update_ui, 'confirm_update', return_value=True), \
                mock.patch('updater.launch_helper', side_effect=lambda *a, **k: (
                    self.order.append('helper') or SimpleNamespace(pid=1))), \
                contextlib.redirect_stdout(io.StringIO()):
            ctl.start_update()
            pump(lambda: self.quits or any('failed' in n or '失敗' in n for n in self.notes))
            ctl._close_progress()

    def test_the_copy_runs_between_the_download_and_the_helper(self):
        ctl = self.make(lambda: self.order.append('copy'))
        self.run_update(ctl)
        self.assertEqual(self.order, ['download', 'copy', 'helper'])
        self.assertEqual(self.quits, [1])

    def test_it_runs_on_the_worker_thread(self):
        seen = []
        ctl = self.make(lambda: seen.append(threading.get_ident()))
        self.run_update(ctl)
        self.assertNotEqual(seen[0], threading.get_ident())

    def test_a_failed_copy_stops_the_update_and_says_why(self):
        def fail():
            raise updater.UpdateError('磁碟空間不足')

        ctl = self.make(fail)
        self.run_update(ctl)
        self.assertEqual(self.order, ['download'], 'the installer never ran')
        self.assertEqual(self.quits, [])
        self.assertIn('磁碟空間不足', self.notes[-1])

    def test_main_wires_the_real_copy(self):
        cm = patched_config(self)
        cm.config['model_options']['whispercpp']['model_path'] = models.BUNDLED_RELATIVE
        host = build_app(self)
        with mock.patch.object(models, 'preserve_bundled_model') as preserve:
            host.preserve_model()
        configured = preserve.call_args.args[0]
        self.assertEqual(configured, models.BUNDLED_RELATIVE)

    def test_the_frozen_app_hands_the_updater_the_copy_step(self):
        patched_config(self)
        host = build_app(self)
        with mock.patch.object(main.app_paths, 'is_frozen', return_value=True), \
                mock.patch('updater.from_environment', return_value=(None, 'update token absent')):
            host.setup_updater()
        self.assertEqual(host.update_controller.before_install, host.preserve_model)


if __name__ == '__main__':
    unittest.main()
