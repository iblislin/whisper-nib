# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#235: the live preview's switch is always there and on by default; while it cannot run, the message
under it says why and has the one button that helps (ui/preview_needs.py, whispercpp_preview.need).

- need(): the reason and the fix for every configuration, for both previews;
- the message: text and button per reason, the download in it, and that it goes when it is fixed;
- nothing is asked of GitHub, and nothing downloaded, without a click;
- a computer where the preview cannot run records and transcribes exactly as with the switch off.

The GitHub side is a stand-in on 127.0.0.1 and the server is tests/fake_whisper_server.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_preview_needs
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import json
import shutil
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import test_model_list as tml  # noqa: E402
import test_models  # noqa: E402
import test_whispercpp_backend as twb  # noqa: E402
import test_whispercpp_preview as twp  # noqa: E402
from test_whispercpp_preview import (  # noqa: E402
    ADAPTER, F16, OLD_ADAPTER, Q6, Q8, R4_Q8, R6_ADAPTER, R6_Q8, VULKAN)
from wait_support import assert_within  # noqa: E402
from whisperwriter import (  # noqa: E402
    main, models, result_thread, streaming_partials, transcription, updater, whisper_stream)
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter import whispercpp_preview as wp  # noqa: E402
from whisperwriter.ui import preview_needs  # noqa: E402

R71_TAG = models.ADAPTER_ASSETS[0].tag
PATH = 'model_options.whispercpp.model_path'
SWITCH = 'misc.whisper_stream_preview'


def download(key):
    return wp.Fix(wp.FIX_DOWNLOAD, key)


def without_pytorch(case, available=False):
    patch = mock.patch.object(whisper_stream, 'available', return_value=available)
    patch.start()
    case.addCleanup(patch.stop)


class TheNeed(twp.Files):
    """need(): one function says what is missing and what a click could do about it."""

    def setUp(self):
        super().setUp()
        without_pytorch(self)
        self.cm = self.configure(Q8)
        self.options = self.cm.config['model_options']

    def need(self, engine=None, **kw):
        got = wp.need(self.options, True, engine=engine, **kw)
        return got.state.reason, got.fix

    def select(self, name):
        self.options['whispercpp']['model_path'] = self.path(name)

    def test_each_missing_file_is_a_download_until_nothing_is_missing(self):
        self.assertEqual(self.need(), (wp.NO_MODEL, download('r7.1-q8_0')))
        self.put(F16)
        self.select(F16)
        self.assertEqual(self.need(), (wp.MODEL_FILE_MISSING, download('r7.1-q8_0')))
        self.put(Q8)
        self.assertEqual(self.need(), (wp.ADAPTER_MISSING, download('r7.1-preview')))
        self.put(R6_ADAPTER)            # an adapter belongs to exactly one model
        self.assertEqual(self.need(), (wp.ADAPTER_MISSING, download('r7.1-preview')))
        self.put(ADAPTER)
        self.assertEqual(self.need(), (wp.NOT_LOADED, None))
        self.assertEqual(wp.need_text(wp.need(self.options, True)), '')

    def test_a_fresh_install_of_a_full_package_is_missing_nothing(self):
        # #208: the shipped default model path, and only what each full package brings
        from whisperwriter import app_paths
        program = os.path.join(self.tmp.name, 'program')
        packaged = os.path.join(program, 'models')
        os.makedirs(packaged)
        patch = mock.patch.object(app_paths, 'install_dir', lambda *a, **k: program)
        patch.start()
        self.addCleanup(patch.stop)
        self.options['whispercpp']['model_path'] = models.BUNDLED_RELATIVE
        self.assertEqual(self.need()[0], wp.NO_MODEL)                   # control: nothing there
        for name, data in ((models.BUNDLED_FILE, b'model'), (ADAPTER, b'GGUF'),
                           ('variant.txt', b'portable\n')):
            with open(os.path.join(packaged, name), 'wb') as f:
                f.write(data)
        for package in ('portable zip', 'MSI'):
            if package == 'MSI':                    # it puts both into the models folder
                shutil.rmtree(packaged)
                self.put(Q8, ADAPTER)
            with self.subTest(package=package):
                self.assertEqual(self.need(), (wp.NOT_LOADED, None))
                self.assertEqual(wp.need_text(wp.need(self.options, True)), '')

    def test_the_model_in_use_decides_which_adapter(self):
        self.put(R6_Q8)
        self.select(R6_Q8)
        self.assertEqual(self.need(), (wp.ADAPTER_MISSING, download('r6-preview')))

    def test_a_model_without_a_preview_offers_the_newest_that_has_one(self):
        self.put(R4_Q8)
        for selected in (R4_Q8, 'ggml-mine.bin'):
            if selected != R4_Q8:
                self.put(selected)
            self.select(selected)
            self.assertEqual(self.need(), (wp.NO_ADAPTER_FOR_MODEL, download('r7.1-q8_0')))
        self.put(Q8)
        self.assertEqual(self.need(), (wp.NO_ADAPTER_FOR_MODEL,
                                       wp.Fix(wp.FIX_USE, 'r7.1-q8_0', self.path(Q8))))

    def test_what_no_click_can_change_has_no_fix(self):
        self.put(Q8, ADAPTER)
        self.options['common']['language'] = 'en'
        self.assertEqual(self.need(), (wp.OTHER_LANGUAGE, None))
        self.options['common']['language'] = 'zh'
        self.options['whispercpp']['device'] = 'cpu'
        self.assertEqual(self.need(), (wp.NO_GPU, None))
        self.options['local']['backend'] = 'ctranslate2'
        self.assertEqual(self.need(), (wp.OTHER_BACKEND, None))
        self.options['use_api'] = True
        self.assertEqual(self.need(), (wp.API_MODE, None))

    def test_the_status_window_comes_first_and_off_says_nothing(self):
        self.assertEqual(self.need(label_on=False), (wp.LABEL_OFF, wp.Fix(wp.FIX_LABEL)))
        for label in (True, False):
            off = wp.need(self.options, False, label)
            self.assertEqual((off.state.reason, off.fix, wp.need_text(off)), (wp.OFF, None, ''))

    def test_a_stock_server_and_an_unused_gpu_are_said_instead_of_a_useless_download(self):
        self.put(Q8)
        engine = self.start()           # no `stream` control: a stock server
        self.options = self.cm.config['model_options']
        self.assertEqual(self.need(engine), (wp.SERVER_UNSUPPORTED, None))
        engine.close()
        engine = self.start(stream={}, no_gpu=True)
        self.options = self.cm.config['model_options']
        self.assertEqual(self.need(engine), (wp.NO_GPU, None))
        # the processor chosen by the user is no news about the card: the form says cpu itself
        self.options['whispercpp']['device'] = 'cpu'
        self.assertEqual(self.need(engine), (wp.NO_GPU, None))

    def test_a_server_that_tried_answers_for_its_own_model_only(self):
        self.put(Q8, ADAPTER, R6_Q8)
        engine = self.start(stream={'*': {'fail': [-4, 'stream']}}, device_lines=VULKAN,
                            using='Vulkan0')
        self.options = self.cm.config['model_options']
        self.assertEqual(self.need(engine), (wp.OUT_OF_MEMORY, None))
        self.assertIn('GPU', wp.need_text(wp.need(self.options, True, engine=engine)))
        self.select(R6_Q8)              # edited in the window, not applied
        self.assertEqual(self.need(engine), (wp.ADAPTER_MISSING, download('r6-preview')))

    def test_a_refused_file_is_offered_again(self):
        self.put(Q8, ADAPTER)
        engine = self.start(stream={Q8: {'fail': [-7, 'adapter']}}, device_lines=VULKAN,
                            using='Vulkan0')
        self.options = self.cm.config['model_options']
        self.assertEqual(self.need(engine), (wp.ADAPTER_REFUSED, download('r7.1-preview')))

    def test_a_preview_that_runs_needs_nothing(self):
        self.put(Q8, ADAPTER)
        engine = self.start(stream={}, device_lines=VULKAN, using='Vulkan0')
        got = wp.need(self.cm.config['model_options'], True, engine=engine)
        self.assertTrue(got.state.ready)
        self.assertEqual(wp.need_text(got), '')

    def test_every_reason_reads_as_whole_sentences_in_chinese(self):
        for reason in {*wp.REASONS, *wp.NEEDS}:
            text = wp.need_text(wp.Need(
                wp.State(False, reason, step='stream', code=-5, file='x.gguf'),
                download('r7.1-q8_0'), 'r7.1'))
            # without a model there is no dictation, so nothing says that there is
            self.assertEqual(text.endswith('照常運作。'), reason != wp.NO_MODEL, text)
            for bad in ('{', 'None', 'live', 'preview'):
                self.assertNotIn(bad, text)


class PyTorchKeepsWorking(twp.Files):
    """The setup of a user of the PyTorch preview (#71): the CTranslate2 engine, the setting on in a
    file of schema version 5. Nothing about it changes."""

    def setUp(self):
        super().setUp()
        without_pytorch(self, available=True)
        self.cm = self.configure(Q8)
        self.cm.config['model_options']['local']['backend'] = 'ctranslate2'

    def test_the_file_loads_as_it_was(self):
        from whisperwriter import config_upgrade
        config = {'schema_version': 5, 'misc': {'whisper_stream_preview': True},
                  'model_options': {'local': {'backend': 'ctranslate2'}}}
        config_upgrade.upgrade(config)
        self.assertEqual(config, {'misc': {'whisper_stream_preview': True},
                                  'model_options': {'local': {'backend': 'ctranslate2'}}})

    def test_nothing_is_missing_and_the_status_page_is_silent(self):
        options = self.cm.config['model_options']
        got = wp.need(options, True, engine=SimpleNamespace(device_name='cuda'))
        self.assertTrue(got.state.ready)
        self.assertEqual(wp.need_text(got), '')
        self.assertEqual(main._preview_problem(options, None), '')

    def test_it_is_loaded_once_and_makes_the_takes_preview(self):
        engine = SimpleNamespace(device_name='cuda')        # a faster-whisper model: no opts
        with mock.patch.object(whisper_stream, 'preload') as preload:
            main._preload_whisper_stream(engine)
        preload.assert_called_once_with()
        recorder = SimpleNamespace(local_model=engine, previewSignal=mock.Mock(),
                                   partialSignal=mock.Mock())
        with mock.patch.object(whisper_stream, 'start_for_take', return_value='PYTORCH') as start:
            self.assertEqual(result_thread.start_preview(recorder), 'PYTORCH')
        start.assert_called_once()

    def test_a_downloaded_adapter_does_not_restart_the_ctranslate2_engine(self):
        host = SimpleNamespace(local_model=object(), reload_backend=mock.Mock())
        self.put(Q8, ADAPTER)
        with mock.patch.object(main, '_refresh_transcripts_engine'):
            main.WhisperWriterApp.on_model_installed(host, self.path(ADAPTER))
        host.reload_backend.assert_not_called()


class DictationAsBefore(twp.Files):
    """The preview is on by default, so it is on where it cannot run: that must cost nothing."""

    def setUp(self):
        super().setUp()
        without_pytorch(self)

    def run_once(self, name, preview, files, selected=Q8, **control):
        """(server starts without the paths that differ per run, the take's preview, its text)."""
        self.record = os.path.join(self.tmp.name, f'{name}-{preview}.jsonl')
        self.put(*files)
        engine = self.start(selected, preview=preview, **control)
        recorder = SimpleNamespace(local_model=engine, previewSignal=mock.Mock(),
                                   partialSignal=mock.Mock())
        with mock.patch.object(streaming_partials, 'available', return_value=False):
            shown = result_thread.start_preview(recorder)
        text = transcription.transcribe_local(twb.SILENCE, engine)
        starts = [[a for i, a in enumerate(argv) if argv[i - 1] != '--port']
                  for argv in self.argvs()]
        asked = [{k: v for k, v in r['fields'].items()} for r in self.requests()]
        engine.close()
        return starts, shown, text, asked

    def test_without_the_files_a_gpu_or_our_server_it_is_the_same_as_off(self):
        gpu = dict(using='Vulkan0', device_lines=VULKAN)
        cases = {'no adapter, our server': ((Q8,), dict(stream={}, **gpu)),
                 'no adapter, stock server': ((Q8,), gpu),
                 'no adapter, no GPU': ((Q8,), dict(stream={}, no_gpu=True)),
                 'no q8_0 file': ((F16,), dict(stream={}, **gpu)),
                 'f16 selected, no adapter': ((F16, Q8), dict(stream={}, **gpu)),
                 'an older model': ((R4_Q8,), dict(stream={}, **gpu))}
        for name, (files, control) in cases.items():
            with self.subTest(name):
                selected = files[0]
                off = self.run_once(name, False, files, selected, **control)
                on = self.run_once(name, True, files, selected, **control)
                self.assertEqual(on, off)
                self.assertEqual(len(on[0]), 1, 'one server start')
                self.assertIsNone(on[1])
                self.assertIn('第一段', on[2])
                for file in files:
                    os.remove(self.path(file))

    def test_a_stock_server_with_the_adapter_still_transcribes(self):
        self.put(Q8, ADAPTER)
        engine = self.start(using='Vulkan0', device_lines=VULKAN)
        self.assertFalse(engine.preview.ready)
        self.assertDictates(engine)

    def test_an_api_user_gets_no_preview_and_no_engine(self):
        cm = self.configure(Q8)
        cm.config['model_options']['use_api'] = True
        recorder = SimpleNamespace(local_model=None, previewSignal=mock.Mock(),
                                   partialSignal=mock.Mock())
        with mock.patch.object(streaming_partials, 'available', return_value=False):
            self.assertIsNone(result_thread.start_preview(recorder))


class ADownloadBringsThePreview(twp.Files):
    """The file that was missing arrives: the engine starts again by itself, without a restart of
    the program, and the next take has a preview."""
    on_model_installed = main.WhisperWriterApp.on_model_installed

    def setUp(self):
        super().setUp()
        without_pytorch(self)
        for patch in (mock.patch.object(main, '_refresh_transcripts_engine'),
                      mock.patch.object(main, '_warm_opencc_in_background'),
                      mock.patch.object(wcpp.app_paths, 'log_dir', return_value=self.log_dir)):
            patch.start()
            self.addCleanup(patch.stop)

    def host(self, *files, selected=Q8, **kw):
        self.put(*files)
        return twp.Host(self, self.start(selected, stream={}, using='Vulkan0',
                                         device_lines=VULKAN, **kw))

    def arrives(self, host, name):
        self.put(name)
        main.WhisperWriterApp.on_model_installed(host, self.path(name))

    def test_the_adapter_restarts_the_engine_and_the_preview_is_ready(self):
        host = self.host(Q8)
        self.assertIsNone(host.local_model.preview)
        self.arrives(host, ADAPTER)
        self.assertEqual(self.started(), [(Q8, None), (Q8, ADAPTER)])
        self.assertTrue(host.local_model.preview.ready)

    def test_the_q8_0_file_does_too_when_f16_is_selected(self):
        host = self.host(F16, ADAPTER, selected=F16)
        self.arrives(host, Q8)
        self.assertEqual(self.started(), [(F16, None), (Q8, ADAPTER)])

    def test_a_file_that_changes_nothing_restarts_nothing(self):
        host = self.host(Q8)
        self.arrives(host, R6_ADAPTER)          # for another model
        self.arrives(host, R6_Q8)
        self.arrives(host, F16)
        self.cm.config['misc']['whisper_stream_preview'] = False
        self.arrives(host, ADAPTER)
        self.assertEqual(self.started(), [(Q8, None)])

    def test_the_new_adapter_moves_a_q6_k_from_q8_0_to_itself(self):
        # #308: with the old adapter q8_0 stands in; the download of the new one ends that
        host = self.host(Q6, Q8, OLD_ADAPTER, selected=Q6, precision='q8_0')
        self.arrives(host, ADAPTER)
        self.assertEqual(self.started(), [(Q8, OLD_ADAPTER), (Q6, ADAPTER)])
        self.assertEqual(host.local_model.preview, wp.State(True, precision='q6_k'))

    def test_a_damaged_file_that_is_replaced_is_tried_again(self):
        host = self.host(Q8, ADAPTER)
        host.local_model.preview = wp.State(False, wp.ADAPTER_REFUSED)
        self.arrives(host, ADAPTER)
        self.assertEqual(self.started(), [(Q8, ADAPTER)] * 2)


class AdapterRelease(test_models.FakeModelsRelease):
    """The stand-in GitHub, which also has the r7.1 adapter's release (its blob is `self.model`)."""

    def __init__(self):
        super().__init__(model_bytes=b'A' * 5000)
        self.sums += f'{hashlib.sha256(self.model).hexdigest()}  {ADAPTER}\n'.encode()
        self.release['assets'][3]['size'] = len(self.sums)

    def route(self, h):
        if h.path.endswith(f'/tags/{R71_TAG}'):
            self._send_tagged(h, json.dumps({'tag_name': R71_TAG, 'assets': [
                {'id': 1, 'name': ADAPTER, 'size': len(self.model), 'state': 'uploaded'},
                self.release['assets'][3]]}).encode())
        else:
            super().route(h)


class MessageCase(tml.ControllerCase):
    """The settings window on the page of the switch, with the real controller."""

    def setUp(self):
        with mock.patch.object(tml, 'FakeModelsRelease', AdapterRelease):
            super().setUp()
        without_pytorch(self)
        self.engine = None

    def open(self, *files, selected=Q8, controller=True):
        for name in files:
            self.put(name, b'x' * 10)
        path = os.path.join(self.dir, selected) if selected else None
        self.window = tml.whispercpp_window(self, path)
        self.window.set_engine_provider(lambda: self.engine)
        if controller:
            self.window.set_model_controller(self.ctl)
        self.switch = self.window.settings[SWITCH]
        self.panel = self.switch.panel
        # its page first: the Model page, which the window opens with, does ask GitHub for its list
        self.window.tabs.setCurrentIndex(
            self.window.tabs.indexOf(self.window.tab_pages['recording_options']))
        self.window.show()
        self.addCleanup(self.window.hide)
        self.settle()
        return self.panel

    def settle(self):
        """Until the last question was answered (the switch is in view, so one was asked)."""
        assert_within(self, lambda: self.panel.needed is not None and not self.panel._reading,
                      'the answer')

    def says(self, *words):
        self.settle()
        assert_within(self, self.panel.isVisible, 'the message')
        for word in words:
            self.assertIn(word, self.panel._text)

    def gone(self):
        assert_within(self, lambda: not self.panel.isVisible() and not self.panel.wanted(),
                      'the message going')

    def button(self):
        """The text of the button in the message, or None."""
        return self.panel.button.text() if self.panel.button.isVisible() else None


class TheMessage(MessageCase):
    def test_the_switch_is_on_enabled_and_the_message_is_right_under_it(self):
        panel = self.open(Q8)
        self.assertTrue(self.switch.peek())
        self.assertTrue(self.switch.field.isVisible() and self.switch.field.control.isEnabled())
        layout = panel.parentWidget().layout()
        self.assertEqual(layout.indexOf(panel), layout.indexOf(self.switch.field) + 1)
        self.assertEqual(panel.message.variant(), 'warning')

    def test_a_missing_adapter_offers_its_download_with_its_size(self):
        self.open(Q8)
        self.says('r7.1', '照常運作')
        self.assertEqual(self.button(), '下載預覽檔（47.2 MB）')

    def test_with_the_model_and_the_adapter_a_package_brought_there_is_no_message(self):
        # #208, what a fresh install of the full MSI leaves in the models folder; no path chosen
        self.open(Q8, ADAPTER, selected=None)
        self.gone()

    def test_showing_the_page_asks_github_nothing(self):
        self.open(Q8)
        tabs, pages = self.window.tabs, self.window.tab_pages
        for page in ('post_processing', 'recording_options'):
            tabs.setCurrentIndex(tabs.indexOf(pages[page]))
        self.settle()
        self.assertEqual(self.gh.seen, [])
        self.assertEqual(self.files(), [Q8])
        self.panel.button.click()       # control: a click does ask
        assert_within(self, lambda: self.gh.seen, 'a request after the click')

    def test_the_disk_is_read_on_a_worker_only(self):
        threads = []
        real = wp.need
        with mock.patch.object(wp, 'need', side_effect=lambda *a, **k: (
                threads.append(threading.current_thread()), real(*a, **k))[1]):
            self.open(Q8)
            self.window.settings['model_options.whispercpp.stream_precision'].set_value('f16')
            self.settle()
            assert_within(self, lambda: len(threads) >= 2, 'a second look')
        self.assertNotIn(threading.main_thread(), threads)

    def test_a_download_shows_its_progress_and_the_message_goes_when_it_is_done(self):
        self.gh.model = b'A' * (3 * updater.CHUNK)
        self.gh.sums = f'{hashlib.sha256(self.gh.model).hexdigest()}  {ADAPTER}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)
        self.gh.hold = threading.Event()
        self.addCleanup(self.gh.hold.set)
        self.open(Q8)
        self.panel.button.click()
        row = self.panel.download
        assert_within(self, lambda: row.isVisible() and row.state == 'running', 'the progress')
        self.assertIsNone(self.button())
        self.assertIn('/ 196.6 kB', row.text())
        self.gh.hold.set()
        self.gone()
        self.assertEqual(self.installed, [os.path.join(self.dir, ADAPTER)])
        self.assertEqual(self.files(), sorted([Q8, ADAPTER]))

    def test_progress_moves_the_bar_and_asks_nothing(self):
        self.open(Q8)
        self.ctl.download_key = 'r7.1-preview'
        self.ctl._progress['r7.1-preview'] = (0, 1000)
        self.ctl.stateChanged.emit()
        self.settle()
        with mock.patch.object(self.panel, 'read') as read, \
                mock.patch.object(self.panel, '_show') as show:
            for done in range(100, 1000, 100):
                self.ctl.on_download_progress('r7.1-preview', done, 1000)
        read.assert_not_called()
        show.assert_not_called()
        self.assertEqual(self.panel.download.percent, 90)
        self.ctl.on_download_retrying('r7.1-preview')           # #274: the connection broke
        self.assertEqual((self.panel.download.state, self.panel.download.text()),
                         ('waiting', '連線中…'))
        self.ctl.on_download_progress('r7.1-preview', 950, 1000)
        self.assertEqual((self.panel.download.state, self.panel.download.percent),
                         ('running', 95))
        before = self.panel.message.text()
        self.ctl.on_download_fell_back('r7.1-preview')          # #274: from zero, and why
        self.ctl.on_download_progress('r7.1-preview', 10, 2000)
        self.assertEqual(self.panel.message.text(), before + ' 壓縮檔無法使用，改為下載原檔。')
        self.ctl._fell_back.setInterval(0)
        assert_within(self, lambda: self.panel.message.text() == before, 'the sentence to go')
        self.ctl.download_key = None

    def test_cancel_brings_the_button_back(self):
        self.gh.hold, self.gh.hold_after = threading.Event(), 100
        self.addCleanup(self.gh.hold.set)
        self.open(Q8)
        self.panel.button.click()
        row = self.panel.download
        assert_within(self, lambda: self.ctl.cancel_event is not None, 'the download')
        row.cancel_button.click()
        self.gh.hold.set()
        assert_within(self, lambda: self.button() is not None, 'the button')
        self.assertFalse(row.isVisible())
        self.assertEqual(self.files(), [Q8])

    def test_a_damaged_download_says_so_and_can_be_tried_again(self):
        good, self.gh.sums = self.gh.sums, f'{"0" * 64}  {ADAPTER}\n'.encode()
        self.open(Q8)
        self.panel.button.click()
        row = self.panel.download
        assert_within(self, lambda: row.isVisible() and row.state == 'failed', 'the failure')
        self.assertEqual(self.files(), [Q8], 'nothing unverified is kept')
        self.gh.sums = good
        self.ctl.release_cache = models.ResponseCache()
        row.retry_button.click()
        self.gone()
        self.assertIn(ADAPTER, self.files())

    def test_no_network_is_said_in_the_message(self):
        self.gh.tag_status = 500
        self.open(Q8)
        self.panel.button.click()
        assert_within(self, lambda: self.panel.download.state == 'failed', 'the failure')
        self.assertIn('500', self.panel.download.text())

    def test_behind_another_download_the_file_waits_in_the_queue_and_can_leave_it(self):
        self.open(Q8)
        self.assertTrue(self.ctl.queue.add('another list', 'x', lambda: None))   # it runs
        self.assertTrue(self.panel.button.isEnabled())
        self.panel.button.click()
        self.assertTrue(self.ctl.queued(self.panel._key()))
        self.assertEqual(self.panel.button.text(), '取消排隊中的下載')
        self.assertIn('排隊中', self.panel.button.toolTip())
        self.panel.button.click()
        self.assertFalse(self.ctl.queued(self.panel._key()))
        self.assertIn('下載', self.panel.button.text())

    def test_a_build_that_cannot_download_says_where_the_file_goes(self):
        self.ctl = self.controller(lambda: (None, 'update token absent'))
        self.open(Q8)
        self.says(self.dir)
        self.assertIsNone(self.button())

    def test_a_model_without_a_preview_is_switched_in_the_form(self):
        self.open(R4_Q8, Q8, ADAPTER, selected=R4_Q8)
        self.says('r7.1')
        self.assertEqual(self.button(), '改用 r7.1 q8_0')
        self.panel.button.click()
        self.assertEqual(self.window.settings[PATH].peek(), os.path.join(self.dir, Q8))
        self.gone()
        self.assertIn(self.window.settings[PATH], self.window.unapplied_settings())

    def test_a_missing_model_is_downloaded_first(self):
        self.open(R4_Q8, selected=R4_Q8)
        self.assertEqual(self.button(), '下載 r7.1 q8_0')

    def test_the_status_window_is_switched_on(self):
        self.open(Q8, ADAPTER)
        self.gone()
        self.window.settings['misc.status_indicator'].set_value(False)
        self.says('顯示狀態視窗')
        self.assertTrue(self.switch.field.control.isEnabled())
        self.assertEqual(self.button(), '開啟狀態視窗')
        self.panel.button.click()
        self.gone()
        self.assertTrue(self.window.settings['misc.status_indicator'].peek())

    def test_an_api_and_another_engine_get_words_only(self):
        self.open(Q8)
        self.window.settings['model_options.use_api'].set_value(True)
        assert_within(self, lambda: '伺服器' in self.panel._text, 'the reason of the API')
        self.assertIsNone(self.button())
        self.window.settings['model_options.use_api'].set_value(False)
        self.window.settings['model_options.local.backend'].set_value('ctranslate2')
        assert_within(self, lambda: 'whispercpp' in self.panel._text, 'the reason of the engine')
        self.assertIsNone(self.button())

    def test_a_stock_server_is_said_when_the_engine_arrives(self):
        self.open(Q8)
        self.assertIsNotNone(self.button())
        self.engine = SimpleNamespace(opts={'model_path': 'x', 'use_gpu': True}, preview=None,
                                      vendor='amd', serves_preview=False)
        self.window.engine_changed()
        assert_within(self, lambda: 'build-whispercpp-fork.sh' in self.panel._text, 'the reason')
        self.assertIsNone(self.button())

    def test_off_has_no_message_and_takes_no_place(self):
        self.open(Q8)
        self.assertTrue(self.panel.isVisible())
        self.switch.set_value(False)
        self.gone()
        self.window.refresh_tabs()          # what every condition change does
        self.assertTrue(self.panel.isHidden())
        self.switch.set_value(True)
        self.says('r7.1')

    def test_a_revisit_builds_nothing(self):
        from PySide6.QtWidgets import QWidget
        self.open(Q8)
        before = len(self.window.findChildren(QWidget))
        for index in (0, self.window.tabs.indexOf(self.window.tab_pages['recording_options'])):
            self.window.tabs.setCurrentIndex(index)
        self.settle()
        self.assertEqual(len(self.window.findChildren(QWidget)), before)

    def test_no_button_text_has_an_ellipsis(self):
        texts = [preview_needs.tr(getattr(preview_needs, name)) for name in (
            'DOWNLOAD_PREVIEW', 'DOWNLOAD_AGAIN', 'DOWNLOAD_MODEL', 'DOWNLOAD_MODEL_SIZE',
            'USE_MODEL', 'SHOW_LABEL')]
        self.assertTrue(all('…' not in t and '...' not in t for t in texts), texts)


class TheListsRow(MessageCase):
    """The same file in the model list, after the models of its round."""

    def list_of(self, *files):
        self.open(*files)
        return self.window.settings[PATH].panel

    def test_it_downloads_as_a_model_does_and_then_has_nothing_to_choose(self):
        panel = self.list_of(Q8)
        self.assertEqual(panel.row_state('r7.1-preview'), 'absent')
        self.assertFalse(panel.button('r7.1-preview').isHidden())
        self.assertIn(ADAPTER, panel.cell_tooltip('r7.1-preview', 0))
        panel.act('r7.1-preview')
        assert_within(self, lambda: panel.row_state('r7.1-preview') == 'downloaded', 'the file')
        self.assertTrue(panel.button('r7.1-preview').isHidden())
        panel.act('r7.1-preview')       # no 「使用」: the model path stays
        self.assertEqual(self.window.settings[PATH].peek(), os.path.join(self.dir, Q8))
        self.assertEqual(self.ctl.check('r7.1-preview').state, 'verified')

    def test_the_one_the_portable_package_brought_is_already_there(self):
        # #208: the full portable zip keeps it in <install>\models, not in the models folder
        from whisperwriter import app_paths
        program = tempfile.TemporaryDirectory()
        self.addCleanup(program.cleanup)
        os.makedirs(os.path.join(program.name, 'models'))
        with open(os.path.join(program.name, 'models', ADAPTER), 'wb') as f:
            f.write(self.gh.model)          # the release's bytes
        with mock.patch.object(app_paths, 'install_dir', lambda *a, **k: program.name):
            panel = self.list_of(Q8)
            assert_within(self, lambda: panel.row_state('r7.1-preview') == 'downloaded', 'the file')
            self.ctl.ensure_listing()
            # until it is hashed, check() is a word ('verifying'), not a LocalCheck
            assert_within(self, lambda: getattr(self.ctl.check('r7.1-preview'), 'state', None) == 'verified',
                          'its checksum')
            self.assertEqual(panel.row_state('r7.1-preview'), 'downloaded')
        self.assertNotIn(ADAPTER, self.files())

    def test_a_file_that_is_not_the_releases_is_a_mismatch_there_too(self):
        panel = self.list_of(Q8, ADAPTER)       # ten bytes, not the release's
        self.ctl.ensure_listing()
        assert_within(self, lambda: panel.row_state('r7.1-preview') == 'mismatch', 'the verdict')
        self.assertFalse(panel.button('r7.1-preview').isHidden())

    def test_it_is_not_counted_as_a_model(self):
        panel = self.list_of(Q8, R6_Q8, R6_ADAPTER)
        self.assertIn('r6-preview', panel.fold_keys)
        self.assertEqual(panel.summary_text(), '6 個模型，1 個已下載')


class TheListsRowWithAnOlderFile(MessageCase):
    """#308: r7.1's preview row when only the adapter from before q6_k is here."""

    def setUp(self):
        super().setUp()
        r71, r6 = models.ADAPTER_ASSETS
        # the old file of these tests is the ten bytes that open() writes
        older = r71.older[0]._replace(sha256=hashlib.sha256(b'x' * 10).hexdigest())
        patch = mock.patch.object(models, 'ADAPTER_ASSETS', (r71._replace(older=(older,)), r6))
        patch.start()
        self.addCleanup(patch.stop)

    def list_of(self, selected, *files):
        self.open(*files, selected=selected)
        return self.window.settings[PATH].panel

    def verified(self, panel):
        self.ctl.ensure_listing()
        assert_within(self, lambda: getattr(self.ctl.check('r7.1-preview'), 'state', None) == 'verified',
                      'the verdict')
        panel.refresh()

    def test_who_runs_q8_0_has_nothing_to_download(self):
        panel = self.list_of(Q8, Q8, OLD_ADAPTER)
        self.verified(panel)
        self.assertEqual(panel.row_state('r7.1-preview'), 'downloaded')
        self.assertTrue(panel.button('r7.1-preview').isHidden())

    def test_who_runs_q6_k_is_offered_the_new_file_and_keeps_the_old_one(self):
        panel = self.list_of(Q6, Q6, Q8, OLD_ADAPTER)
        self.verified(panel)
        self.assertEqual((panel.row_state('r7.1-preview'), panel.status_text('r7.1-preview')),
                         ('outdated', '舊版檔案'))
        self.assertIn('q6_k', panel.status_label('r7.1-preview').toolTip())
        self.assertFalse(panel.button('r7.1-preview').isHidden())
        panel.act('r7.1-preview')
        assert_within(self, lambda: panel.row_state('r7.1-preview') == 'downloaded', 'the file')
        self.assertIn(ADAPTER, self.files())
        with open(os.path.join(self.dir, OLD_ADAPTER), 'rb') as f:
            self.assertEqual(f.read(), b'x' * 10, 'the old file is as it was')

    def test_a_damaged_old_file_is_not_written_over(self):
        panel = self.list_of(Q8, Q8, OLD_ADAPTER)
        with open(os.path.join(self.dir, OLD_ADAPTER), 'wb') as f:
            f.write(b'broken')
        self.ctl.ensure_listing()
        assert_within(self, lambda: panel.row_state('r7.1-preview') == 'mismatch', 'the verdict')
        panel.act('r7.1-preview')
        assert_within(self, lambda: panel.row_state('r7.1-preview') == 'downloaded', 'the file')
        self.assertIn(ADAPTER, self.files())
        with open(os.path.join(self.dir, OLD_ADAPTER), 'rb') as f:
            self.assertEqual(f.read(), b'broken')


class TheStatusPage(twp.Files):
    def test_its_sentence_is_found_off_the_gui_thread_and_kept(self):
        without_pytorch(self)
        self.put(Q8)
        self.cm = self.configure(Q8)
        jobs, clock = [], [100.0]
        host = SimpleNamespace(_run_off_gui=lambda work, done: jobs.append((work, done)),
                               _clock=lambda: clock[0], settings_window=mock.Mock())
        options = self.cm.config['model_options']

        def ask():
            return main._preview_sentence(host, options, None)
        with mock.patch.object(models, 'resolve_model', side_effect=AssertionError('disk')):
            self.assertEqual([ask(), ask()], ['', ''])
        self.assertEqual(len(jobs), 1)
        work, done = jobs.pop()
        done(work(), None)
        host.settings_window.refresh_status.assert_called_once_with()
        self.assertIn('模型 r7.1 的一個額外檔案', ask())
        self.assertEqual(jobs, [])
        clock[0] += main.PREVIEW_PROBLEM_KEEP_S + 1
        self.assertIn('模型 r7.1 的一個額外檔案', ask(), 'the last answer meanwhile')
        self.assertEqual(len(jobs), 1)
        options['use_api'] = True       # a change is asked about at once
        ask()
        self.assertEqual(len(jobs), 2)

    def test_it_names_a_preview_that_was_tried_and_failed(self):
        # an error, which nobody would look for under the switch
        without_pytorch(self)
        self.put(Q8, ADAPTER)
        self.cm = self.configure(Q8)
        self.assertGreater(len(wp.TRIED_AND_FAILED), 5)
        for reason in sorted(wp.TRIED_AND_FAILED):
            with self.subTest(reason):
                engine = SimpleNamespace(
                    opts={'model_path': self.path(Q8), 'selected_model': self.path(Q8),
                          'stream_adapter': self.path(ADAPTER), 'use_gpu': True},
                    preview=wp.State(False, reason, step='stream', code=-5), vendor='amd',
                    serves_preview=None)
                self.assertTrue(main._preview_problem(self.cm.config['model_options'], engine))

    def test_it_names_no_lasting_state_that_a_click_cannot_change(self):
        # the preview is on for everybody, so a computer without a GPU is not told about it on this
        # page for ever
        without_pytorch(self)
        self.cm = self.configure(Q8)
        options, misc = self.cm.config['model_options'], self.cm.config['misc']

        def says(engine=None):
            return main._preview_problem(options, engine)
        self.assertEqual(says(), '', 'no model: the page has a notice of its own')
        self.put(Q8, R4_Q8)
        self.assertIn('r7.1', says())                               # the adapter
        misc['status_indicator'] = False
        self.assertIn('顯示狀態視窗', says())
        misc['whisper_stream_preview'] = False
        self.assertEqual(says(), '')
        misc.update(status_indicator=True, whisper_stream_preview=True)
        options['whispercpp']['model_path'] = self.path(R4_Q8)
        self.assertIn('支援的是 r7.1', says())                       # another model
        options['whispercpp']['model_path'] = self.path(Q8)

        def engine(**kw):
            return SimpleNamespace(**{'opts': {'model_path': self.path(Q8), 'use_gpu': True},
                                      'preview': None, 'vendor': 'amd', 'serves_preview': True, **kw})
        self.assertIn('r7.1', says(engine()))                       # control for the next two
        self.assertEqual(says(engine(vendor='cpu')), '')
        self.assertEqual(says(engine(serves_preview=False)), '')
        for path, value in (('common', {'language': 'en'}), ('whispercpp', {'device': 'cpu'}),
                            ('local', {'backend': 'ctranslate2'})):
            with self.subTest(path), mock.patch.dict(options[path], value):
                self.assertEqual(says(), '')
        with mock.patch.dict(options, {'use_api': True}):
            self.assertEqual(says(), '')

    def test_it_still_says_that_q8_0_runs_instead_of_f16(self):
        without_pytorch(self)
        self.put(Q8, F16, ADAPTER)
        engine = self.start(precision='f16', stream={F16: {'fail': [-4, 'buffers']}},
                            using='Vulkan0', device_lines=VULKAN)
        self.assertIn('q8_0', main._preview_problem(self.cm.config['model_options'], engine))


if __name__ == '__main__':
    unittest.main()
