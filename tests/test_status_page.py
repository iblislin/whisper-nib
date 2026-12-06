# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.status_page (rc.5 item 21): the 「狀態」 page -- listening key, backend + model, GPU or CPU,
live memory of this program, the last transcription's duration; refreshed every 2 s while the
page is visible, measured off the GUI thread.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_status_page
"""
import os
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import resources  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from ui import status_page as sp  # noqa: E402

MB = 2 ** 20

FACTS = {'activation_key': 'ctrl_right', 'mode': 'Local (whispercpp)', 'model': 'ggml-large-v3.bin',
         'device': 'AMD Radeon RX 570', 'last_transcription_s': None, 'reloading': False}


def ram(total=1500 * MB):
    return resources.RamUsage(total, (resources.ProcessMemory(1, 'WhisperWriter.exe', 300 * MB),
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


def rows(page):
    """{label: value text} of the table."""
    table = page.table
    out = {}
    for r in range(table.row_count()):
        value = table.cell_widget(r, 1)
        out[table.cell(r, 0).text()] = (' '.join(l.text() for l in value.findChildren(QLabel))
                                        if value is not None else table.cell(r, 1).text())
    return out


def tree(page):
    """[(label, indent level, content text, share percent or None)] of every table row."""
    table = page.table
    out = []
    for r in range(table.row_count()):
        label = table.cell(r, 0)
        bar = table.cell_widget(r, 2)
        content = table.cell_widget(r, 1)
        text = table.cell(r, 1).text() if content is None else None
        out.append((label.text(), label.property('semanticIndent') or 0, text,
                    None if bar is None else bar.percent()))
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
    def test_the_rows_in_order(self):
        page = build(self)
        page.refresh_facts()
        self.assertEqual(list(rows(page)),
                         ['正在監聽', '辨識方式', '模型', '運算裝置', '記憶體',
                          'GPU 記憶體（專用）', 'GPU 記憶體（共用）', '最近一次轉寫'])

    def test_it_is_a_table_with_a_header_row(self):
        page = build(self)
        self.assertEqual([page.table.header_cell(c).text() for c in range(3)],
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

    def test_the_last_transcription_is_shown_in_seconds(self):
        page = build(self, {'last_transcription_s': 1.84})
        page.refresh_facts()
        self.assertEqual(rows(page)['最近一次轉寫'], '1.8 秒')

    def test_the_last_transcription_is_given_per_30_second_window(self):
        page = build(self, {'last_transcription_s': 1.84, 'last_audio_s': 7.5})
        page.refresh_facts()
        self.assertEqual(rows(page)['最近一次轉寫'],
                         '1.8 秒（錄音 7.5 秒，1 個 30 秒視窗 → 每視窗 1.8 秒）')

    def test_a_recording_over_two_windows_divides_by_two(self):
        page = build(self, {'last_transcription_s': 6.0, 'last_audio_s': 45.0})
        page.refresh_facts()
        self.assertEqual(rows(page)['最近一次轉寫'],
                         '6.0 秒（錄音 45.0 秒，2 個 30 秒視窗 → 每視窗 3.0 秒）')

    def test_without_a_recording_length_only_the_time_is_shown(self):
        page = build(self, {'last_transcription_s': 1.84, 'last_audio_s': None})
        page.refresh_facts()
        self.assertEqual(rows(page)['最近一次轉寫'], '1.8 秒')


class Numbers(unittest.TestCase):
    def setUp(self):
        self.page = build(self)
        self.page.refresh_facts()

    def test_memory_is_a_total_with_a_row_per_process_under_it(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        self.assertIn('1.46 GB', rows(self.page)['記憶體'])
        self.assertEqual(under(self.page, '記憶體'),
                         [('WhisperWriter', '300 MB', 20), ('whisper-server', '1.17 GB', 80)])

    def test_the_total_row_has_no_bar_and_the_children_are_indented(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        by_label = {row[0]: row for row in tree(self.page)}
        self.assertEqual(by_label['記憶體'][1:], (0, '1.46 GB', None))
        self.assertEqual(by_label['whisper-server'][1], 1)

    def test_the_table_is_not_rebuilt_while_the_rows_stay_the_same(self):
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0)))
        cell = self.page.table.cell(5, 0)
        bar = self.page.table.cell_widget(5, 2)
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0),
                                         ram_usage=ram(1800 * MB)))
        self.assertIs(self.page.table.cell(5, 0), cell)
        self.assertIs(self.page.table.cell_widget(5, 2), bar)
        self.assertEqual(under(self.page, '記憶體')[1], ('whisper-server', '1.46 GB', 83))

    def test_without_the_server_there_is_only_the_app_row(self):
        only_app = resources.RamUsage(
            300 * MB, (resources.ProcessMemory(1, 'WhisperWriter.exe', 300 * MB),), app_pid=1)
        self.page.show_snapshot(snapshot(resources.GpuUsage(resources.GPU_UNUSED, 0, 0),
                                         ram_usage=only_app))
        self.assertEqual(under(self.page, '記憶體'), [('WhisperWriter', '300 MB', 100)])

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
        # the Windows B measurement of the issue: server 1,170 MB, WhisperWriter 8 MB
        gpu = resources.GpuUsage(resources.GPU_OK, 1178 * MB, 30 * MB, source='pdh', instances=3,
                                 dedicated_by_pid={1: 8 * MB, 2: 1170 * MB},
                                 shared_by_pid={2: 30 * MB})
        self.page.show_snapshot(snapshot(gpu))
        self.assertEqual(under(self.page, 'GPU 記憶體（專用）'),
                         [('WhisperWriter', '8 MB', 1), ('whisper-server', '1.14 GB', 99)])
        # WhisperWriter has no shared instance: it holds none, which is 0 MB, not unknown
        self.assertEqual(under(self.page, 'GPU 記憶體（共用）'),
                         [('WhisperWriter', '0 MB', 0), ('whisper-server', '30 MB', 100)])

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


# -- refreshing only while visible, off the GUI thread ------------------------------------------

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
        self.assertIn('正在重新載入引擎', page.reloading_message.content.text())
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
