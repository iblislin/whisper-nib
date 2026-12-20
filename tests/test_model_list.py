# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #65: the model download lives in the settings' Model tab, as the list 「可用的模型」 right
under the whisper.cpp model path (ui/model_list.py), driven by update_ui.ModelController.

- one row per catalogue model (models.MODEL_ASSETS): name, size, state (未下載／下載中 %／已下載／
  使用中／檢查碼不符) and one action (下載／取消／使用);
- the download runs inside the row, on a worker thread, and can be cancelled there;
- 「使用」 fills the model path field; nothing is written before 套用, and 套用 rebuilds the
  engine once (the field's apply level, reload_backend);
- with no path set, the row 「使用中」 is the model models.resolve_model picks;
- under the list: the download folder and 「開啟資料夾」;
- the 狀態 page has no 「下載模型」 button any more; its no-model notice opens this tab.

The GitHub side is test_models.FakeModelsRelease on 127.0.0.1 (a fake token): nothing real is
ever downloaded, and every folder is a temporary one.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_model_list
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import os
import shutil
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
from PySide6.QtWidgets import QApplication, QGridLayout  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import models  # noqa: E402
from whisperwriter import update_ui  # noqa: E402
from whisperwriter import updater  # noqa: E402
from test_models import F16, Q8, SENTINEL, FakeModelsRelease  # noqa: E402
from wait_support import assert_within  # noqa: E402

MODEL_PATH = ('model_options', 'whispercpp', 'model_path')


def pump(until, limit=500):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Temp(unittest.TestCase):
    """A temporary models folder (models.models_dir patched to it) and a fake release."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dir = os.path.join(self.root, 'models')
        patch = mock.patch.object(models, 'model_dirs', lambda environ=None: [self.dir])
        patch.start()
        self.addCleanup(patch.stop)
        # never an rc.5 install's bundled model of the machine running the tests
        bundled = os.path.join(self.root, 'install', 'models', models.BUNDLED_FILE)
        for name, value in (('bundled_model_path', lambda frozen=None, executable=None: bundled),
                            ('bundled_model_paths', lambda frozen=None, executable=None: [bundled])):
            p = mock.patch.object(models, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.gh = FakeModelsRelease()
        self.addCleanup(self.gh.close)
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=lambda m: None,
                                      api_base=self.gh.base)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def put(self, name, data, folder=None):
        folder = folder or self.dir
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def files(self):
        return sorted(os.listdir(self.dir)) if os.path.isdir(self.dir) else []

    def slow_model(self):
        """A model whose download is still running when the test looks, however long the test's
        own thread is held up (#185): the fake release stops after the first block and sends the
        rest only when `let_it_finish()` is called. (Three blocks over localhost took a few
        milliseconds, so a stalled GUI thread saw the download END between its two clicks.)
        The gate is opened in a cleanup, so a test that never opens it does not hang the server."""
        self.gh.model = b'Q' * (3 * updater.CHUNK)
        self.gh.hold = threading.Event()
        self.addCleanup(self.gh.hold.set)           # runs before gh.close: no handler stays blocked
        self.gh.release['assets'][0]['size'] = len(self.gh.model)
        self.gh.sums = f'{hashlib.sha256(self.gh.model).hexdigest()}  {Q8}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)

    def let_it_finish(self):
        """Send the rest of a `slow_model`: the download can end now (or, after a cancel, hang up)."""
        self.gh.hold.set()


class ControllerCase(Temp):
    def setUp(self):
        super().setUp()
        self.notes, self.installed = [], []
        self.ctl = self.controller()

    def controller(self, factory=None):
        ctl = update_ui.ModelController(
            factory or (lambda: (self.client, 'enabled')), lambda t, m: self.notes.append(m),
            self.installed.append, models_dir=lambda: self.dir,
            digests=models.DigestCache())
        self.addCleanup(ctl.shutdown)
        return ctl

    def listed(self):
        self.ctl.ensure_listing()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))


class Listing(ControllerCase):
    def test_nothing_is_requested_until_the_list_asks(self):
        self.assertEqual(self.gh.seen, [])
        self.assertIsNone(self.ctl.listing)

    def test_the_listing_is_fetched_once(self):
        self.listed()
        self.ctl.ensure_listing()
        pump(lambda: False, limit=10)
        tags = [p for p, _a in self.gh.seen if 'tags/' in p]
        self.assertEqual(len(tags), len(models.ROUNDS))        # one release per round, once
        self.assertEqual([r.key for r in self.ctl.listing.models], ['q8_0', 'f16'])

    def test_a_failed_listing_is_kept_as_its_reason_and_retried_later(self):
        self.gh.tag_status = 401
        self.ctl.ensure_listing()
        self.assertTrue(pump(lambda: self.ctl.list_error))
        self.assertIn('401', self.ctl.list_error)
        self.assertNotIn(SENTINEL, self.ctl.list_error)
        self.gh.tag_status = 200
        self.ctl.ensure_listing()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertIsNone(self.ctl.list_error)

    def test_a_build_without_the_token_says_so_and_where_to_put_a_model(self):
        ctl = self.controller(lambda: (None, 'update token absent'))
        ctl.ensure_listing()
        self.assertIn('update token absent', ctl.list_error)
        self.assertIn(self.dir, ctl.list_error)
        self.assertFalse(ctl.can_download())
        self.assertEqual(self.gh.seen, [])


class Checks(ControllerCase):
    def test_a_local_file_is_verifying_then_verified_off_the_gui_thread(self):
        self.put(Q8, self.gh.model)
        seen = []
        real = models.sha256_file

        def spy(path, cancel=None):
            seen.append(threading.get_ident())
            return real(path, cancel)
        self.ctl.digests = models.DigestCache(hasher=spy)
        self.listed()
        self.assertTrue(pump(lambda: getattr(self.ctl.check('q8_0'), 'state', None) == 'verified'))
        self.assertNotEqual(seen[0], threading.get_ident())
        self.assertIsNone(self.ctl.check('f16'), 'no file, nothing to check')

    def settled(self, key):
        return pump(lambda: self.ctl.check(key) not in (None, update_ui.VERIFYING))

    def test_a_file_that_differs_is_a_mismatch(self):
        self.put(Q8, b'not the release')
        self.listed()
        self.assertTrue(pump(lambda: getattr(self.ctl.check('q8_0'), 'state', None) == 'mismatch'))

    def test_the_rows_are_independent(self):
        self.put(Q8, self.gh.model)
        self.put(F16, b'wrong')
        self.listed()
        self.assertTrue(self.settled('q8_0') and self.settled('f16'))
        self.assertEqual((self.ctl.check('q8_0').state, self.ctl.check('f16').state),
                         ('verified', 'mismatch'))

    def test_an_unchanged_file_is_not_hashed_again(self):
        path = self.put(Q8, self.gh.model)
        calls = []

        def counting(p, cancel=None):
            calls.append(p)
            return models.sha256_file(p, cancel)
        self.ctl.digests = models.DigestCache(hasher=counting)
        self.listed()
        self.assertTrue(self.settled('q8_0'))
        self.ctl.start_checks()                 # the list is shown again
        self.assertTrue(self.settled('q8_0'))
        self.assertEqual(len(calls), 1)
        self.put(Q8, self.gh.model + b'!')       # changed: hashed again, and no longer the release's
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.ctl.start_checks()
        self.assertTrue(self.settled('q8_0'))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.ctl.check('q8_0').state, 'mismatch')

    def test_the_full_msis_bundled_model_is_checked_too(self):
        install = os.path.join(self.root, 'install')
        # an rc.5 install: the legacy-named file is the r3.2 model (the neutral name is the newest round's)
        bundled = self.put(models.LEGACY_BUNDLED_FILES[0], self.gh.model,
                           os.path.join(install, 'models'))
        with open(os.path.join(install, 'models', 'variant.txt'), 'w') as f:
            f.write('q8_0\n')
        with mock.patch('whisperwriter.app_paths.install_dir', lambda frozen=None, executable=None: install), \
                mock.patch.object(models, 'bundled_model_path', lambda frozen=None, executable=None: bundled), \
                mock.patch.object(models, 'bundled_model_paths', lambda frozen=None, executable=None: [bundled]):
            self.listed()
            self.assertTrue(self.settled('q8_0'))
        self.assertEqual(self.ctl.check('q8_0'), models.LocalCheck('verified', bundled))
        self.assertIsNone(self.ctl.check('f16'))

    def test_a_release_that_cannot_be_compared_falls_back_to_unverified(self):
        self.put(Q8, self.gh.model)
        with mock.patch.object(models, 'fetch_expected',
                               side_effect=updater.UpdateError('sums unreachable')):
            self.listed()
            self.assertTrue(self.settled('q8_0'))
        self.assertEqual(self.ctl.check('q8_0').state, 'unverified')

    def test_a_mismatching_file_is_replaced_in_place(self):
        legacy = self.put('ggml-breeze-turbo-r32-q8_0.bin', b'not the release')
        self.listed()
        self.assertTrue(self.settled('q8_0'))
        self.ctl.download('q8_0')
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.installed, [legacy])
        self.assertEqual(self.files(), ['ggml-breeze-turbo-r32-q8_0.bin'])


class Download(ControllerCase):
    def test_a_download_runs_off_the_gui_thread_and_reports_progress_per_row(self):
        self.listed()
        progress, threads = [], []
        self.ctl.rowChanged.connect(lambda key: progress.append((key, self.ctl.progress(key))))
        real = models.download_model

        def spy(*a, **kw):
            threads.append(threading.get_ident())
            return real(*a, **kw)
        with mock.patch.object(models, 'download_model', spy):
            self.assertTrue(self.ctl.download('q8_0'))
            self.assertEqual(self.ctl.download_key, 'q8_0')
            self.assertTrue(pump(lambda: self.installed))
        self.assertNotEqual(threads[0], threading.get_ident())
        self.assertTrue(any(key == 'q8_0' and p is not None for key, p in progress))
        final = os.path.join(self.dir, Q8)
        self.assertEqual(self.installed, [final])
        self.assertEqual(self.files(), [Q8])
        self.assertIsNone(self.ctl.download_key)
        self.assertEqual(self.ctl.check('q8_0'), models.LocalCheck('verified', final))

    def test_a_held_download_does_not_end_until_it_is_let_to(self):
        # #185, the control of every cancel test: the gate of `slow_model` really holds the
        # worker mid-body, so "cancelled while running" is not a race with the download's end
        self.slow_model()
        self.listed()
        self.ctl.download('q8_0')
        assert_within(self, lambda: self.gh.served == 1, 'the worker to ask for the model')
        pump(lambda: False, limit=30)               # 0.3 s with the event loop running
        self.assertEqual(self.ctl.download_key, 'q8_0')
        self.assertEqual((self.installed, self.files()), ([], [Q8 + '.part']))
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.files(), [Q8])

    def test_one_download_at_a_time(self):
        self.slow_model()
        self.listed()
        self.assertTrue(self.ctl.download('q8_0'))
        self.assertFalse(self.ctl.download('f16'))
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.installed))

    def test_cancel_leaves_no_file_and_does_not_hand_anything_over(self):
        self.slow_model()
        self.listed()
        self.ctl.download('q8_0')
        self.ctl.cancel()
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.ctl.download_key is None))
        self.assertEqual(self.installed, [])
        self.assertEqual(self.files(), [])
        self.assertIsNone(self.ctl.error('q8_0'), 'a cancel is not a failure')

    def test_a_failed_download_keeps_the_reason_on_the_row(self):
        self.gh.close()
        self.gh = FakeModelsRelease(sums_ok=False)
        self.addCleanup(self.gh.close)
        self.client = updater.Updater(SENTINEL, '0.2.0', 'app', log=lambda m: None,
                                      api_base=self.gh.base)
        self.listed()
        self.ctl.download('q8_0')
        self.assertTrue(pump(lambda: self.ctl.error('q8_0')))
        self.assertIn('SHA-256', self.ctl.error('q8_0'))
        self.assertEqual(self.files(), [])
        self.assertEqual(self.installed, [])
        self.assertIn('下載失敗', self.notes[-1])
        self.assertNotIn(SENTINEL, self.out.getvalue() + ' '.join(self.notes))

    def test_a_download_before_the_listing_waits_for_it(self):
        self.assertTrue(self.ctl.download('q8_0'))
        self.assertEqual(self.ctl.download_key, 'q8_0')
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.files(), [Q8])


class Names(unittest.TestCase):
    def test_a_short_name_per_catalogue_model(self):
        self.assertEqual([models.short_name(s) for s in models.MODEL_ASSETS],
                         ['r6 q8_0', 'r6 f16', 'r4 q8_0', 'r4 f16', 'r3.2 q8_0', 'r3.2 f16'])

    def test_the_catalogue_key_of_a_path(self):
        self.assertEqual(models.catalogue_key(os.path.join('x', Q8)), 'q8_0')
        self.assertEqual(models.catalogue_key('/y/ggml-breeze-turbo-r32-f16.bin'), 'f16')
        self.assertIsNone(models.catalogue_key('/y/ggml-mine.bin'))
        self.assertIsNone(models.catalogue_key(None))


def whispercpp_window(testcase, model_path=None):
    """The settings window in local whisper.cpp mode (a patched ConfigManager of the schema
    defaults; never the user's config) on a big screen."""
    from test_settings_conformance import ENVIRONMENTS, env_window
    return env_window(testcase, ENVIRONMENTS['linux (all tools)'], **{
        'model_options.use_api': False, 'model_options.local.backend': 'whispercpp',
        'model_options.whispercpp.model_path': model_path})


class ListCase(ControllerCase):
    def setUp(self):
        super().setUp()
        self.window = whispercpp_window(self)
        self.window.set_model_controller(self.ctl)
        self.setting = self.window.settings['.'.join(MODEL_PATH)]
        self.list = self.setting.panel
        self.list.refresh()

    def state(self, key):
        return self.list.row_state(key)

    def show_list(self):
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window.show_model_settings()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))


class Placement(ListCase):
    def test_the_list_sits_in_the_model_path_field_with_one_row_per_catalogue_model(self):
        from whisperwriter.ui.model_list import ModelList
        self.assertIsInstance(self.list, ModelList)
        self.assertEqual(self.list.keys(), [s.key for s in models.MODEL_ASSETS])
        self.assertEqual(self.list.title.text(), '可用的模型')
        self.assertEqual(self.list.cell('q8_0', 0).toolTip(), Q8)
        self.assertIn('r3.2 q8_0', self.list.cell('q8_0', 0).text())

    def test_the_list_is_its_own_block_right_under_the_field(self):
        # the field's hover and focus highlight covers the path input only (#65 follow-up)
        field = self.setting.field
        self.assertFalse(field.isAncestorOf(self.list))
        layout = field.parentWidget().layout()
        self.assertIs(self.list.parentWidget(), field.parentWidget())
        self.assertEqual(layout.indexOf(self.list), layout.indexOf(field) + 1)

    def test_the_list_follows_the_fields_visibility(self):
        self.assertFalse(self.list.isHidden())
        backend = self.window.settings['model_options.local.backend']
        backend.set_value('ctranslate2')
        self.window.refresh_conditions()
        self.assertTrue(self.setting.field.isHidden())
        self.assertTrue(self.list.isHidden())
        backend.set_value('whispercpp')
        self.window.refresh_conditions()
        self.assertFalse(self.list.isHidden())

    def test_the_size_never_wraps_and_a_name_breaks_only_between_its_words(self):
        # #56: the list must fit the narrowest English window, so the name column gives way at
        # a space or a hyphen; the size is never broken
        from PySide6.QtWidgets import QGridLayout
        grid = self.list.table.findChild(QGridLayout)
        size = self.list.cell('q8_0', 1)
        size.setWordWrap(False)
        unwrapped = size.sizeHint().width()
        size.setWordWrap(True)
        self.assertGreaterEqual(grid.columnMinimumWidth(1), unwrapped)
        name = self.list.cell('q8_0', 0)
        words =[w for w in name.text().split(' ') if w]
        self.assertGreater(len(words), 1)                   # control: 「r3.2 q8_0」 has a break
        longest = max(name.fontMetrics().horizontalAdvance(w) for w in words)
        self.assertGreaterEqual(grid.columnMinimumWidth(0), longest)    # never inside a word
        self.assertLess(grid.columnMinimumWidth(0),
                        name.fontMetrics().horizontalAdvance(name.text()) + longest)

    def test_only_the_two_model_paths_declare_a_list(self):
        # the whisper.cpp model file (0.2.1 #65) and the CT2 model folder (#54); the other panel
        # is the account block under the API key (#48, ui/api_account.py)
        from whisperwriter import config_models
        found = {k: config_models.field_meta(k)['panel'] for k in config_models.setting_paths()
                 if config_models.field_meta(k).get('panel')}
        self.assertEqual(found, {MODEL_PATH: 'model_list',
                                 ('model_options', 'local', 'model_path'): 'ct2_model_list',
                                 ('model_options', 'api', 'api_key'): 'api_account'})

    def test_the_download_folder_and_open_folder(self):
        label = self.list.folder_label
        self.assertEqual(label.full_text(), f'下載位置：{self.dir}')
        self.assertEqual(label.toolTip(), self.dir)
        self.assertEqual(self.list.open_button.text(), '開啟資料夾')
        from whisperwriter.ui import model_list
        with mock.patch.object(model_list.QDesktopServices, 'openUrl', return_value=True) as open_url:
            self.list.open_button.click()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), self.dir)
        self.assertTrue(os.path.isdir(self.dir), 'created before it is opened')

    def test_a_long_folder_is_elided_in_the_middle_never_wrapped(self):
        from whisperwriter.ui.model_list import MiddleElidedLabel
        self.assertIsInstance(self.list.folder_label, MiddleElidedLabel)
        self.assertFalse(self.list.folder_label.wordWrap())
        label = MiddleElidedLabel(self.list.folder_label.full_text())
        self.addCleanup(label.deleteLater)
        label.show()
        self.addCleanup(label.hide)
        label.resize(label.fontMetrics().horizontalAdvance(label.full_text()) * 2 // 3,
                     label.height())
        shown = label.text()
        self.assertIn('…', shown)
        self.assertTrue(shown.startswith('下載位置'), shown)
        self.assertTrue(shown.endswith('models'), 'the end of the path stays: ' + shown)
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(shown), label.width())
        label.resize(label.fontMetrics().horizontalAdvance(label.full_text()) + 10, label.height())
        self.assertEqual(label.text(), label.full_text())

    def test_showing_the_tab_fetches_the_listing_and_the_sizes(self):
        self.assertEqual(self.gh.seen, [], 'nothing before the list is shown')
        self.show_list()
        self.assertTrue(pump(lambda: self.list.cell('f16', 1).text() == '1.0 GB'))


class States(ListCase):
    def test_nothing_on_disk_is_not_downloaded_with_download(self):
        self.assertEqual(self.state('q8_0'), 'absent')
        self.assertEqual(self.list.status_text('q8_0'), '未下載')
        # the download is the icon alone (compact list: the English page must fit the narrowest
        # window, #56); its text is the accessible name
        self.assertEqual(self.list.button('q8_0').accessibleName(), '下載')
        self.assertEqual(self.list.button('q8_0').text(), '')
        self.assertTrue(self.list.button('q8_0').isEnabled())

    def test_with_no_path_set_the_newest_model_is_in_use(self):
        self.put(Q8, self.gh.model)
        self.list.refresh()
        self.assertEqual(self.state('q8_0'), 'in_use')
        self.assertEqual(self.list.status_text('q8_0'), '使用中')
        self.assertTrue(self.list.button('q8_0').isHidden())

    def test_each_round_has_its_own_row_and_the_file_name_decides_it(self):
        # #78, #152: every round is in the list; the file's name decides the row, never its size
        self.put('ggml-whisper-turbo-zhtw-r6-q8_0.bin', b'r6')
        self.put('ggml-whisper-turbo-zhtw-r4-q8_0.bin', b'r4')
        self.put(Q8, b'r32')
        os.utime(os.path.join(self.dir, Q8), (1, 1))         # the r6 file is the newest
        os.utime(os.path.join(self.dir, 'ggml-whisper-turbo-zhtw-r4-q8_0.bin'), (2, 2))
        self.list.refresh()
        self.assertEqual(self.state('r6-q8_0'), 'in_use')
        self.assertEqual(self.state('r4-q8_0'), 'downloaded')
        self.assertEqual(self.state('q8_0'), 'downloaded')
        self.assertEqual(self.state('r6-f16'), 'absent')
        self.assertEqual(self.state('r4-f16'), 'absent')
        self.assertEqual(self.state('f16'), 'absent')

    def test_the_newest_round_comes_first_under_its_own_title_and_the_older_one_below(self):
        # #188: 「最新」 is a title row of the table; 「舊版」 is the title of the accordion under it
        self.assertEqual([self.list.table.cell(r, 0).text() for r in self.list.group_rows], ['最新'])
        self.assertEqual(self.list.fold_title, '舊版')
        self.assertEqual(list(self.list.group_members.values()), [['r6-q8_0', 'r6-f16']])
        self.assertEqual(self.list.fold_keys, ['r4-q8_0', 'r4-f16', 'q8_0', 'f16'])
        # r6 on top, then r4, then r3.2: the older rounds under 「舊版」 in order, newest first
        newest = [self.list.row_of[k] for k in ('r6-q8_0', 'r6-f16')]
        older = [self.list.row_of[k] for k in self.list.fold_keys]
        self.assertEqual(newest, sorted(newest))
        self.assertEqual(older, sorted(older))
        self.assertLess(self.list.group_rows[0], newest[0])
        self.assertTrue(all(self.list.table_of[k] is self.list.table for k in ('r6-q8_0', 'r6-f16')))
        self.assertTrue(all(self.list.table_of[k] is self.list.fold_table
                            for k in self.list.fold_keys))
        # the folded rows sit under the newest ones, inside the table's frame (#188: the fold row
        # is a row of the table), and the table comes before the message under it
        inner = self.list.table.layout()
        self.assertGreaterEqual(inner.indexOf(self.list.fold_layout), 0)
        self.assertEqual(self.list.fold_layout.indexOf(self.list.accordion), 0)
        self.assertIs(self.list.accordion.parentWidget(), self.list.table)
        layout = self.list.layout()
        self.assertLess(layout.indexOf(self.list.table), layout.indexOf(self.list.message))

    def test_a_group_title_is_one_bold_left_aligned_cell_across_every_column(self):
        self.show_list()
        table = self.list.table
        last = table.column_count() - 1
        for r in self.list.group_rows:
            title = table.cell(r, 0)
            self.assertTrue(all(table.cell(r, c) is title for c in range(table.column_count())))
            self.assertTrue(title.font().bold())
            self.assertFalse(title.font().italic())
            self.assertTrue(title.alignment() & Qt.AlignLeft)
            first_model = table.cell(r + 1, 0).geometry()
            last_model = table.cell(r + 1, last).geometry()
            self.assertEqual(title.geometry().left(), first_model.left())
            self.assertEqual(title.geometry().right(), last_model.right())

    def test_a_bold_group_title_never_widens_the_name_column(self):
        grid = self.list.table.findChild(QGridLayout)
        widths = [grid.columnMinimumWidth(c) for c in range(self.list.table.column_count())]
        for r in self.list.group_rows:
            self.list.table.cell(r, 0).setText('W' * 300)
        self.list.refresh()
        self.assertEqual([grid.columnMinimumWidth(c)
                          for c in range(self.list.table.column_count())], widths)

    def test_only_the_recommended_row_gets_the_primary_download_button(self):
        from whisperwriter.ui import theme
        primary = {k for k in self.list.keys()
                   if self.list.button(k).property(theme.VARIANT) == theme.PRIMARY_VARIANT}
        self.assertEqual(primary, {'r6-q8_0'})

    def test_a_downloaded_model_not_in_use_offers_use(self):
        self.put(Q8, self.gh.model)
        self.put(F16, b'f' * 10)
        os.utime(os.path.join(self.dir, F16), (1, 1))        # q8_0 is the newest
        self.list.refresh()
        self.assertEqual(self.state('f16'), 'downloaded')
        self.assertEqual(self.list.status_text('f16'), '已下載')
        self.assertEqual(self.list.button('f16').text(), '使用')
        self.assertEqual(self.list.button('f16').accessibleName(), '使用')

    def test_a_file_that_is_not_the_release_says_checksum_mismatch_and_downloads_again(self):
        self.put(Q8, b'not the release')
        self.show_list()
        self.assertTrue(pump(lambda: self.state('q8_0') == 'mismatch'))
        self.assertEqual(self.list.status_text('q8_0'), '檢查碼不符')
        # the download is the icon alone (compact list: the English page must fit the narrowest
        # window, #56); its text is the accessible name
        self.assertEqual(self.list.button('q8_0').accessibleName(), '下載')
        self.assertEqual(self.list.button('q8_0').text(), '')

    def test_downloading_shows_a_tiny_progress_and_cancel(self):
        self.slow_model()
        self.show_list()
        self.list.button('q8_0').click()
        self.assertEqual(self.state('q8_0'), 'downloading')
        self.assertEqual(self.list.button('q8_0').text(), '取消')
        # #158: what a screen reader says matches what the button shows
        self.assertEqual(self.list.button('q8_0').accessibleName(), '取消')
        self.ctl.on_download_progress('q8_0', 42, 100)
        row = self.list.download_row('q8_0')
        self.assertFalse(row.isHidden())
        self.assertTrue(self.list.status_label('q8_0').isHidden())
        self.assertEqual(row.percent, 42)
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.state('q8_0') != 'downloading'))
        self.assertTrue(row.isHidden())

    def test_the_download_counts_as_on_the_updates_page(self):
        # #143: a percentage in the cell, the megabytes (1 MB = 1,000,000 bytes) in the tooltip
        cell = self.list._cells['q8_0']
        cell.show_download(0, 109_800_000)
        cell.show_download(49_500_000, 109_800_000)
        self.assertTrue(pump(lambda: self.list.status_text('q8_0') == '45%'))
        self.assertIn('已下載 49.5 / 109.8 MB', cell.download.toolTip())
        cell.show_download(109_800_000, 109_800_000)
        self.assertEqual(self.list.status_text('q8_0'), '檢查中…')
        cell.show_text('未下載')
        cell.show_download(0, 0)                    # the next download begins at nothing
        self.assertEqual(self.list.status_text('q8_0'), '下載中…')

    def test_cancel_in_the_row_stops_it_and_leaves_nothing(self):
        self.slow_model()
        self.show_list()
        self.list.button('q8_0').click()
        self.list.button('q8_0').click()            # 取消
        self.let_it_finish()                        # the worker reads on, sees the cancel, stops
        self.assertTrue(pump(lambda: self.ctl.download_key is None))
        self.assertEqual(self.state('q8_0'), 'absent')
        self.assertEqual(self.files(), [])
        self.assertEqual(self.installed, [])

    def test_a_finished_download_reads_downloaded_with_use_when_a_path_is_set(self):
        other = self.put('ggml-mine.bin', b'm', folder=os.path.join(self.root, 'mine'))
        self.setting.set_value(other)
        self.window.mark_clean()
        self.show_list()
        self.list.button('q8_0').click()
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.state('q8_0'), 'downloaded')
        self.assertEqual(self.list.button('q8_0').text(), '使用')

    def test_a_failed_download_says_so_on_the_row(self):
        self.ctl._errors['q8_0'] = 'SHA-256 不符'
        self.list.refresh()
        self.assertEqual(self.list.status_text('q8_0'), '下載失敗')
        self.assertIn('SHA-256 不符', self.list.status_label('q8_0').toolTip())
        # the download is the icon alone (compact list: the English page must fit the narrowest
        # window, #56); its text is the accessible name
        self.assertEqual(self.list.button('q8_0').accessibleName(), '下載')
        self.assertEqual(self.list.button('q8_0').text(), '')

    def test_a_build_that_cannot_download_says_why(self):
        ctl = self.controller(lambda: (None, 'update token absent'))
        self.window.set_model_controller(ctl)
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window.show_model_settings()
        self.assertFalse(self.list.button('q8_0').isEnabled())
        self.assertIn('update token absent', self.list.message.text())
        self.assertFalse(self.list.message.isHidden())


class FoldedOlder(ControllerCase):
    """#188: the whisper.cpp list's older rounds are one accordion item under the newest round,
    closed until something the user works with is inside."""

    NEWEST = 'ggml-whisper-turbo-zhtw-r6-q8_0.bin'
    OLDER = 'ggml-whisper-turbo-zhtw-r4-q8_0.bin'

    def make(self, path=None):
        """A list whose model path field holds `path` (a mutable cell: panel.field['path'])."""
        from whisperwriter.ui.model_list import ModelList
        field = {'path': path}
        panel = ModelList(path_value=lambda: field['path'])
        panel.field = field
        panel.resize(700, 500)

        def tear_down():
            panel.hide()
            panel.deleteLater()
        self.addCleanup(tear_down)
        return panel

    def phase(self, panel):
        return panel.accordion.phase(0)

    def settle(self, panel, phase='open'):
        assert_within(self, lambda: panel.accordion.phase(0) == phase, f'the accordion {phase}')

    def title_summary(self, panel):
        return panel.accordion.summary(0)

    # -- what it is ------------------------------------------------------------------------
    def test_the_older_group_is_one_accordion_item_titled_older_and_it_starts_closed(self):
        panel = self.make()
        accordion = panel.accordion
        self.assertEqual((accordion.count(), accordion.exclusive), (1, False))
        self.assertEqual(panel.fold_title, '舊版')
        self.assertEqual(self.phase(panel), 'closed')
        self.assertFalse(accordion.content_shown(0))
        self.assertIs(accordion.content_widget(0), panel.fold_table)
        self.assertTrue(accordion.focusable_titles)
        # the rows are in the accordion, not in the newest group's table, and are not shown
        self.assertEqual(panel.table.row_count(), 1 + 2)            # 「最新」 and its two rows
        self.assertEqual(panel.fold_table.row_count(), 4)
        panel.show()
        self.assertFalse(panel.button('q8_0').isVisible())
        self.assertTrue(panel.button('r6-q8_0').isVisible())

    def test_the_header_and_the_newest_rows_are_as_they_were(self):
        panel = self.make()
        self.assertEqual([panel.table.header_cell(c).text() for c in range(4)],
                         ['模型', '大小', '狀態', '動作'])
        self.assertEqual([panel.cell(k, 0).text().replace('\u200b', '') for k in panel.keys()],
                         ['r6 q8_0', 'r6 f16', 'r4 q8_0', 'r4 f16', 'r3.2 q8_0', 'r3.2 f16'])
        self.assertEqual([panel.row_state(k) for k in panel.keys()], ['absent'] * 6)
        # the folded table has no header of its own: the one above serves both
        self.assertTrue(all(panel.fold_table.header_cell(c).isHidden() for c in range(4)))

    def test_the_folded_rows_line_up_with_the_ones_above(self):
        # the newest model is in use and an older one is downloaded: its 「使用」 button is wider
        # than the download icon of the rows above, and the action column still lines up
        self.put(self.NEWEST, b'newest')
        self.put(self.OLDER, b'older')
        os.utime(os.path.join(self.dir, self.OLDER), (1, 1))
        panel = self.make()
        panel.show()
        panel.accordion.open(0, animate=False)
        self.assertEqual(panel.button('r4-q8_0').text(), '使用')
        self.assertEqual(panel.button('r6-f16').text(), '')
        for _ in range(5):
            APP.processEvents()
        top, bottom = panel.table, panel.fold_table
        for column in range(4):
            a = top.cell(panel.row_of['r6-f16'], column)
            b = bottom.cell(panel.row_of['q8_0'], column)
            self.assertTrue(a.isVisible() and b.isVisible())        # control: both are laid out
            self.assertEqual(a.mapTo(panel, a.rect().topLeft()).x(),
                             b.mapTo(panel, b.rect().topLeft()).x(), f'column {column}')
            self.assertEqual(a.width(), b.width(), f'column {column}')

    def test_the_ct2_list_has_no_accordion(self):
        from whisperwriter.ui.model_list import Ct2ModelList
        panel = Ct2ModelList()
        self.addCleanup(panel.deleteLater)
        self.assertIsNone(panel.accordion)
        self.assertIsNone(panel.fold_table)
        self.assertEqual(panel.tables(), [panel.table])

    # -- opening by itself ---------------------------------------------------------------
    def test_the_model_in_use_opens_it_at_once_with_no_slide(self):
        self.put(self.OLDER, b'older')                  # the only model: the one in use
        panel = self.make()
        self.assertEqual(panel.row_state('r4-q8_0'), 'in_use')
        self.assertEqual(self.phase(panel), 'open')     # not 'opening': built open, no animation
        self.assertTrue(panel.accordion.content_shown(0))

    def test_an_in_use_model_in_the_newest_round_leaves_it_closed(self):
        self.put(self.NEWEST, b'newest')
        self.put(self.OLDER, b'older')
        os.utime(os.path.join(self.dir, self.OLDER), (1, 1))
        panel = self.make()
        self.assertEqual(panel.row_state('r6-q8_0'), 'in_use')
        self.assertEqual(panel.row_state('r4-q8_0'), 'downloaded')
        self.assertEqual(self.phase(panel), 'closed', 'downloaded is not worked with')

    def test_a_row_chosen_later_opens_it_with_a_slide(self):
        # 「使用」 and a path typed into the field both land in the field the list follows
        self.put(self.NEWEST, b'newest')
        older = self.put(self.OLDER, b'older')
        panel = self.make(os.path.join(self.dir, self.NEWEST))
        self.assertEqual(self.phase(panel), 'closed')
        panel.field['path'] = older
        panel.refresh()
        self.assertEqual(panel.row_state('r4-q8_0'), 'in_use')
        self.assertEqual(self.phase(panel), 'opening', 'after construction it slides')
        self.settle(panel)

    def test_a_download_in_progress_opens_it(self):
        self.slow_model()
        panel = self.make()
        panel.set_controller(self.ctl)
        panel.show()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertEqual(self.phase(panel), 'closed', 'control: nothing is downloading')
        panel.button('q8_0').click()
        self.assertEqual(self.ctl.download_key, 'q8_0')
        self.assertEqual(panel.row_state('q8_0'), 'downloading')
        self.assertEqual(self.phase(panel), 'opening')
        self.assertFalse(panel.download_row('q8_0').isHidden())
        self.settle(panel)
        self.let_it_finish()            # #185's held download ends only when released
        self.assertTrue(pump(lambda: self.ctl.download_key is None))

    def test_nothing_the_user_opened_is_closed_by_the_list(self):
        panel = self.make()
        panel.accordion.open(0, animate=False)
        self.put(self.NEWEST, b'newest')                # the model in use moves to the newest round
        panel.refresh()
        self.assertEqual(panel.row_state('r6-q8_0'), 'in_use')
        self.assertEqual(self.phase(panel), 'open')
        self.put(self.OLDER, b'older')
        panel.field['path'] = os.path.join(self.dir, self.OLDER)
        panel.refresh()
        panel.field['path'] = os.path.join(self.dir, self.NEWEST)
        panel.refresh()
        self.assertEqual(self.phase(panel), 'open')

    def test_what_the_user_closed_stays_closed_while_the_same_row_is_still_worked_with(self):
        self.put(self.OLDER, b'older')
        panel = self.make()
        self.assertEqual(self.phase(panel), 'open')
        panel.accordion.close(0)
        self.settle(panel, 'closed')
        for _ in range(3):
            panel.refresh()                             # every progress tick refreshes
        self.assertEqual(self.phase(panel), 'closed')

    # -- the summary ---------------------------------------------------------------------
    def test_the_summary_counts_the_models_and_the_downloaded_ones(self):
        panel = self.make()
        self.assertEqual(self.title_summary(panel), '4 個模型，0 個已下載')
        self.put(self.OLDER, b'older')
        self.put(F16, b'f' * 10)
        panel.refresh()
        self.assertEqual(self.title_summary(panel), '4 個模型，2 個已下載')

    def test_a_model_in_the_newest_round_is_not_counted(self):
        self.put(self.NEWEST, b'newest')
        panel = self.make()
        self.assertEqual(self.title_summary(panel), '4 個模型，0 個已下載')

    def test_the_summary_follows_a_finished_download_and_a_deleted_model(self):
        panel = self.make()
        panel.set_controller(self.ctl)
        panel.show()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertEqual(self.title_summary(panel), '4 個模型，0 個已下載')
        panel.button('q8_0').click()
        self.assertTrue(pump(lambda: self.installed))
        assert_within(self, lambda: self.title_summary(panel) == '4 個模型，1 個已下載',
                      'the summary to count the finished download')
        os.remove(os.path.join(self.dir, Q8))               # deleted outside the program
        self.ctl.start_checks()
        panel.refresh()
        self.assertEqual(self.title_summary(panel), '4 個模型，0 個已下載')

    def test_the_summary_in_english_reads_a_singular_and_a_plural(self):
        from whisperwriter import i18n
        text = i18n.translate_in('en', 'model_list', '%n model(s), {downloaded} downloaded')
        self.assertIn('{downloaded} downloaded', text)
        self.assertEqual(text.split(',')[0], '%n model')     # the singular form; "%n models" follows

    # -- the keyboard ----------------------------------------------------------------------
    def test_tab_reaches_the_title_and_enter_and_space_toggle_it(self):
        from PySide6.QtTest import QTest
        panel = self.make()
        panel.show()
        self.assertTrue(QTest.qWaitForWindowExposed(panel))
        accordion = panel.accordion
        self.assertEqual(accordion.focusPolicy(), Qt.TabFocus)
        before = accordion.previousInFocusChain()
        while not (before.isVisible() and before.isEnabled() and before.focusPolicy() & Qt.TabFocus):
            before = before.previousInFocusChain()     # the widget Tab leaves for the title
        before.setFocus(Qt.TabFocusReason)
        QTest.keyClick(before, Qt.Key_Tab)
        self.assertIs(QApplication.focusWidget(), accordion)
        self.assertEqual(accordion.focused_title(), 0)
        QTest.keyClick(accordion, Qt.Key_Return)
        self.assertIn(self.phase(panel), ('opening', 'open'))
        self.settle(panel)
        QTest.keyClick(accordion, Qt.Key_Space)
        self.assertIn(self.phase(panel), ('closing', 'closed'))
        self.settle(panel, 'closed')

    def test_a_closed_accordion_takes_no_tab_stop_inside_it(self):
        panel = self.make()
        panel.show()
        self.assertFalse(panel.button('q8_0').isVisible())
        self.assertFalse(panel.fold_table.isVisible())


class FoldRowInTheTable(ListCase):
    """#188, maintainer 2026-12-20 on 0.3.5: the 「舊版」 fold is a row of the table (in its frame,
    right under the newest rows, as tall as the 「最新」 row), and its slide never changes the size
    of the rows above it. In the settings window, whose page is several widgets deep in a scroll
    area: that depth is what made the rows above give way while the page caught up."""

    def setUp(self):
        super().setUp()
        self.show_list()
        self.accordion = self.list.accordion
        if self.accordion.phase(0) != 'closed':         # the fold starts closed in these tests
            self.accordion.close(0)
            slide = self.accordion.animations()[0]
            slide.setCurrentTime(slide.duration())
        assert_within(self, lambda: self.accordion.phase(0) == 'closed', 'the fold closed')
        for _ in range(5):
            APP.processEvents()

    def rect_in_panel(self, widget, rect=None):
        rect = widget.rect() if rect is None else rect
        return rect.translated(widget.mapTo(self.list, rect.topLeft()) - rect.topLeft())

    def newest_cells(self):
        """The first cell of the 「最新」 title row and of each newest model's row."""
        table = self.list.table
        return [table.cell(r, 0) for r in range(table.row_count())]

    def test_the_fold_row_is_a_row_of_the_table_under_its_last_row(self):
        table, accordion = self.list.table, self.accordion
        self.assertIs(accordion.parentWidget(), table, 'inside the table, not under it')
        box = self.rect_in_panel(accordion, accordion.box_rect().toAlignedRect())
        frame = self.rect_in_panel(table, table.contentsRect())
        last = table.row_count() - 1
        first_cell = self.rect_in_panel(table.cell(last, 0))
        last_cell = self.rect_in_panel(table.cell(last, table.column_count() - 1))
        self.assertTrue(first_cell.isValid() and box.isValid())       # control: laid out
        # the row spans the table's inner width exactly, as a row of cells does
        self.assertEqual((box.left(), box.right()), (first_cell.left(), last_cell.right()))
        self.assertEqual((box.left(), box.right()), (frame.left(), frame.right()))
        # right under the last newest row, with no gap; and inside the frame's border
        self.assertEqual(box.top(), first_cell.bottom() + 1)
        self.assertTrue(frame.contains(box), f'{box} inside {frame}')
        # the fold row is as tall as the 「最新」 group row
        title = table.cell(self.list.group_rows[0], 0)
        self.assertEqual(accordion.layout().items[0].title.height(), title.height())
        # closed, it is the table's last row: the frame ends under it
        self.assertEqual(box.bottom(), frame.bottom())

    def test_the_rows_above_never_change_size_while_the_fold_opens(self):
        from PySide6.QtCore import QEvent, QObject
        cells = self.newest_cells()
        resized = []

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Resize:
                    resized.append((cells.index(obj), event.oldSize().height(),
                                    event.size().height()))
                return False
        watch = Watch()
        for cell in cells:
            cell.installEventFilter(watch)
        self.addCleanup(lambda: [cell.removeEventFilter(watch) for cell in cells])
        before = [self.rect_in_panel(c) for c in cells]
        start_height = self.list.height()
        self.accordion.open(0)                              # the user's click: a slide
        slide = self.accordion.animations()[0]
        slide.pause()                                       # stepped by hand, frame by frame
        heights = []
        for t in range(0, slide.duration() + 1, 25):
            slide.setCurrentTime(t)
            APP.processEvents()                             # one pass of the event loop
            heights.append(self.list.height())
            self.assertEqual([self.rect_in_panel(c) for c in cells], before, f'at {t} ms')
        slide.setCurrentTime(slide.duration())
        slide.stop()
        # control: the slide ran and the list grew with it, step by step
        self.assertGreater(heights[-1], start_height)
        self.assertGreater(len(set(heights)), 5, heights)
        self.assertEqual(resized, [], 'a row above the fold changed height during the slide')


class Use(ListCase):
    def setUp(self):
        super().setUp()
        self.q8 = self.put(Q8, self.gh.model)
        self.f16 = self.put(F16, b'f' * 10)
        os.utime(self.f16, (1, 1))
        self.list.refresh()

    def test_use_fills_the_field_and_writes_nothing_before_apply(self):
        from whisperwriter.utils import ConfigManager
        self.list.button('f16').click()
        self.assertEqual(self.setting.value(), self.f16)
        self.assertIsNone(ConfigManager.get_config_value(*MODEL_PATH))
        self.assertTrue(self.window.has_unsaved_changes())
        self.assertEqual(self.state('f16'), 'in_use', 'the list follows the field')
        self.assertEqual(self.state('q8_0'), 'downloaded')

    def test_apply_stores_it_and_rebuilds_the_engine_once(self):
        from whisperwriter.utils import ConfigManager
        from whisperwriter.ui import settings_window as sw
        applied = []
        self.window.settings_applied.connect(lambda level, paths: applied.append((level, paths)))
        self.list.button('f16').click()
        with mock.patch.object(ConfigManager, 'save_config'), \
                mock.patch.object(sw, 'credentials'), \
                mock.patch.dict(os.environ, {}):
            self.assertEqual(self.window.apply_settings(), 'reload_backend')
        self.assertEqual(ConfigManager.get_config_value(*MODEL_PATH), self.f16)
        self.assertEqual(applied, [('reload_backend', ['.'.join(MODEL_PATH)])])

    def test_revert_puts_the_list_back(self):
        self.list.button('f16').click()
        self.window.reset_settings()
        self.assertEqual(self.state('q8_0'), 'in_use')


if __name__ == '__main__':
    unittest.main()
