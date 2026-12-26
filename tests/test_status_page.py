# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.status_page (rc.5 item 21): the 「狀態」 page -- listening key, backend + model, GPU or CPU,
live memory of this program, the last transcription's duration; refreshed every 2 s while the
page is visible, measured off the GUI thread.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_status_page
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import resources  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter.ui.widgets.tiny_progress import TinyProgress as Progress  # noqa: E402
from whisperwriter.ui import status_page as sp  # noqa: E402

MB = 2 ** 20

FACTS = {'activation_key': 'ctrl_right', 'mode': 'Local (whispercpp)', 'model': 'ggml-large-v3.bin',
         'device': 'AMD Radeon RX 570', 'last_transcription_s': None, 'reloading': False}


def ram(total=1500 * MB):
    return resources.RamUsage(total, (resources.ProcessMemory(1, 'WhisperNib.exe', 300 * MB),
                                      resources.ProcessMemory(2, 'whisper-server.exe', total - 300 * MB)),
                              app_pid=1)


def snapshot(gpu, ram_usage='measured', reason=''):
    """A Snapshot; ram_usage=None is a memory reading that could not be taken."""
    return resources.Snapshot(ram() if ram_usage == 'measured' else ram_usage, reason, gpu)


class FakeSampler(QObject):
    sampled = Signal(object)

    def __init__(self):
        super().__init__()
        self.requests = 0

    def request(self):
        self.requests += 1


def dispose(widget):
    """Hide and really delete a widget now: deleteLater() alone waits for an event loop that
    unittest never runs, so the page would stay alive and each later theme restyle would walk it."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def build(testcase, facts=None):
    patched_config(testcase)
    page = sp.StatusPage()
    testcase.addCleanup(dispose, page)
    page.set_facts_provider(lambda: dict(FACTS, **(facts or {})))
    return page


def tables(page):
    """The page's tables, top to bottom: the general one, then the memory one."""
    return (page.table, page.memory_table)


def rows(page):
    """{label: value text} of both tables."""
    out = {}
    for table in tables(page):
        for r in range(table.row_count()):
            value = table.cell_widget(r, 1)
            out[table.cell(r, 0)] = (' '.join(l.text() for l in value.findChildren(QLabel))
                                     if value is not None else table.cell(r, 1))
    return out


def last_cell(page):
    """The value cell of 「最近一次轉寫」."""
    for r in range(page.table.row_count()):
        if page.table.cell(r, 0) == '最近一次轉寫':
            return CellView(page.table, r, 1)
    raise AssertionError('no 最近一次轉寫 row')


def bar_of(table, r):
    """The progress bar of a row: the share column's, or (2-column table) the one inside the
    value cell."""
    if table.column_count() > 2:
        return table.cell_widget(r, 2)
    value = table.cell_widget(r, 1)
    return None if value is None else value.findChild(Progress)


def tree(page):
    """[(label, indent level, content text, bar percent or None)] of every row of both tables."""
    out = []
    for table in tables(page):
        for r in range(table.row_count()):
            bar = bar_of(table, r)
            content = table.cell_widget(r, 1)
            text = table.cell(r, 1) if content is None else None
            out.append((table.cell(r, 0), table.rows[r].indent, text,
                        None if bar is None else round(bar.percent())))
    return out


def under(page, label):
    """The child rows under the top-level row `label`: [(name, text, share)]."""
    rows_ = tree(page)
    start = next(i for i, row in enumerate(rows_) if row[0] == label and row[1] == 0)
    out = []
    for name, indent, text, percent in rows_[start + 1:]:
        if indent == 0:
            break
        out.append((name, text, percent))
    return out


class Rows(unittest.TestCase):
    def test_the_general_table_has_two_columns_and_the_memory_table_three(self):
        page = build(self)
        self.assertEqual(page.table.column_count(), 2)
        self.assertEqual(page.memory_table.column_count(), 3)

    def test_each_table_holds_its_own_rows(self):
        page = build(self)
        page.refresh_facts()
        self.assertEqual([page.table.cell(r, 0) for r in range(page.table.row_count())],
                         ['正在監聽', '辨識方式', '模型', '運算裝置', '最近一次轉寫'])
        self.assertEqual([page.memory_table.cell(r, 0)
                          for r in range(page.memory_table.row_count())],
                         ['記憶體', 'GPU 記憶體（專用）', 'GPU 記憶體（共用）'])

    def test_a_heading_titled_memory_sits_between_the_tables(self):
        page = build(self)
        self.assertEqual(page.memory_header.text(), '記憶體')
        layout = page.layout()
        order = [layout.itemAt(i).widget() for i in range(layout.count())]
        self.assertLess(order.index(page.table), order.index(page.memory_header))
        self.assertLess(order.index(page.memory_header), order.index(page.memory_table))

    def test_the_rows_in_order(self):
        page = build(self)
        page.refresh_facts()
        self.assertEqual(list(rows(page)),
                         ['正在監聽', '辨識方式', '模型', '運算裝置', '最近一次轉寫',
                          '記憶體', 'GPU 記憶體（專用）', 'GPU 記憶體（共用）'])

    def test_it_is_a_table_with_a_header_row(self):
        page = build(self)
        self.assertEqual(list(page.table.headers), ['項目', '內容'])
        self.assertEqual(list(page.memory_table.headers),
                         ['項目', '內容', '占比'])

    def test_the_facts_fill_the_cheap_rows(self):
        page = build(self)
        page.refresh_facts()
        shown = rows(page)
        self.assertEqual(shown['辨識方式'], 'Local (whispercpp)')
        self.assertEqual(shown['模型'], 'ggml-large-v3.bin')
        self.assertEqual(shown['運算裝置'], 'AMD Radeon RX 570')

    def test_the_listening_key_is_keycaps(self):
        page = build(self)
        page.refresh_facts()
        caps = [c.text() for c in page.keys.findChildren(QLabel) if c.property('semanticRole') == 'key']
        self.assertEqual(caps, ['右 Ctrl'])
        self.assertIn('正在監聽', rows(page))

    def test_new_keys_replace_the_old_ones(self):
        page = build(self)
        page.refresh_facts()
        page.set_listening_keys('f13, ctrl+shift+space')
        caps = [c.text() for c in page.keys.findChildren(QLabel) if c.property('semanticRole') == 'key']
        self.assertEqual(caps, ['F13', 'Ctrl', 'Shift', 'Space'])

    def test_before_anything_is_measured_the_numbers_are_dashes(self):
        page = build(self)
        page.refresh_facts()
        shown = rows(page)
        for label in ('記憶體', 'GPU 記憶體（專用）', 'GPU 記憶體（共用）', '最近一次轉寫'):
            self.assertEqual(shown[label], '—', label)


class LastTranscriptionRate(unittest.TestCase):
    """#26: 「最近一次轉寫」 is a RATE -- the time per started 30 s window and the output tokens
    per second -- never a bare absolute time; the full detail is the cell's tooltip."""

    def shown(self, **facts):
        page = build(self, facts)
        page.refresh_facts()
        return rows(page)['最近一次轉寫'], last_cell(page).toolTip()

    def test_time_per_window_and_token_rate(self):
        text, _tip = self.shown(last_transcription_s=1.84, last_audio_s=7.5, last_output_tokens=77)
        self.assertEqual(text, '每視窗 1.8 秒 · 42 token/秒')

    def test_a_recording_over_two_windows_divides_by_two(self):
        text, _tip = self.shown(last_transcription_s=6.0, last_audio_s=45.0, last_output_tokens=90)
        self.assertEqual(text, '每視窗 3.0 秒 · 15 token/秒')

    def test_without_a_tokenizer_only_the_time_per_window(self):
        text, _tip = self.shown(last_transcription_s=1.84, last_audio_s=7.5,
                                last_output_tokens=None)
        self.assertEqual(text, '每視窗 1.8 秒')

    def test_without_a_recording_length_only_the_token_rate(self):
        text, _tip = self.shown(last_transcription_s=1.84, last_audio_s=None,
                                last_output_tokens=77)
        self.assertEqual(text, '42 token/秒')

    def test_never_bare_absolute_seconds_when_the_length_is_unknown(self):
        # the 0.2.3 symptom: '1.8 秒' for every dictation of the default (continuous) mode
        text, _tip = self.shown(last_transcription_s=1.84, last_audio_s=None,
                                last_output_tokens=None)
        self.assertEqual(text, '—')

    def test_the_tooltip_carries_the_full_detail(self):
        _text, tip = self.shown(last_transcription_s=6.0, last_audio_s=45.0,
                                last_output_tokens=90)
        self.assertEqual(tip.splitlines(), ['處理時間 6.00 秒', '錄音長度 45.0 秒',
                                            '30 秒視窗 2 個', '輸出 token 90 個'])

    API = {'trace_id': 'ab' * 16, 'total_s': 2.5, 'queue_s': 0.1, 'decode_s': 1.9,
           'network_s': 0.5}

    def test_an_api_take_splits_its_time_into_network_queue_and_decode(self):
        # #47: durations only, from the app's own total and the server's Server-Timing
        _text, tip = self.shown(last_transcription_s=2.6, last_audio_s=7.5,
                                last_output_tokens=None, last_api_timing=self.API)
        self.assertEqual(tip.splitlines(), [
            '處理時間 2.60 秒', '錄音長度 7.5 秒', '30 秒視窗 1 個',
            '輸出 token 數無法計算（沒有這個模型的 tokenizer）',
            '請求總時間 2.50 秒', '網路與傳輸 0.50 秒', '伺服器排隊 0.10 秒',
            '伺服器解碼 1.90 秒'])

    def test_a_server_that_reported_no_timing_is_said_not_left_out(self):
        api = dict(self.API, queue_s=None, decode_s=None, network_s=None)
        _text, tip = self.shown(last_transcription_s=2.6, last_audio_s=7.5,
                                last_output_tokens=None, last_api_timing=api)
        self.assertEqual(tip.splitlines()[-2:], ['請求總時間 2.50 秒',
                                                 '伺服器沒有回報時間，無法得知網路時間'])

    def test_a_local_take_has_no_split_lines(self):
        _text, tip = self.shown(last_transcription_s=2.6, last_audio_s=7.5,
                                last_output_tokens=9, last_api_timing=None)
        self.assertEqual(len(tip.splitlines()), 4)

    def test_the_rates_text_is_unchanged_by_the_split(self):
        text, _tip = self.shown(last_transcription_s=1.84, last_audio_s=7.5,
                                last_output_tokens=77, last_api_timing=self.API)
        self.assertEqual(text, '每視窗 1.8 秒 · 42 token/秒')

    def test_the_tooltip_says_what_is_unknown(self):
        _text, tip = self.shown(last_transcription_s=1.84, last_audio_s=None,
                                last_output_tokens=None)
        self.assertEqual(tip.splitlines(), ['處理時間 1.84 秒', '錄音長度不明',
                                            '輸出 token 數無法計算（沒有這個模型的 tokenizer）'])

    def test_nothing_measured_yet_is_a_dash_with_no_detail(self):
        text, tip = self.shown(last_transcription_s=None)
        self.assertEqual(text, '—')
        self.assertEqual(tip, '—')

    def test_the_tooltip_survives_a_refresh(self):
        page = build(self, {'last_transcription_s': 1.84, 'last_audio_s': 7.5,
                            'last_output_tokens': 77})
        page.refresh_facts()
        page.refresh_facts()
        self.assertEqual(last_cell(page).toolTip().splitlines()[0], '處理時間 1.84 秒')

    def test_english(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        self.assertEqual(sp.last_transcription_text(1.84, 7.5, 77),
                         '1.8 s per window · 42 tokens/s')
        self.assertEqual(sp.last_transcription_tooltip(6.0, 45.0, 90).splitlines(),
                         ['Processing time 6.00 s', 'Recording 45.0 s', 'Windows of 30 s: 2',
                          'Output tokens: 90'])
        self.assertEqual(sp.last_transcription_tooltip(1.84, None, None).splitlines(),
                         ['Processing time 1.84 s', 'Recording length unknown',
                          'Output tokens not counted (no tokenizer for this model)'])
        self.assertEqual(sp.last_transcription_tooltip(
            2.6, None, None, self.API).splitlines()[-4:],
            ['Request total 2.50 s', 'Network and transfer 0.50 s', 'Server queue 0.10 s',
             'Server decode 1.90 s'])
        self.assertEqual(sp.last_transcription_tooltip(
            2.6, None, None, dict(self.API, queue_s=None, network_s=None)).splitlines()[-2:],
            ['Request total 2.50 s', 'The server reported no timing; network time unknown'])


class Numbers(unittest.TestCase):
    def setUp(self):
        self.page = build(self)
        self.page.refresh_facts()

    def test_memory_is_a_total_with_a_row_per_process_under_it(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        self.assertIn('1.46 GB', rows(self.page)['記憶體'])
        self.assertEqual(under(self.page, '記憶體'),
                         [('WhisperNib', '300 MB', 20), ('whisper-server', '1.17 GB', 80)])

    def test_the_total_row_has_no_bar_and_the_children_are_indented(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        by_label = {row[0]: row for row in tree(self.page)}
        self.assertEqual(by_label['記憶體'][1:], (0, '1.46 GB', None))
        self.assertEqual(by_label['whisper-server'][1], 1)

    def test_the_table_is_not_rebuilt_while_the_rows_stay_the_same(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        cell = self.page.memory_table.rows
        bar = self.page.memory_table.cell_widget(1, 2)
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0),
                                         ram_usage=ram(1800 * MB)))
        self.assertEqual(len(self.page.memory_table.rows), len(cell))   # the same rows
        self.assertIs(self.page.memory_table.cell_widget(1, 2), bar)
        self.assertEqual(under(self.page, '記憶體')[1], ('whisper-server', '1.46 GB', 83))

    def test_without_the_server_there_is_only_the_app_row(self):
        only_app = resources.RamUsage(
            300 * MB, (resources.ProcessMemory(1, 'WhisperNib.exe', 300 * MB),), app_pid=1)
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0),
                                         ram_usage=only_app))
        self.assertEqual(under(self.page, '記憶體'), [('WhisperNib', '300 MB', 100)])

    def test_the_keycaps_survive_the_table_being_rebuilt(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0),
                                         ram_usage=None, reason='psutil_missing'))
        caps = [c.text() for c in self.page.keys.findChildren(QLabel)
                if c.property('semanticRole') == 'key']
        self.assertEqual(caps, ['右 Ctrl'])
        self.assertIs(self.page.table.cell_widget(0, 1), self.page.listening)

    def test_dedicated_and_shared_gpu_memory_are_separate_rows(self):
        gpu = resources.GpuUsage(resources.GPU_OK, 950 * MB, 30 * MB, source='pdh', instances=3)
        self.page.show_snapshot(snapshot(gpu))
        shown = rows(self.page)
        self.assertEqual(shown['GPU 記憶體（專用）'], '950 MB')
        self.assertEqual(shown['GPU 記憶體（共用）'], '30 MB')

    def test_gpu_memory_is_a_tree_per_process_too(self):
        # the Windows B measurement of the issue: server 1,170 MB, WhisperNib 8 MB
        gpu = resources.GpuUsage(resources.GPU_OK, 1178 * MB, 30 * MB, source='pdh', instances=3,
                                 dedicated_by_pid={1: 8 * MB, 2: 1170 * MB},
                                 shared_by_pid={2: 30 * MB})
        self.page.show_snapshot(snapshot(gpu))
        self.assertEqual(under(self.page, 'GPU 記憶體（專用）'),
                         [('WhisperNib', '8 MB', 1), ('whisper-server', '1.14 GB', 99)])
        # WhisperNib has no shared instance: it holds none, which is 0 MB, not unknown
        self.assertEqual(under(self.page, 'GPU 記憶體（共用）'),
                         [('WhisperNib', '0 MB', 0), ('whisper-server', '30 MB', 100)])

    def test_a_hidden_per_process_figure_says_unavailable_and_has_no_bar(self):
        gpu = resources.GpuUsage(resources.GPU_OK, 700 * MB, None, source='nvml', instances=1,
                                 dedicated_by_pid={1: None, 2: 700 * MB})
        self.page.show_snapshot(snapshot(gpu))
        children = under(self.page, 'GPU 記憶體（專用）')
        self.assertTrue(children[0][1].startswith('無法取得：'), children)
        self.assertIsNone(children[0][2])
        self.assertEqual(children[1], ('whisper-server', '700 MB', 100))
        self.assertEqual(under(self.page, 'GPU 記憶體（共用）'), [], 'NVML has no shared figure')

    def test_an_unavailable_gpu_has_only_its_total_row_with_the_reason(self):
        gpu = resources.GpuUsage(resources.GPU_UNAVAILABLE, reason='nvml_missing')
        self.page.show_snapshot(snapshot(gpu))
        self.assertEqual(under(self.page, 'GPU 記憶體（專用）'), [])
        self.assertIn('nvidia-ml-py', rows(self.page)['GPU 記憶體（專用）'])

    def test_a_gpu_that_goes_away_drops_its_child_rows(self):
        gpu = resources.GpuUsage(resources.GPU_OK, 8 * MB, 0, source='pdh', instances=1,
                                 dedicated_by_pid={1: 8 * MB}, shared_by_pid={})
        self.page.show_snapshot(snapshot(gpu))
        self.assertTrue(under(self.page, 'GPU 記憶體（專用）'))
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        self.assertEqual(under(self.page, 'GPU 記憶體（專用）'), [])

    def test_a_process_without_a_gpu_instance_reads_not_using_the_gpu(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        shown = rows(self.page)
        self.assertEqual(shown['GPU 記憶體（專用）'], '未使用 GPU')
        self.assertEqual(shown['GPU 記憶體（共用）'], '未使用 GPU')

    def test_an_unavailable_gpu_reading_says_why(self):
        for reason, detail, words in (
                ('nvml_missing', '', '未安裝 nvidia-ml-py 套件'),
                ('nvml_init_failed', 'Driver Not Loaded', 'Driver Not Loaded'),
                ('nvml_no_device', '', '找不到 NVIDIA GPU'),
                ('pdh_no_counters', '', 'GPU 效能計數器'),
                ('pdh_failed', 'PdhOpenQuery failed: 0x800007D0', '0x800007D0'),
                ('unsupported', '', '這個平台無法回報 GPU 記憶體')):
            gpu = resources.GpuUsage(resources.GPU_UNAVAILABLE, reason=reason, detail=detail)
            self.page.show_snapshot(snapshot(gpu))
            value = rows(self.page)['GPU 記憶體（專用）']
            self.assertTrue(value.startswith('無法取得：'), (reason, value))
            self.assertIn(words, value, reason)

    def test_nvml_has_no_shared_figure_so_none_is_a_dash_not_a_zero(self):
        gpu = resources.GpuUsage(resources.GPU_OK, 700 * MB, None, source='nvml', instances=1)
        self.page.show_snapshot(snapshot(gpu))
        self.assertEqual(rows(self.page)['GPU 記憶體（共用）'], '—')

    def test_memory_that_cannot_be_read_says_why(self):
        gpu = resources.GpuUsage(resources.GPU_UNUSED, 0, 0)
        self.page.show_snapshot(snapshot(gpu, ram_usage=None, reason='psutil_missing'))
        self.assertEqual(rows(self.page)['記憶體'], '無法取得：未安裝 psutil 套件')


def x_of(page, widget):
    return widget.mapTo(page, QPoint(0, 0)).x()


def cell_x(page, table, row, column):
    """The left edge of a painted cell in `page`'s coordinates (#205)."""
    return table.mapTo(page, table.cell_rect(row, column).topLeft().toPoint()).x()


class CellView:
    """A painted table cell, read as the old QLabel cell was (its text and tooltip)."""

    def __init__(self, table, row, column):
        self.table, self.row, self.column = table, row, column

    def text(self):
        return self.table.cell(self.row, self.column)

    def toolTip(self):  # noqa: N802
        return self.table.tooltip(self.row, self.column)


class Alignment(unittest.TestCase):
    """#53: the item column is as wide in both tables, so the value columns start at one x."""

    def shown(self, snap=None):
        page = build(self)
        self.addCleanup(page.hide)
        page.resize(900, 900)
        page.refresh_facts()
        page.show()
        if snap is not None:
            page.show_snapshot(snap)
        APP.processEvents()
        return page

    def gpu_snapshot(self):
        return snapshot(resources.GpuUsage(resources.GPU_OK, 1178 * MB, 30 * MB, source='pdh',
                                           instances=3, dedicated_by_pid={1: 8 * MB, 2: 1170 * MB},
                                           shared_by_pid={2: 30 * MB}))

    def assert_aligned(self, page):
        general, memory = page.table, page.memory_table
        self.assertEqual(general.layout().col_w[0], memory.layout().col_w[0])
        self.assertEqual(cell_x(page, general, 0, 1), cell_x(page, memory, 0, 1))
        self.assertEqual(cell_x(page, general, 0, 0), cell_x(page, memory, 0, 0))
        # control: the value column really lies right of the item column (a collapsed item
        # column makes every x above equal, and the cells overlap)
        for table in (general, memory):
            self.assertGreater(table.layout().col_w[0], 0)
            self.assertGreaterEqual(cell_x(page, table, 0, 1),
                                    cell_x(page, table, 0, 0) + table.layout().col_w[0] - 1)

    def test_the_item_columns_are_equally_wide_and_the_values_start_together(self):
        page = self.shown(self.gpu_snapshot())
        self.assert_aligned(page)

    def test_the_item_column_fits_its_longest_label_in_either_table(self):
        page = self.shown(self.gpu_snapshot())
        labels = [page.memory_table.cell(r, 0) for r in range(page.memory_table.row_count())]
        self.assertIn('GPU 記憶體（專用）', labels)                  # control: the long label
        from fomantic_qt._box import text_width
        from fomantic_qt._css import px
        from fomantic_qt.table import TOKENS
        needed = text_width('GPU 記憶體（專用）', px(TOKENS['emSize']), 400)
        self.assertGreaterEqual(page.table.layout().col_w[0], needed)

    def test_they_stay_aligned_when_the_memory_rows_come_and_go(self):
        page = self.shown()
        self.assert_aligned(page)
        page.show_snapshot(self.gpu_snapshot())
        APP.processEvents()
        self.assert_aligned(page)
        page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        APP.processEvents()
        self.assert_aligned(page)

    def test_a_label_wider_than_the_other_table_widens_both(self):
        page = self.shown()
        before = page.table.layout().col_w[0]
        # general labels are the short ones: widen via a longer memory label
        page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0),
                                    ram_usage=resources.RamUsage(
                                        1, (resources.ProcessMemory(1, 'WhisperNib.exe', 1),
                                            resources.ProcessMemory(
                                                2, 'a-really-quite-long-helper-process.exe', 0)),
                                        app_pid=1)))
        APP.processEvents()
        self.assertGreater(page.table.layout().col_w[0], before)
        self.assert_aligned(page)

    def test_the_same_at_a_larger_font(self):
        page = build(self)
        self.addCleanup(page.hide)
        font = page.font()
        font.setPixelSize(int(max(1, page.fontInfo().pixelSize()) * 1.5))
        page.setFont(font)
        page.resize(1200, 900)
        page.refresh_facts()
        page.show()
        page.show_snapshot(self.gpu_snapshot())
        APP.processEvents()
        self.assert_aligned(page)


class BarsFillTheirCells(unittest.TestCase):
    """#451: a share bar takes the width of its column, the bar of a loading model the rest of its
    value cell. `ui progress` is a block; a plain widget in a cell keeps its size hint."""

    SHARES = resources.GpuUsage(resources.GPU_UNUSED, 0, 0)

    def shown(self, facts=None, width=900):
        page = build(self, facts)
        page.resize(width, 900)
        page.refresh_facts()
        page.show()
        page.show_snapshot(snapshot(self.SHARES))
        self.settle(page, width)
        return page

    def settle(self, page, width):
        page.resize(width, 900)
        for _ in range(10):
            APP.processEvents()

    def gaps(self, table, row, column, widget):
        """(left, right): what of the cell is beside `widget`, in pixels."""
        cell = table.cell_rect(row, column)
        left = widget.mapTo(table, QPoint(0, 0)).x()
        return left - cell.left(), cell.left() + cell.width() - (left + widget.width())

    def assert_full(self, page):
        table = page.memory_table
        looked = 0
        for r in range(table.row_count()):
            bar = table.cell_widget(r, 2)
            if bar is None:
                continue
            left, right = self.gaps(table, r, 2, bar)
            self.assertLessEqual(abs(left - right), 2, f'row {r}: {left} px left, {right} px right')
            self.assertLess(right, bar.height() * 3, f'row {r}: {right} px of the cell are empty')
            looked += 1
        self.assertEqual(looked, 2, 'control: one bar for each of the two processes')

    def test_the_share_bars_are_as_wide_as_their_column(self):
        page = self.shown()
        self.assert_full(page)

    def test_they_follow_the_window_wider_and_narrower_and_an_update_in_place(self):
        page = self.shown(width=700)
        bar = page.memory_table.cell_widget(1, 2)
        narrow = bar.width()
        self.settle(page, 1400)
        self.assertGreater(bar.width(), narrow)
        self.assert_full(page)
        page.show_snapshot(snapshot(self.SHARES, ram_usage=ram(1800 * MB)))
        self.assertIs(page.memory_table.cell_widget(1, 2), bar)
        self.settle(page, 1400)
        self.assert_full(page)
        self.settle(page, 700)
        self.assertEqual(bar.width(), narrow)
        self.assert_full(page)

    def test_the_column_is_never_narrower_than_the_bar_was(self):
        page = self.shown(width=250)        # narrower than the page ever is: the column is squeezed
        bar = page.memory_table.cell_widget(1, 2)
        self.assertGreaterEqual(bar.width(), bar.sizeHint().width())

    def test_the_bar_of_a_loading_model_takes_the_rest_of_its_cell(self):
        page = self.shown(ModelLoadBar.LOADING, width=1200)
        cell, bar = page.table.cell_widget(2, 1), bar_of(page.table, 2)
        for width in (1200, 800, 1400):
            with self.subTest(width=width):
                self.settle(page, width)
                _left, right = self.gaps(page.table, 2, 1, cell)
                self.assertLess(right, bar.height() * 3, f'{right} px of the cell are empty')
                self.assertEqual(bar.geometry().right(), cell.width() - 1)
                self.assertGreaterEqual(bar.width(), bar.sizeHint().width())


class ModelLoadBar(unittest.TestCase):
    """#51 on #53: the read bar sits in the model row's value cell of the general table."""

    LOADING = {'load_stage_text': '載入模型中：讀取模型 45%', 'load_percent': 45}

    def test_the_bar_is_in_the_value_cell_of_the_model_row_while_loading(self):
        page = build(self, self.LOADING)
        page.refresh_facts()
        value = page.table.cell_widget(2, 1)
        self.assertEqual(page.table.cell(2, 0), '模型')
        bar = value.findChild(Progress)
        self.assertIsNotNone(bar)
        self.assertTrue(bar.tiny)
        self.assertEqual(bar.percent(), 45)
        self.assertEqual(bar.toolTip(), '45 %')
        self.assertIn('載入模型中：讀取模型 45%', [l.text() for l in value.findChildren(QLabel)])
        self.assertEqual(page.table.column_count(), 2)
        self.assertEqual(page.memory_table.findChildren(Progress), [])

    def test_the_bar_is_gone_when_loading_ends(self):
        facts = dict(self.LOADING)
        page = build(self)
        page.set_facts_provider(lambda: dict(FACTS, **facts))
        page.refresh_facts()
        self.assertIsNotNone(bar_of(page.table, 2))
        facts.clear()
        page.refresh_facts()
        self.assertIsNone(bar_of(page.table, 2))
        self.assertIsNone(page.table.cell_widget(2, 1))
        self.assertEqual(page.table.cell(2, 1), FACTS['model'])

    def test_the_bar_and_text_update_in_place(self):
        facts = dict(self.LOADING)
        page = build(self)
        page.set_facts_provider(lambda: dict(FACTS, **facts))
        page.refresh_facts()
        value = page.table.cell_widget(2, 1)
        bar = bar_of(page.table, 2)
        facts.update(load_stage_text='載入模型中：讀取模型 80%', load_percent=80)
        page.refresh_facts()
        self.assertIs(page.table.cell_widget(2, 1), value)
        self.assertIs(bar_of(page.table, 2), bar)
        self.assertEqual(bar.percent(), 80)
        self.assertEqual(bar.toolTip(), '80 %')
        self.assertIn('載入模型中：讀取模型 80%', rows(page)['模型'])

    def test_a_snapshot_arriving_does_not_rebuild_the_general_table(self):
        page = build(self, self.LOADING)
        page.refresh_facts()
        cell = page.table.cell(2, 0)
        value = page.table.cell_widget(2, 1)
        page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        self.assertEqual(page.table.cell(2, 0), cell)
        self.assertIs(page.table.cell_widget(2, 1), value)


# -- refreshing only while visible, off the GUI thread ------------------------------------------

class HeatmapCentring(unittest.TestCase):
    """#121: on the page the calendar is centred in a wider window and fills a narrower one."""

    def shown(self, width):
        page = build(self)
        self.addCleanup(page.hide)
        page.resize(width, 900)
        page.refresh_facts()
        page.show()
        APP.processEvents()
        return page

    def test_a_wide_page_centres_the_calendar_within_the_heatmap(self):
        page = self.shown(1400)
        heatmap, grid = page.heatmap, page.heatmap.grid
        geometry = grid.geometry()
        self.assertLess(geometry.width(), heatmap.width())             # control: not full width
        self.assertEqual(geometry.width(), grid.sizeHint().width())   # it keeps its own size
        left = geometry.left()
        right = heatmap.width() - (geometry.left() + geometry.width())
        self.assertGreater(left, 0)
        self.assertLessEqual(abs(left - right), 1)

    def test_a_narrow_page_still_fills_the_width(self):
        page = self.shown(560)
        geometry = page.heatmap.grid.geometry()
        self.assertLess(page.heatmap.width(), page.heatmap.grid.sizeHint().width())   # control
        self.assertEqual((geometry.left(), geometry.width()), (0, page.heatmap.width()))


class Refresh(unittest.TestCase):
    def setUp(self):
        self.page = build(self)
        self.sampler = FakeSampler()
        self.page.set_sampler(self.sampler)
        self.addCleanup(self.page.hide)

    def test_the_interval_is_two_seconds(self):
        self.assertEqual(sp.REFRESH_MS, 2000)
        self.assertEqual(self.page.timer.interval(), 2000)

    def test_nothing_runs_while_hidden(self):
        self.assertFalse(self.page.timer.isActive())
        self.assertEqual(self.sampler.requests, 0)

    def test_showing_the_page_measures_at_once_and_starts_the_timer(self):
        self.page.show()
        APP.processEvents()
        self.assertTrue(self.page.timer.isActive())
        self.assertEqual(self.sampler.requests, 1)
        self.page.timer.timeout.emit()
        self.assertEqual(self.sampler.requests, 2)

    def test_hiding_it_stops_the_timer(self):
        self.page.show()
        self.page.hide()
        self.assertFalse(self.page.timer.isActive())

    def test_a_minimised_window_is_not_measured(self):
        self.page.show()
        before = self.sampler.requests
        with mock.patch.object(self.page, 'window') as window:
            window.return_value.isMinimized.return_value = True
            self.page.timer.timeout.emit()
        self.assertEqual(self.sampler.requests, before)

    def test_a_sample_arriving_updates_the_rows(self):
        self.sampler.sampled.emit(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        self.assertIn('1.46 GB', rows(self.page)['記憶體'])

    def test_a_page_without_a_sampler_shows_dashes_and_does_not_fail(self):
        page = build(self)
        self.addCleanup(page.hide)
        page.show()
        page.timer.timeout.emit()
        page.refresh_facts()
        self.assertEqual(rows(page)['記憶體'], '—')


class SamplerThread(unittest.TestCase):
    """ResourceSampler runs the meter on ONE worker thread, never the GUI thread, and never two
    samples at once."""

    def test_the_sample_runs_off_the_gui_thread_and_comes_back_as_a_signal(self):
        seen = {}
        done = threading.Event()

        class Meter:
            def sample(self):
                seen['thread'] = threading.get_ident()
                return 'a snapshot'

            def close(self):
                seen['closed'] = True

        sampler = sp.ResourceSampler(meter_factory=Meter)
        self.addCleanup(sampler.close)
        got = []
        sampler.sampled.connect(lambda s: (got.append(s), done.set()))
        sampler.request()
        for _ in range(200):
            APP.processEvents()
            if done.wait(0.01):
                break
        APP.processEvents()
        self.assertEqual(got, ['a snapshot'])
        self.assertNotEqual(seen['thread'], threading.get_ident())

    def test_a_request_while_one_is_running_is_dropped(self):
        release = threading.Event()
        started = threading.Event()
        calls = []

        class Meter:
            def sample(self):
                calls.append(1)
                started.set()
                release.wait(5)
                return 'x'

            def close(self):
                pass

        sampler = sp.ResourceSampler(meter_factory=Meter)
        self.addCleanup(sampler.close)
        sampler.request()
        self.assertTrue(started.wait(5))
        sampler.request()
        sampler.request()
        release.set()
        for _ in range(100):
            APP.processEvents()
        self.assertEqual(len(calls), 1)

    def test_the_meter_is_built_and_used_on_the_worker_thread(self):
        threads = []
        done = threading.Event()

        class Meter:
            def __init__(self):
                threads.append(threading.get_ident())

            def sample(self):
                threads.append(threading.get_ident())
                done.set()
                return 'x'

            def close(self):
                pass

        sampler = sp.ResourceSampler(meter_factory=Meter)
        self.addCleanup(sampler.close)
        sampler.request()
        self.assertTrue(done.wait(5))
        self.assertEqual(len(set(threads)), 1)
        self.assertNotIn(threading.get_ident(), threads)

    def test_a_meter_that_raises_is_reported_as_an_unavailable_sample(self):
        done = threading.Event()

        class Meter:
            def sample(self):
                raise RuntimeError('boom')

            def close(self):
                pass

        sampler = sp.ResourceSampler(meter_factory=Meter)
        self.addCleanup(sampler.close)
        got = []
        sampler.sampled.connect(lambda s: (got.append(s), done.set()))
        sampler.request()
        for _ in range(200):
            APP.processEvents()
            if done.wait(0.01):
                break
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].gpu.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(got[0].ram_reason, 'sample_failed')


class Reloading(unittest.TestCase):
    def test_a_message_says_the_engine_is_reloading(self):
        page = build(self)
        self.addCleanup(page.hide)
        page.show()
        self.assertFalse(page.reloading_message.isVisible())
        page.set_reloading(True)
        self.assertTrue(page.reloading_message.isVisible())
        self.assertIn('正在重新載入引擎', page.reloading_message.text())
        page.set_reloading(False)
        self.assertFalse(page.reloading_message.isVisible())

    def test_the_facts_can_say_it_too(self):
        page = build(self, {'reloading': True})
        self.addCleanup(page.hide)
        page.show()
        page.refresh_facts()
        self.assertTrue(page.reloading_message.isVisible())


if __name__ == '__main__':
    unittest.main()
