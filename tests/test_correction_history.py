# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 25: how many recent dictations the correction list shows is a setting
(`correction_popup.history_length`, default 100, 10-1000, step 10, live), and `read_recent`
reads index.tsv BACKWARDS from its end until it has that many parsed entries -- no fixed byte
window any more.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_history
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

PATH = ('correction_popup', 'history_length')


def wav_name(i):
    """A unique, sortable synthetic name for the i-th dictation."""
    seconds = i % 86400
    return (f'20261{(i // 86400) % 10}{(i // 3000) % 28 + 1:02d}-'
            f'{seconds // 3600:02d}{seconds // 60 % 60:02d}{seconds % 60:02d}-{i % 1000:03d}.wav')


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        patcher = mock.patch.dict(os.environ, {cpn.RECORDINGS_DIR_ENV: self.tmp})
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_index(self, count, text=lambda i: f'句子{i} '):
        with open(os.path.join(self.tmp, 'index.tsv'), 'w', encoding='utf-8', newline='\n') as f:
            for i in range(count):
                f.write(f'{wav_name(i)}\t1.00\t{text(i)}\n')

    def configure(self, value):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        if value is not None:
            cm.config['correction_popup']['history_length'] = value
        patcher = mock.patch.object(ConfigManager, '_instance', cm)
        patcher.start()
        self.addCleanup(patcher.stop)


class TheSetting(unittest.TestCase):
    def meta(self):
        return config_models.field_meta(list(PATH))

    def test_it_is_an_int_setting_on_the_correction_tab_with_the_agreed_range(self):
        info = config_models.CorrectionPopup.model_fields['history_length']
        self.assertEqual(info.title, 'Entries in the list')
        self.assertEqual(info.annotation, int)
        self.assertEqual(info.default, 100)
        self.assertEqual(config_models.Config().correction_popup.history_length, 100)
        constraints = {type(m).__name__: m for m in info.metadata}
        self.assertEqual((constraints['Ge'].ge, constraints['Le'].le), (10, 1000))
        self.assertEqual(self.meta().get('step'), 10)
        self.assertEqual(self.meta().get('apply'), 'live')

    def test_values_outside_the_range_are_rejected(self):
        self.assertIsNone(config_models.field_error(PATH, 10))
        self.assertIsNone(config_models.field_error(PATH, 1000))
        self.assertTrue(config_models.field_error(PATH, 9))
        self.assertTrue(config_models.field_error(PATH, 1001))

    def test_the_tooltip_says_this_is_separate_from_the_saved_recordings(self):
        text = config_models.CorrectionPopup.model_fields['history_length'].description
        self.assertIn('Save recordings', text)
        self.assertIn('text only', text)

    def test_the_zh_tw_title_is_the_agreed_one(self):
        from whisperwriter.i18n import translate
        self.assertEqual(translate('config:correction_popup.history_length',
                                   'Entries in the list'), '清單顯示筆數')


class ReadBackwards(Env):
    def test_it_reads_more_than_the_old_512_kib_window_held(self):
        # ~1 KiB per line: 1000 lines are ~1 MiB, twice the old fixed window.
        self.write_index(1500, text=lambda i: f'句子{i} ' + '字' * 300)
        size = os.path.getsize(os.path.join(self.tmp, 'index.tsv'))
        self.assertGreater(size, 2 * 512 * 1024)       # control: the file outgrows the old window
        entries = cpn.read_recent(limit=1000)
        self.assertEqual(len(entries), 1000)
        self.assertEqual([wav for wav, _ in entries], [wav_name(i) for i in range(1499, 499, -1)])

    def test_every_line_comes_back_whole_across_chunk_boundaries(self):
        # Multi-byte text of varying length: any chunk edge falls inside some character or line.
        self.write_index(700, text=lambda i: f'第{i}句' + '漢' * (i % 97))
        entries = cpn.read_recent(limit=700)
        self.assertEqual(len(entries), 700)
        for (wav, text), i in zip(entries, range(699, -1, -1)):
            self.assertEqual((wav, text), (wav_name(i), f'第{i}句' + '漢' * (i % 97)))

    def test_it_stops_at_the_limit_and_keeps_the_newest(self):
        self.write_index(50)
        entries = cpn.read_recent(limit=10)
        self.assertEqual([wav for wav, _ in entries], [wav_name(i) for i in range(49, 39, -1)])

    def test_unparsed_lines_do_not_count_towards_the_limit(self):
        self.write_index(30)
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('garbage without tabs\n')
            f.write(f'{wav_name(0)}\t1.0\t   \n')
        entries = cpn.read_recent(limit=10)
        self.assertEqual(len(entries), 10)
        self.assertEqual(entries[0][0], wav_name(29))

    def test_a_file_shorter_than_the_limit_returns_what_it_has(self):
        self.write_index(3)
        self.assertEqual(len(cpn.read_recent(limit=100)), 3)

    def test_a_missing_or_empty_file_is_an_empty_list(self):
        self.assertEqual(cpn.read_recent(limit=10), [])
        open(os.path.join(self.tmp, 'index.tsv'), 'w').close()
        self.assertEqual(cpn.read_recent(limit=10), [])

    def test_crlf_rows_and_a_last_line_without_a_newline_still_parse(self):
        with open(os.path.join(self.tmp, 'index.tsv'), 'wb') as f:
            f.write(f'{wav_name(1)}\t1.0\tone \r\n{wav_name(2)}\t1.0\ttwo'.encode())
        self.assertEqual(cpn.read_recent(limit=10),
                         [(wav_name(2), 'two'), (wav_name(1), 'one ')])

    def test_the_old_byte_window_constant_is_gone(self):
        self.assertFalse(hasattr(cpn, 'TAIL_BYTES'))


class LimitFromTheSetting(Env):
    def test_the_default_limit_is_the_setting(self):
        self.write_index(300)
        self.configure(250)
        self.assertEqual(len(cpn.read_recent()), 250)
        self.configure(20)
        self.assertEqual(len(cpn.read_recent()), 20)

    def test_the_setting_is_read_again_on_every_reload(self):
        self.write_index(300)
        self.configure(30)
        state = cpn.CorrectionState()
        state.reload()
        self.assertEqual(len(state.entries), 30)
        ConfigManager._instance.config['correction_popup']['history_length'] = 60
        state.reload()
        self.assertEqual(len(state.entries), 60)

    def test_without_a_configuration_the_default_of_100_applies(self):
        self.write_index(150)
        with mock.patch.object(ConfigManager, '_instance', None):
            self.assertEqual(len(cpn.read_recent()), cpn.MAX_ENTRIES)
        self.assertEqual(cpn.MAX_ENTRIES, 100)

    def test_a_configuration_that_lacks_or_breaks_the_value_falls_back_to_100(self):
        self.write_index(150)
        self.configure(None)
        for bad in (None, 'many', 0, -5, True):
            ConfigManager._instance.config['correction_popup']['history_length'] = bad
            self.assertEqual(len(cpn.read_recent()), 100, repr(bad))
        del ConfigManager._instance.config['correction_popup']['history_length']
        self.assertEqual(len(cpn.read_recent()), 100)

    def test_an_explicit_limit_wins_over_the_setting(self):
        self.write_index(50)
        self.configure(10)
        self.assertEqual(len(cpn.read_recent(limit=25)), 25)


if __name__ == '__main__':
    unittest.main()
