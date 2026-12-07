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
        # A dialog a test leaves open would stay a visible top-level Modal for the later tests of
        # the process; test_semantic_modal clicks the primary button of every visible Modal, and
        # the list has no buttons since rc.6 (item 18b).
        self.addCleanup(self.ctl._close_progress)
        self.addCleanup(self.ctl._close_list)
        self.addCleanup(self.ctl._close_downloaded)      # #63: the finished download's dialog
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

    def test_a_file_that_is_not_the_release_offers_a_new_download(self):
        # (rc.6 item 16: presence alone no longer reads as 「已下載」; see VerifyingLocalModels)
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, F16), 'wb') as f:
            f.write(b'x')
        modal = self.open_list()
        self.assertTrue(pump(lambda: dict((r.key, b) for r, b in modal.rows)['f16'].isEnabled()))
        by_key = {r.key: b for r, b in modal.rows}
        self.assertEqual(by_key['f16'].text(), '重新下載')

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


MISMATCH_TEXT = '檔案與發布版本不符，建議重新下載'


class VerifyingLocalModels(Flow):
    """rc.6 item 16: opening the dialog hashes every local candidate on a worker thread and
    compares it with the release's SHA256SUMS.txt; each row says verifying / verified /
    mismatch / absent."""

    def put(self, name, data):
        os.makedirs(self.dir, exist_ok=True)
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def use_cache(self, hasher=None):
        calls = []

        def counting(path, cancel=None):
            calls.append((path, threading.get_ident()))
            return (hasher or models.sha256_file)(path, cancel)
        self.digests = models.DigestCache(hasher=counting)
        self.ctl.digests = self.digests
        return calls

    def settled(self, modal, *keys):
        return pump(lambda: all(modal.row_state(k) != 'verifying' for k in keys))

    def parts(self, modal, key):
        return modal.row_parts[key]

    def test_a_matching_file_is_verified_and_its_button_is_disabled(self):
        self.put(Q8, self.gh.model)
        self.use_cache()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        row = self.parts(modal, 'q8_0')
        self.assertEqual(modal.row_state('q8_0'), 'verified')
        self.assertEqual(row.button.text(), '已下載，已驗證')
        self.assertFalse(row.button.isEnabled())
        self.assertTrue(row.warning.isHidden())
        self.assertFalse(row.ring.isVisible())

    def test_a_file_that_differs_offers_a_new_download_and_warns(self):
        self.put(Q8, b'not the release' * 10)
        self.use_cache()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        row = self.parts(modal, 'q8_0')
        self.assertEqual(modal.row_state('q8_0'), 'mismatch')
        self.assertEqual(row.button.text(), '重新下載')
        self.assertTrue(row.button.isEnabled())
        self.assertFalse(row.warning.isHidden())
        self.assertIn(MISMATCH_TEXT, row.warning.text())
        self.assertFalse(row.ring.isVisible())

    def test_a_model_that_is_not_there_is_as_before(self):
        self.use_cache()
        modal = self.open_list()
        row = self.parts(modal, 'f16')
        self.assertEqual(modal.row_state('f16'), 'absent')
        self.assertEqual(row.button.text(), '下載')
        self.assertTrue(row.button.isEnabled())
        self.assertTrue(row.warning.isHidden())
        self.assertFalse(row.ring.isVisible())
        self.assertEqual(self.gh.served, 0)

    def test_the_rows_are_independent(self):
        self.put(Q8, self.gh.model)
        self.put(F16, b'wrong')
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0', 'f16'))
        self.assertEqual((modal.row_state('q8_0'), modal.row_state('f16')), ('verified', 'mismatch'))

    def test_while_it_hashes_the_row_shows_a_loader_and_the_button_is_disabled(self):
        self.put(Q8, self.gh.model)
        release = threading.Event()

        def slow(path, cancel=None):
            release.wait(10)
            return models.sha256_file(path, cancel)
        self.use_cache(slow)
        modal = self.open_list()
        pump(lambda: False, limit=20)
        row = self.parts(modal, 'q8_0')
        self.assertEqual(modal.row_state('q8_0'), 'verifying')
        self.assertTrue(row.ring.isVisible())
        self.assertTrue(row.ring.animation.state() == row.ring.animation.State.Running)
        self.assertFalse(row.button.isEnabled())
        self.assertIn('驗證中', row.note.text())
        release.set()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.assertFalse(row.ring.isVisible())
        self.assertNotEqual(row.ring.animation.state(), row.ring.animation.State.Running)

    def test_hashing_is_off_the_gui_thread(self):
        self.put(Q8, self.gh.model)
        calls = self.use_cache()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(calls[0][1], threading.get_ident())

    def test_an_unchanged_file_is_not_hashed_again(self):
        path = self.put(Q8, self.gh.model)
        calls = self.use_cache()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.ctl._close_list()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.assertEqual(modal.row_state('q8_0'), 'verified')
        self.assertEqual(len(calls), 1, 'the second opening used the cached digest')
        # a changed file (size or modification time) is hashed again
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.ctl._close_list()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.assertEqual(len(calls), 2)
        self.assertEqual(modal.row_state('q8_0'), 'verified')
        self.put(Q8, self.gh.model + b'!')
        self.ctl._close_list()
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.assertEqual(len(calls), 3)
        self.assertEqual(modal.row_state('q8_0'), 'mismatch')

    def test_the_full_msis_bundled_model_is_checked_too(self):
        # an rc.5 full install: the model is under the install dir; its variant.txt says which
        install = os.path.join(os.path.dirname(self.dir), 'install')
        bundled = os.path.join(install, 'models', models.BUNDLED_FILE)
        os.makedirs(os.path.dirname(bundled))
        with open(bundled, 'wb') as f:
            f.write(self.gh.model)
        with open(os.path.join(install, 'models', 'variant.txt'), 'w') as f:
            f.write('q8_0\n')
        with mock.patch.object(models, 'bundled_model_path', lambda frozen=None, executable=None: bundled), \
                mock.patch('app_paths.install_dir', lambda frozen=None, executable=None: install):
            modal = self.open_list()
            self.assertTrue(self.settled(modal, 'q8_0'))
        self.assertEqual(modal.row_state('q8_0'), 'verified')
        self.assertEqual(modal.row_state('f16'), 'absent')

    def test_a_release_that_cannot_be_compared_falls_back_to_present_but_unverified(self):
        self.put(Q8, self.gh.model)
        with mock.patch.object(models, 'fetch_expected',
                               side_effect=updater.UpdateError('sums unreachable')):
            modal = self.open_list()
            self.assertTrue(self.settled(modal, 'q8_0'))
        row = self.parts(modal, 'q8_0')
        self.assertEqual(modal.row_state('q8_0'), 'unverified')
        self.assertTrue(row.button.isEnabled())
        self.assertEqual(row.button.text(), '重新下載')
        self.assertIn('已下載', row.note.text())

    def test_closing_the_dialog_while_hashing_is_harmless(self):
        self.put(Q8, self.gh.model)
        release = threading.Event()

        def slow(path, cancel=None):
            release.wait(10)
            return models.sha256_file(path, cancel)
        self.use_cache(slow)
        self.open_list()
        self.ctl._close_list()
        release.set()
        pump(lambda: False, limit=30)
        self.assertIsNone(self.ctl.list_modal)

    def test_a_download_button_still_starts_the_download(self):
        modal = self.open_list()
        self.assertTrue(self.settled(modal, 'q8_0'))
        self.parts(modal, 'q8_0').button.click()
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.files(), [Q8])


class DialogPolish(Flow):
    """rc.6 item 18 (a), (b): the download buttons carry Phosphor download-simple; the list has
    no 「關閉」 button of its own (the window's own close and Escape are the way out)."""

    def test_the_download_buttons_carry_the_icon_in_every_state(self):
        os.makedirs(self.dir)
        with open(os.path.join(self.dir, F16), 'wb') as f:
            f.write(b'x')
        modal = self.open_list()
        self.assertTrue(pump(lambda: modal.row_state('f16') != 'verifying'))
        for remote, button in modal.rows:
            with self.subTest(model=remote.key):
                self.assertFalse(button.icon().isNull())
                self.assertFalse(button.iconSize().isEmpty())

    def test_the_icon_is_download_simple(self):
        import icons
        seen = []
        real = icons.icon

        def spy(name, *a, **kw):
            seen.append(name)
            return real(name, *a, **kw)
        with mock.patch.object(icons, 'icon', spy):
            self.open_list()
        self.assertEqual(set(seen), {'download-simple'})

    def test_the_icon_weight_follows_the_physical_size(self):
        import icons
        self.assertEqual(icons.weight_for(17, 1.0), 'regular')       # <= 20 px physical
        self.assertEqual(icons.weight_for(17, 1.5), 'thin')          # 25.5 px

    def test_the_list_has_no_close_button_and_no_empty_action_bar(self):
        modal = self.open_list()
        self.assertEqual(modal.buttons(), [])
        self.assertTrue(modal.actions.isHidden())
        self.assertFalse(hasattr(modal, 'close_button'))
        texts = [b.text() for b in modal.findChildren(update_ui.QPushButton)]
        self.assertNotIn('關閉', texts)

    def test_escape_closes_the_list(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        modal = self.open_list()
        QTest.keyClick(modal, Qt.Key_Escape)
        self.assertTrue(pump(lambda: self.ctl.list_modal is None))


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
