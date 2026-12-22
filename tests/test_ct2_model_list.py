# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#54: the CT2 (faster-whisper) model list in the Model tab (ui/model_list.py `Ct2ModelList`),
driven by ct2_controller.Ct2ModelController, the counterpart of the whisper.cpp list (#65).

- one row per catalogue model in two groups, our own and the original OpenAI sizes, each with
  name, size, state and one action, the same states and actions as the whisper.cpp list;
- the old `local.model` dropdown is gone, the file still loads: with no model path the row
  「使用中」 is the size the settings file names (`large` / `turbo` are aliases);
- 「下載」 downloads into <models dir>/ct2/<key> with every file checked, 「使用」 puts that
  FOLDER into the model path (nothing is stored before 套用), a folder of your own is allowed;
- our own model reads the models release: until its assets are uploaded the row says 尚未發佈;
- the list fits the narrowest window in both languages (tests/test_settings_layout.py), and the
  panel of one backend never answers to the other's controller.

The Hugging Face side is tests/ct2_support.FakeHuggingFace on 127.0.0.1; every folder is temporary.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ct2_model_list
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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import ct2_controller  # noqa: E402
from whisperwriter import ct2_models  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter.ui.model_list import Ct2ModelList, ModelList  # noqa: E402
from ct2_support import FakeHuggingFace, make_spec  # noqa: E402

MODEL_PATH = 'model_options.local.model_path'
TINY = {'model.bin': b'T' * 50000, 'config.json': b'{"t": 1}'}
BASE = {'model.bin': b'B' * 60000, 'config.json': b'{"b": 1}'}


def pump(until, limit=500):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Case(unittest.TestCase):
    """A temporary models folder, a two-model stock catalogue served by a fake Hugging Face,
    and the settings window in local CT2 mode."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dir = os.path.join(self.root, 'models')
        for name, value in (('model_dirs', lambda environ=None: [self.dir]),
                            ('models_dir', lambda environ=None: self.dir)):
            patch = mock.patch.object(models, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.tiny, self.base = make_spec('tiny', TINY), make_spec('base', BASE)
        patch = mock.patch.object(ct2_models, '_STOCK', [self.tiny, self.base])
        patch.start()
        self.addCleanup(patch.stop)
        # two of our own rounds, the newest and one older (the fake GitHub below serves two
        # releases); the real catalogue has more (#177: r7.1, r6, r4), which changes nothing here
        patch = mock.patch.object(ct2_models, '_OWN', ct2_models.own_models()[:2])
        patch.start()
        self.addCleanup(patch.stop)
        # a read returns once CHUNK bytes came (http.client): small, so the progress of a slow
        # test download is seen in steps and a cancel has something to interrupt
        patch = mock.patch.object(ct2_models, 'CHUNK', 2048)
        patch.start()
        self.addCleanup(patch.stop)
        self.hf = FakeHuggingFace()
        self.addCleanup(self.hf.close)
        self.hf.serve(self.tiny, TINY)
        self.hf.serve(self.base, BASE)
        self.out = io.StringIO()
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.notes, self.installed = [], []
        self.release = {'assets': []}
        self.asked_tags, self.release_error, self.release_error_tag = [], None, None
        self.own_files = {'model.bin': b'O' * 40000, 'config.json': b'{"own": 1}'}
        self.older_files = {'model.bin': b'R' * 30000, 'config.json': b'{"older": 1}'}
        self.older_release = {'assets': []}     # the release of the older round (#154)

        class Client:
            """The GitHub side: the models release of the tag asked for, its SHA256SUMS.txt and
            a download that writes the asset's bytes (the real one is updater.Updater)."""

            def release_by_tag(inner, tag):
                self.asked_tags.append(tag)
                if self.release_error is not None and self.release_error_tag in (None, tag):
                    raise self.release_error
                return self.release if tag == self.own.tag else self.older_release

            def open_asset(inner, asset):
                body = self.sums_parts[asset['round']].encode()      # each release has its own
                return contextlib.closing(io.BytesIO(body))

            def fetch_verified(inner, asset, sums, final, need, progress=None, cancel=None,
                               disk_usage=None):
                files = self.older_files if asset['name'].startswith(self.older.prefix) \
                    else self.own_files
                prefix = self.older.prefix if files is self.older_files else self.own.prefix
                data = files[asset['name'][len(prefix):]]
                with open(final, 'wb') as f:
                    f.write(data)
                if progress:
                    progress(len(data), len(data))
                return final

        self.client = Client()
        self.own = ct2_models.own_model()
        self.older = ct2_models.own_models()[1]
        self.sums_parts = {}
        self.ctl = self.controller()

    def asked(self):
        """Every release was read, or the read failed (#154: then the rows stay, with the reason)."""
        return self.ctl.listing is not None or bool(self.ctl.read_failed)

    def sums_line(self, spec, files):
        return ''.join(f'{hashlib.sha256(data).hexdigest()}  {spec.prefix}{name}\n'
                       for name, data in files.items())

    def release_of(self, spec, files, part):
        return {'assets': [{'name': spec.prefix + name, 'size': len(data), 'state': 'uploaded'}
                           for name, data in files.items()]
                + [{'name': models.SUMS_FILE, 'size': 1, 'state': 'uploaded', 'round': part}]}

    def publish(self):
        """The release now carries our model: its assets and a SHA256SUMS.txt naming them."""
        self.sums_parts['own'] = self.sums_line(self.own, self.own_files)
        self.release = self.release_of(self.own, self.own_files, 'own')

    def publish_older(self):
        """The same for the older round (r6 since #177, r4 before), with a SHA256SUMS.txt of its own as every real
        release has: it names only that round's files."""
        self.sums_parts['older'] = self.sums_line(self.older, self.older_files)
        self.older_release = self.release_of(self.older, self.older_files, 'older')

    def controller(self, client='default'):
        client = self.client if client == 'default' else client
        ctl = ct2_controller.Ct2ModelController(
            lambda: (client, 'enabled' if client else 'no token'),
            lambda title, text: self.notes.append(text), self.installed.append,
            models_dir=lambda: self.dir, digests=models.DigestCache(),
            hf_base=self.hf.base)
        self.addCleanup(ctl.shutdown)
        return ctl

    def window(self, **overrides):
        from test_settings_conformance import ENVIRONMENTS, env_window
        w = env_window(self, ENVIRONMENTS['linux (all tools)'], **{
            'model_options.use_api': False, 'model_options.local.backend': 'ctranslate2',
            **overrides})
        w.set_ct2_model_controller(self.ctl)
        setting = w.settings[MODEL_PATH]
        return w, setting, setting.panel

    def put_model(self, key, data):
        folder = os.path.join(self.dir, ct2_models.SUBDIR, key)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'model.bin'), 'wb') as f:
            f.write(data)
        return folder


class Placement(Case):
    def test_the_list_is_the_ct2_one_under_the_model_path_and_the_old_dropdown_is_gone(self):
        w, setting, panel = self.window()
        self.assertIsInstance(panel, Ct2ModelList)
        self.assertIsInstance(panel, ModelList)
        self.assertNotIn('model_options.local.model', w.settings)      # no dropdown any more
        self.assertEqual(panel.title.text(), '可用的模型')
        layout = setting.field.parentWidget().layout()
        self.assertEqual(layout.indexOf(panel), layout.indexOf(setting.field) + 1)

    def test_the_whispercpp_list_still_has_the_whispercpp_controller_only(self):
        w, _setting, panel = self.window()
        other = w.settings['model_options.whispercpp.model_path'].panel
        self.assertNotIsInstance(other, Ct2ModelList)
        self.assertIs(panel.controller, self.ctl)
        self.assertIsNot(other.controller, self.ctl)

    def test_three_groups_our_newest_our_older_then_the_original_sizes_each_with_a_title_row(self):
        _w, _setting, panel = self.window()
        table = panel.table
        keys = panel.keys()
        self.assertEqual(keys, [self.own.key, self.older.key, 'tiny', 'base'])
        titles = [table.cell(r, 0) for r in panel.title_rows]
        self.assertEqual(titles, ['WhisperNib', 'WhisperNib 舊版', 'OpenAI 原版'])
        self.assertEqual(panel.title_rows, [0, 2, 4])
        for r in panel.title_rows:      # each title is one bold cell across the whole row
            self.assertTrue(table.is_group(r))
            self.assertTrue(table.rows[r].cells[0].bold)
        self.assertEqual(table.row_count(), 7)
        self.assertEqual([panel.row_of[k] for k in keys], [1, 3, 5, 6])
        self.assertEqual(table.cell(5, 0), 'tiny')
        self.assertIn('test/tiny', table.tooltip(5, 0))

    def test_titles_and_states_are_zh_tw_and_english_is_the_source_text(self):
        # this module runs in zh-TW (zh_tw_module); the English is the source text
        from whisperwriter.ui import model_list
        _w, _setting, panel = self.window()
        self.assertEqual(panel.status_text('tiny'), '未下載')
        self.assertEqual(model_list.GROUP_OPENAI, 'OpenAI original')


class WhatIsInUse(Case):
    def test_with_no_path_the_row_in_use_is_the_size_an_old_file_names(self):
        _w, _setting, panel = self.window(**{'model_options.local.model': 'base'})
        self.assertEqual(panel.row_state('base'), 'in_use')
        self.assertEqual(panel.row_state('tiny'), 'absent')
        self.assertTrue(panel.button('base').isHidden())

    def test_the_openai_sizes_fold_and_open_at_once_when_one_of_them_is_in_use(self):
        # #205 (maintainer 2026-12-20): 「OpenAI 原版」 folds as the whisper.cpp 「舊版」 does (#188)
        _w, _setting, panel = self.window(**{'model_options.local.model': 'base'})
        self.assertEqual(panel.fold_title, 'OpenAI 原版')
        self.assertTrue(panel.table.rows[panel.fold_row].collapsible)
        self.assertEqual([panel.row_of[k] for k in ('tiny', 'base')],
                         panel.table.group_rows(panel.fold_row))
        self.assertEqual(panel.fold_phase(), 'open', 'built open, with no slide')
        self.assertEqual(panel.fold_summary(), '2 個模型，0 個已下載')

    def test_the_openai_sizes_stay_folded_while_our_own_model_is_in_use(self):
        folder = self.put_model(self.own.key, b'own')
        _w, _setting, panel = self.window(**{'model_options.local.model': 'base',
                                             MODEL_PATH: folder})
        self.assertEqual(panel.row_state(self.own.key), 'in_use')
        self.assertEqual(panel.fold_phase(), 'closed')
        self.assertFalse(panel.button('tiny').isVisible())
        # a stock size picked later (a path into its folder) opens it with a slide
        tiny = self.put_model('tiny', TINY['model.bin'])
        panel.path_value = lambda: tiny
        panel.refresh()
        self.assertEqual(panel.row_state('tiny'), 'in_use')
        self.assertEqual(panel.fold_phase(), 'opening')

    def test_an_alias_names_its_row(self):
        # the stock catalogue of this test has no turbo row: the real one does
        with mock.patch.object(ct2_models, '_STOCK', ct2_models._load_stock()):
            _w, _setting, panel = self.window(**{'model_options.local.model': 'turbo'})
            self.assertEqual(panel.row_state('large-v3-turbo'), 'in_use')
            self.assertEqual(panel.row_state('large-v3'), 'absent')

    def test_a_path_that_is_a_row_folder_wins_over_the_old_name(self):
        folder = self.put_model('tiny', TINY['model.bin'])
        _w, _setting, panel = self.window(**{'model_options.local.model': 'base',
                                             MODEL_PATH: folder})
        self.assertEqual(panel.row_state('tiny'), 'in_use')
        self.assertEqual(panel.row_state('base'), 'absent')

    def test_a_folder_of_your_own_marks_no_row(self):
        mine = os.path.join(self.root, 'my-own-model')
        os.makedirs(mine)
        _w, _setting, panel = self.window(**{MODEL_PATH: mine})
        self.assertEqual({k: panel.row_state(k) for k in panel.keys()},
                         {self.own.key: 'absent', self.older.key: 'absent', 'tiny': 'absent',
                          'base': 'absent'})

    def test_the_old_name_is_still_stored_and_saved_untouched(self):
        w, _setting, _panel = self.window(**{'model_options.local.model': 'small'})
        self.assertEqual(w.shown_value('model_options.local.model'), 'small')
        config = w.widget_config()
        self.assertEqual(config['model_options']['local']['model'], 'small')


class Downloading(Case):
    def start(self, key):
        # no size of this catalogue is the one the old setting names: no row is 「使用中」
        w, setting, panel = self.window(**{'model_options.local.model': 'small'})
        w.show()
        self.addCleanup(w.hide)
        self.assertTrue(pump(self.asked))
        return w, setting, panel

    def test_a_download_fills_the_row_and_use_puts_the_folder_into_the_path(self):
        w, setting, panel = self.start('tiny')
        self.assertEqual(panel.row_state('tiny'), 'absent')
        self.assertTrue(panel.button('tiny').isEnabled())
        panel.button('tiny').click()
        self.assertEqual(panel.row_state('tiny'), 'downloading')
        self.assertTrue(pump(lambda: panel.row_state('tiny') != 'downloading'))
        folder = os.path.join(self.dir, ct2_models.SUBDIR, 'tiny')
        self.assertEqual(self.installed, [folder])
        self.assertTrue(pump(lambda: panel.row_state('tiny') == 'downloaded'))
        self.assertEqual(os.listdir(folder).__len__(), len(TINY))
        # nothing is stored yet: 「使用」 is an edit of the field like 「瀏覽」
        self.assertEqual(setting.peek(), None)
        panel.button('tiny').click()
        self.assertEqual(setting.peek(), folder)
        self.assertIn(setting.path, w.changed_paths())
        self.assertEqual(panel.row_state('tiny'), 'in_use')
        self.assertTrue(panel.button('tiny').isHidden())

    def test_a_download_the_window_does_not_use_leaves_the_configuration_alone(self):
        w, setting, panel = self.start('base')
        panel.button('base').click()
        self.assertTrue(pump(lambda: panel.row_state('base') == 'downloaded'))
        self.assertEqual(w.changed_paths(), [])

    def test_the_progress_shows_in_the_row_and_cancel_removes_the_partial_folder(self):
        self.hf.gate = threading.Event()        # held after the first chunk until the cancel is asked
        _w, _setting, panel = self.start('base')
        panel.button('base').click()
        self.assertTrue(pump(lambda: self.ctl.progress('base') and self.ctl.progress('base')[0] > 0),
                        f'{self.ctl._errors} {self.ctl.download_key} {self.out.getvalue()}')
        self.assertIn('%', panel.status_text('base'))
        self.assertFalse(panel.download_row('base').isHidden())
        self.assertEqual(panel.button('base').text(), '取消')
        panel.button('base').click()                 # 「取消」
        self.hf.gate.set()                           # the cancel is asked: the next read sees it
        self.assertTrue(pump(lambda: not self.ctl.downloading))
        self.assertEqual(panel.row_state('base'), 'absent')
        root = os.path.join(self.dir, ct2_models.SUBDIR)
        self.assertEqual(os.listdir(root) if os.path.isdir(root) else [], [])
        self.assertEqual(self.installed, [])

    def test_the_download_button_is_the_icon_alone_with_its_text_as_tooltip_and_name(self):
        _w, _setting, panel = self.start('base')
        button = panel.button('base')
        self.assertEqual((button.text(), button.toolTip(), button.accessibleName()),
                         ('', '下載', '下載'))
        self.assertIsNotNone(button.icon_rect())

    def test_only_one_download_runs_at_a_time(self):
        self.hf.gate = threading.Event()        # the download stays in flight until the test says so
        _w, _setting, panel = self.start('base')
        panel.button('base').click()
        panel.button('tiny').click()                        # #246: it waits its turn
        self.assertEqual((self.ctl.download_key, self.ctl.queued('tiny')), ('base', True))
        self.assertEqual(panel.row_state('tiny'), 'waiting')
        panel.button('tiny').click()                        # 取消
        self.assertEqual(panel.row_state('tiny'), 'absent')
        self.ctl.cancel()
        self.hf.gate.set()
        self.assertTrue(pump(lambda: not self.ctl.downloading))

    def test_a_failed_download_is_shown_on_its_row_with_the_reason_and_can_be_tried_again(self):
        self.hf.status[f'/{self.base.repo}/resolve/{self.base.revision}/model.bin'] = 500
        _w, _setting, panel = self.start('base')
        panel.button('base').click()
        self.assertTrue(pump(lambda: panel.row_state('base') == 'failed'))
        self.assertIn('500', panel.status_label('base').toolTip())
        self.assertTrue(self.notes)
        self.assertTrue(panel.button('base').isEnabled())
        del self.hf.status[f'/{self.base.repo}/resolve/{self.base.revision}/model.bin']
        panel.button('base').click()
        self.assertTrue(pump(lambda: panel.row_state('base') == 'downloaded'))

    def test_a_folder_that_does_not_match_the_pinned_digest_is_flagged_and_replaced(self):
        self.put_model('tiny', b'Z' * 50000)
        _w, _setting, panel = self.start('tiny')
        self.assertTrue(pump(lambda: panel.row_state('tiny') == 'mismatch'))
        panel.button('tiny').click()
        self.assertTrue(pump(lambda: panel.row_state('tiny') == 'downloaded'))
        with open(os.path.join(self.dir, ct2_models.SUBDIR, 'tiny', 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), TINY['model.bin'])

    def test_a_good_folder_is_verified_and_offers_use(self):
        self.put_model('tiny', TINY['model.bin'])
        _w, _setting, panel = self.start('tiny')
        self.assertTrue(pump(lambda: isinstance(self.ctl.check('tiny'), models.LocalCheck)
                             and self.ctl.check('tiny').state == 'verified'))
        self.assertEqual(panel.row_state('tiny'), 'downloaded')
        self.assertTrue(panel.button('tiny').isEnabled())

    def test_the_original_models_need_no_token_or_release(self):
        self.ctl = self.controller(client=None)
        _w, _setting, panel = self.start('tiny')
        self.assertTrue(panel.button('tiny').isEnabled())
        panel.button('tiny').click()
        self.assertTrue(pump(lambda: panel.row_state('tiny') == 'downloaded'))


class OurOwnModelRow(Case):
    """Our own rounds are read from the releases `own.tag` and `older.tag` (the `own` list of
    ct2_catalogue.json, newest first, #154); a round's row is hidden until its release carries
    its files, and stays (with the reason) when the release cannot be asked."""

    def shown(self):
        w, setting, panel = self.window()
        w.show()
        self.addCleanup(w.hide)
        self.assertTrue(pump(self.asked))
        APP.processEvents()
        return w, setting, panel

    def hidden(self, panel, key):
        return panel.table.rows[panel.row_of[key]].hidden

    def title_hidden(self, panel, index=0):
        return panel.table.rows[panel.title_rows[index]].hidden

    def test_it_asks_for_every_release_the_catalogue_names(self):
        self.shown()
        self.assertEqual(self.asked_tags, [self.own.tag, self.older.tag])

    def test_until_a_release_carries_a_round_its_row_and_group_title_are_not_shown(self):
        _w, _setting, panel = self.shown()
        for spec in (self.own, self.older):
            self.assertTrue(self.hidden(panel, spec.key))
        self.assertTrue(self.title_hidden(panel, 0))
        self.assertTrue(self.title_hidden(panel, 1))
        self.assertFalse(self.hidden(panel, 'tiny'))                  # the originals stay
        self.assertFalse(self.title_hidden(panel, 2))

    def test_a_release_that_does_not_exist_yet_is_not_an_error(self):
        from whisperwriter import updater
        self.release_error = updater.HttpStatusError('GitHub answered HTTP 404', 404, True)
        _w, _setting, panel = self.shown()
        self.assertTrue(self.hidden(panel, self.own.key))
        self.assertTrue(panel.message.isHidden())                     # no warning line
        self.assertIsNone(self.ctl.list_error)

    def test_only_the_older_round_published_shows_only_it(self):
        self.publish_older()
        _w, _setting, panel = self.shown()
        self.assertTrue(self.hidden(panel, self.own.key))
        self.assertFalse(self.hidden(panel, self.older.key))
        self.assertTrue(self.title_hidden(panel, 0))
        self.assertFalse(self.title_hidden(panel, 1))

    def test_when_the_release_cannot_be_asked_the_rows_stay_and_say_why(self):
        from whisperwriter import updater
        self.release_error = updater.HttpStatusError('GitHub answered HTTP 403 rate limit', 403, True)
        _w, _setting, panel = self.shown()
        for spec in (self.own, self.older):
            self.assertFalse(self.hidden(panel, spec.key))
            self.assertEqual(panel.row_state(spec.key), 'absent')
            self.assertFalse(panel.button(spec.key).isEnabled())
            self.assertIn('rate limit', panel.button(spec.key).toolTip())
        self.assertFalse(panel.message.isHidden())
        self.assertIn('rate limit', panel.message.text())
        self.assertTrue(panel.button('tiny').isEnabled())             # the originals work

    def test_a_failed_read_is_asked_again_when_the_list_is_shown_again(self):
        from whisperwriter import updater
        self.release_error = updater.HttpStatusError('GitHub answered HTTP 500', 500, True)
        w, _setting, panel = self.shown()
        self.assertFalse(panel.button(self.own.key).isEnabled())
        self.release_error = None
        self.publish()
        self.publish_older()
        panel.hide()
        panel.show()
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        APP.processEvents()
        self.assertIsNone(self.ctl.list_error)
        self.assertTrue(panel.message.isHidden())
        self.assertTrue(panel.button(self.own.key).isEnabled())
        self.assertTrue(panel.button(self.older.key).isEnabled())

    def test_one_round_that_cannot_be_read_leaves_the_other_usable(self):
        from whisperwriter import updater
        self.publish()
        self.release_error = updater.HttpStatusError('GitHub answered HTTP 500', 500, True)
        self.release_error_tag = self.older.tag
        _w, _setting, panel = self.shown()
        self.assertTrue(panel.button(self.own.key).isEnabled())
        self.assertFalse(panel.button(self.older.key).isEnabled())
        self.assertFalse(self.hidden(panel, self.older.key))

    def test_a_copy_on_this_computer_stays_usable_while_the_release_cannot_be_asked(self):
        from whisperwriter import updater
        folder = self.put_model(self.own.key, b'mine')
        self.release_error = updater.HttpStatusError('GitHub answered HTTP 500', 500, True)
        _w, setting, panel = self.shown()
        self.assertTrue(pump(lambda: panel.row_state(self.own.key) == 'downloaded'))
        self.assertTrue(panel.button(self.own.key).isEnabled())       # 「使用」
        panel.button(self.own.key).click()
        self.assertEqual(setting.peek(), folder)

    def test_without_a_release_client_the_rows_stay_and_the_originals_work(self):
        self.ctl = self.controller(client=None)
        _w, _setting, panel = self.shown()
        for spec in (self.own, self.older):
            self.assertFalse(self.hidden(panel, spec.key))
            self.assertFalse(panel.button(spec.key).isEnabled())
        self.assertIn('no token', panel.message.text())
        self.assertTrue(panel.button('tiny').isEnabled())

    def test_once_the_release_carries_it_the_row_shows_with_its_size_and_a_download(self):
        self.publish()
        _w, _setting, panel = self.shown()
        self.assertFalse(self.hidden(panel, self.own.key))
        self.assertFalse(self.title_hidden(panel))
        self.assertEqual(panel.row_state(self.own.key), 'absent')
        self.assertTrue(panel.button(self.own.key).isEnabled())
        # the release's size is known (not the dash of an unknown one)
        self.assertNotEqual(panel.table.cell(panel.row_of[self.own.key], 1), '—')

    def test_the_newest_round_is_recommended_and_first_the_older_one_is_listed_as_older(self):
        from whisperwriter.ui import theme
        from whisperwriter.ui.stylesheet import PRIMARY_VARIANT
        self.publish()
        self.publish_older()
        _w, _setting, panel = self.shown()
        self.assertEqual(panel.keys()[:2], [self.own.key, self.older.key])
        self.assertEqual([panel.table.cell(r, 0) for r in panel.title_rows],
                         ['WhisperNib', 'WhisperNib 舊版', 'OpenAI 原版'])
        self.assertTrue(self.own.recommended)
        self.assertFalse(self.older.recommended)
        self.assertEqual(panel.button(self.own.key).kind, PRIMARY_VARIANT)
        self.assertNotEqual(panel.button(self.older.key).kind, PRIMARY_VARIANT)
        # r4 sits between the older group's title and the originals' title
        self.assertTrue(panel.title_rows[1] < panel.row_of[self.older.key] < panel.title_rows[2])
        self.assertTrue(panel.row_of[self.own.key] < panel.title_rows[1])
        for spec in (self.own, self.older):
            self.assertFalse(self.hidden(panel, spec.key))

    def test_it_downloads_into_the_folder_of_its_key_and_is_checked_against_the_release(self):
        self.publish()
        _w, _setting, panel = self.shown()
        panel.button(self.own.key).click()
        self.assertTrue(pump(lambda: panel.row_state(self.own.key) == 'downloaded'))
        folder = os.path.join(self.dir, ct2_models.SUBDIR, self.own.key)
        self.assertEqual(self.installed, [folder])
        with open(os.path.join(folder, 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), self.own_files['model.bin'])
        # a folder that is not the release's file is flagged, from SHA256SUMS.txt
        self.put_model(self.own.key, b'Z' * 40000)
        self.ctl.start_checks()
        self.assertTrue(pump(lambda: panel.row_state(self.own.key) == 'mismatch'))

    def test_the_older_round_downloads_into_its_own_folder_and_is_checked_against_its_release(self):
        self.publish()
        self.publish_older()
        _w, _setting, panel = self.shown()
        panel.button(self.older.key).click()
        self.assertTrue(pump(lambda: panel.row_state(self.older.key) == 'downloaded'))
        folder = os.path.join(self.dir, ct2_models.SUBDIR, self.older.key)
        self.assertEqual(self.installed, [folder])
        with open(os.path.join(folder, 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), self.older_files['model.bin'])
        self.assertEqual(panel.row_state(self.own.key), 'absent')      # nobody's choice changed
        self.assertIsNone(_setting.peek())
        # hashed again, the good copy is the one ITS release lists (not the newest round's)
        self.ctl.start_checks()
        self.assertTrue(pump(lambda: isinstance(self.ctl.check(self.older.key), models.LocalCheck)
                             and self.ctl.check(self.older.key).state == 'verified'))
        self.put_model(self.older.key, b'Z' * 30000)
        self.ctl.start_checks()
        self.assertTrue(pump(lambda: panel.row_state(self.older.key) == 'mismatch'))

    def test_a_local_copy_shows_the_row_whatever_the_release_says(self):
        folder = self.put_model(self.own.key, b'mine')
        _w, _setting, panel = self.shown()
        self.assertFalse(self.hidden(panel, self.own.key))
        self.assertTrue(pump(lambda: panel.row_state(self.own.key) == 'downloaded'))
        self.assertEqual(ct2_models.local_folders(self.own), [folder])
        self.assertFalse(self.title_hidden(panel))

    def test_another_round_is_a_catalogue_edit_only(self):
        r5 = ct2_models.Ct2Spec('whisper-turbo-zhtw-r5', 'zhtw r5', ct2_models.WHISPERNIB,
                                'release', None, None, (), True, 'models-r5', 'ct2-r5-')
        with mock.patch.object(ct2_models, '_OWN', [r5, self.older]):
            self.own = r5
            self.ctl = self.controller()
            self.publish()
            _w, _setting, panel = self.shown()
            self.assertEqual(self.asked_tags, ['models-r5', self.older.tag])
            self.assertEqual(panel.keys()[:2], ['whisper-turbo-zhtw-r5', self.older.key])
            self.assertFalse(self.hidden(panel, 'whisper-turbo-zhtw-r5'))
            self.assertEqual(panel.table.cell(panel.row_of['whisper-turbo-zhtw-r5'], 0),
                             'zhtw r5')


class SourceInstall(Case):
    """#154: the list on a SOURCE install (the tests run as one: `app_paths.is_frozen()` is False)
    reads the real `updater.client_from_environment` factory, with the network replaced by a
    stand-in that serves the two models releases of this repository."""

    def setUp(self):
        super().setUp()
        from whisperwriter import app_paths, updater
        self.assertFalse(app_paths.is_frozen())
        self.publish()
        self.publish_older()
        self.requests, self.tampered = [], set()
        self.bodies = {}
        releases = {}
        next_id = [100]
        for spec, release, files in ((self.own, self.release, self.own_files),
                                     (self.older, self.older_release, self.older_files)):
            assets = []
            for asset in release['assets']:
                asset = dict(asset, id=next_id[0])
                next_id[0] += 1
                name = asset['name']
                if name == models.SUMS_FILE:
                    body = self.sums_parts['own' if spec is self.own else 'older'].encode()
                else:
                    body = files[name[len(spec.prefix):]]
                self.bodies[f'/releases/assets/{asset["id"]}'] = (name, body)
                assets.append(asset)
            releases[f'/releases/tags/{spec.tag}'] = {'assets': assets}
        outer = self

        class Response(io.BytesIO):
            headers = {}

        class Opener:
            def open(inner, request, timeout=None):
                import json
                import urllib.error
                url = request.full_url
                outer.requests.append(url)
                assert url.startswith('https://api.github.com/repos/iblislin/whisper-nib/'), url
                tail = url.split('/whisper-nib', 1)[1]
                if tail in releases:
                    if outer.release_error is not None:
                        raise urllib.error.HTTPError(url, 403, 'rate limit exceeded', {}, None)
                    return Response(json.dumps(releases[tail]).encode())
                if tail in outer.bodies:
                    name, body = outer.bodies[tail]
                    if name in outer.tampered:
                        body = b'X' * len(body)
                    return Response(body)
                raise urllib.error.HTTPError(url, 404, 'Not Found', {}, None)

        patch = mock.patch.object(updater, 'default_opener', lambda: Opener())
        patch.start()
        self.addCleanup(patch.stop)
        self.ctl = ct2_controller.Ct2ModelController(
            updater.client_from_environment, lambda title, text: self.notes.append(text),
            self.installed.append, models_dir=lambda: self.dir, digests=models.DigestCache(),
            hf_base=self.hf.base)
        self.addCleanup(self.ctl.shutdown)

    def shown(self):
        w, setting, panel = self.window()
        w.show()
        self.addCleanup(w.hide)
        self.assertTrue(pump(self.asked))
        APP.processEvents()
        return w, setting, panel

    def test_the_list_has_the_newest_round_recommended_first_and_r6_older(self):
        from whisperwriter.ui import theme
        from whisperwriter.ui.stylesheet import PRIMARY_VARIANT
        _w, _setting, panel = self.shown()
        self.assertIsNone(self.ctl.list_error)
        self.assertEqual(panel.keys()[:2], ['whisper-turbo-zhtw-r7.1', 'whisper-turbo-zhtw-r6'])
        titles = [panel.table.cell(r, 0) for r in panel.title_rows]
        self.assertEqual(titles, ['WhisperNib', 'WhisperNib 舊版', 'OpenAI 原版'])
        self.assertTrue(panel.title_rows[1] < panel.row_of['whisper-turbo-zhtw-r6']
                        < panel.title_rows[2])
        self.assertEqual(panel.button('whisper-turbo-zhtw-r7.1').kind,
                         PRIMARY_VARIANT)
        self.assertNotEqual(panel.button('whisper-turbo-zhtw-r6').kind,
                            PRIMARY_VARIANT)
        for key in ('whisper-turbo-zhtw-r7.1', 'whisper-turbo-zhtw-r6'):
            self.assertTrue(panel.button(key).isEnabled())
        # only the public releases are asked, no token goes with it
        self.assertTrue(all('/releases/' in u for u in self.requests))

    def test_a_download_is_checked_and_lands_where_it_always_did(self):
        _w, setting, panel = self.shown()
        panel.button('whisper-turbo-zhtw-r7.1').click()
        self.assertTrue(pump(lambda: panel.row_state('whisper-turbo-zhtw-r7.1') == 'downloaded'))
        folder = os.path.join(self.dir, ct2_models.SUBDIR, 'whisper-turbo-zhtw-r7.1')
        self.assertEqual(self.installed, [folder])
        self.assertEqual(sorted(os.listdir(folder)), sorted(self.own_files))
        with open(os.path.join(folder, 'model.bin'), 'rb') as f:
            self.assertEqual(f.read(), self.own_files['model.bin'])
        self.assertIsNone(setting.peek())                  # nobody's chosen model changed

    def test_a_download_that_does_not_match_the_release_leaves_nothing_behind(self):
        self.tampered.add(self.own.prefix + 'model.bin')
        _w, _setting, panel = self.shown()
        panel.button('whisper-turbo-zhtw-r7.1').click()
        self.assertTrue(pump(lambda: panel.row_state('whisper-turbo-zhtw-r7.1') == 'failed'))
        root = os.path.join(self.dir, ct2_models.SUBDIR)
        self.assertEqual(os.listdir(root) if os.path.isdir(root) else [], [])
        self.assertEqual(self.installed, [])

    def test_rate_limited_the_rows_stay_and_say_why(self):
        self.release_error = RuntimeError('offline')
        _w, _setting, panel = self.shown()
        self.assertFalse(panel.table.rows[panel.row_of['whisper-turbo-zhtw-r7.1']].hidden)
        self.assertFalse(panel.button('whisper-turbo-zhtw-r7.1').isEnabled())
        self.assertFalse(panel.message.isHidden())


if __name__ == '__main__':
    unittest.main()
