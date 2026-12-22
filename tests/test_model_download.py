# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 22, the app side of the model download: after a verified download the engine is
rebuilt with no restart when the new file is the model in use. Also: the updater's copy of the
bundled model before it runs the app-only MSI (UpdateController.before_install).

The list itself (rows, states, download, cancel, 「使用」; 0.2.1 #65 replaced the 「下載模型」
button and its dialogs) is tests/test_model_list.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_download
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

from whisperwriter import main  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import update_ui  # noqa: E402
from whisperwriter import updater  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402


def pump(until, limit=500):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class AfterTheDownload(unittest.TestCase):
    """main.py: a model arrived -> the engine is rebuilt through the item 3 path, no restart."""

    def setUp(self):
        self.cm = patched_config(self)
        self.host = build_app(self)
        self.host.reload_backend = mock.Mock()
        self.cm.config['model_options']['use_api'] = False
        self.cm.config['model_options']['local']['backend'] = 'whispercpp'

    def model(self, folder, name='ggml-x.bin'):
        path = os.path.join(folder, name)
        with open(path, 'wb') as f:
            f.write(b'm')
        return path

    def test_a_new_model_that_becomes_the_one_in_use_rebuilds_the_engine(self):
        # no path set: the newest model of the models folder is the one in use
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.object(models, 'model_dirs', lambda environ=None: [t]):
            self.host.on_model_installed(self.model(t))
        self.host.reload_backend.assert_called_once_with()

    def test_a_new_model_while_another_is_configured_waits_for_use_and_apply(self):
        # 0.2.1 #65: 「使用」 and 套用 switch to it; the download alone rebuilds nothing
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.object(models, 'model_dirs', lambda environ=None: [t]):
            mine = self.model(t, 'ggml-mine.bin')
            os.utime(mine, (1, 1))
            self.cm.config['model_options']['whispercpp']['model_path'] = mine
            self.host.on_model_installed(self.model(t))
        self.host.reload_backend.assert_not_called()

    def test_api_mode_keeps_the_engine_as_it_is(self):
        self.cm.config['model_options']['use_api'] = True
        self.host.on_model_installed('/m/ggml-x.bin')
        self.host.reload_backend.assert_not_called()

    def test_the_window_gets_the_controller_of_its_model_list(self):
        window = mock.MagicMock()
        host = build_app(self, window)
        window.set_model_controller.assert_called_once_with(host.model_controller)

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
                    mock.patch.object(models, 'model_dirs', lambda environ=None: [t]):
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
        with mock.patch('whisperwriter.updater.installer_present', return_value=True), \
                mock.patch('whisperwriter.updater.launch_installer', side_effect=lambda *a, **k: (
                    self.order.append('helper') or SimpleNamespace(pid=1))), \
                mock.patch('whisperwriter.app_paths.log_dir', return_value=ctl.updates_dir), \
                contextlib.redirect_stdout(io.StringIO()):
            ctl.start_update()
            ctl.confirm()
            pump(lambda: self.quits or any('failed' in n or '失敗' in n for n in self.notes))

    def test_the_copy_runs_between_the_download_and_the_helper(self):
        ctl = self.make(lambda: self.order.append('copy'))
        self.run_update(ctl)
        self.assertEqual(self.order, ['download', 'copy', 'helper'])
        self.assertEqual(self.quits, [1])

    def test_it_is_made_again_when_the_update_waited_for_the_user(self):
        # #144: hours may have passed, and the settings applied meanwhile may name another model
        ctl = self.make(lambda: self.order.append('copy'))
        blockers = ['settings']
        ctl.find_blockers = lambda: list(blockers)
        ctl._look_timer.setInterval(1)
        ctl.stateChanged.connect(
            lambda: blockers.clear() if ctl.state == update_ui.WAITING else None)
        self.run_update(ctl)
        self.assertEqual(self.order, ['download', 'copy', 'copy', 'helper'])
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
                mock.patch('whisperwriter.updater.from_environment', return_value=(None, 'update token absent')):
            host.setup_updater()
        self.assertEqual(host.update_controller.before_install, host.preserve_model)


if __name__ == '__main__':
    unittest.main()
