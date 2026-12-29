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

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_list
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

import shiboken6  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QGridLayout  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import models  # noqa: E402
from whispernib import update_ui  # noqa: E402
from whispernib import updater  # noqa: E402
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
            digests=models.DigestCache(), release_cache=models.ResponseCache())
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
        # one release per round and one per preview adapter (#235), once
        self.assertEqual(len(tags), len(models.ROUNDS) + len(models.ADAPTER_ASSETS))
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
        # #233: QUEUED (waiting for the hashing thread) is not a verdict either
        return pump(lambda: self.ctl.check(key) not in (None, update_ui.VERIFYING,
                                                        update_ui.QUEUED))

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
        with mock.patch('whispernib.app_paths.install_dir', lambda frozen=None, executable=None: install), \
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
        self.assertEqual(self.installed, [])
        self.assertIn(Q8 + '.part', self.files())
        self.assertNotIn(Q8, self.files())
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.files(), [Q8])

    def test_one_download_at_a_time(self):
        self.slow_model()
        self.listed()
        self.assertTrue(self.ctl.download('q8_0'))
        self.assertTrue(self.ctl.download('f16'))            # #246: it waits its turn
        self.assertEqual((self.ctl.download_key, self.ctl.queued('f16')), ('q8_0', True))
        self.ctl.cancel('f16')
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.installed))
        self.assertEqual(self.files(), [Q8])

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
                         ['r7.1 q8_0', 'r7.1 q6_k', 'r7.1 f16', 'r8.1 q8_0', 'r8.1 q6_k', 'r8.1 f16',
                          'r6 q8_0', 'r6 f16', 'r4 q8_0', 'r4 f16', 'r3.2 q8_0', 'r3.2 f16'])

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


class PreviewAfterApply(ListCase):
    """#427: the preview file's row changes when the settings are applied, not only when the
    engine that follows from them is built."""

    def test_the_row_follows_what_a_later_listener_changed(self):
        from whispernib import model_delete
        adapter = models.adapter_asset('r7.1')
        path = os.path.join(self.ctl.models_dir(), adapter.file)
        os.makedirs(self.ctl.models_dir(), exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(b'x')
        holding = {}
        self.ctl.held = lambda: holding
        self.list.refresh()
        self.assertTrue(pump(lambda: self.list.row_state(adapter.key) == 'downloaded'))
        # as main.py does it: connected after the window was built
        self.window.settings_applied.connect(
            lambda *_: holding.update({model_delete._norm(path): model_delete.PREVIEW}))
        self.window.settings_applied.emit('live', ['misc.whisper_stream_preview'])
        self.assertTrue(pump(lambda: self.list.row_state(adapter.key) == 'in_use'))


class Placement(ListCase):
    def test_the_list_sits_in_the_model_path_field_with_one_row_per_catalogue_model(self):
        from whispernib.ui.model_list import ModelList
        self.assertIsInstance(self.list, ModelList)
        self.assertEqual([k for k in self.list.keys() if not k.endswith('-preview')],
                         [s.key for s in models.MODEL_ASSETS])
        # #235: the live preview's file is a row right after the models of its round
        self.assertEqual(self.list.keys()[:10], ['r7.1-q8_0', 'r7.1-q6_k', 'r7.1-f16',
                                                 'r7.1-preview', 'r8.1-q8_0', 'r8.1-q6_k',
                                                 'r8.1-f16', 'r6-q8_0', 'r6-f16', 'r6-preview'])
        self.assertEqual(self.list.title.text(), '可用的模型')
        self.assertEqual(self.list.cell_tooltip('q8_0', 0).split('\n\n')[0], Q8)
        self.assertIn('r3.2 q8_0', self.list.cell('q8_0', 0))

    def test_the_list_is_its_own_block_right_under_the_field(self):
        # the field's hover and focus highlight covers the path input only (#65 follow-up)
        field = self.setting.field
        self.assertFalse(field.isAncestorOf(self.list))
        layout = field.parentWidget().layout()
        self.assertIs(self.list.parentWidget(), field.parentWidget())
        self.assertEqual(layout.indexOf(self.list), layout.indexOf(field) + 1)

    def test_the_list_follows_the_fields_visibility(self):
        self.assertFalse(self.list.isHidden())
        use_api = self.window.settings['model_options.use_api']
        use_api.set_value(True)
        self.window.refresh_conditions()
        self.assertTrue(self.setting.field.isHidden())
        self.assertTrue(self.list.isHidden())
        use_api.set_value(False)
        self.window.refresh_conditions()
        self.assertFalse(self.list.isHidden())

    def test_a_name_and_a_size_break_only_between_their_words(self):
        # #56: the list must fit the narrowest English window, so a name and, since #251, a size
        # give way at a space. No column is `collapsing`: fomantic-qt's minimum width of a table
        # leaves those out, and the page believed it fitted while its last button was cut
        from fomantic_qt import table as fomantic_table
        t = self.list.table
        self.assertEqual(t.collapsing, ())
        self.assertEqual(t.column_width(0), 1.0)
        row = self.list.row_of['q8_0']
        self.assertGreater(len(self.list.cell('q8_0', 0).split(' ')), 1)  # control: a break
        # at the narrowest the table can be: both break between their words only
        narrow = fomantic_table.layout(t.headers, t.rows, t.celled, t.compact, t.very_basic,
                                       width=0, widths={0: 1.0})
        self.assertEqual(' '.join(narrow.lines[row][1]), self.list.cell('q8_0', 1))
        self.assertEqual(' '.join(narrow.lines[row][0]), self.list.cell('q8_0', 0))
        self.assertGreater(len(narrow.lines[row][0]), 1, 'the name gave way at its space')
        # with room, the name is one line too
        self.assertEqual(t.layout().lines[row][0], [self.list.cell('q8_0', 0)])

    def test_only_the_two_model_paths_declare_a_list(self):
        # the whisper.cpp model file (0.2.1 #65) and the CT2 model folder (#54); the other panel
        # is the account block under the API key (#48, ui/api_account.py)
        from whispernib import config_models
        found = {k: config_models.field_meta(k)['panel'] for k in config_models.setting_paths()
                 if config_models.field_meta(k).get('panel')}
        self.assertEqual(found, {MODEL_PATH: 'model_list',
                                 ('model_options', 'api', 'api_key'): 'api_account',
                                 # #235: what the live preview still needs, no list
                                 ('misc', 'whisper_stream_preview'): 'preview_needs',
                                 # #255: what the style's parts start from, no list
                                 ('misc', 'status_style_custom'): 'style_parts'})

    def test_the_download_folder_and_open_folder(self):
        label = self.list.folder_label
        self.assertEqual(label.full_text(), f'下載位置：{self.dir}')
        self.assertEqual(label.toolTip(), self.dir)
        self.assertEqual(self.list.open_button.text(), '開啟資料夾')
        from whispernib.ui import model_list
        with mock.patch.object(model_list.QDesktopServices, 'openUrl', return_value=True) as open_url:
            self.list.open_button.click()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), self.dir)
        self.assertTrue(os.path.isdir(self.dir), 'created before it is opened')

    def test_a_long_folder_is_elided_in_the_middle_never_wrapped(self):
        from whispernib.ui.model_list import MiddleElidedLabel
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
        self.assertTrue(pump(lambda: self.list.cell('f16', 1) == '1.0 GB'))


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
        # #188: 「建議」 is a title row of the table; 「舊版」 is a collapsible title row of the
        # same table (#16 F8), and its rows follow it in that table
        table = self.list.table
        # #293: r8.1 stands between them under a title of its own, which says when to take it
        recommended, beside = (table.cell(r, 0) for r in self.list.group_rows)
        self.assertEqual(recommended, '建議')
        self.assertEqual(beside.accessibleName(), '另一種選擇 詞庫裡的詞更準，但同音字較常選錯；沒有即時預覽')
        self.assertEqual(self.list.group_members[self.list.group_rows[1]],
                         ['r8.1-q8_0', 'r8.1-q6_k', 'r8.1-f16'])
        self.assertEqual(self.list.fold_title, '舊版')
        self.assertEqual(table.cell(self.list.fold_row, 0), '舊版')
        self.assertEqual(table.groups(), [self.list.fold_row])
        self.assertEqual(self.list.group_members[self.list.group_rows[0]],
                         ['r7.1-q8_0', 'r7.1-q6_k', 'r7.1-f16', 'r7.1-preview'])
        self.assertEqual(self.list.fold_keys,
                         ['r6-q8_0', 'r6-f16', 'r6-preview', 'r4-q8_0', 'r4-f16', 'q8_0', 'f16'])
        # r7.1 on top, then r6, r4 and r3.2: the older rounds under 「舊版」 in order, newest first
        newest = [self.list.row_of[k]
                  for k in ('r7.1-q8_0', 'r7.1-q6_k', 'r7.1-f16', 'r7.1-preview')]
        older = [self.list.row_of[k] for k in self.list.fold_keys]
        self.assertEqual(newest, sorted(newest))
        self.assertEqual(older, sorted(older))
        self.assertLess(self.list.group_rows[0], newest[0])
        self.assertEqual(self.list.group_rows[1], newest[-1] + 1)
        self.assertEqual(self.list.fold_row, self.list.row_of['r8.1-f16'] + 1)
        self.assertEqual(table.group_rows(self.list.fold_row), older)
        layout = self.list.layout()
        self.assertLess(layout.indexOf(self.list.table), layout.indexOf(self.list.message))

    def test_r8_1_has_no_row_before_it_is_published_unless_a_copy_is_here(self):
        # #293: its release could not be read here (it does not exist yet): no row and no title, while
        # the recommended round, whose release is not there either, keeps its rows
        keys = ('r8.1-q8_0', 'r8.1-q6_k', 'r8.1-f16')
        self.show_list()
        self.assertIsNone(self.ctl.remote('r7.1-q8_0'))
        self.assertNotIn('r7.1-q8_0', self.list.hidden_keys, 'control')
        for key in keys:
            self.assertIn(key, self.list.hidden_keys)
            self.assertFalse(self.list.is_recommended(models.asset_by_key(key)))
        self.put(models.asset_by_key('r8.1-q8_0').file, b'r81')
        self.list.refresh()
        self.assertNotIn('r8.1-q8_0', self.list.hidden_keys)
        self.assertIn('r8.1-f16', self.list.hidden_keys)
        # published: every row is there, without a copy
        os.remove(os.path.join(self.dir, models.asset_by_key('r8.1-q8_0').file))
        found = [models.RemoteModel(models.asset_by_key(k), {'id': 9, 'size': 5}, 5) for k in keys]
        self.ctl.listing = self.ctl.listing._replace(models=[*self.ctl.listing.models, *found])
        self.list.refresh()
        self.assertFalse(set(keys) & set(self.list.hidden_keys))

    def test_a_group_title_is_one_bold_cell_across_every_column(self):
        from fomantic_qt.table import Span
        self.show_list()
        table = self.list.table
        for r in self.list.group_rows + [self.list.fold_row]:
            (title,) = table.rows[r].cells
            self.assertIsInstance(title, Span)
            self.assertEqual(title.columns, table.column_count())
            self.assertTrue(title.bold)
            first, last = table.cell_rect(r + 1, 0), table.cell_rect(r + 1, table.column_count() - 1)
            self.assertEqual(table.cell_rect(r, 0).left(), first.left())
            self.assertEqual(table.cell_rect(r, 0).right(), last.right())

    def test_every_round_offered_beside_says_when_to_take_it(self):
        from whispernib.ui import model_list
        self.assertEqual(set(model_list.BESIDE_NOTES), set(models.BESIDE))

    def test_a_long_group_title_wraps_and_never_widens_the_table(self):
        # a title wider than the table wraps in its row (a long translation); the table stays
        # as wide as it was and every button still has its room (#16 F8: in fomantic-qt a title
        # row is a span, so unlike the old grid it may move the columns, as a browser's does)
        self.show_list()
        table = self.list.table
        width = table.width()
        table.set_text(self.list.group_rows[0], 0, 'Wide ' * 80)
        self.list.refresh()
        lay = table.layout()
        widest = max(self.list.button(key).sizeHint().width() for key in self.list.keys())
        self.assertGreater(lay.col_w[3], widest)
        self.assertEqual(table.width(), width)
        self.assertGreater(len(lay.lines[self.list.group_rows[0]][0]), 1, 'the title wrapped')

    def test_a_file_its_release_does_not_carry_has_no_row_unless_it_is_here(self):
        # #272: r7.1 before q6_k is uploaded. A round that could not be read keeps its rows.
        self.show_list()
        self.assertIsNone(self.ctl.remote('r7.1-q6_k'))
        self.assertNotIn('r7.1-q6_k', self.list.hidden_keys, 'control: no r7.1 release at all')
        listing = self.ctl.listing
        spec = models.asset_by_key('r7.1-q8_0')
        self.ctl.listing = listing._replace(
            models=[*listing.models, models.RemoteModel(spec, {'name': spec.file}, 5)])
        self.list.refresh()
        self.assertIn('r7.1-q6_k', self.list.hidden_keys)
        self.assertNotIn('r7.1-q8_0', self.list.hidden_keys)
        self.put(models.asset_by_key('r7.1-q6_k').file, b'q')
        self.list.refresh()
        self.assertNotIn('r7.1-q6_k', self.list.hidden_keys)

    def test_only_the_recommended_row_gets_the_primary_download_button(self):
        from whispernib.ui import theme
        primary = {k for k in self.list.keys()
                   if self.list.button(k).kind == theme.PRIMARY_VARIANT}
        self.assertEqual(primary, {'r7.1-q8_0'})

    def test_without_a_discrete_card_q6_k_gets_the_primary_button(self):
        # #272
        from whispernib.ui import theme
        self.addCleanup(models.note_server_device, False)
        models.note_server_device(True)
        self.list.refresh()
        self.assertEqual({k for k in self.list.keys()
                          if self.list.button(k).kind == theme.PRIMARY_VARIANT}, {'r7.1-q6_k'})

    def test_a_rows_tooltip_says_whom_the_file_is_for_and_follows_the_recommendation(self):
        # #272
        self.addCleanup(models.note_server_device, False)
        q6 = models.asset_by_key('r7.1-q6_k').file
        name, text = self.list.cell_tooltip('r7.1-q6_k', 0).split('\n\n')
        self.assertEqual(name, q6)
        self.assertIn('沒有獨立顯示卡', text)
        self.assertNotIn('建議', text)
        self.assertIn('建議', self.list.cell_tooltip('r7.1-q8_0', 0))
        models.note_server_device(True)
        self.list.refresh()
        self.assertIn('建議', self.list.cell_tooltip('r7.1-q6_k', 0))
        self.assertNotIn('建議', self.list.cell_tooltip('r7.1-q8_0', 0))
        with mock.patch.object(self.list.table, 'set_tooltip') as set_tooltip:
            self.list.refresh()                 # nothing changed: nothing is set again
        set_tooltip.assert_not_called()

    def test_the_line_about_q6_k_shows_only_without_a_card_and_until_it_is_in_use(self):
        # #272
        self.addCleanup(models.note_server_device, False)
        hint = self.list.hint
        self.assertTrue(hint.isHidden())        # a computer with a card, or nothing known
        models.note_server_device(True)
        self.list.refresh()
        self.assertFalse(hint.isHidden())
        said = self.list.hint_text(self.list.in_use_key())
        self.assertIn('r7.1 q6_k', said)
        self.assertIn('處理器或內建顯示晶片轉寫', said)
        self.assertNotIn('獨立顯示卡', said)       # a computer with a card set to CPU has one
        with mock.patch.object(hint, 'setText') as set_text:
            self.list.refresh()
        set_text.assert_not_called()
        layout = self.list.layout()
        self.assertGreater(layout.indexOf(hint), layout.indexOf(self.list.table))
        self.put(models.asset_by_key('r7.1-q6_k').file, b'q')
        self.list.refresh()
        self.assertEqual(self.list.in_use_key(), 'r7.1-q6_k')       # control
        self.assertTrue(hint.isHidden())

    def test_a_downloaded_model_not_in_use_offers_use(self):
        self.put(Q8, self.gh.model)
        self.put(F16, b'f' * 10)
        os.utime(os.path.join(self.dir, F16), (1, 1))        # q8_0 is the newest
        self.list.refresh()
        self.assertEqual(self.state('f16'), 'downloaded')
        self.assertEqual(self.list.status_text('f16'), '已下載')
        button = self.list.button('f16')
        # without a word on the button the tooltip alone says that 套用 comes after
        self.assert_icon_alone(button, 'check', '使用這個模型\n\n按「套用」後才會使用。',
                               f"使用模型 {self.name_of('f16')}")
        self.assertEqual(button.accessibleDescription(), '按「套用」後才會使用。')
        self.assertTrue(button.isEnabled())
        spec = next(s for s in self.list.specs if s.key == 'f16')
        self.list._show_button(spec, 'mismatch', True)
        self.assertEqual(button.accessibleDescription(), '')

    def name_of(self, key):
        """The model's name as the trash button says it."""
        return self.list.delete_button(key).accessibleName().removeprefix('刪除 ')

    def assert_icon_alone(self, button, icon, tip, name):
        """`ui icon button` (#450, the maintainer 2026-12-27: no word on 「使用」)."""
        self.assertEqual((button.text(), button.icon_name()), ('', icon))
        self.assertEqual((button.toolTip(), button.accessibleName()), (tip, name))

    def test_use_is_disabled_and_says_why_while_the_file_is_checked(self):
        self.put(Q8, self.gh.model)
        self.put(F16, b'f' * 10)
        os.utime(os.path.join(self.dir, F16), (1, 1))        # q8_0 is the newest: f16 is not in use
        self.list.refresh()
        spec = next(s for s in self.list.specs if s.key == 'f16')
        for state in ('verifying', 'queued'):
            with self.subTest(state):
                self.list._show_button(spec, state, True)
                button = self.list.button('f16')
                self.assert_icon_alone(button, 'check', '使用這個模型\n\n要等檔案檢查完。',
                                       f"使用模型 {self.name_of('f16')}")
                self.assertEqual(button.accessibleDescription(), '要等檔案檢查完。')
                self.assertFalse(button.isEnabled())

    def test_every_state_of_the_row_is_one_square_button_and_the_row_does_not_jump(self):
        self.show_list()
        spec = next(s for s in self.list.specs if s.key == 'f16')
        button = self.list.button('f16')
        sizes = {}
        for state in ('absent', 'downloading', 'waiting', 'downloaded', 'verifying', 'queued',
                      'mismatch', 'failed', 'outdated'):
            self.list._show_button(spec, state, True)
            sizes[state] = button.sizeHint()
            self.assertEqual(button.text(), '', state)
            self.assertIsNotNone(button.icon_name(), state)
            self.assertTrue(button.accessibleName(), state)
        self.assertEqual(len({(s.width(), s.height()) for s in sizes.values()}), 1, sizes)
        self.assertEqual(sizes['downloaded'], self.list.delete_button('f16').sizeHint())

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
        # #158: what a screen reader says is about this state, not the download before it
        button = self.list.button('q8_0')
        self.assertEqual((button.text(), button.icon_name(), button.toolTip()), ('', 'x', '取消下載'))
        self.assertTrue(button.accessibleName().startswith('取消下載 '), button.accessibleName())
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
        self.assertEqual(self.list.status_text('q8_0'), '0%')   # #251: no word, no room for one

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
        self.assertEqual(self.list.button('q8_0').icon_name(), 'check')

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


class ProgressReports(ListCase):
    """A report of progress comes ten times a second: it changes its row's state cell and nothing
    else. It used to refresh every row (files looked up on the disk, icons read, buttons styled),
    which kept the GUI thread busy for a whole download (0.3.6-rc.1). Counts of work, not times."""

    WORK = ((models, 'local_candidates'), (models, 'resolve_model'), (os.path, 'getsize'))

    def work_of(self, act):
        """{what: calls} during `act()`, over everything a refresh does."""
        spies = {}
        with contextlib.ExitStack() as stack:
            for owner, name in self.WORK + ((type(self.list), 'refresh'),
                                            (type(self.list), '_show_button'),
                                            (type(self.list), '_show_state')):
                spies[name] = stack.enter_context(mock.patch.object(
                    owner, name, autospec=True, side_effect=getattr(owner, name)))
            act()
        return {name: spy.call_count for name, spy in spies.items()}

    def looks_of(self, act):
        """{path: how often `act()` asked the disk about it}."""
        asked, real = {}, os.stat

        def stat(path, *args, **kwargs):
            asked[str(path)] = asked.get(str(path), 0) + 1
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'stat', stat):
            act()
        return asked

    def test_a_refresh_looks_once_for_each_file(self):
        """Each row looked twice, for its state and for its size, and each time for the bundled model too, which
        has nothing to do with the row."""
        self.put(Q8, self.gh.model)
        self.show_list()
        asked = self.looks_of(self.list.refresh)
        self.assertGreaterEqual(asked.pop(os.path.join(self.dir, Q8)), 1)       # the size is one more look
        self.assertGreater(len([path for path in asked if path.endswith(('.bin', '.gguf'))]), 10, 'the control')
        # (the field's path and the row's own file are found on two ways)
        self.assertEqual({path: n for path, n in asked.items() if n > 1}, {})

    def test_the_next_refresh_looks_again(self):
        self.show_list()
        self.assertEqual(self.state('q8_0'), 'absent')
        path = self.put(Q8, self.gh.model)
        self.list.refresh()
        self.assertIn(self.state('q8_0'), ('in_use', 'downloaded'))
        self.assertTrue(self.list.local_files(models.asset_by_key('q8_0')))
        os.remove(path or os.path.join(self.dir, Q8))
        self.assertFalse(self.list.local_files(models.asset_by_key('q8_0')), 'nothing is kept after a refresh')
        self.list.refresh()
        self.assertEqual(self.state('q8_0'), 'absent')

    def test_a_download_report_touches_its_own_cell_only(self):
        self.slow_model()
        self.show_list()
        self.list.button('q8_0').click()
        self.assertEqual(self.state('q8_0'), 'downloading')
        self.assertGreater(self.work_of(self.list.refresh)['local_candidates'], 0, 'the control')

        def reports():
            for done in range(1, 21):
                self.ctl.on_download_progress('q8_0', done, 100)
        work = self.work_of(reports)
        self.assertEqual(work.pop('_show_state'), 20)
        self.assertEqual(set(work.values()), {0}, work)
        self.assertEqual(self.list.download_row('q8_0').percent, 20)

    def test_a_check_report_touches_its_own_cell_only(self):
        self.put(Q8, self.gh.model)
        self.put(F16, b'f' * 10)
        os.utime(os.path.join(self.dir, F16), (1, 1))        # q8_0 is the newest: in use
        cancel = self.ctl.check_cancel = threading.Event()
        self.ctl._waiting.update(('q8_0', 'f16'))
        for key in ('q8_0', 'f16'):
            self.ctl._set_check(key, update_ui.QUEUED)
            self.ctl._on_hash_progress(cancel, key, 0)       # queued -> checking: a new state
        self.assertEqual((self.state('q8_0'), self.state('f16')), ('verifying', 'verifying'))

        def reports():
            for percent in range(1, 11):
                for key in ('q8_0', 'f16'):
                    self.ctl._on_hash_progress(cancel, key, percent)
        work = self.work_of(reports)
        self.assertEqual(work.pop('_show_state'), 20)
        self.assertEqual(set(work.values()), {0}, work)
        self.assertEqual(self.list.status_text('f16'), '檢查中… 10%')
        self.assertEqual(self.list.status_text('q8_0'), '檢查中… 10%')  # #542: the row in use too
        self.assertTrue(self.list.button('q8_0').isHidden())

    def test_a_file_that_is_read_shows_no_percentage_while_the_checksums_are_awaited(self):
        """#432: its last report was 「檢查中… 100%」, and the row stayed on that until the checksums came."""
        self.put(Q8, self.gh.model)
        self.put(F16, b'f' * 10)
        os.utime(os.path.join(self.dir, F16), (1, 1))        # q8_0 is the newest: in use
        come, real, shown = threading.Event(), models.fetch_expected, []
        self.addCleanup(come.set)

        def late(*args):
            come.wait(60)
            return real(*args)

        def note(_key):
            shown.append(self.list.status_text('f16'))
        self.ctl.rowChanged.connect(note)
        self.addCleanup(self.ctl.rowChanged.disconnect, note)
        with mock.patch.object(models, 'fetch_expected', late):
            self.show_list()
            self.assertTrue(pump(lambda: shown and not self.ctl._waiting))
            self.assertIn('檢查中… 100%', shown, 'the control: the file was read before the eyes')
            self.assertTrue(self.ctl.checking(), 'the checksums are awaited')
            self.assertEqual(self.list.status_text('f16'), '檢查中…')
            come.set()
            self.assertTrue(pump(lambda: not self.ctl.checking()))
        self.assertEqual(self.state('f16'), 'mismatch')

    def test_the_end_of_a_download_is_a_change_of_every_row(self):
        self.slow_model()
        self.show_list()
        self.list.button('q8_0').click()
        self.assertTrue(self.list.button('f16').isEnabled(), '#246: a click would queue it')
        self.ctl.on_download_progress('q8_0', 42, 100)
        self.list.button('q8_0').click()                     # 取消
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.ctl.download_key is None))
        self.assertEqual(self.state('q8_0'), 'absent')
        self.assertTrue(self.list.button('f16').isEnabled())

    def test_a_refresh_that_changes_nothing_styles_no_button_and_reads_no_icon(self):
        from fomantic_qt import icon as fomantic_icon
        self.show_list()
        self.list.refresh()
        button = type(self.list.button('q8_0'))
        with mock.patch.object(fomantic_icon, 'register') as register, \
                mock.patch.object(button, 'set_active') as styled:
            self.list.refresh()
            self.assertEqual((register.call_count, styled.call_count), (0, 0))
            self.list.button('q8_0').set_variant('red')      # the control
            self.assertEqual(styled.call_count, 1)


class FoldedOlder(ControllerCase):
    """#188: the whisper.cpp list's older rounds are one collapsible group row of the table under
    the newest round (#16 F8: fomantic-qt's collapsible row), closed until something the user
    works with is inside."""

    NEWEST = 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin'
    OLDER = 'ggml-whisper-turbo-zhtw-r4-q8_0.bin'

    def make(self, path=None):
        """A list whose model path field holds `path` (a mutable cell: panel.field['path'])."""
        from whispernib.ui.model_list import ModelList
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
        return panel.fold_phase()

    def settle(self, panel, phase='open'):
        assert_within(self, lambda: panel.fold_phase() == phase, f'the fold {phase}')

    def title_summary(self, panel):
        return panel.fold_summary()

    # -- what it is ------------------------------------------------------------------------
    def test_the_older_group_is_one_collapsible_row_titled_older_and_it_starts_closed(self):
        panel = self.make()
        table = panel.table
        self.assertEqual(panel.fold_title, '舊版')
        self.assertEqual(table.groups(), [panel.fold_row])
        self.assertTrue(table.rows[panel.fold_row].collapsible)
        self.assertEqual(self.phase(panel), 'closed')
        self.assertFalse(panel.folded_open())
        self.assertEqual(table.focusPolicy(), Qt.TabFocus)
        # one table: 「建議」, its three models and their preview file, 「另一種選擇」 and its three
        # (#293), 「舊版」, its six models and one
        self.assertEqual(table.row_count(), 1 + 4 + 1 + 3 + 1 + 7)
        self.assertEqual(len(table.group_rows(panel.fold_row)), 7)
        panel.show()
        self.assertFalse(panel.button('q8_0').isVisible())
        self.assertTrue(panel.button('r7.1-q8_0').isVisible())

    def test_the_header_and_the_newest_rows_are_as_they_were(self):
        panel = self.make()
        self.assertEqual(list(panel.table.headers), ['模型', '大小', '狀態', '動作'])
        self.assertEqual([panel.cell(k, 0) for k in panel.keys()],
                         ['r7.1 q8_0', 'r7.1 q6_k', 'r7.1 f16', 'r7.1 即時預覽',
                          'r8.1 q8_0', 'r8.1 q6_k', 'r8.1 f16', 'r6 q8_0', 'r6 f16', 'r6 即時預覽',
                          'r4 q8_0', 'r4 f16', 'r3.2 q8_0', 'r3.2 f16'])
        self.assertEqual([panel.row_state(k) for k in panel.keys()], ['absent'] * 14)

    def test_the_folded_rows_line_up_with_the_ones_above(self):
        # the newest model is in use and an older one is downloaded: the action column of both
        # lines up (one table: the same columns), and opening the group changes no column
        self.put(self.NEWEST, b'newest')
        self.put(self.OLDER, b'older')
        os.utime(os.path.join(self.dir, self.OLDER), (1, 1))
        panel = self.make()
        panel.show()
        closed = list(panel.table.layout().col_w)
        panel.table.open_group(panel.fold_row, animate=False)
        self.assertEqual(panel.button('r4-q8_0').icon_name(), 'check')
        self.assertEqual(panel.button('r7.1-f16').text(), '')
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(panel.table.layout().col_w, closed)
        a, b = panel.button('r7.1-f16'), panel.button('r4-q8_0')
        self.assertTrue(a.isVisible() and b.isVisible())        # control: both are laid out
        self.assertEqual(a.mapTo(panel, a.rect().topLeft()).x(),
                         b.mapTo(panel, b.rect().topLeft()).x())
        for column in range(4):
            self.assertEqual(panel.table.cell_rect(panel.row_of['r7.1-f16'], column).left(),
                             panel.table.cell_rect(panel.row_of['q8_0'], column).left())

    # -- opening by itself ---------------------------------------------------------------
    def test_the_model_in_use_opens_it_at_once_with_no_slide(self):
        self.put(self.OLDER, b'older')                  # the only model: the one in use
        panel = self.make()
        self.assertEqual(panel.row_state('r4-q8_0'), 'in_use')
        self.assertEqual(self.phase(panel), 'open')     # not 'opening': built open, no animation
        self.assertTrue(panel.folded_open())

    def test_an_in_use_model_in_the_newest_round_leaves_it_closed(self):
        self.put(self.NEWEST, b'newest')
        self.put(self.OLDER, b'older')
        os.utime(os.path.join(self.dir, self.OLDER), (1, 1))
        panel = self.make()
        self.assertEqual(panel.row_state('r7.1-q8_0'), 'in_use')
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
        panel.table.open_group(panel.fold_row, animate=False)
        self.put(self.NEWEST, b'newest')                # the model in use moves to the newest round
        panel.refresh()
        self.assertEqual(panel.row_state('r7.1-q8_0'), 'in_use')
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
        panel.table.close_group(panel.fold_row)
        self.settle(panel, 'closed')
        for _ in range(3):
            panel.refresh()                             # every progress tick refreshes
        self.assertEqual(self.phase(panel), 'closed')

    # -- the summary ---------------------------------------------------------------------
    def test_the_summary_counts_the_models_and_the_downloaded_ones(self):
        panel = self.make()
        self.assertEqual(self.title_summary(panel), '6 個模型，0 個已下載')
        self.put(self.OLDER, b'older')
        self.put(F16, b'f' * 10)
        panel.refresh()
        self.assertEqual(self.title_summary(panel), '6 個模型，2 個已下載')

    def test_a_model_in_the_newest_round_is_not_counted(self):
        self.put(self.NEWEST, b'newest')
        panel = self.make()
        self.assertEqual(self.title_summary(panel), '6 個模型，0 個已下載')

    def test_the_summary_follows_a_finished_download_and_a_deleted_model(self):
        panel = self.make()
        panel.set_controller(self.ctl)
        panel.show()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertEqual(self.title_summary(panel), '6 個模型，0 個已下載')
        panel.button('q8_0').click()
        self.assertTrue(pump(lambda: self.installed))
        assert_within(self, lambda: self.title_summary(panel) == '6 個模型，1 個已下載',
                      'the summary to count the finished download')
        os.remove(os.path.join(self.dir, Q8))               # deleted outside the program
        self.ctl.start_checks()
        panel.refresh()
        self.assertEqual(self.title_summary(panel), '6 個模型，0 個已下載')

    def test_the_summary_in_english_reads_a_singular_and_a_plural(self):
        from whispernib import i18n
        text = i18n.translate_in('en', 'model_list', '%n model(s), {downloaded} downloaded')
        self.assertIn('{downloaded} downloaded', text)
        self.assertEqual(text.split(',')[0], '%n model')     # the singular form; "%n models" follows

    # -- the keyboard ----------------------------------------------------------------------
    def test_tab_reaches_the_title_and_enter_and_space_toggle_it(self):
        from PySide6.QtTest import QTest
        panel = self.make()
        panel.show()
        self.assertTrue(QTest.qWaitForWindowExposed(panel))
        table = panel.table
        self.assertEqual(table.focusPolicy(), Qt.TabFocus)
        before = table.previousInFocusChain()
        while not (before.isVisible() and before.isEnabled() and before.focusPolicy() & Qt.TabFocus):
            before = before.previousInFocusChain()     # the widget Tab leaves for the title
        before.setFocus(Qt.TabFocusReason)
        QTest.keyClick(before, Qt.Key_Tab)
        self.assertIs(QApplication.focusWidget(), table)
        self.assertEqual(table.focused_group(), panel.fold_row)
        QTest.keyClick(table, Qt.Key_Return)
        self.assertIn(self.phase(panel), ('opening', 'open'))
        self.settle(panel)
        QTest.keyClick(table, Qt.Key_Space)
        self.assertIn(self.phase(panel), ('closing', 'closed'))
        self.settle(panel, 'closed')

    def test_a_closed_group_takes_no_tab_stop_inside_it(self):
        panel = self.make()
        panel.show()
        self.assertFalse(panel.button('q8_0').isVisible())
        self.assertFalse(panel.download_row('q8_0').isVisible())


class FoldRowInTheTable(ListCase):
    """#188, maintainer 2026-12-20 on 0.3.5: the 「舊版」 fold is a row of the table (#16 F8: a
    collapsible row of the same fomantic-qt table, right under the newest rows, as tall as the
    「建議」 row), and its slide never moves the rows above it nor anything above the table. In the
    settings window, whose page is several widgets deep in a scroll area: that depth is what made
    the rows above give way while the page caught up (0.3.5)."""

    def setUp(self):
        super().setUp()
        self.show_list()
        # the counts of the tokens come from a thread and make the page higher, which ends a slide
        budget = self.window.token_budget
        assert_within(self, lambda: 0 < budget.sequence == budget.applied and not budget.timer.isActive(),
                      'the counts of the tokens')
        table, row = self.list.table, self.list.fold_row
        if table.group_phase(row) != 'closed':          # the fold starts closed in these tests
            table.close_group(row, animate=False)
        for _ in range(5):
            APP.processEvents()

    def test_the_fold_row_is_a_row_of_the_table_under_its_last_row(self):
        table, row = self.list.table, self.list.fold_row
        lay = table.layout()
        self.assertTrue(table.is_group(row) and table.rows[row].collapsible)
        # the last row in view above it: r8.1's rows and their title are hidden here (#293)
        last = max(r for r in range(row) if lay.shown[r])
        self.assertEqual(last, self.list.row_of['r7.1-preview'])
        self.assertTrue(lay.shown[row])                                 # control: laid out
        self.assertEqual(lay.rows[row].top(), lay.rows[last].bottom(), 'no gap')
        self.assertEqual((lay.rows[row].left(), lay.rows[row].right()),
                         (lay.rows[last].left(), lay.rows[last].right()))
        # as tall as the 「建議」 row (which, the first body row, has no top border of its own)
        top = self.list.group_rows[0]
        self.assertEqual(lay.rows[row].height() - lay.boxes[row][0].border[0],
                         lay.rows[top].height() - lay.boxes[top][0].border[0])
        # closed, it is the table's last row: the frame ends under it
        self.assertAlmostEqual(lay.height, lay.rows[row].bottom() + lay.border, places=3)

    def test_nothing_above_the_fold_moves_while_it_opens(self):
        table, row = self.list.table, self.list.fold_row
        above = list(range(row + 1))

        def where():
            lay = table.layout()
            top = table.mapTo(self.list, table.rect().topLeft()).y()
            return ([(lay.rows[r].top() + top, lay.rows[r].height()) for r in above],
                    self.list.title.geometry(), table.y())
        before = where()
        start_height = self.list.height()
        table.open_group(row)                               # the user's click: a slide (#328)
        slide = table.slide()
        slide.animation.pause()                             # stepped by hand, frame by frame
        bar, heights, ends = slide.area.verticalScrollBar(), [], []
        for t in range(0, slide.animation.duration(), 25):
            slide.animation.setCurrentTime(t)
            APP.processEvents()                             # one pass of the event loop
            heights.append((self.list.height(), table.height()))
            ends.append(bar.maximum())
            self.assertEqual(where(), before, f'at {t} ms')
            # the page took the table's new height in the same pass: the list holds it whole
            self.assertGreaterEqual(self.list.height(),
                                    table.y() + table.height(), f'at {t} ms')
        self.assertEqual(self.list.fold_phase(), 'opening')
        slide.animation.setCurrentTime(slide.animation.duration())
        self.assertEqual(self.list.fold_phase(), 'open')
        # one layout for the whole way, and what is shown grows step by step
        self.assertGreater(heights[0][0], start_height)
        self.assertEqual(len(set(heights)), 1, heights)
        self.assertEqual(ends, sorted(ends))
        self.assertGreater(len(set(ends)), 5, ends)

    def counts_arrive(self, page):
        """The counts of the tokens come from a worker, and the page gets longer below the list."""
        high = page.height()
        for note in self.window.token_budget.notes.values():
            note.setText(note.text() + '\none\ntwo\nthree\nfour\nfive')
            note.show()
        assert_within(self, lambda: page.height() > high, 'a higher page')

    def test_a_line_that_comes_late_below_the_list_does_not_end_the_slide(self):
        """Until 0.4.1 it did (#328): the pictures show a page that is gone. But on a slow computer the rows
        jumped then, and what is old in the pictures is only below the list, for the rest of the slide."""
        table, row = self.list.table, self.list.fold_row
        table.open_group(row)
        slide = table.slide()
        slide.animation.pause()
        slide.animation.setCurrentTime(75)
        self.counts_arrive(slide.area.widget())
        slide.animation.setCurrentTime(100)
        self.assertIs(table.slide(), slide)
        self.assertEqual(self.list.fold_phase(), 'opening')
        slide.animation.setCurrentTime(slide.animation.duration())
        self.assertIsNone(table.slide())
        self.assertEqual(self.list.fold_phase(), 'open')

    def test_a_slide_that_was_ended_is_not_touched_by_what_comes_later(self):
        """It dies with its animation; the counts, a new size and the next slide find nothing of it."""
        table, row = self.list.table, self.list.fold_row
        table.open_group(row)
        slide = table.slide()
        page, animation = slide.area.widget(), slide.animation
        slide.animation.pause()
        slide.animation.setCurrentTime(75)
        self.list._row_changed('q8_0')              # a refresh ends it
        self.assertIsNone(table.slide())
        assert_within(self, lambda: not shiboken6.isValid(slide), 'the slide to be deleted')
        assert_within(self, lambda: not shiboken6.isValid(animation), 'its animation to be deleted')
        self.counts_arrive(page)
        self.assertEqual(self.list.fold_phase(), 'open')
        table.close_group(row)
        self.assertIsNot(table.slide(), slide)
        self.assertEqual(self.list.fold_phase(), 'closing')
        table.end_slide()
        self.assertEqual(self.list.fold_phase(), 'closed')

    def test_a_refresh_ends_the_slide_and_a_report_of_progress_does_not(self):
        table, row, key = self.list.table, self.list.fold_row, 'q8_0'
        for only_progress, phase in ((True, 'opening'), (False, 'open')):
            table.close_group(row, animate=False)
            table.open_group(row)
            self.assertEqual(self.list.fold_phase(), 'opening')
            with mock.patch.object(self.list, '_only_progress', lambda key: only_progress):
                self.list._row_changed(key)
            self.assertEqual(self.list.fold_phase(), phase)


class Use(ListCase):
    def setUp(self):
        super().setUp()
        self.q8 = self.put(Q8, self.gh.model)
        self.f16 = self.put(F16, b'f' * 10)
        os.utime(self.f16, (1, 1))
        self.list.refresh()

    def test_use_fills_the_field_and_writes_nothing_before_apply(self):
        from whispernib.utils import ConfigManager
        self.list.button('f16').click()
        self.assertEqual(self.setting.value(), self.f16)
        self.assertIsNone(ConfigManager.get_config_value(*MODEL_PATH))
        self.assertTrue(self.window.has_unsaved_changes())
        self.assertEqual(self.state('f16'), 'in_use', 'the list follows the field')
        self.assertEqual(self.state('q8_0'), 'downloaded')

    def test_apply_stores_it_and_rebuilds_the_engine_once(self):
        from whispernib.utils import ConfigManager
        from whispernib.ui import settings_window as sw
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
