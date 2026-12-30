# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#545: the program remembers its automatic choice of a model, so a download alone never changes the
model in use. Invented folders (test_model_list's temporary models folder and fake release) and a
ui-state.json of each test's own.
"""
import json
import os
import stat
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whispernib import app_paths, main, models  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from test_model_list import ListCase, Temp, pump  # noqa: E402

R71 = {a.variant: a for a in models.assets_of('r7.1')}
Q8, Q6 = R71['q8_0'].file, R71['q6_k'].file
OTHER = 'ggml-somebody-else.bin'


class OwnState:
    """A ui-state.json of the test's own, and models put by their age."""

    def own_state(self):
        self.state_file = os.path.join(self.root, 'data', 'ui-state.json')
        patch = mock.patch.object(app_paths, 'ui_state_path', lambda environ=None: self.state_file)
        patch.start()
        self.addCleanup(patch.stop)

    def put_at(self, name, age_s=0):
        path = self.put(name, b'm')
        then = 1_800_000_000 - age_s
        os.utime(path, (then, then))
        return path

    def used(self, configured=None):
        path = models.resolve_model(configured).path
        return os.path.basename(path) if path else None

    def remembered(self):
        try:
            with open(self.state_file, encoding='utf-8') as f:
                return json.load(f).get(models.AUTOMATIC_KEY)
        except (OSError, ValueError):
            return None


class TheMemory(OwnState, Temp):
    def setUp(self):
        super().setUp()
        self.own_state()

    def start(self, configured=None):
        """What a start of the program does."""
        return models.settle_automatic(configured)

    def test_a_later_file_of_the_same_round_does_not_take_over(self):
        self.put_at(Q8, age_s=100)
        self.start()
        self.put_at(Q6)
        self.start()
        self.assertEqual(self.used(), Q8)
        self.assertEqual(os.path.basename(models.resolve_model(None, anew=True).path), Q6,
                         'control: without the memory the newer file would be taken')

    def test_a_later_model_of_another_source_does_not_take_over(self):
        self.put_at(Q8, age_s=100)
        self.start()
        self.put_at(OTHER)
        self.assertEqual(self.used(), Q8)
        os.remove(self.state_file)
        self.assertEqual(self.used(), OTHER, 'control: with nothing remembered it would')

    def test_the_first_start_keeps_what_is_in_use(self):
        self.put_at(Q8, age_s=100)
        self.put_at(Q6)
        before = self.used()
        self.start()
        self.assertEqual((self.used(), self.remembered()), (before, before))

    def test_asking_writes_nothing(self):
        self.put_at(Q8)
        self.used()
        self.assertFalse(os.path.exists(self.state_file))

    def test_a_deleted_file_makes_the_program_choose_anew_and_keep_that(self):
        first = self.put_at(Q8, age_s=100)
        self.start()
        self.put_at(Q6, age_s=50)
        os.remove(first)
        self.assertEqual(self.used(), Q6)
        self.start()
        self.assertEqual(self.remembered(), Q6)
        self.put_at(OTHER)
        self.assertEqual(self.used(), Q6)

    def test_no_model_for_a_while_keeps_the_memory(self):
        first = self.put_at(Q8)
        self.start()
        os.remove(first)
        self.start()
        self.assertEqual(self.remembered(), Q8)

    def test_a_damaged_state_file_is_as_at_the_first_start(self):
        self.put_at(Q8, age_s=100)
        self.put_at(Q6)
        os.makedirs(os.path.dirname(self.state_file))
        for damaged in ('{not json', '[]', '{"automatic_model": 5}', '{"automatic_model": "../x.bin"}'):
            with open(self.state_file, 'w') as f:
                f.write(damaged)
            self.assertEqual(self.used(), Q6, damaged)
            self.start()
            self.assertEqual(self.remembered(), Q6, damaged)

    def test_two_starts_at_once(self):
        self.put_at(Q8)
        threads = [threading.Thread(target=self.start) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(self.remembered(), Q8)
        self.assertEqual(os.listdir(os.path.dirname(self.state_file)), ['ui-state.json'])

    @unittest.skipIf(os.name == 'nt' or os.geteuid() == 0, 'a folder cannot be made read-only here')
    def test_a_data_folder_that_cannot_be_written_stops_nothing(self):
        self.put_at(Q8)
        folder = os.path.dirname(self.state_file)
        os.makedirs(folder)
        os.chmod(folder, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, folder, stat.S_IRWXU)
        self.assertEqual(os.path.basename(self.start().path), Q8)
        self.assertIsNone(self.remembered())
        self.assertIn('could not remember', self.out.getvalue())

    def test_a_chosen_file_leaves_the_memory_as_it_is(self):
        self.put_at(Q8, age_s=100)
        self.start()
        chosen = self.put_at(Q6)
        self.start(chosen)
        self.assertEqual(self.remembered(), Q8)

    def test_back_to_automatic_chooses_anew(self):
        self.put_at(Q8, age_s=100)
        self.start()
        self.put_at(Q6)
        models.settle_automatic(None, anew=True)
        self.assertEqual(self.used(), Q6)


class TheApp(OwnState, Temp):
    """main.py's part: what is kept at 套用."""

    def setUp(self):
        super().setUp()
        self.own_state()
        self.options = {'use_api': False, 'local': {'backend': 'whispercpp'},
                        'whispercpp': {'model_path': None}}
        for name, value in (('get_config_section', lambda *_: self.options),
                            ('get_config_value', lambda *keys: self.options['whispercpp']['model_path'])):
            patch = mock.patch.object(ConfigManager, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def apply(self, host, path):
        self.options['whispercpp']['model_path'] = path
        with mock.patch.object(main, '_prefetch_server_version'), \
                mock.patch.object(main, '_refresh_transcripts_engine'):
            main.WhisperWriterApp.on_settings_applied(host, 'reload_backend',
                                                      ['model_options.whispercpp.model_path'])

    def test_choosing_a_file_and_going_back(self):
        host = mock.Mock(guest=False, _chosen_model=None)
        self.put_at(Q8, age_s=100)
        main._settle_model()
        chosen = self.put_at(Q6)
        self.apply(host, chosen)
        self.assertEqual(self.remembered(), Q8)
        self.apply(host, None)
        self.assertEqual(self.remembered(), Q6, '「自動」 chooses anew')

    def test_the_copy_made_before_an_update_is_the_model_that_stays(self):
        install = os.path.join(self.root, 'install')
        bundled = self.put(models.BUNDLED_FILE, b'm', os.path.join(install, 'models'))
        with open(os.path.join(install, 'models', 'variant.txt'), 'w') as f:
            f.write('q8_0\n')
        with mock.patch.object(app_paths, 'install_dir', lambda frozen=None, executable=None: install):
            main._settle_model()
            self.assertEqual(self.remembered(), models.BUNDLED_FILE)
            main.WhisperWriterApp.preserve_model(mock.Mock())
            copy = self.remembered()
            self.assertNotEqual(copy, models.BUNDLED_FILE)
            self.assertIn(copy, self.files())
            os.remove(bundled)              # what the update does
            self.put_at(OTHER)
            self.assertEqual(self.used(), copy)


class TheList(OwnState, ListCase):
    def setUp(self):
        super().setUp()
        self.own_state()
        self.ctl.before_download = lambda: models.settle_automatic(self.setting.peek())
        self.listed()

    def arrive(self, key):
        self.list.act(key)
        self.assertTrue(pump(lambda: key in self.ctl.arrived and self.state(key) == 'downloaded'),
                        (self.state(key), self.ctl.error(key)))

    # the fake release can send only its q8_0 file; the model in use beside it is the f16 one

    def test_the_download_of_another_file_changes_nothing_and_offers_it(self):
        self.put_at(F16_OLD, age_s=100)
        self.list.refresh()
        self.assertEqual(self.list.in_use_key(), 'f16')
        with mock.patch.object(self.list, '_recommended_key', lambda: 'q8_0'):
            self.arrive('q8_0')
            self.assertEqual(self.used(), F16_OLD)
            self.assertEqual(self.list.button('q8_0').variant, 'primary')
            self.assertEqual(self.list.hint.text(),
                             '已下載 r3.2 q8_0。目前仍使用 r3.2 f16。要換的話，按 r3.2 q8_0 旁邊的打勾鈕。')
            self.list.act('q8_0')                # 「使用」
            self.assertEqual(os.path.basename(self.setting.peek()), Q8_OLD)
            self.assertTrue(self.list.hint.isHidden())

    def test_a_file_that_is_not_the_recommended_one_is_not_offered(self):
        self.put_at(F16_OLD, age_s=100)
        with mock.patch.object(self.list, '_recommended_key', lambda: 'r7.1-q8_0'):
            self.arrive('q8_0')
            self.assertEqual(self.list.button('q8_0').variant, 'default')

    def test_the_first_model_of_all_is_simply_in_use(self):
        with mock.patch.object(self.list, '_recommended_key', lambda: 'q8_0'):
            self.list.act('q8_0')
            self.assertTrue(pump(lambda: self.list.row_state('q8_0') == 'in_use'))
            self.assertTrue(self.list.hint.isHidden())

    def test_the_line_shows_before_apply_what_automatic_will_take(self):
        self.put_at(Q8, age_s=100)
        models.settle_automatic(None)
        chosen = self.put_at(Q6)
        with mock.patch.object(ConfigManager, 'get_config_value', self.saved(chosen)):
            self.setting.widget.set_value(None, user=True)
            self.list.refresh()
            self.assertEqual(self.setting.widget.display.text(), f'自動：{Q6}')
        with mock.patch.object(ConfigManager, 'get_config_value', self.saved(None)):
            self.list.refresh()
            self.assertEqual(self.setting.widget.display.text(), f'自動：{Q8}',
                             'control: with no file chosen the line has the remembered one')

    def saved(self, path):
        real = ConfigManager.get_config_value
        return lambda *keys: path if keys[-1] == 'model_path' else real(*keys)


from test_models import F16 as F16_OLD, Q8 as Q8_OLD  # noqa: E402

if __name__ == '__main__':
    unittest.main()
