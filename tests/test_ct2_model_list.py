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
import contextlib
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

        class Client:
            def release_by_tag(inner, tag):
                return self.release

        self.client = Client()
        self.ctl = self.controller()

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

    def test_two_groups_our_own_first_then_the_original_sizes_each_with_a_title_row(self):
        _w, _setting, panel = self.window()
        table = panel.table
        keys = panel.keys()
        self.assertEqual(keys, [ct2_models.OWN_KEY, 'tiny', 'base'])
        titles = [table.cell(r, 0).text() for r in panel.group_rows]
        self.assertEqual(titles, ['WhisperNib', 'OpenAI 原版'])
        self.assertEqual(panel.group_rows, [0, 2])
        self.assertEqual(table.row_count(), 5)
        self.assertEqual([panel.row_of[k] for k in keys], [1, 3, 4])
        self.assertEqual(table.cell(3, 0).text(), 'tiny')
        self.assertIn('test/tiny', table.cell(3, 0).toolTip())

    def test_titles_and_states_are_zh_tw_and_english_is_the_source_text(self):
        # this module runs in zh-TW (zh_tw_module); the English is the source text
        from whisperwriter.ui import model_list
        _w, _setting, panel = self.window()
        self.assertEqual(panel.status_text('tiny'), '未下載')
        self.assertEqual(model_list.GROUP_OPENAI, 'OpenAI original')
        self.assertEqual(model_list.STATE_TEXT['unavailable'], 'Not published yet')


class WhatIsInUse(Case):
    def test_with_no_path_the_row_in_use_is_the_size_an_old_file_names(self):
        _w, _setting, panel = self.window(**{'model_options.local.model': 'base'})
        self.assertEqual(panel.row_state('base'), 'in_use')
        self.assertEqual(panel.row_state('tiny'), 'absent')
        self.assertTrue(panel.button('base').isHidden())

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
                         {ct2_models.OWN_KEY: 'absent', 'tiny': 'absent', 'base': 'absent'})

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
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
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
        # nothing is stored yet: 「使用」 is an edit of the field like 「瀏覽…」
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
        self.hf.slow = True
        _w, _setting, panel = self.start('base')
        panel.button('base').click()
        self.assertTrue(pump(lambda: self.ctl.progress('base') and self.ctl.progress('base')[0] > 0),
                        f'{self.ctl._errors} {self.ctl.download_key} {self.out.getvalue()}')
        self.assertIn('%', panel.status_text('base'))
        self.assertFalse(panel.bar('base').isHidden())
        self.assertEqual(panel.button('base').text(), '取消')
        panel.button('base').click()                 # 「取消」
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
        self.assertFalse(button.icon().isNull())

    def test_only_one_download_runs_at_a_time(self):
        self.hf.slow = True
        _w, _setting, panel = self.start('base')
        panel.button('base').click()
        self.assertFalse(panel.button('tiny').isEnabled())
        self.assertFalse(self.ctl.download('tiny'))
        self.ctl.cancel()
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
    def test_until_the_release_carries_it_the_row_says_so_and_offers_no_download(self):
        w, _setting, panel = self.window()
        w.show()
        self.addCleanup(w.hide)
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertEqual(panel.row_state(ct2_models.OWN_KEY), 'unavailable')
        self.assertEqual(panel.status_text(ct2_models.OWN_KEY), '尚未發佈')
        button = panel.button(ct2_models.OWN_KEY)
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.toolTip(), '模型 release 還沒有這個模型。')
        # the download is the icon alone, its text the accessible name and the tooltip when usable
        self.assertEqual(button.text(), '')
        self.assertEqual(button.accessibleName(), '下載')

    def test_without_a_release_client_it_says_why(self):
        self.ctl = self.controller(client=None)
        w, _setting, panel = self.window()
        w.show()
        self.addCleanup(w.hide)
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertEqual(panel.row_state(ct2_models.OWN_KEY), 'unavailable')
        self.assertIn('no token', panel.button(ct2_models.OWN_KEY).toolTip())

    def test_a_local_copy_of_it_is_used_whatever_the_release_says(self):
        folder = self.put_model(ct2_models.OWN_KEY, b'mine')
        w, _setting, panel = self.window()
        w.show()
        self.addCleanup(w.hide)
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertTrue(pump(lambda: panel.row_state(ct2_models.OWN_KEY) == 'downloaded'))
        self.assertEqual(ct2_models.local_folders(ct2_models.own_model()), [folder])


if __name__ == '__main__':
    unittest.main()
