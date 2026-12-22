# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#51: the first model load shows where it is -- a stage text on the tray tooltip and the status
page's model row, and for the read stage a true percentage from pre-reading the model file.

Everything runs on temp files and fake backends; no real config, model or recording is touched.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_load_progress
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import load_progress as lp  # noqa: E402
from whisperwriter import main  # noqa: E402
import test_status_page as tsp  # noqa: E402
import test_whispercpp_backend as twb  # noqa: E402
from whisperwriter import tray  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from test_app_window import build  # noqa: E402

MB = 2 ** 20


def model_file(testcase, size):
    folder = tempfile.TemporaryDirectory()
    testcase.addCleanup(folder.cleanup)
    path = os.path.join(folder.name, 'ggml-test.bin')
    with open(path, 'wb') as f:
        f.write(b'\0' * size)
    return path


class PrereadSpec(unittest.TestCase):
    def test_percentages_never_go_down_and_end_at_100(self):
        path = model_file(self, 10 * MB + 123)
        seen = []
        self.assertTrue(lp.preread_model(path, seen.append, chunk=MB))
        self.assertEqual(seen[-1], 100)
        self.assertEqual(seen, sorted(seen))
        self.assertGreater(len(seen), 5)
        self.assertEqual(len(seen), len(set(seen)), 'a percent is reported once')

    def test_a_file_smaller_than_a_chunk_goes_from_0_to_100(self):
        seen = []
        self.assertTrue(lp.preread_model(model_file(self, 1000), seen.append))
        self.assertEqual(seen, [0, 100])

    def test_an_empty_file_is_100_at_once(self):
        seen = []
        self.assertTrue(lp.preread_model(model_file(self, 0), seen.append))
        self.assertEqual(seen, [100])

    def test_a_file_already_in_the_cache_is_read_through_without_waiting(self):
        path = model_file(self, 16 * MB)
        lp.preread_model(path, lambda p: None, chunk=MB)      # now cached
        seen, started = [], __import__('time').monotonic()
        lp.preread_model(path, seen.append, chunk=MB)
        self.assertEqual(seen[-1], 100)
        self.assertLess(__import__('time').monotonic() - started, 5.0)

    def test_a_model_directory_counts_the_bytes_of_all_its_files(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, size in (('config.json', 100), ('model.bin', 4 * MB)):
            with open(os.path.join(folder.name, name), 'wb') as f:
                f.write(b'\0' * size)
        seen = []
        self.assertTrue(lp.preread_model(folder.name, seen.append, chunk=MB))
        self.assertEqual((seen[0], seen[-1]), (0, 100))
        self.assertEqual(seen, sorted(seen))

    def test_a_missing_file_is_false_and_reports_nothing(self):
        seen = []
        self.assertFalse(lp.preread_model('/nonexistent/dir/ggml-x.bin', seen.append))
        self.assertEqual(seen, [])

    def test_a_permission_error_is_false_not_an_exception(self):
        path = model_file(self, 1000)
        seen = []
        with mock.patch('builtins.open', side_effect=PermissionError('denied')):
            self.assertFalse(lp.preread_model(path, seen.append))
        self.assertEqual(seen, [])

    def test_a_read_error_half_way_is_false_and_the_percents_stay_monotone(self):
        path = model_file(self, 4 * MB)
        seen = []
        real_open = open

        class Failing:
            def __init__(self, handle):
                self.handle, self.calls = handle, 0

            def read(self, n):
                self.calls += 1
                if self.calls > 2:
                    raise OSError('I/O error')
                return self.handle.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.handle.close()

        with mock.patch('builtins.open', lambda *a, **k: Failing(real_open(*a, **k))):
            self.assertFalse(lp.preread_model(path, seen.append, chunk=MB))
        self.assertEqual(seen, sorted(seen))
        self.assertNotIn(100, seen)

    def test_cancelling_stops_the_read(self):
        seen = []
        self.assertFalse(lp.preread_model(model_file(self, 4 * MB), seen.append, chunk=MB,
                                          cancelled=lambda: True))
        self.assertNotIn(100, seen)

    def test_it_runs_on_the_thread_that_asked_not_the_gui_thread(self):
        path = model_file(self, 3 * MB)
        threads = []
        reporter = lp.LoadProgress(lambda stage, percent: threads.append(threading.current_thread()))

        def loader():
            with lp.reporting(reporter):
                lp.preread(path)

        worker = threading.Thread(target=loader, name='loader')
        worker.start()
        worker.join()
        self.assertTrue(threads)
        self.assertTrue(all(t is worker for t in threads))
        self.assertIsNot(worker, threading.main_thread())

    def test_without_a_reporter_nothing_is_read(self):
        with mock.patch.object(lp, 'preread_model') as read:
            self.assertFalse(lp.preread(model_file(self, 10)))
        read.assert_not_called()

    def test_without_a_path_nothing_is_read(self):
        with lp.reporting(lp.LoadProgress(lambda s, p: None)), \
                mock.patch.object(lp, 'preread_model') as read:
            self.assertFalse(lp.preread(None))
            self.assertFalse(lp.preread(''))
        read.assert_not_called()


class ReporterSpec(unittest.TestCase):
    def setUp(self):
        self.seen = []
        self.reporter = lp.LoadProgress(lambda stage, percent: self.seen.append((stage, percent)))

    def test_a_stage_never_moves_back(self):
        for stage in (lp.STAGE_START, lp.STAGE_GPU, lp.STAGE_START, lp.STAGE_WARMUP, lp.STAGE_GPU):
            self.reporter.stage_is(stage)
        self.assertEqual(self.seen, [(lp.STAGE_START, None), (lp.STAGE_GPU, None),
                                     (lp.STAGE_WARMUP, None)])

    def test_the_read_stage_carries_its_percent_and_only_advances(self):
        for percent in (0, 10, 10, 5, 50, 100):
            self.reporter.stage_is(lp.STAGE_READ, percent)
        self.assertEqual([p for _s, p in self.seen], [0, 10, 50, 100])

    def test_no_percent_outside_the_read_stage(self):
        self.reporter.stage_is(lp.STAGE_GPU, 40)
        self.assertEqual(self.seen, [(lp.STAGE_GPU, None)])

    def test_a_failing_display_does_not_stop_the_load(self):
        reporter = lp.LoadProgress(mock.Mock(side_effect=RuntimeError('display')))
        reporter.stage_is(lp.STAGE_START)       # must not raise

    def test_log_lines_move_the_stage(self):
        self.reporter.stage_is(lp.STAGE_START)
        self.reporter.line('ggml_vulkan: 0 = AMD Radeon (AMD) | uma: 0')
        self.reporter.line('whisper_backend_init_gpu: using Vulkan0 backend')
        self.assertEqual(self.seen, [(lp.STAGE_START, None), (lp.STAGE_GPU, None)])

    def test_a_cpu_run_has_no_gpu_stage(self):
        self.assertIsNone(lp.stage_for_line('whisper_backend_init_gpu: no GPU found'))

    def test_report_reaches_only_the_current_threads_reporter(self):
        lp.report(lp.STAGE_START)                       # none set: nothing
        self.assertEqual(self.seen, [])
        with lp.reporting(self.reporter):
            lp.report(lp.STAGE_START)
        lp.report(lp.STAGE_GPU)                         # left the block: nothing
        self.assertEqual(self.seen, [(lp.STAGE_START, None)])


class StageTextSpec(unittest.TestCase):
    def test_zh_tw_texts(self):
        self.assertEqual(lp.stage_text(lp.STAGE_READ, 45), '載入模型中：讀取模型 45%')
        self.assertEqual(lp.stage_text(lp.STAGE_START), '載入模型中：啟動引擎')
        self.assertEqual(lp.stage_text(lp.STAGE_GPU), '載入模型中：初始化 GPU')
        self.assertEqual(lp.stage_text(lp.STAGE_WARMUP), '載入模型中：準備中（第一次會比較久）')

    def test_there_is_no_text_for_an_unknown_stage(self):
        self.assertEqual(lp.stage_text('nonsense'), '')


class BackendStagesSpec(twb.FakeServerCase):
    """The stages follow the real backend's own events, driven by the fake whisper-server."""

    def run_backend(self, **control):
        seen = []
        reporter = lp.LoadProgress(lambda stage, percent: seen.append(stage))
        with lp.reporting(reporter):
            self.backend(**control)
        return seen

    def test_gpu_run_goes_start_gpu_warmup(self):
        self.assertEqual(self.run_backend(using='Vulkan0', prompt_tokens=3),
                         [lp.STAGE_START, lp.STAGE_GPU, lp.STAGE_WARMUP])

    def test_cpu_run_skips_the_gpu_stage(self):
        seen = self.run_backend(prompt_tokens=3, **{})
        # use_gpu defaults on, so ask for the CPU explicitly
        seen = []
        reporter = lp.LoadProgress(lambda stage, percent: seen.append(stage))
        with lp.reporting(reporter):
            self.backend(whispercpp={'use_gpu': False}, prompt_tokens=3)
        self.assertEqual(seen, [lp.STAGE_START, lp.STAGE_WARMUP])

    def test_a_local_prompt_count_has_no_warmup_stage(self):
        # #49: with a readable model file the probe request, which was this stage, never runs
        model = os.path.join(self.tmp.name, 'ggml-tiny.bin')
        twb.write_ggml(model, twb.small_vocabulary_tokens(b' Kafka', b',', b' Docker'))
        seen = []
        reporter = lp.LoadProgress(lambda stage, percent: seen.append(stage))
        with lp.reporting(reporter):
            backend = self.backend(whispercpp={'model_path': model}, using='Vulkan0', prompt_tokens=99)
        self.assertEqual(seen, [lp.STAGE_START, lp.STAGE_GPU])
        self.assertEqual((backend.prompt_tokens, backend.prompt_source), (7, 'local'))

    def test_without_a_reporter_nothing_changes(self):
        backend = self.backend(using='Vulkan0', prompt_tokens=3)
        self.assertIsNone(backend.server.line_hook)

    def test_fake_server_events_drive_the_stages_in_order(self):
        """No process: a stand-in server whose log lines arrive through its line_hook."""
        seen = []

        class FakeServer:
            load_s = 0.1
            port = 1
            device_log = wcpp.DeviceLog()
            line_hook = None

            def __init__(self, opts, server_log=None):
                pass

            def start(self, abort_if=None):
                for line in ('ggml_vulkan: 0 = X (Y) | uma: 0',
                             'whisper_backend_init_gpu: using Vulkan0 backend'):
                    self.line_hook(line)

            def stop(self):
                pass

            def infer(self, fields, wav):
                return '{}'

            def stream_info(self):
                return {'status': 'none'}

        reporter = lp.LoadProgress(lambda stage, percent: seen.append(stage))
        opts = wcpp.parse_options(twb.model_options())
        with lp.reporting(reporter), mock.patch.object(wcpp.PromptTokenProbe, 'count', return_value=1):
            wcpp.WhisperCppBackend(opts, server_factory=FakeServer, log=twb.quiet,
                                   log_dir=self.log_dir)
        self.assertEqual(seen, [lp.STAGE_START, lp.STAGE_GPU, lp.STAGE_WARMUP])


class EngineBuildersSpec(unittest.TestCase):
    """transcription.py: the pre-read happens before the engine opens the file, first load only."""

    def setUp(self):
        from whisperwriter import transcription
        self.transcription = transcription
        self.path = model_file(self, 3 * MB)
        self.events = []

    def reporter(self):
        return lp.LoadProgress(lambda stage, percent: self.events.append((stage, percent)))

    def test_whispercpp_reads_the_model_before_the_backend_is_built(self):
        def backend(opts, log=None):
            self.events.append('backend built')
            return 'BACKEND'

        with lp.reporting(self.reporter()), \
                mock.patch.object(self.transcription, 'whispercpp_options',
                                  return_value={'model_path': self.path}), \
                mock.patch.object(wcpp, 'WhisperCppBackend', backend):
            self.assertEqual(self.transcription._start_whispercpp_server(), 'BACKEND')
        self.assertEqual(self.events[0], (lp.STAGE_READ, 0))
        self.assertEqual(self.events[-2:], [(lp.STAGE_READ, 100), 'backend built'])

    def test_whispercpp_reads_nothing_when_no_load_is_reported(self):
        with mock.patch.object(self.transcription, 'whispercpp_options',
                               return_value={'model_path': self.path}), \
                mock.patch.object(wcpp, 'WhisperCppBackend', return_value='BACKEND'), \
                mock.patch.object(lp, 'preread_model') as read:
            self.transcription._start_whispercpp_server()
        read.assert_not_called()

    def test_whispercpp_still_builds_the_engine_when_the_read_fails(self):
        with lp.reporting(self.reporter()), \
                mock.patch.object(self.transcription, 'whispercpp_options',
                                  return_value={'model_path': '/nonexistent/ggml.bin'}), \
                mock.patch.object(wcpp, 'WhisperCppBackend', return_value='BACKEND'):
            self.assertEqual(self.transcription._start_whispercpp_server(), 'BACKEND')
        self.assertEqual(self.events, [])

    def test_ctranslate2_reads_the_model_then_says_it_is_starting(self):
        fake = mock.Mock(WhisperModel=lambda *a, **k: self.events.append('model built') or 'MODEL')
        local = {'model_path': self.path, 'compute_type': 'default', 'device': 'cpu', 'model': 'x'}
        with lp.reporting(self.reporter()), mock.patch.dict(sys.modules, {'faster_whisper': fake}), \
                mock.patch.object(self.transcription.ConfigManager, 'get_config_section',
                                  return_value=local), \
                mock.patch.object(self.transcription, '_say'):
            self.assertEqual(self.transcription._load_faster_whisper_model(), 'MODEL')
        self.assertEqual(self.events[0], (lp.STAGE_READ, 0))
        self.assertEqual(self.events[-2:], [(lp.STAGE_START, None), 'model built'])
        self.assertIn((lp.STAGE_READ, 100), self.events)


class MainWiringSpec(unittest.TestCase):
    """main.py: stages reach the tooltip and the model row only through the GUI-thread path."""

    def host(self, **attrs):
        host = SimpleNamespace(_engine_loading=True, tray=mock.Mock(), settings_window=mock.Mock())
        host._on_gui = lambda job: self.queued.append(job)
        for name, value in attrs.items():
            setattr(host, name, value)
        return host

    def setUp(self):
        self.queued = []

    def test_a_stage_is_queued_not_applied_on_the_loader_thread(self):
        host = self.host()
        main._load_progress_for(host).stage_is(lp.STAGE_START)
        self.assertEqual(len(self.queued), 1)
        host.tray.set_loading_stage.assert_not_called()
        self.queued[0]()
        host.tray.set_loading_stage.assert_called_once_with('載入模型中：啟動引擎')
        host.settings_window.refresh_status.assert_called_once_with()

    def test_the_read_stage_keeps_its_percent_for_the_status_facts(self):
        host = self.host()
        main._show_load_stage(host, lp.STAGE_READ, 45)
        self.assertEqual((host._load_stage_text, host._load_percent), ('載入模型中：讀取模型 45%', 45))
        main._show_load_stage(host, lp.STAGE_GPU, None)
        self.assertEqual((host._load_stage_text, host._load_percent), ('載入模型中：初始化 GPU', None))

    def test_a_stage_after_the_engine_was_adopted_is_dropped(self):
        host = self.host(_engine_loading=False)
        main._show_load_stage(host, lp.STAGE_GPU, None)
        host.tray.set_loading_stage.assert_not_called()
        self.assertFalse(hasattr(host, '_load_stage_text'))

    def test_a_host_with_no_tray_or_window_is_fine(self):
        host = self.host(tray=None, settings_window=None)
        main._show_load_stage(host, lp.STAGE_WARMUP, None)

    def test_the_loader_thread_wraps_the_build_in_a_reporter(self):
        current = []
        host = self.host(_shutting_down=False)
        host._engine_lock = threading.Lock()
        host._build_engine = lambda old: current.append(lp.current()) or 'ENGINE'
        self.assertEqual(main.WhisperWriterApp._load_first_engine(host), 'ENGINE')
        self.assertIsInstance(current[0], lp.LoadProgress)
        self.assertIsNone(lp.current(), 'the reporter does not outlive the build')

    def test_a_preread_that_fails_still_builds_the_engine_without_a_read_stage(self):
        stages = []
        host = self.host(_shutting_down=False)
        host._engine_lock = threading.Lock()
        host._on_gui = lambda job: job()
        host._build_engine = lambda old: (lp.preread('/nonexistent/ggml.bin'), lp.report(lp.STAGE_START),
                                          'ENGINE')[-1]
        host.tray.set_loading_stage.side_effect = stages.append
        self.assertEqual(main.WhisperWriterApp._load_first_engine(host), 'ENGINE')
        self.assertEqual(stages, ['載入模型中：啟動引擎'])

    def test_status_facts_carry_the_stage_only_while_loading(self):
        for loading, expected in ((True, ('載入模型中：讀取模型 45%', 45)), (False, (None, None))):
            host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
            host._engine_loading = loading
            host._load_stage_text, host._load_percent = '載入模型中：讀取模型 45%', 45
            with mock.patch.object(main, '_model_options', return_value={'use_api': True, 'api': {}}), \
                    mock.patch.object(main.ConfigManager, 'get_config_value', return_value=None):
                facts = main.WhisperWriterApp.status_facts(host)
            self.assertEqual((facts['load_stage_text'], facts['load_percent']), expected)


class TrayTooltipSpec(unittest.TestCase):
    def test_the_tooltip_says_the_stage(self):
        with tempfile.TemporaryDirectory():
            t = tray.Tray(APP, on_open_window=lambda: None, on_correct=lambda: None,
                          on_open_logs=lambda: None, on_exit=lambda: None)
            t.set_status('loading')
            t.set_loading_stage(lp.stage_text(lp.STAGE_READ, 45))
            self.assertEqual(t.icon.toolTip(), 'WhisperNib — 載入模型中：讀取模型 45%')
            t.set_status('idle')
            self.assertEqual(t.icon.toolTip(), tray.tray_tooltip('idle'))


class StatusRowSpec(unittest.TestCase):
    def stage_page(self, **facts):
        page = tsp.build(self, dict(facts, reloading=True))
        page.refresh_facts()
        return page

    def model_row(self, page):
        return next(row for row in tsp.tree(page) if row[0] == '模型')

    def test_the_read_stage_shows_text_and_a_tiny_bar(self):
        page = self.stage_page(load_stage_text='載入模型中：讀取模型 45%', load_percent=45)
        label, _indent, text, percent = self.model_row(page)
        self.assertEqual(percent, 45)
        self.assertIn('載入模型中：讀取模型 45%', tsp.rows(page)['模型'])
        bar = tsp.bar_of(page.table, next(i for i in range(page.table.row_count())
                                          if page.table.cell(i, 0) == '模型'))
        self.assertTrue(bar.tiny)

    def test_later_stages_show_the_text_and_no_bar(self):
        page = self.stage_page(load_stage_text='載入模型中：初始化 GPU', load_percent=None)
        self.assertEqual(self.model_row(page)[3], None)
        self.assertIn('載入模型中：初始化 GPU', tsp.rows(page)['模型'])

    def test_the_bar_follows_the_percent_and_goes_when_loading_ends(self):
        facts = {'load_stage_text': '載入模型中：讀取模型 10%', 'load_percent': 10}
        page = self.stage_page(**facts)
        facts.update(load_stage_text='載入模型中：讀取模型 80%', load_percent=80)
        page.set_facts_provider(lambda: dict(tsp.FACTS, reloading=True, **facts))
        page.refresh_facts()
        self.assertEqual(self.model_row(page)[3], 80)
        page.set_facts_provider(lambda: dict(tsp.FACTS))
        page.refresh_facts()
        self.assertIsNone(self.model_row(page)[3])
        self.assertIn(tsp.FACTS['model'], tsp.rows(page)['模型'])

    def test_without_a_stage_the_row_is_the_model_name_as_before(self):
        page = tsp.build(self)
        page.refresh_facts()
        self.assertIn(tsp.FACTS['model'], tsp.rows(page)['模型'])
        self.assertIsNone(self.model_row(page)[3])


def use_zh_tw():
    import i18n_support
    i18n_support.use_language('zh_TW')


class FirstLoadWordingSpec(unittest.TestCase):
    """The run's first load says 「正在載入模型…」; only a real rebuild says it reloads."""

    def window(self):
        w = build(self)
        w.resize(900, 700)
        w.show()
        APP.processEvents()
        return w

    def test_the_overlay_and_the_status_message_say_loading_on_the_first_load(self):
        w = self.window()
        w.set_reloading(True, None, first=True)
        self.assertTrue(w.reload_overlay.text().startswith('正在載入模型…'))
        self.assertEqual(w.status_page.reloading_message.text(), '正在載入模型…')
        self.assertTrue(w.status_page.reloading_message.isVisibleTo(w.status_page))

    def test_a_rebuild_still_says_reloading(self):
        w = self.window()
        w.set_reloading(True)
        self.assertTrue(w.reload_overlay.text().startswith('正在重新載入引擎…'))
        self.assertEqual(w.status_page.reloading_message.text(), '正在重新載入引擎…')

    def test_the_wording_goes_back_to_reloading_after_the_first_load(self):
        w = self.window()
        w.set_reloading(True, None, first=True)
        w.set_reloading(False)
        w.set_reloading(True)
        self.assertTrue(w.reload_overlay.text().startswith('正在重新載入引擎…'))
        self.assertEqual(w.status_page.reloading_message.text(), '正在重新載入引擎…')

    def test_the_page_refresh_keeps_the_first_load_wording(self):
        w = self.window()
        w.set_status_provider(lambda: {'reloading': True, 'first_load': True})
        w.status_page.refresh_facts()
        self.assertEqual(w.status_page.reloading_message.text(), '正在載入模型…')
        w.set_status_provider(lambda: {'reloading': True, 'first_load': False})
        w.status_page.refresh_facts()
        self.assertEqual(w.status_page.reloading_message.text(), '正在重新載入引擎…')

    def test_english_wording(self):
        from whisperwriter import i18n
        i18n.uninstall()
        self.addCleanup(use_zh_tw)
        w = self.window()
        w.set_reloading(True, None, first=True)
        self.assertTrue(w.reload_overlay.text().startswith('Loading the model…'))
        self.assertEqual(w.status_page.reloading_message.text(), 'Loading the model…')
        w.set_reloading(False)
        w.set_reloading(True)
        self.assertEqual(w.status_page.reloading_message.text(), 'Reloading the engine…')

    def test_main_asks_for_first_load_wording_only_for_the_first_load(self):
        window = mock.Mock()
        host = SimpleNamespace(settings_window=window)
        main.WhisperWriterApp._show_reloading(host, True, 3.0, first=True)
        window.set_reloading.assert_called_once_with(True, 3.0, first=True)
        window.reset_mock()
        main.WhisperWriterApp._show_reloading(host, True, 3.0)
        window.set_reloading.assert_called_once_with(True, 3.0)

    def test_load_engine_marks_the_load_as_the_first(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        host._show_reloading = mock.Mock()
        host._run_off_gui = mock.Mock()
        with mock.patch.object(main, '_model_options', return_value={}), \
                mock.patch.object(main.load_times, 'model_key', return_value='K'):
            host.load_engine()
        host._show_reloading.assert_called_once_with(True, None, first=True)

    def test_status_facts_say_whether_it_is_the_first_load(self):
        for loading in (True, False):
            host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
            host._engine_loading = loading
            with mock.patch.object(main, '_model_options', return_value={'use_api': True, 'api': {}}), \
                    mock.patch.object(main.ConfigManager, 'get_config_value', return_value=None):
                self.assertIs(main.WhisperWriterApp.status_facts(host)['first_load'], loading)


if __name__ == '__main__':
    unittest.main()
