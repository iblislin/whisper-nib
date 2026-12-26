# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app starts whisper-server with the live preview's adapter (#208, src/whisperwriter/
whispercpp_preview.py, whispercpp_backend._start, transcription.whispercpp_options).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispercpp_preview

tests/fake_whisper_server.py is the server, a stock one or our fork's; no whisper.cpp, model or GPU.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import socket
import threading
import unittest
from unittest import mock

from wait_support import assert_within, sleep_pump  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import test_whispercpp_backend as twb  # noqa: E402
from test_whispercpp_tokens import small_vocabulary_tokens, write_ggml  # noqa: E402
from whisperwriter import app_paths, main, model_delete, model_use, models  # noqa: E402
from whisperwriter import shipped_files  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter import whispercpp_preview as wp  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

Q8 = 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin'
F16 = 'ggml-whisper-turbo-zhtw-r7.1-f16.bin'
Q6 = 'ggml-whisper-turbo-zhtw-r7.1-q6_k.bin'
R6_Q8 = 'ggml-whisper-turbo-zhtw-r6-q8_0.bin'
R4_Q8 = 'ggml-whisper-turbo-zhtw-r4-q8_0.bin'
ADAPTER = 'whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf'    # as published (#308: q6_k too)
OLD_ADAPTER = 'whisper-turbo-zhtw-r7.1-blockcausal1-adapter.gguf'   # the first one: f16 and q8_0
R6_ADAPTER = 'whisper-turbo-zhtw-r6-blockcausal1-adapter.gguf'
VULKAN = ['ggml_vulkan: 0 = Some Card (driver) | uma: 0 | fp16: 1']


class Files(twb.FakeServerCase):
    """A models folder with the files a test puts there, and the real configuration's shape."""

    def setUp(self):
        super().setUp()
        self.models = os.path.join(self.tmp.name, 'models')
        os.makedirs(self.models)
        patch = mock.patch.object(models, 'model_dirs', return_value=[self.models])
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, *names):
        for name in names:
            path = self.path(name)
            if name.endswith('.bin'):       # a readable vocabulary: no prompt probe
                write_ggml(path, small_vocabulary_tokens(b' Kafka', b',', b' Docker'))
            else:
                with open(path, 'wb') as f:
                    f.write(b'GGUF')

    def path(self, name):
        return os.path.join(self.models, name)

    def configure(self, selected, preview=True, precision='q8_0', **control):
        """The ConfigManager's configuration with the fake server; its options are read from it."""
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['print_to_terminal'] = False
        cm.config['misc']['whisper_stream_preview'] = preview
        fake = self.opts(**control)
        section = cm.config['model_options']
        section['local']['backend'] = 'whispercpp'
        section['common'].update(language='zh', hotwords=['Kafka', 'Docker'])
        section['whispercpp'].update(
            server_path=self.binary, model_path=self.path(selected), stream_precision=precision,
            extra_args=' '.join(fake['extra_args']))
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)
        return cm

    def start(self, selected=Q8, **kw):
        self.cm = self.configure(selected, **kw)
        return self.build()

    def build(self):
        backend = wcpp.WhisperCppBackend(transcription.whispercpp_options(), log=twb.quiet,
                                         log_dir=self.log_dir)
        self.backends.append(backend)
        return backend

    def started(self):
        """[(model file, adapter file or None)] of every server start, in order."""
        out = []
        for argv in self.argvs():
            adapter = argv[argv.index('--stream-adapter') + 1] if '--stream-adapter' in argv else None
            out.append((os.path.basename(argv[argv.index('-m') + 1]),
                        adapter and os.path.basename(adapter)))
        return out

    def assertDictates(self, backend):
        self.assertEqual(backend.transcribe(twb.SILENCE), ' 第一段 第二段')

    def assertOneAtATime(self):
        starts = [e for e in self.events() if 'argv' in e]
        self.assertEqual([e['alive'] for e in starts], [[] for _ in starts],
                         'a server was started while an earlier one still ran')


class ShippedPrecision(Files):
    """q8_0 for everyone, f16 by hand (maintainer, 2026-12-20, #208)."""

    def test_a_default_configuration_runs_the_preview_on_q8_0(self):
        self.put(Q8, F16, ADAPTER)
        cm = self.configure(F16, stream={})     # the selected file does not decide the precision
        shipped = cm.load_default_config()['model_options']['whispercpp']['stream_precision']
        self.assertEqual(shipped, 'q8_0')
        cm.config['model_options']['whispercpp']['stream_precision'] = shipped
        self.build()
        self.assertEqual(self.started(), [(Q8, ADAPTER)])

    def test_a_configuration_without_the_key_runs_it_on_q8_0_too(self):
        self.put(Q8, F16, ADAPTER)
        cm = self.configure(F16, stream={})
        del cm.config['model_options']['whispercpp']['stream_precision']
        self.build()
        self.assertEqual(self.started(), [(Q8, ADAPTER)])


class Plan(Files):
    def test_every_selected_file_precision_and_adapter(self):
        # #308. With every model file here: (the model started, the adapter used or None, the
        # fallback, the reason, the stood-in reason), for each selected file, setting and adapter(s).
        self.put(Q8, F16, Q6)
        new, old = ADAPTER, OLD_ADAPTER
        table = {
            # (selected, setting): {adapters on disk: expected}
            **{(selected, 'q8_0'): {
                'none': (selected, None, None, wp.ADAPTER_MISSING, None),
                'old': (Q8, old, None, None, None),
                'new': (Q8, new, None, None, None),
                'both': (Q8, new, None, None, None),
            } for selected in (Q8, F16)},
            (Q6, 'q8_0'): {
                'none': (Q6, None, None, wp.ADAPTER_MISSING, None),
                'old': (Q8, old, None, None, wp.ADAPTER_OLD),
                'new': (Q6, new, None, None, None),     # q8_0 is larger: no help (#464)
                'both': (Q6, new, None, None, None),
            },
            **{(selected, 'f16'): {
                'none': (selected, None, None, wp.ADAPTER_MISSING, None),
                'old': (F16, old, Q8, None, None),
                'new': (F16, new, Q8, None, None),
                'both': (F16, new, Q8, None, None),
            } for selected in (Q8, F16, Q6)},
        }
        self.assertEqual(len(table), 6)
        for adapters in ('none', 'old', 'new', 'both'):
            for name in (old, new):
                if os.path.exists(self.path(name)):
                    os.remove(self.path(name))
            self.put(*{'none': (), 'old': (old,), 'new': (new,), 'both': (old, new)}[adapters])
            for (selected, setting), expected in table.items():
                model, adapter, fallback, reason, stood_in = expected[adapters]
                with self.subTest(selected=selected, setting=setting, adapters=adapters):
                    got = wp.plan(self.path(selected), setting)
                    self.assertEqual(
                        (got.model, got.adapter, got.fallback, got.reason,
                         got.earlier and got.earlier.reason),
                        (self.path(model), adapter and self.path(adapter),
                         fallback and self.path(fallback), reason, stood_in))
                    self.assertEqual(got.file, ADAPTER if reason else None)

    def test_a_q6_k_without_q8_0(self):
        self.put(Q6, ADAPTER)
        self.assertEqual(wp.plan(self.path(Q6)), wp.Plan(self.path(Q6), self.path(ADAPTER)))
        os.remove(self.path(ADAPTER))
        self.put(OLD_ADAPTER)
        self.assertEqual(wp.plan(self.path(Q6)),
                         wp.Plan(self.path(Q6), reason=wp.ADAPTER_OLD, file=ADAPTER))
        self.assertEqual(wp.plan(self.path(Q6), use_gpu=False),
                         wp.Plan(self.path(Q6), reason=wp.NO_GPU))

    def test_the_small_file_is_q6_k_where_only_that_one_is_on_the_disk(self):
        self.put(F16, Q6, ADAPTER)
        self.assertEqual(wp.plan(self.path(F16)), wp.Plan(self.path(Q6), self.path(ADAPTER)))
        # f16 is followed by it then, and by nothing where the adapter cannot run it
        self.assertEqual(wp.plan(self.path(F16), 'f16'),
                         wp.Plan(self.path(F16), self.path(ADAPTER), self.path(Q6)))
        os.remove(self.path(ADAPTER))
        self.put(OLD_ADAPTER)
        self.assertEqual(wp.plan(self.path(F16)),
                         wp.Plan(self.path(F16), reason=wp.ADAPTER_OLD, file=ADAPTER))
        self.assertEqual(wp.plan(self.path(F16), 'f16'),
                         wp.Plan(self.path(F16), self.path(OLD_ADAPTER)))
        adapter = models.adapter_asset('r7.1')
        self.assertIs(wp.wants_newer_adapter(adapter, self.path(F16), 'q8_0', True), True)

    def test_without_any_small_file_the_missing_one_is_q8_0(self):
        self.put(F16, ADAPTER)
        self.assertEqual(wp.plan(self.path(F16)),
                         wp.Plan(self.path(F16), reason=wp.MODEL_FILE_MISSING, file=Q8))

    def test_q6_k_with_the_new_adapter_alone_runs_the_preview(self):
        self.put(Q6, ADAPTER)
        backend = self.start(Q6, precision='q8_0', stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(self.started(), [(Q6, ADAPTER)])
        self.assertEqual(backend.preview, wp.State(True, precision='q6_k'))
        self.assertDictates(backend)

    def test_q6_k_with_the_old_adapter_alone_dictates_and_says_what_is_missing(self):
        self.put(Q6, OLD_ADAPTER)
        backend = self.start(Q6, precision='q8_0', stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(self.started(), [(Q6, None)])
        self.assertDictates(backend)
        options = self.cm.config['model_options']
        needed = wp.need(options, True, True, backend, {})
        self.assertEqual((needed.state.reason, needed.fix),
                         (wp.ADAPTER_OLD, wp.Fix(wp.FIX_DOWNLOAD, 'r7.1-preview')))
        self.assertIn('q6_k', wp.need_text(needed))
        self.assertIn(wp.WORKS_ANYWAY, wp.need_text(needed))

    def test_the_old_adapter_and_both_files_run_on_q8_0_and_offer_the_new_one(self):
        self.put(Q6, Q8, OLD_ADAPTER)
        backend = self.start(Q6, precision='q8_0', stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(self.started(), [(Q8, OLD_ADAPTER)])
        self.assertEqual((backend.preview.ready, backend.preview.precision,
                          backend.preview.earlier.reason, backend.preview.earlier.precision),
                         (True, 'q8_0', wp.ADAPTER_OLD, 'q6_k'))
        self.assertIn('instead of q6_k', wp.text(backend.preview))
        needed = wp.need(self.cm.config['model_options'], True, True, backend, {})
        self.assertEqual(needed.fix, wp.Fix(wp.FIX_DOWNLOAD, 'r7.1-preview'))
        self.assertEqual(wp.need_text(needed), wp.ON_Q8)
        self.assertDictates(backend)

    def test_a_q8_0_that_runs_with_the_old_adapter_asks_for_nothing(self):
        self.put(Q8, OLD_ADAPTER)
        backend = self.start(Q8, precision='q8_0', stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(backend.preview, wp.State(True, precision='q8_0'))
        needed = wp.need(self.cm.config['model_options'], True, True, backend, {})
        self.assertEqual((needed.fix, wp.need_text(needed)), (None, ''))

    def test_the_list_offers_the_new_file_only_to_who_runs_q6_k(self):
        adapter = models.adapter_asset('r7.1')
        self.put(Q6, Q8, OLD_ADAPTER)
        for selected, setting, on, wanted in ((Q6, 'q8_0', True, True), (Q6, None, True, True),
                                              (Q6, 'q8_0', False, False), (Q6, 'f16', True, False),
                                              (Q8, 'q8_0', True, False), (F16, 'q8_0', True, False)):
            with self.subTest(selected=selected, setting=setting, preview=on):
                self.assertIs(wp.wants_newer_adapter(adapter, self.path(selected), setting, on),
                              wanted)
        self.put(ADAPTER)
        self.assertIs(wp.wants_newer_adapter(adapter, self.path(Q6), 'q8_0', True), False)
        os.remove(self.path(ADAPTER))
        os.remove(self.path(OLD_ADAPTER))     # nothing at all: the row says 「未下載」 as ever
        self.assertIs(wp.wants_newer_adapter(adapter, self.path(Q6), 'q8_0', True), False)

    def test_an_older_adapter_is_verified_by_its_own_digest_and_never_written_over(self):
        adapter = models.adapter_asset('r7.1')
        remote = models.RemoteModel(adapter, None, 0)
        old, new = self.path(OLD_ADAPTER), self.path(ADAPTER)
        good = adapter.older[0].sha256
        release = {ADAPTER: 'b' * 64}
        for expected in (release, None, {}):        # pinned: no release has to be asked
            self.assertEqual(models.verdict(remote, expected, [(old, good)]).state, 'verified')
        self.assertEqual(models.verdict(remote, release, [(old, 'c' * 64)]).state, 'mismatch')
        self.assertEqual(models.verdict(remote, release, [(new, good)]).state, 'mismatch')
        self.assertEqual(models.verdict(remote, release, [(new, 'b' * 64)]).state, 'verified')
        self.assertEqual(models.verdict(remote, None, [(new, 'b' * 64)]).state, 'unverified')
        self.put(OLD_ADAPTER)
        cache = mock.Mock(digest=mock.Mock(return_value=good))
        self.assertEqual(models.check_local(remote, None, cache).state, 'verified')
        self.assertTrue(models.is_older_adapter(old))
        self.assertFalse(models.is_older_adapter(new))
        self.assertFalse(models.is_older_adapter(self.path(Q8)))

    def test_deleting_the_preview_row_takes_both_files(self):
        self.put(OLD_ADAPTER, ADAPTER)
        adapter = models.adapter_asset('r7.1')
        self.assertEqual(sorted(model_delete.files_of(adapter)),
                         sorted([self.path(OLD_ADAPTER), self.path(ADAPTER)]))
        model_delete.delete(adapter)
        self.assertEqual(os.listdir(self.models), [])

    def test_the_adapter_belongs_to_the_round_of_the_model(self):
        self.put(Q8, R6_Q8, ADAPTER, R6_ADAPTER)
        for model, adapter in ((Q8, ADAPTER), (R6_Q8, R6_ADAPTER)):
            self.assertEqual(wp.plan(self.path(model)), wp.Plan(self.path(model), self.path(adapter)))

    def test_every_adapter_belongs_to_a_round_and_is_never_taken_for_a_model(self):
        rounds = [r.key for r in models.ROUNDS]
        self.assertEqual([a.round for a in models.ADAPTER_ASSETS], ['r7.1', 'r6'])
        for asset in models.ADAPTER_ASSETS:
            self.assertIn(asset.round, rounds)
            self.assertFalse(models.is_model_name(asset.file))
        self.put(ADAPTER)
        self.assertEqual(models.resolve_model(None), models.NO_MODEL)
        self.put(Q8)        # control: a model in the same folder is found
        self.assertEqual(models.resolve_model(None).path, self.path(Q8))

    def test_q8_0_is_used_whatever_file_is_selected_and_f16_only_when_chosen(self):
        self.put(Q8, F16, ADAPTER)
        for selected in (Q8, F16):
            self.assertEqual(wp.plan(self.path(selected)).model, self.path(Q8))
            got = wp.plan(self.path(selected), 'f16')
            self.assertEqual((got.model, got.fallback), (self.path(F16), self.path(Q8)))

    def test_what_is_missing_is_named_and_the_selected_model_stays(self):
        self.put(F16)
        cases = [(self.path(F16), 'q8_0', wp.MODEL_FILE_MISSING, Q8),
                 (self.path(F16), 'f16', wp.ADAPTER_MISSING, ADAPTER),
                 (self.path(R4_Q8), 'q8_0', wp.NO_ADAPTER_FOR_MODEL, None),
                 (self.path('ggml-mine.bin'), 'q8_0', wp.NO_ADAPTER_FOR_MODEL, None)]
        for selected, precision, reason, file in cases:
            self.assertEqual(wp.plan(selected, precision),
                             wp.Plan(selected, reason=reason, file=file))

    def test_no_preview_on_the_cpu(self):
        self.put(Q8, ADAPTER)
        self.assertEqual(wp.plan(self.path(Q8), use_gpu=False).reason, wp.NO_GPU)


class Start(Files):
    def setUp(self):
        super().setUp()
        self.put(Q8, F16, ADAPTER)

    def test_the_stream_is_ready(self):
        b = self.start(stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(self.started(), [(Q8, ADAPTER)])
        self.assertEqual(b.preview, wp.State(True, precision='q8_0'))
        self.assertEqual(wp.text(b.preview), '')
        self.assertDictates(b)

    def test_a_port_lost_to_another_process_costs_no_preview(self):
        # free_port() closes the port it found; whoever takes it before the server binds it must not
        # look like a server that crashed with the adapter
        with socket.create_server(('127.0.0.1', 0)) as held:
            free, taken = wcpp.free_port, [held.getsockname()[1]]
            with mock.patch.object(wcpp, 'free_port', lambda: taken.pop() if taken else free()):
                b = self.start(stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(taken, [], 'the held port was tried')
        self.assertTrue(b.preview.ready)
        self.assertEqual(self.started(), [(Q8, ADAPTER)])
        self.assertDictates(b)

    def test_the_preview_off_starts_the_server_as_before(self):
        b = self.start(F16, preview=False, stream={})
        self.assertEqual(self.started(), [(F16, None)])
        self.assertIsNone(b.preview)
        self.assertNotIn('stream_adapter', b.opts)

    def test_q6_k_that_fails_without_q8_0_dictates_without_a_preview(self):
        os.remove(self.path(Q8))
        self.put(Q6)
        b = self.start(Q6, precision='q8_0', stream={'*': {'fail': [-4, 'stream']}})
        self.assertEqual(self.started(), [(Q6, ADAPTER)])
        self.assertEqual((b.preview.ready, b.preview.reason), (False, wp.OUT_OF_MEMORY))
        self.assertDictates(b)

    def test_q6_k_that_does_not_fit_is_not_followed_by_the_larger_q8_0(self):
        """#464"""
        self.put(Q6)
        b = self.start(Q6, precision='q8_0', stream={'*': {'die_at': 'stream'}})
        self.assertEqual(self.started(), [(Q6, ADAPTER), (Q6, None)])
        self.assertEqual((b.preview.reason, b.running_model), (wp.CRASHED, self.path(Q6)))
        self.assertDictates(b)

    def test_a_stand_in_that_does_not_fit_gives_way_to_the_selected_q6_k(self):
        """#464: q8_0 stands in for the old preview file only, and it is larger than q6_k."""
        os.remove(self.path(ADAPTER))
        self.put(Q6, OLD_ADAPTER)
        b = self.start(Q6, precision='q8_0', stream={'*': {'die_at': 'stream'}})
        self.assertEqual(self.started(), [(Q8, OLD_ADAPTER), (Q6, None)])
        self.assertDictates(b)
        held = model_delete.in_use(self.cm.config['model_options'], True, b)
        self.assertEqual(held.get(model_delete._norm(self.path(Q6))), model_delete.IN_USE)
        self.assertNotIn(model_delete._norm(self.path(Q8)), held)

    def test_a_second_file_that_was_deleted_is_not_looked_for(self):
        """#464"""
        launch = None

        def delete_then_launch(backend, model, adapter, *args):
            if os.path.basename(model) == F16 and os.path.exists(self.path(Q8)):
                os.remove(self.path(Q8))
            return launch(backend, model, adapter, *args)
        launch = wcpp.WhisperCppBackend._launch
        with mock.patch.object(wcpp.WhisperCppBackend, '_launch', delete_then_launch):
            b = self.start(F16, precision='f16', stream={F16: {'die_at': 'stream'}})
        self.assertEqual(self.started(), [(F16, ADAPTER), (F16, None)])
        self.assertDictates(b)

    def test_f16_that_cannot_be_allocated_goes_on_as_q8_0(self):
        b = self.start(precision='f16', stream={F16: {'fail': [-4, 'buffers']}})
        self.assertEqual(self.started(), [(F16, ADAPTER), (Q8, ADAPTER)])
        self.assertTrue(b.preview.ready)
        self.assertEqual(b.preview.precision, 'q8_0')
        self.assertEqual((b.preview.earlier.reason, b.preview.earlier.step), (wp.OUT_OF_MEMORY, 'buffers'))
        self.assertIn('q8_0', wp.text(b.preview))
        self.assertEqual(b.running_model, self.path(Q8))
        self.assertEqual(self.cm.config['model_options']['whispercpp']['stream_precision'], 'f16',
                         'the choice stays stored')
        self.assertOneAtATime()
        self.assertDictates(b)

    def test_the_day_is_noted_for_the_files_that_run(self):
        """#309: the q8_0 file that took the place of the f16 one, and the adapter; not the f16."""
        record = app_paths.model_use_path()
        if os.path.exists(record):
            os.remove(record)
        with mock.patch.object(model_use, 'FIRST_DAY', datetime.date(2000, 1, 1)):
            self.start(precision='f16', stream={F16: {'fail': [-4, 'buffers']}})
        found = models.read_json_dict(record)
        self.assertEqual([name for name, _day in found['turns']], [Q8])
        started = {name for name, entry in found['files'].items() if 'started' in entry}
        self.assertEqual(started, {Q8, ADAPTER})
        self.assertIn(F16, found['files'])

    def test_both_precisions_fail_and_the_running_server_is_kept(self):
        b = self.start(precision='f16', stream={'*': {'fail': [-4, 'stream']}})
        self.assertEqual(self.started(), [(F16, ADAPTER), (Q8, ADAPTER)])
        self.assertFalse(b.preview.ready)
        self.assertEqual(b.preview.reason, wp.OUT_OF_MEMORY)
        self.assertDictates(b)
        self.assertEqual(len(self.started()), 2)
        self.assertOneAtATime()

    def test_a_server_that_dies_in_any_step_names_it_and_is_not_started_again(self):
        for step in ('model', 'inference', 'adapter', 'stream', 'buffers', 'warmup'):
            with self.subTest(step=step):
                self.record = os.path.join(self.tmp.name, f'record-{step}.jsonl')
                b = self.start(precision='f16', stream={'*': {'die_at': step}})
                self.assertEqual(self.started(), [(F16, ADAPTER), (Q8, ADAPTER), (Q8, None)])
                self.assertEqual((b.preview.reason, b.preview.step), (wp.CRASHED, step))
                self.assertEqual(b.preview.earlier.step, step)
                self.assertIn('GPU', wp.text(b.preview))
                self.assertDictates(b)
                self.assertEqual(len(self.started()), 3)
                self.assertOneAtATime()
                b.close()

    def test_f16_dies_and_q8_0_works(self):
        b = self.start(precision='f16', stream={F16: {'die_at': 'inference'}})
        self.assertEqual(self.started(), [(F16, ADAPTER), (Q8, ADAPTER)])
        self.assertTrue(b.preview.ready)
        self.assertEqual(b.preview.earlier.reason, wp.CRASHED)
        self.assertDictates(b)

    def test_the_model_step_reported_as_failed_ends_the_server(self):
        b = self.start(stream={Q8: {'fail': [-4, 'inference']}})
        self.assertEqual(self.started(), [(Q8, ADAPTER), (Q8, None)])
        self.assertEqual((b.preview.reason, b.preview.step), (wp.OUT_OF_MEMORY, 'inference'))

    def test_a_restart_after_a_crash_in_a_request_does_not_try_again(self):
        b = self.start(precision='f16', die_times=1,
                       stream={'*': {'die_at': 'stream'}}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual(len(self.started()), 3)
        self.assertDictates(b)
        self.assertEqual(self.started()[3:], [(Q8, None)])
        self.assertEqual(b.preview.reason, wp.CRASHED)

    def test_the_cpu_fallback_drops_the_preview(self):
        b = self.start(stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertTrue(b.preview.ready)
        b.cpu_fallback = True
        b.update_options(dict(b.opts, threads=b.opts['threads'] + 1))
        self.assertEqual(self.started(), [(Q8, ADAPTER), (Q8, None)])
        self.assertEqual(b.preview.reason, wp.NO_GPU)

    def test_a_server_without_the_flag_is_started_without_it(self):
        b = self.start(F16)     # no `stream` control: a stock server
        self.assertEqual(self.started(), [(Q8, ADAPTER), (F16, None)])
        self.assertEqual(b.preview.reason, wp.SERVER_UNSUPPORTED)
        self.assertTrue(wp.text(b.preview))
        self.assertDictates(b)

    def test_a_server_that_computes_on_the_cpu_gives_no_preview(self):
        b = self.start(F16, stream={}, no_gpu=True)
        self.assertEqual(self.started(), [(Q8, ADAPTER), (F16, None)])
        self.assertEqual(b.preview.reason, wp.NO_GPU)
        self.assertDictates(b)
        self.assertOneAtATime()

    def test_an_adapter_for_another_model_is_refused_and_q8_0_is_not_tried_for_it(self):
        self.cm = self.configure(Q8, precision='f16', stream={})
        opts = transcription.whispercpp_options()
        self.put(R6_ADAPTER)
        opts['stream_adapter'] = self.path(R6_ADAPTER)
        b = wcpp.WhisperCppBackend(opts, log=twb.quiet, log_dir=self.log_dir)
        self.backends.append(b)
        self.assertEqual(self.started(), [(F16, R6_ADAPTER)])
        self.assertEqual((b.preview.reason, b.preview.code), (wp.ADAPTER_REFUSED, -7))
        self.assertDictates(b)

    def test_a_server_that_cannot_start_at_all_is_the_error_it_always_was(self):
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'exited with code 7.*failed to open model'):
            self.start(precision='f16', stream={}, exit_on_start=7)
        self.assertEqual(self.started()[-1], (Q8, None))
        self.assertEqual(len(self.started()), 3)

    def test_an_intel_card_gets_the_adapter_and_no_flash_attention(self):
        b = self.start(stream={}, using='Vulkan0', slow_load_with_fa_s=1.0,
                       device_lines=['ggml_vulkan: 0 = Intel(R) Iris(R) Xe Graphics (Intel) | uma: 1'])
        self.assertTrue(b.preview.ready)
        self.assertEqual(b.flash_attn, 'off')
        self.assertEqual(self.started(), [(Q8, ADAPTER)] * 2)
        self.assertOneAtATime()

    def test_the_time_for_the_stream_counts_from_the_loaded_model(self):
        opts = dict(self.opts(stream={'*': {'hang_at': 'warmup'}}), model_path=self.path(Q8),
                    stream_adapter=self.path(ADAPTER))
        server = wcpp.WhisperCppServer(opts, start_timeout=600, stream_start_timeout=0.2)
        self.addCleanup(server.stop)
        # A server that hangs never opens its port, and a server of another test shard that got the same
        # one answered "ready" for it. So the port stays bound here: nobody else can have it.
        with socket.socket() as held:
            held.bind(('127.0.0.1', 0))
            with mock.patch.object(wcpp, 'free_port', lambda: held.getsockname()[1]), \
                    self.assertRaises(wcpp.ServerDied) as caught:
                server.start()
        self.assertTrue(caught.exception.timed_out)
        state = wp.state_of_death(server.stream_log, timed_out=True)
        self.assertEqual((state.reason, state.step), (wp.TIMED_OUT, 'warmup'))


class DamagedModelFile(Files):
    """The preview runs on the round's q8_0 file, whichever file is selected. When that file does not
    load, the selected one is used, as without the preview."""

    def take(self, selected=F16, bad=(Q8,), **kw):
        self.put(Q8, F16, ADAPTER)
        return self.start(selected, stream={}, using='Vulkan0', device_lines=VULKAN,
                          bad_models=list(bad), **kw)

    def test_the_selected_file_is_started_once_without_the_preview(self):
        b = self.take()
        self.assertEqual(self.started(), [(Q8, ADAPTER), (Q8, None), (F16, None)])
        self.assertDictates(b)
        self.assertEqual(b.running_model, self.path(F16))
        self.assertEqual((b.preview.ready, b.preview.reason, b.preview.step, b.preview.precision),
                         (False, wp.FAILED, 'model', 'q8_0'))
        self.assertTrue(wp.text(b.preview))
        path, error = b.failed_model
        self.assertEqual(path, self.path(Q8))
        self.assertIsInstance(error, wcpp.ServerDied)
        self.assertOneAtATime()

    def test_the_result_is_kept(self):
        b = self.take()
        transcription.transcribe_local(twb.SILENCE, b)
        self.assertEqual(len(self.started()), 3, 'a take starts nothing')
        b.update_options(dict(b.opts, threads=b.opts['threads'] + 1))
        self.assertEqual(self.started()[3:], [(F16, None)])
        self.assertEqual((b.failed_model[0], b.preview.reason), (self.path(Q8), wp.FAILED))
        b.server.proc.kill()
        b.server.proc.wait()
        self.assertDictates(b)
        self.assertEqual(self.started()[4:], [(F16, None)])

    def test_when_that_fails_too_the_error_is_the_selected_files(self):
        with self.assertRaisesRegex(wcpp.ServerDied, 'exited with code 3'):
            self.take(bad=(Q8, F16))
        self.assertEqual(self.started(), [(Q8, ADAPTER), (Q8, None), (F16, None)])

    def test_the_selected_file_is_not_started_twice(self):
        with self.assertRaisesRegex(wcpp.ServerDied, 'exited with code 3'):
            self.take(selected=Q8)
        self.assertEqual(self.started(), [(Q8, ADAPTER), (Q8, None)])

    def test_a_chosen_f16_preview_has_the_same_way_out(self):
        b = self.take(precision='f16', bad=(F16,))
        self.assertEqual(self.started(), [(F16, ADAPTER), (Q8, ADAPTER)])
        self.assertTrue(b.preview.ready)
        self.assertIsNone(b.failed_model)

    def test_a_file_that_loaded_before_is_not_given_up(self):
        """A server that does not come back during a take: the file is not the reason."""
        b = self.take(bad=())
        self.assertTrue(b.preview.ready)
        b.server.proc.kill()
        b.server.proc.wait()
        starts, launch = [], b._launch

        def no_gpu(model, adapter, use_gpu, *args):
            starts.append((os.path.basename(model), use_gpu))
            if use_gpu:
                raise wcpp.ServerDied('no GPU memory')
            return launch(model, adapter, use_gpu, *args)
        with mock.patch.object(b, '_launch', no_gpu):
            self.assertDictates(b)
        self.assertEqual(starts, [(Q8, True), (Q8, False)])
        self.assertIsNone(b.failed_model)

    def test_the_prompt_is_counted_with_the_file_that_runs(self):
        self.put(Q8, F16, ADAPTER)
        with open(self.path(Q8), 'wb') as f:
            f.write(b'not a model')
        b = self.start(F16, stream={}, bad_models=[Q8])
        self.assertEqual(b.prompt_source, 'local')


class InUse500(Files):
    """HTTP 500 for a take from a server on the GPU (#208): the preview is given up first, its memory
    may be enough; then the GPU. test_whispercpp_backend.Http500OnTheGpu has the rest."""

    def take(self, precision='q8_0', stream=None, **control):
        self.put(Q8, F16, ADAPTER)
        b = self.start(precision=precision, stream=stream or {}, using='Vulkan0', device_lines=VULKAN,
                       **control)
        self.seen = []
        b.set_notifier(lambda title, message: self.seen.append(title))
        self.at_start = len(self.started())
        return b

    def later(self):
        """(model, adapter, device) of the starts after the first server was up."""
        devices = ['cpu' if '-ng' in argv else 'gpu' for argv in self.argvs()]
        return [s + (d,) for s, d in zip(self.started(), devices)][self.at_start:]

    def test_without_the_preview_the_gpu_does_it(self):
        b = self.take(http_500=['adapter'])
        self.assertTrue(b.preview.ready)
        self.assertDictates(b)
        self.assertEqual(self.later(), [(Q8, None, 'gpu')])
        self.assertEqual(b.preview.reason, wp.DIED_IN_USE)
        self.assertFalse(b.cpu_fallback)
        self.assertEqual(self.seen, [], 'nothing got slower')
        self.assertDictates(b)
        self.assertEqual(len(self.later()), 1)

    def test_when_that_fails_too_the_cpu_does_it(self):
        b = self.take(http_500=['adapter', 'gpu'])
        self.assertDictates(b)
        self.assertEqual(self.later(), [(Q8, None, 'gpu'), (Q8, None, 'cpu')])
        self.assertTrue(b.cpu_fallback)
        self.assertEqual(self.seen, [wcpp.NOTICE_TITLE])
        self.assertDictates(b)
        self.assertEqual(len(self.later()), 2)
        self.assertOneAtATime()

    def test_a_request_at_fault_gives_the_gpu_and_the_preview_back(self):
        for precision, model in (('q8_0', Q8), ('f16', F16)):
            with self.subTest(precision):
                b = self.take(precision, http_500=True)
                for _ in range(2):
                    with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
                        b.transcribe(twb.SILENCE)
                    self.assertEqual(self.later(), [(model, None, 'gpu'), (model, None, 'cpu'),
                                                    (model, ADAPTER, 'gpu')])
                self.assertTrue(b.preview.ready)
                self.assertFalse(b.cpu_fallback)
                self.assertEqual(self.seen, [])
                b.close()

    def test_a_gpu_server_that_dies_after_the_500_is_not_used_again(self):
        """The death speaks against the GPU, whatever the CPU says to the take."""
        b = self.take(http_500=['adapter', 'cpu'])
        infer = wcpp.WhisperCppServer.infer

        def dying(server, fields, wav):
            if server.opts['use_gpu'] and not server.opts['stream_adapter']:
                raise ConnectionError('gone')
            return infer(server, fields, wav)
        with mock.patch.object(wcpp.WhisperCppServer, 'infer', dying):
            with self.assertRaisesRegex(wcpp.WhisperCppError, 'HTTP 500'):
                b.transcribe(twb.SILENCE)
        self.assertEqual(self.later(), [(Q8, None, 'gpu'), (Q8, None, 'cpu')])
        self.assertTrue(b.cpu_fallback)
        self.assertEqual(self.seen, [wcpp.NOTICE_TITLE])

    def test_no_room_for_the_cache_at_the_start_then_at_the_first_take(self):
        """`failed -4 inference`: the same model runs on the GPU without the adapter, which leaves
        the cache to the first take."""
        no_room = {'*': {'fail': [-4, 'inference']}}
        b = self.take(stream=no_room, http_500=['gpu'])
        self.assertEqual(self.started(), [(Q8, ADAPTER), (Q8, None)])
        self.assertEqual((b.preview.reason, b.preview.step), (wp.OUT_OF_MEMORY, 'inference'))
        self.assertDictates(b)
        self.assertEqual(self.later(), [(Q8, None, 'cpu')])
        self.assertEqual(self.seen, [wcpp.NOTICE_TITLE])
        self.assertDictates(b)
        self.assertEqual(len(self.later()), 1)

    def test_the_memory_was_free_again_at_the_first_take(self):
        b = self.take(stream={'*': {'fail': [-4, 'inference']}})
        self.assertDictates(b)
        self.assertEqual((self.later(), self.seen, b.cpu_fallback), ([], [], False))


class NoAnswerInTime(Files):
    """A slow computer: /health answers, /stream/info does not within its limit. The server has said
    on stderr how its stream ended before it opened the port, so that decides, at once."""

    def setUp(self):
        super().setUp()
        self.put(Q8, F16, ADAPTER)
        self.hold = os.path.join(self.tmp.name, 'hold')
        open(self.hold, 'w').close()
        self.addCleanup(lambda: os.path.exists(self.hold) and os.remove(self.hold))
        patch = mock.patch.object(wcpp, 'STREAM_INFO_TIMEOUT_S', 0.2)
        patch.start()
        self.addCleanup(patch.stop)

    def begin(self, **kw):
        engine = self.start(info_while=self.hold, using='Vulkan0', device_lines=VULKAN, **kw)
        self.assertTrue(os.path.exists(self.hold), 'still held: nothing was answered')
        return engine

    def asked(self):
        return sum(1 for e in self.events() if 'info_asked' in e)

    def test_a_ready_preview_is_kept_and_nobody_asks_or_waits_again(self):
        b = self.begin(stream={})
        self.assertTrue(b.preview.ready)
        self.assertEqual(self.started(), [(Q8, ADAPTER)])
        self.assertEqual(self.asked(), 1)
        self.assertDictates(b)
        self.assertEqual(wp.state(self.cm.config['model_options'], True, b), b.preview)

    def test_f16_stays_f16(self):
        b = self.begin(precision='f16', stream={})
        self.assertEqual((b.preview.ready, b.preview.precision), (True, 'f16'))
        self.assertEqual(self.started(), [(F16, ADAPTER)])

    def test_a_failure_the_server_reported_is_still_that_failure(self):
        b = self.begin(precision='f16', stream={F16: {'fail': [-4, 'buffers']}})
        self.assertEqual(self.started(), [(F16, ADAPTER), (Q8, ADAPTER)])
        self.assertTrue(b.preview.ready)
        self.assertEqual((b.preview.earlier.reason, b.preview.earlier.step), (wp.OUT_OF_MEMORY, 'buffers'))
        b.close()
        self.record += '2'
        b = self.begin(stream={Q8: {'fail': [-7, 'adapter']}})
        self.assertEqual(b.preview.reason, wp.ADAPTER_REFUSED)
        self.assertEqual(self.started(), [(Q8, ADAPTER)])
        self.assertDictates(b)

    def test_a_server_that_died_meanwhile_is_not_ready_whatever_its_log_says(self):
        os.remove(self.hold)
        # the connection breaks a moment before the process is seen to have ended: that moment, held
        with mock.patch.object(wcpp.WhisperCppServer, 'alive', return_value=True):
            b = self.start(info_dies=True, stream={}, using='Vulkan0', device_lines=VULKAN)
        self.assertEqual((b.preview.ready, b.preview.reason), (False, wp.FAILED))
        self.assertEqual(self.started()[0], (Q8, ADAPTER))

    def test_without_a_word_in_the_log_it_is_a_failure_as_before(self):
        self.assertEqual(wp.state_of_info({'status': wp.NO_ANSWER}, wp.StartupLog()),
                         wp.State(False, wp.FAILED))
        self.assertEqual(wp.state_of_info({'status': wp.NO_ANSWER}).reason, wp.FAILED)
        self.assertIsNone(wp.serves_preview({'status': wp.NO_ANSWER}))


class ShippedFileOnASlowDisk(Files):
    """A configured server or VAD file on a disk that answers late (#252): the engine starts with
    the shipped one, and the take after the answer does not load the model a second time."""

    def setUp(self):
        super().setUp()
        self.put(Q8)
        self.mine, self.own = self.path('my-vad.bin'), self.path('shipped-vad.bin')
        for name in (self.mine, self.own, self.path('other-vad.bin')):
            with open(name, 'wb') as f:
                f.write(b'x')
        self.late = threading.Event()
        real = os.path.exists

        def exists(path):
            if path == self.mine:
                self.late.wait(30)
            return real(path)
        exists.__name__ = 'exists'
        for patch in (mock.patch.object(shipped_files.os.path, 'exists', exists),
                      mock.patch.object(shipped_files, 'shipped',
                                        lambda key, *a: self.own if key == 'vad_model_path' else None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.late.set)

    def vad_files(self):
        return [os.path.basename(argv[argv.index('-vm') + 1]) for argv in self.argvs()]

    def built(self):
        cm = self.configure(Q8, preview=False)
        cm.config['model_options']['whispercpp']['vad_model_path'] = self.mine
        return self.build(), cm.config['model_options']['whispercpp']

    def answer(self):
        self.late.set()
        assert_within(self, lambda: shipped_files.is_there(self.mine) is True, 'the late answer')

    def test_the_first_take_does_not_start_the_server_again(self):
        backend, _section = self.built()
        self.assertEqual(self.vad_files(), ['shipped-vad.bin'], 'no answer yet: the shipped one')
        self.answer()
        for _ in range(2):
            transcription.transcribe_local(twb.SILENCE, backend)
        self.assertEqual(self.vad_files(), ['shipped-vad.bin'])

    def test_another_path_in_the_settings_is_still_taken(self):
        backend, section = self.built()
        self.answer()
        section['vad_model_path'] = self.path('other-vad.bin')
        transcription.transcribe_local(twb.SILENCE, backend)
        self.assertEqual(self.vad_files(), ['shipped-vad.bin', 'other-vad.bin'])


class Host:
    """What on_settings_applied and rebuild_backend use of the app, the engine built in place."""
    on_settings_applied = main.WhisperWriterApp.on_settings_applied
    reload_backend = main.WhisperWriterApp.reload_backend
    result_thread = None
    _backend_reloading = False
    _engine_loading = False

    def __init__(self, case, engine):
        self.case, self.local_model = case, engine

    def rebuild_backend(self):
        old, self.local_model = self.local_model, None
        self.local_model = main.WhisperWriterApp._build_engine(self, old)
        self.case.backends.append(self.local_model)


class Settings(Files):
    def setUp(self):
        super().setUp()
        self.put(Q8, F16, ADAPTER)
        for patch in (mock.patch.object(main, '_refresh_transcripts_engine'),
                      mock.patch.object(main, '_warm_opencc_in_background'),
                      mock.patch.object(wcpp.app_paths, 'log_dir', return_value=self.log_dir)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_toggle_and_the_precision_restart_the_server_once_each(self):
        host = Host(self, self.start(preview=False, stream={}))
        self.cm.config['misc']['whisper_stream_preview'] = True
        host.on_settings_applied('live', ['misc.whisper_stream_preview'])
        self.assertEqual(self.started(), [(Q8, None), (Q8, ADAPTER)])
        self.cm.config['model_options']['whispercpp']['stream_precision'] = 'f16'
        host.on_settings_applied('reload_backend', ['model_options.whispercpp.stream_precision'])
        self.assertEqual(self.started()[2:], [(F16, ADAPTER)])
        self.cm.config['misc']['whisper_stream_preview'] = False
        host.on_settings_applied('live', ['misc.whisper_stream_preview'])
        self.assertEqual(self.started()[3:], [(Q8, None)])
        self.assertOneAtATime()

    def test_turning_the_preview_off_lets_go_of_the_second_file(self):
        """#464: what the tooltip of that file tells the user to do."""
        host = Host(self, self.start(F16, precision='f16', stream={}))  # Q8 is not the chosen one
        second = model_delete._norm(self.path(Q8))

        def held(on):
            return model_delete.in_use(self.cm.config['model_options'], on, host.local_model)
        self.assertEqual(held(True).get(second), model_delete.STANDBY)
        self.cm.config['misc']['whisper_stream_preview'] = False
        host.on_settings_applied('live', ['misc.whisper_stream_preview'])
        self.assertNotIn(second, held(False))

    def test_a_toggle_that_changes_nothing_for_the_server_does_not_restart_it(self):
        self.put(R4_Q8)
        host = Host(self, self.start(R4_Q8, preview=False, stream={}))
        self.cm.config['misc']['whisper_stream_preview'] = True
        host.on_settings_applied('live', ['misc.whisper_stream_preview'])
        self.assertEqual(len(self.started()), 1)

    def test_a_take_never_restarts_the_server_for_the_preview(self):
        engine = self.start(preview=False, stream={})
        self.cm.config['misc']['whisper_stream_preview'] = True      # saved while it was recording
        transcription.transcribe_local(twb.SILENCE, engine)
        self.assertEqual(len(self.started()), 1)
        engine.close()
        engine = self.build()
        os.remove(self.path(ADAPTER))
        transcription.transcribe_local(twb.SILENCE, engine, context='前一段')
        self.assertEqual(self.started()[1:], [(Q8, ADAPTER)])

    def test_the_decode_log_names_the_file_that_runs(self):
        engine = self.start(precision='f16', stream={F16: {'die_at': 'stream'}})
        with mock.patch.object(transcription.decode_log, 'note_decode') as note:
            transcription.transcribe_local(twb.SILENCE, engine)
        self.assertEqual(note.call_args.kwargs['model'], self.path(Q8))
        self.assertEqual(len(self.started()), 2, 'the take kept the q8_0 server')


class TheState(Files):
    """whispercpp_preview.state(): one answer for the whole configuration."""

    def state(self, engine=None, on=True):
        return wp.state(self.cm.config['model_options'], on, engine)

    def test_the_reasons_of_the_configuration(self):
        self.cm = self.configure(Q8)
        options = self.cm.config['model_options']
        self.assertEqual(self.state().reason, wp.NO_MODEL)
        self.put(Q8)
        self.assertEqual(self.state(), wp.State(False, wp.ADAPTER_MISSING, file=ADAPTER))
        self.put(ADAPTER)
        self.assertEqual(self.state().reason, wp.NOT_LOADED)
        options['whispercpp']['device'] = 'cpu'
        self.assertEqual(self.state().reason, wp.NO_GPU)
        options['use_api'] = True
        self.assertEqual(self.state().reason, wp.API_MODE)
        self.assertEqual(self.state(on=False).reason, wp.OFF)

    def test_the_running_engine_answers_when_it_tried(self):
        self.put(Q8, ADAPTER)
        engine = self.start(stream={'*': {'fail': [-4, 'stream']}})
        self.assertIs(self.state(engine), engine.preview)

    def test_the_status_page_says_it(self):
        self.put(Q8)
        self.cm = self.configure(Q8)
        self.assertIn('one more file for the model r7.1',
                      main._preview_problem(self.cm.config['model_options'], None))

    def test_every_reason_the_page_shows_has_whole_words(self):
        for reason in wp.REASONS:
            for step in (*wp.STEPS, None):
                text = wp.text(wp.State(False, reason, step=step, code=-5, file='x.gguf'))
                self.assertTrue(text)
                self.assertNotIn('{', text)
                self.assertNotIn('None', text)

    def test_a_server_that_runs_without_an_adapter_says_whether_it_could(self):
        # #235: nobody is told to download a file that a stock whisper-server cannot use
        self.put(Q8)
        for control, serves, reason in (({'stream': {}}, True, wp.ADAPTER_MISSING),
                                        ({}, False, wp.SERVER_UNSUPPORTED)):
            engine = self.start(using='Vulkan0', device_lines=VULKAN, **control)
            self.assertIsNone(engine.preview)
            self.assertIs(engine.serves_preview, serves)
            self.assertEqual(self.state(engine).reason, reason)
            self.assertDictates(engine)
            engine.close()

    def test_a_gpu_that_is_not_used_is_said_before_any_file(self):
        self.put(Q8)
        engine = self.start(stream={}, no_gpu=True)
        self.assertEqual(engine.vendor, 'cpu')
        self.assertEqual(self.state(engine).reason, wp.NO_GPU)


class StatusPage(unittest.TestCase):
    def test_the_line_comes_and_goes_with_the_fact(self):
        from PySide6.QtWidgets import QApplication
        from whisperwriter.ui.status_page import StatusPage as Page
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        page = Page()
        self.addCleanup(page.deleteLater)
        for text in ('No live preview', ''):
            page.set_facts_provider(lambda text=text: {'preview_problem': text})
            page.refresh_facts()
            self.assertEqual(page.preview_message.isHidden(), not text)


class ReaderIsDrained(Files):
    def test_the_last_words_of_a_dead_server_are_read_before_it_is_judged(self):
        self.put(Q8, ADAPTER)
        opts = dict(self.opts(stream={'*': {'die_at': 'buffers'}}), model_path=self.path(Q8),
                    stream_adapter=self.path(ADAPTER))
        server = wcpp.WhisperCppServer(opts)
        with self.assertRaises(wcpp.ServerDied):
            server.start()
        self.assertEqual(server.stream_log.step, 'buffers')
        assert_within(self, lambda: not server._reader.is_alive(), 'the reader to end', pump=sleep_pump)


if __name__ == '__main__':
    unittest.main()
