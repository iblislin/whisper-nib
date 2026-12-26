# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 21 and the follow-ups of items 3/4, the app's side: what main.WhisperWriterApp hands
the 「狀態」 page (the cheap facts, a resource sampler), the last transcription's duration, and
the engine rebuild that must NOT run on the GUI thread (the window froze for the model load).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_status_wiring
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
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import main  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


def pump(until, limit=300):
    """Process events until `until()` is true (a queued signal from a worker thread)."""
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


class Facts(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        self.host = build_app(self)

    def set(self, path, value):
        node = self.cm.config
        *parents, last = path.split('.')
        for key in parents:
            node = node[key]
        node[last] = value

    def test_the_cheap_facts(self):
        self.set('recording_options.activation_key', 'f13')
        facts = self.host.status_facts()
        self.assertEqual(facts['activation_key'], 'f13')
        self.assertIn('本機', facts['mode'])
        self.assertIsNone(facts['last_transcription_s'])
        self.assertFalse(facts['reloading'])

    def test_the_api_mode_names_the_api_model_and_no_device(self):
        self.set('model_options.use_api', True)
        self.set('model_options.api.model', 'whisper-1')
        facts = self.host.status_facts()
        self.assertEqual(facts['mode'], 'API')
        self.assertEqual(facts['model'], 'whisper-1')
        self.assertIn('API', facts['device'])

    def test_a_whispercpp_engine_names_its_model_file_and_the_gpu_it_computes_on(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        self.host.local_model = mock.Mock(opts={'model_path': 'C:\\app\\models\\ggml-large-v3.bin'},
                                          device_name='AMD Radeon RX 570')
        facts = self.host.status_facts()
        # the file name of a Windows path, whichever platform is asked
        self.assertEqual(facts['model'], 'ggml-large-v3.bin')
        self.assertEqual(facts['device'], 'AMD Radeon RX 570')

    def test_a_model_path_in_the_configuration_is_shown_by_file_name(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, 'ggml-small.bin')
        with open(path, 'wb') as f:
            f.write(b'model')
        self.set('model_options.whispercpp.model_path', path)
        self.host.local_model = None
        self.assertEqual(self.host.status_facts()['model'], 'ggml-small.bin')
        os.remove(path)     # rc.5 item 22: a configured model that is gone is no model
        with mock.patch('whisperwriter.models.downloaded_models', return_value=[]), \
                mock.patch('whisperwriter.models.bundled_model_paths', return_value=[os.path.join(tmp.name, 'x')]):
            facts = self.host.status_facts()
        self.assertIsNone(facts['model'])
        self.assertTrue(facts['model_missing'])

    def test_ctranslate2_shows_its_model_name_and_the_configured_device(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'ctranslate2')
        self.set('model_options.local.model', 'large-v3')
        self.set('model_options.local.model_path', None)
        self.set('model_options.local.device', 'cuda')
        self.host.local_model = object()
        facts = self.host.status_facts()
        self.assertEqual(facts['model'], 'large-v3')
        self.assertEqual(facts['device'], 'cuda')

    def test_the_window_gets_the_provider_and_a_sampler(self):
        window = mock.MagicMock()
        host = build_app(self, window)
        window.set_status_provider.assert_called_once_with(host.status_facts)
        window.set_resource_sampler.assert_called_once_with(host.resource_sampler)

    def test_cleanup_stops_the_sampler(self):
        self.host.resource_sampler = mock.Mock()
        self.host.win_hotkey = None
        self.host.cleanup()
        self.host.resource_sampler.close.assert_called_once_with()


class LastTranscription(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.host = build_app(self)
        self.host.input_simulator = mock.Mock()
        self.host.correction_popup = mock.Mock()
        self.host.key_listener = mock.Mock()

    def test_the_recorders_timing_reaches_the_facts(self):
        # #26: delivered from the recorder's timing worker, queued to the GUI thread
        self.host.note_transcription_timing({'seconds': 1.84, 'audio_s': 7.5, 'tokens': 42})
        facts = self.host.status_facts()
        self.assertEqual((facts['last_transcription_s'], facts['last_audio_s'],
                          facts['last_output_tokens']), (1.84, 7.5, 42))

    def test_the_api_split_reaches_the_facts_and_a_later_local_take_clears_it(self):
        # #47: network / queue / decode of an API take; a take without one leaves no stale split
        api = {'trace_id': 'ab' * 16, 'total_s': 2.5, 'queue_s': 0.1, 'decode_s': 1.9,
               'network_s': 0.5}
        self.host.note_transcription_timing({'seconds': 2.6, 'audio_s': 7.5, 'tokens': None,
                                             'api': api})
        self.assertEqual(self.host.status_facts()['last_api_timing'], api)
        self.host.note_transcription_timing({'seconds': 1.0, 'audio_s': 7.5, 'tokens': 9})
        self.assertIsNone(self.host.status_facts()['last_api_timing'])

    def test_the_text_arriving_keeps_the_figures_of_its_timing(self):
        self.host.note_transcription_timing({'seconds': 3.0, 'audio_s': 12.0, 'tokens': 30})
        self.host.on_transcription_complete('hello')
        facts = self.host.status_facts()
        self.assertEqual((facts['last_transcription_s'], facts['last_audio_s']), (3.0, 12.0))


class TokenRateWiring(unittest.TestCase):
    """#27: each take's timing feeds the token rate ring; a take with no token count (API mode)
    is not recorded; a host without the store (a guest --replay run, a test host) records
    nothing."""

    def setUp(self):
        patched_config(self)
        self.host = build_app(self)
        self.store = mock.Mock()
        self.host.token_rates = self.store

    def test_a_test_host_never_owns_a_real_store(self):
        # build_app() once left token_rate.default() unpatched, so every test that fed the host a
        # timing appended a synthetic rate to the user's real token-rate.bin
        from whisperwriter import token_rate
        host = build_app(self)
        self.assertNotIsInstance(host.token_rates, token_rate.TokenRateStore)

    def test_a_timing_goes_to_the_store(self):
        timing = {'seconds': 2.0, 'audio_s': 7.5, 'tokens': 42}
        self.host.note_transcription_timing(timing)
        self.store.record_timing_async.assert_called_once_with(timing)

    def test_the_store_skips_a_take_without_tokens_so_the_ring_is_unchanged(self):
        import tempfile
        from whisperwriter import token_rate
        folder = tempfile.mkdtemp(prefix='wwwiring')
        self.addCleanup(__import__('shutil').rmtree, folder, True)
        real = token_rate.TokenRateStore(os.path.join(folder, 'token-rate.bin'))
        self.host.token_rates = real
        self.host.note_transcription_timing({'seconds': 1.0, 'audio_s': 5.0, 'tokens': None})
        self.host.note_transcription_timing({'seconds': 2.0, 'audio_s': 5.0, 'tokens': 40})
        real.wait()
        self.assertEqual(real.rates(), [20.0])

    def test_a_host_without_the_store_records_nothing(self):
        self.host.token_rates = None
        self.host.note_transcription_timing({'seconds': 2.0, 'audio_s': 7.5, 'tokens': 42})

    def test_the_window_gets_the_store_as_the_charts_source(self):
        window = mock.MagicMock()
        self.host.settings_window = window
        self.host.attach_window()
        window.set_token_rate_source.assert_called_once_with(self.store.rates)


class DailyStatsWiring(unittest.TestCase):
    """#16: a finished dictation is counted once; nothing is counted without the app's counter
    (a guest --replay run, a test host)."""

    def setUp(self):
        patched_config(self)
        self.host = build_app(self)
        self.host.input_simulator = mock.Mock()
        self.host.correction_popup = mock.Mock()
        self.host.key_listener = mock.Mock()
        self.stats = mock.Mock()
        self.host.daily_stats = self.stats

    def test_a_finished_dictation_is_recorded_once(self):
        self.host.on_transcription_complete('你好 world')
        self.assertEqual(self.stats.record_async.call_count, 1)
        self.assertEqual(self.stats.record_async.call_args.args[0], '你好 world')

    def test_an_empty_result_after_an_error_is_not_recorded(self):
        self.host.on_transcription_complete('')
        self.stats.record_async.assert_not_called()

    def test_a_host_without_the_counter_records_nothing(self):
        self.host.daily_stats = None
        self.host.on_transcription_complete('你好')       # does not raise


class ReloadOffTheGuiThread(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        self.host = build_app(self)
        self.window = mock.MagicMock()
        self.host.settings_window = self.window
        self.host.local_model = mock.Mock(name='old')
        self.old = self.host.local_model
        self.created_on = []
        self.new_model = mock.Mock(name='new')
        self.release = threading.Event()

        def create():
            self.created_on.append(threading.get_ident())
            self.release.wait(5)
            return self.new_model

        patch = mock.patch.object(main, 'create_local_model', side_effect=create)
        self.create = patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.release.set)
        self.host.attach_backend_notices = mock.Mock()
        self.host.result_thread = None
        self.host.start_result_thread = mock.Mock()

    def test_the_model_is_built_on_a_worker_thread_and_adopted_on_the_gui_thread(self):
        self.host.rebuild_backend()
        self.assertTrue(pump(lambda: self.created_on))
        self.assertNotEqual(self.created_on[0], threading.get_ident())
        self.assertIsNone(self.host.local_model, 'no engine while it is being rebuilt')
        self.release.set()
        self.assertTrue(pump(lambda: self.host.local_model is self.new_model))
        self.host.attach_backend_notices.assert_called_once_with()

    def test_the_window_says_so_while_it_runs_and_stops_saying_so_after(self):
        self.host.rebuild_backend()
        self.window.set_reloading.assert_called_with(True, None)
        self.assertTrue(self.host.status_facts()['reloading'])
        self.release.set()
        self.assertTrue(pump(lambda: self.host.local_model is self.new_model))
        self.window.set_reloading.assert_called_with(False, None)
        self.assertFalse(self.host.status_facts()['reloading'])

    def test_an_activation_while_it_runs_is_refused_with_a_notice(self):
        self.host.rebuild_backend()
        self.host._last_activation = float('-inf')
        self.host.on_activation()
        self.host.start_result_thread.assert_not_called()
        self.host.notify_mock.assert_called_once()
        self.assertIn('重新載入', self.host.notify_mock.call_args.args[1])
        self.release.set()
        self.assertTrue(pump(lambda: self.host.local_model is self.new_model))
        self.host._last_activation = float('-inf')
        self.host.on_activation()
        self.host.start_result_thread.assert_called_once_with()

    def test_another_reload_asked_meanwhile_waits_for_the_first(self):
        self.host.rebuild_backend()
        self.host.reload_backend()
        self.assertEqual(self.create.call_count, 1)
        self.release.set()
        self.assertTrue(pump(lambda: self.create.call_count == 2))
        self.assertTrue(pump(lambda: not self.host._backend_reloading))

    def test_a_failed_build_is_announced_and_the_window_is_released(self):
        self.create.side_effect = RuntimeError('model file missing')
        self.host.rebuild_backend()
        self.assertTrue(pump(lambda: self.host.notify_mock.called))
        self.assertIn('model file missing', self.host.notify_mock.call_args.args[1])
        self.assertIsNone(self.host.local_model)
        self.window.set_reloading.assert_called_with(False, None)
        self.assertFalse(self.host._backend_reloading)

    def test_the_old_engine_is_closed_on_the_worker_before_the_new_one_is_built(self):
        order = []
        self.old.close.side_effect = lambda: order.append(('close', threading.get_ident()))
        self.create.side_effect = lambda: order.append(('create', threading.get_ident())) or self.new_model
        self.host.rebuild_backend()
        self.assertTrue(pump(lambda: self.host.local_model is self.new_model))
        self.assertEqual([name for name, _ in order], ['close', 'create'])
        self.assertTrue(all(ident != threading.get_ident() for _, ident in order))


if __name__ == '__main__':
    unittest.main()
