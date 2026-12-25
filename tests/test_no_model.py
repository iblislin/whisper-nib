# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 22: NO MODEL is a normal state of the app-only install, never a start-up failure.

- the whisper.cpp backend is not started, nothing is raised (transcription.create_local_model);
- an activation shows the notice instead of recording (main.on_activation);
- API mode works without any model;
- the 「狀態」 page says 「尚未下載模型」 and offers 「下載模型」;
- the frozen app's `--selftest` has a no-model case that passes (src/whisperwriter/selftest.py), and a
  model-present case that reports which rule found the model.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_no_model
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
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

from whisperwriter.ui.widgets.buttons import Button  # noqa: E402

from whisperwriter import main  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import selftest  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

NOTICE = '請先下載模型，或在設定改用 API 模式'


class Env:
    """No model anywhere (the default) or one in a models directory, with models.* pointed at a
    temp tree so nothing of the developer's machine is read."""

    def __init__(self, testcase):
        tmp = tempfile.TemporaryDirectory()
        testcase.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.models_dir = os.path.join(self.root, 'models')
        self.bundled = os.path.join(self.root, 'install', 'models', models.BUNDLED_FILE)
        for p in (mock.patch.object(models, 'model_dirs', lambda environ=None: [self.models_dir]),
                  mock.patch.object(models, 'bundled_model_paths', lambda frozen=None, executable=None: [self.bundled])):
            p.start()
            testcase.addCleanup(p.stop)

    def put_model(self, name='ggml-breeze-turbo-r32-q8_0.bin'):
        os.makedirs(self.models_dir, exist_ok=True)
        path = os.path.join(self.models_dir, name)
        with open(path, 'wb') as f:
            f.write(b'model')
        return path


def whispercpp_config(testcase, use_api=False, backend='whispercpp'):
    cm = patched_config(testcase)
    options = cm.config['model_options']
    options['use_api'] = use_api
    options['local']['backend'] = backend
    options['whispercpp'].update(server_path='/opt/whisper-server', model_path=models.BUNDLED_RELATIVE)
    cm.config['misc']['print_to_terminal'] = False
    return cm


class EngineIsNotStarted(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        whispercpp_config(self)

    def test_create_local_model_returns_none_and_starts_nothing(self):
        with mock.patch.object(wcpp, 'WhisperCppBackend') as backend:
            self.assertIsNone(transcription.create_local_model())
        backend.assert_not_called()

    def test_with_a_model_the_backend_starts(self):
        self.env.put_model()
        with mock.patch.object(wcpp, 'WhisperCppBackend') as backend:
            self.assertIs(transcription.create_local_model(), backend.return_value)
        opts = backend.call_args.args[0]
        self.assertEqual(opts['model_path'], os.path.join(self.env.models_dir,
                                                          'ggml-breeze-turbo-r32-q8_0.bin'))

    def test_the_bundled_model_still_starts_the_backend(self):
        os.makedirs(os.path.dirname(self.env.bundled))
        with open(self.env.bundled, 'wb') as f:
            f.write(b'model')
        with mock.patch.object(wcpp, 'WhisperCppBackend') as backend:
            transcription.create_local_model()
        self.assertEqual(backend.call_args.args[0]['model_path'], self.env.bundled)

    def test_transcribing_locally_without_a_model_is_the_no_model_error_not_a_crash(self):
        with self.assertRaises(models.NoModel) as cm:
            transcription.transcribe_local(None)
        self.assertEqual(str(cm.exception), NOTICE)

    def test_an_engine_that_never_had_a_model_path_cannot_transcribe(self):
        running = mock.Mock(opts={})
        with self.assertRaises(models.NoModel):
            transcription.transcribe_local(None, running)
        running.transcribe.assert_not_called()

    def test_a_running_engine_is_not_torn_down_when_its_file_disappears(self):
        # nothing resolves any more, but the engine holds the model: it keeps its own path
        path = self.env.put_model()
        opts = transcription.whispercpp_options()
        os.remove(path)
        running = mock.Mock(opts=opts)
        running.transcribe.return_value = ' x'
        self.assertEqual(transcription.transcribe_local(None, running), ' x')
        running.update_options.assert_not_called()

    def test_the_other_local_backend_never_asks_for_a_whispercpp_model(self):
        whispercpp_config(self, backend='ctranslate2')
        with mock.patch('faster_whisper.WhisperModel') as faster, \
                mock.patch.object(wcpp, 'WhisperCppBackend') as backend:
            transcription.create_local_model()
        faster.assert_called_once()
        backend.assert_not_called()


class ApiModeNeedsNoModel(unittest.TestCase):
    def test_a_dictation_in_api_mode_runs_without_any_model(self):
        Env(self)
        whispercpp_config(self, use_api=True)
        with mock.patch.object(transcription, 'transcribe_api', return_value='你好') as api, \
                mock.patch.object(transcription, 'transcribe_local') as local:
            self.assertEqual(transcription.transcribe(mock.MagicMock(), None).strip(), '你好')
        api.assert_called_once()
        local.assert_not_called()

    def test_api_mode_is_not_a_missing_model(self):
        Env(self)
        cm = whispercpp_config(self, use_api=True)
        self.assertFalse(models.model_missing(cm.config['model_options']))


class Activation(unittest.TestCase):
    """main.on_activation: the notice instead of a recording."""

    def setUp(self):
        self.env = Env(self)
        self.cm = whispercpp_config(self)
        self.host = build_app(self)
        self.host.local_model = None
        self.host.result_thread = None
        self.host.start_result_thread = mock.Mock()
        self.host._last_activation = float('-inf')

    def test_no_model_shows_the_notice_and_does_not_record(self):
        self.host.on_activation()
        self.host.start_result_thread.assert_not_called()
        self.host.notify_mock.assert_called_once()
        title, message = self.host.notify_mock.call_args.args
        self.assertEqual(message, NOTICE)
        self.host.input_simulator.remember_target_window.assert_not_called()

    def test_the_notice_comes_again_on_every_activation(self):
        for _ in range(2):
            self.host._last_activation = float('-inf')
            self.host.on_activation()
        self.assertEqual(self.host.notify_mock.call_count, 2)

    def test_api_mode_records_as_always(self):
        self.cm.config['model_options']['use_api'] = True
        self.host.on_activation()
        self.host.start_result_thread.assert_called_once_with()
        self.host.notify_mock.assert_not_called()

    def test_a_model_on_disk_records_as_always(self):
        self.env.put_model()
        self.host.local_model = mock.Mock()
        self.host.on_activation()
        self.host.start_result_thread.assert_called_once_with()

    def test_startup_without_a_model_builds_no_engine_and_raises_nothing(self):
        # create_local_model() returns None with no model (EngineIsNotStarted); the app must
        # come up all the same, listening, with no engine
        self.assertIsNone(transcription.create_local_model())
        main.create_local_model.return_value = None
        host = self.host
        host.initialize_components()
        self.assertIsNone(host.local_model)
        host.key_listener.start.assert_called()

    def test_the_status_facts_say_there_is_no_model(self):
        facts = self.host.status_facts()
        self.assertTrue(facts['model_missing'])
        self.assertIsNone(facts['model'])

    def test_the_status_facts_name_the_model_found(self):
        path = self.env.put_model('ggml-breeze-turbo-r32-f16.bin')
        facts = self.host.status_facts()
        self.assertFalse(facts['model_missing'])
        self.assertEqual(facts['model'], os.path.basename(path))

    def test_api_mode_status_is_not_a_missing_model(self):
        self.cm.config['model_options']['use_api'] = True
        self.assertFalse(self.host.status_facts()['model_missing'])


class Selftest(unittest.TestCase):
    """--selftest on an app-only install with no model: it must PASS and say what it checked."""

    def setUp(self):
        self.env = Env(self)
        whispercpp_config(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.report_path = os.path.join(self.tmp.name, 'report.json')

    def run_selftest(self):
        wav = os.path.join(self.tmp.name, 'x.wav')
        with mock.patch('whisperwriter.utils.ConfigManager.initialize'), \
                mock.patch.object(wcpp, 'WhisperCppBackend') as backend:
            status = selftest.main(['--selftest', wav, '--report', self.report_path, '--no-gpu'])
        with open(self.report_path, encoding='utf-8') as f:
            return status, json.load(f), backend

    def test_the_no_model_case_passes_without_starting_a_server(self):
        status, report, backend = self.run_selftest()
        self.assertEqual(status, 0, report.get('error'))
        backend.assert_not_called()
        self.assertTrue(report['no_model'])
        self.assertIsNone(report['model_source'])
        self.assertIs(report['engine_started'], False)
        self.assertIs(report['missing_local'], True)
        self.assertIs(report['missing_with_api'], False, 'API mode is unaffected')
        self.assertEqual(report['notice'], models.no_model_notice())
        self.assertEqual(report['whisper_server_children'], [])
        self.assertEqual(report['status'], 0)

    def test_the_no_model_case_still_checks_the_bundle_and_the_resources(self):
        _status, report, _backend = self.run_selftest()
        self.assertTrue(report['pydantic_core'])
        self.assertIn('frozen', report)
        self.assertGreater(report['resources']['ram_bytes'], 0)
        self.assertIsNone(report['resources']['server_counted'], 'no server to count')
        self.assertEqual(report['resource_problems'], [])

    def test_a_server_child_that_should_not_be_there_fails_it(self):
        with mock.patch.object(selftest, 'server_children', return_value=['whisper-server.exe']):
            status, report, _backend = self.run_selftest()
        self.assertEqual(status, 2)
        self.assertIn('whisper-server', report['error'])

    def test_an_engine_that_started_anyway_fails_it(self):
        with mock.patch.object(transcription, 'create_local_model', return_value=mock.Mock()):
            status, report, _backend = self.run_selftest()
        self.assertEqual(status, 2)
        self.assertIn('engine', report['error'])

    def test_api_mode_without_a_model_is_not_the_no_model_case(self):
        whispercpp_config(self, use_api=True)
        self.assertEqual(selftest.model_state(ConfigManager.get_config_section('model_options')),
                         (None, None, False))

    def test_the_report_names_the_rule_that_found_a_model(self):
        path = self.env.put_model()
        source, name, missing = selftest.model_state(ConfigManager.get_config_section('model_options'))
        self.assertEqual((source, name, missing), ('models_dir', os.path.basename(path), False))


class StatusPage(unittest.TestCase):
    """「尚未下載模型」 and the way to the model list (0.2.1 #65: the page has no download
    button of its own any more; the notice opens the Model tab's 「可用的模型」)."""

    def build(self, **facts):
        from whisperwriter.ui import status_page as sp
        patched_config(self)
        page = sp.StatusPage()
        self.addCleanup(page.deleteLater)
        base = {'activation_key': 'ctrl_right', 'mode': '本機', 'model': None, 'device': None,
                'last_transcription_s': None, 'reloading': False, 'model_missing': True}
        page.set_facts_provider(lambda: dict(base, **facts))
        page.refresh_facts()
        return page

    def test_it_says_there_is_no_model_and_where_to_download_one(self):
        page = self.build()
        self.assertFalse(page.no_model_message.isHidden())
        self.assertEqual(page.no_model_message.text(), '尚未下載模型，請到設定 → 模型下載')
        self.assertEqual(page.no_model_button.text(), '前往模型下載')
        self.assertEqual(page.table.cell(2, 1), '尚未下載模型', 'the model row says so too')

    def test_the_button_asks_for_the_model_settings(self):
        page = self.build()
        asked = []
        page.openSettingsRequested.connect(lambda: asked.append(1))
        page.no_model_button.click()
        self.assertEqual(asked, [1])

    def test_with_a_model_the_message_goes_and_the_name_shows(self):
        page = self.build(model='ggml-breeze-turbo-r32-q8_0.bin', model_missing=False)
        self.assertTrue(page.no_model_message.isHidden())
        # the cell holds the name as it is (fomantic-qt breaks a long one itself, #205)
        self.assertEqual(page.table.cell(2, 1),
                         'ggml-breeze-turbo-r32-q8_0.bin')

    def test_the_page_has_no_download_button(self):
        page = self.build()
        self.assertFalse(hasattr(page, 'download_button'))
        self.assertFalse(hasattr(page, 'downloadModelRequested'))
        self.assertFalse(any(b.text() == '下載模型' for b in page.findChildren(Button)))

    def test_the_window_opens_the_model_list(self):
        from whisperwriter.ui import app_window as aw
        patched_config(self)
        window = aw.AppWindow()
        self.addCleanup(window.deleteLater)
        self.assertFalse(hasattr(window, 'downloadModelRequested'))
        with mock.patch.object(window, 'bring_to_front'):
            window.status_page.no_model_button.click()
        self.assertIs(window.tabs.currentWidget(), window.tab_pages['model_options'])


if __name__ == '__main__':
    unittest.main()
