# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Intel integrated-GPU hardening of the whisper.cpp backend (0.1.2).

Covers: which GPU whisper-server picked, read from its own start-up log; the
whispercpp.flash_attn auto/on/off resolution and the -fa/-nfa flags it produces; the
restart on the CPU after the server dies on a GPU; that Intel + q8_0 raises no
notification; and whisper-server.log (rotation, and no dictation text in it).

Run:  QT_QPA_PLATFORM=offscreen \
          ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whispercpp_intel

The lifecycle tests reuse tests/fake_whisper_server.py (see FakeServerCase), so no
whisper.cpp, model or GPU is needed.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whispernib import whispercpp_backend as wcpp  # noqa: E402
from test_whispercpp_backend import FakeServerCase, SILENCE, quiet  # noqa: E402

# Captured from ~/src/whisper.cpp-vulkan (v1.9.6, 96ec4d9) on this machine, 2026-12-03.
NVIDIA_VK = ('ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | rebar: 1 | fp16: 1 | '
             'bf16: 1 | fp4: 0 | warp size: 32 | shared memory: 49152 | int dot: 1 | matrix cores: NV_coopmat2')
# The others follow the same v1.9.6 format string (ggml-vulkan.cpp ggml_vk_print_gpu_info,
# "%zu = %s (%s) | uma: %d | ..."; device name, then the driver name in parentheses) with
# the device and driver names those drivers report. Not captured: no such GPU here.
INTEL_VK_WINDOWS = ('ggml_vulkan: 0 = Intel(R) Iris(R) Xe Graphics (Intel Corporation) | uma: 1 | rebar: 0 | '
                    'fp16: 1 | bf16: 0 | fp4: 0 | warp size: 32 | shared memory: 32768 | int dot: 1 | '
                    'matrix cores: none')
INTEL_VK_MESA = ('ggml_vulkan: 0 = Intel(R) Iris(R) Xe Graphics (TGL GT2) (Intel open-source Mesa driver) | '
                 'uma: 1 | rebar: 0 | fp16: 1 | bf16: 0 | fp4: 0 | warp size: 32 | shared memory: 65536 | '
                 'int dot: 1 | matrix cores: none')
AMD_VK_WINDOWS = ('ggml_vulkan: 0 = AMD Radeon RX 9070 XT (AMD proprietary driver) | uma: 0 | rebar: 1 | '
                  'fp16: 1 | bf16: 1 | fp4: 0 | warp size: 64 | shared memory: 32768 | int dot: 1 | '
                  'matrix cores: KHR_coopmat')
AMD_VK_RADV = ('ggml_vulkan: 1 = AMD Radeon RX 9070 XT (RADV GFX1201) (radv) | uma: 0 | rebar: 1 | fp16: 1 | '
               'bf16: 1 | fp4: 0 | warp size: 64 | shared memory: 65536 | int dot: 1 | matrix cores: KHR_coopmat')
# ggml-cuda.cu: "  Device %d: %s, compute capability %d.%d, VMM: %s, VRAM: %zu MiB"
CUDA_DEVICE = '  Device 0: NVIDIA GeForce RTX 5060 Ti, compute capability 12.0, VMM: yes, VRAM: 15848 MiB'
VK_HEADER = 'ggml_vulkan: Found 1 Vulkan devices:'


def device_log(*lines):
    log = wcpp.DeviceLog()
    for line in lines:
        log.feed(line)
    return log


class VendorParsing(unittest.TestCase):
    def test_intel_windows(self):
        log = device_log(VK_HEADER, INTEL_VK_WINDOWS, 'whisper_backend_init_gpu: using Vulkan0 backend')
        self.assertEqual(log.vulkan[0], ('Intel(R) Iris(R) Xe Graphics', 'Intel Corporation'))
        self.assertEqual(log.resolve(True), ('Intel(R) Iris(R) Xe Graphics', 'intel'))

    def test_intel_mesa_name_with_parentheses(self):
        log = device_log(INTEL_VK_MESA, 'whisper_backend_init_gpu: using Vulkan0 backend')
        self.assertEqual(log.vulkan[0], ('Intel(R) Iris(R) Xe Graphics (TGL GT2)', 'Intel open-source Mesa driver'))
        self.assertEqual(log.resolve(True)[1], 'intel')

    def test_amd(self):
        self.assertEqual(device_log(AMD_VK_WINDOWS, 'whisper_backend_init_gpu: using Vulkan0 backend')
                         .resolve(True), ('AMD Radeon RX 9070 XT', 'amd'))
        log = device_log(NVIDIA_VK.replace(': 0 =', ': 0 ='), AMD_VK_RADV,
                         'whisper_backend_init_gpu: using Vulkan1 backend')
        self.assertEqual(log.resolve(True), ('AMD Radeon RX 9070 XT (RADV GFX1201)', 'amd'),
                         'the device whisper.cpp USES decides, not the first one listed')

    def test_nvidia_vulkan_real_line(self):
        log = device_log(VK_HEADER, NVIDIA_VK, 'whisper_init_with_params_no_state: flash attn = 1',
                         'whisper_model_load: ftype         = 7',
                         'whisper_backend_init_gpu: device 0: Vulkan0 (type: 1)',
                         'whisper_backend_init_gpu: found GPU device 0: Vulkan0 (type: 1, cnt: 0)',
                         'whisper_backend_init_gpu: using Vulkan0 backend')
        self.assertEqual(log.resolve(True), ('NVIDIA GeForce RTX 5060 Ti', 'nvidia'))
        self.assertEqual((log.flash_attn, log.ftype), (1, 7))

    def test_nvidia_cuda(self):
        log = device_log('ggml_cuda_init: found 1 CUDA devices (Total VRAM: 15848 MiB):', CUDA_DEVICE,
                         'whisper_backend_init_gpu: using CUDA0 backend')
        self.assertEqual(log.resolve(True), ('NVIDIA GeForce RTX 5060 Ti', 'nvidia'))

    def test_no_gpu(self):
        # run 46908840412 (CI, lavapipe): no usable Vulkan device -> CPU
        log = device_log('ggml_vulkan: No devices found.', 'whisper_backend_init_gpu: no GPU found')
        self.assertEqual(log.resolve(True), ('CPU', 'cpu'))
        # -ng: the device is still listed, but the CPU computes
        self.assertEqual(device_log(INTEL_VK_WINDOWS, 'whisper_backend_init_gpu: no GPU found')
                         .resolve(False), ('CPU', 'cpu'))

    def test_unknown_log_is_other_not_cpu(self):
        self.assertEqual(device_log('whisper server listening at http://127.0.0.1:1').resolve(True),
                         (None, 'other'))

    def test_vendor_of_names(self):
        for name, driver, want in (('Intel(R) UHD Graphics 750', 'Intel Corporation', 'intel'),
                                   ('AMD Radeon(TM) Graphics', 'AMD proprietary driver', 'amd'),
                                   ('Radeon RX 6600', '', 'amd'),
                                   ('NVIDIA GeForce GTX 1650', 'NVIDIA', 'nvidia'),
                                   ('Apple M2', 'MoltenVK', 'other')):
            self.assertEqual(wcpp.vendor_of(name, driver), want, name)

    def test_prediction_before_the_model_load(self):
        self.assertEqual(device_log(VK_HEADER, INTEL_VK_WINDOWS).predicted_vendor(0), 'intel')
        self.assertIsNone(device_log(VK_HEADER).predicted_vendor(0), 'nothing listed yet')
        self.assertIsNone(device_log(INTEL_VK_WINDOWS).predicted_vendor(1), 'another device was asked for')
        self.assertIsNone(device_log(CUDA_DEVICE, INTEL_VK_WINDOWS).predicted_vendor(0),
                          'a CUDA device comes first in ggml order: cannot tell early')

    def test_gpu_device_index(self):
        self.assertEqual(wcpp.gpu_device_index({'extra_args': []}, environ={}), 0)
        self.assertEqual(wcpp.gpu_device_index({'extra_args': ['-dev', '1']}, environ={}), 1)
        self.assertEqual(wcpp.gpu_device_index({'extra_args': ['--device', '2']}, environ={}), 2)
        self.assertEqual(wcpp.gpu_device_index({'extra_args': []}, environ={'WHISPER_ARG_DEVICE': '3'}), 3)

    def test_model_is_q8_0(self):
        self.assertTrue(wcpp.model_is_q8_0('/m/ggml-breeze-turbo-r32.bin', 7))
        self.assertFalse(wcpp.model_is_q8_0('/m/ggml-breeze-turbo-r32-q8_0.bin', 1), 'the server says f16')
        self.assertTrue(wcpp.model_is_q8_0('/m/ggml-breeze-turbo-r32-q8_0.bin'))
        with tempfile.TemporaryDirectory() as d:   # the MSI layout: models\variant.txt
            model = os.path.join(d, 'ggml-breeze-turbo-r32.bin')
            for variant, want in (('q8_0\n', True), ('f16\n', False)):
                with open(os.path.join(d, 'variant.txt'), 'w', encoding='utf-8') as f:
                    f.write(variant)
                self.assertEqual(wcpp.model_is_q8_0(model), want, variant)


class FlashAttnResolution(unittest.TestCase):
    def test_matrix(self):
        for setting in ('auto', 'on', 'off'):
            for vendor in ('intel', 'amd', 'nvidia', 'other', 'cpu', None):
                want = setting if setting != 'auto' else ('off' if vendor == 'intel' else 'auto')
                self.assertEqual(wcpp.resolve_flash_attn(setting, vendor), want, (setting, vendor))


def using(vendor_line):
    return {'device_lines': [VK_HEADER, vendor_line], 'using': 'Vulkan0'}


class FlashAttnOnTheServer(FakeServerCase):
    """The flags whisper-server is actually started with, per setting and GPU."""

    def flags(self, argv):
        return {'-fa', '-nfa', '-ng'} & set(argv)

    def test_matrix(self):
        cases = {  # (setting, GPU line) -> flags of the server that ends up running
            ('auto', AMD_VK_WINDOWS): set(), ('auto', NVIDIA_VK): set(), ('auto', INTEL_VK_WINDOWS): {'-nfa'},
            ('on', AMD_VK_WINDOWS): {'-fa'}, ('on', INTEL_VK_WINDOWS): {'-fa'},
            ('off', AMD_VK_WINDOWS): {'-nfa'}, ('off', INTEL_VK_WINDOWS): {'-nfa'},
        }
        for (setting, line), want in cases.items():
            with self.subTest(setting=setting, gpu=line[:40]):
                if os.path.exists(self.record):
                    os.remove(self.record)
                b = self.backend({'flash_attn': setting}, prompt_tokens=7, **using(line))
                self.assertEqual(self.flags(self.argvs()[-1]), want)
                self.assertEqual(b.flash_attn, 'auto' if not want else ('on' if '-fa' in want else 'off'))
                self.assertEqual(b.server.device_log.flash_attn, 0 if '-nfa' in want else 1)
                b.close()

    def test_cpu_keeps_upstream_default(self):
        b = self.backend({'device': 'cpu'}, prompt_tokens=7, **using(INTEL_VK_WINDOWS))
        self.assertEqual(self.flags(self.argvs()[-1]), {'-ng'})
        self.assertEqual((b.vendor, b.device_name), ('cpu', 'CPU'))

    def test_intel_is_restarted_before_the_model_load(self):
        # With flash attention on, this fake "loads the model" for 20 s; with -nfa at once.
        t0 = time.monotonic()
        b = self.backend(prompt_tokens=7, slow_load_with_fa_s=20, **using(INTEL_VK_WINDOWS))
        # 20 s is what the first server's load takes if it is waited for; 10 s sits halfway.
        self.assertLess(time.monotonic() - t0, 10, 'the first server must be stopped before its load')
        argvs = self.argvs()
        self.assertEqual(len(argvs), 2)
        self.assertNotIn('-nfa', argvs[0])
        self.assertIn('-nfa', argvs[1])
        self.assertEqual((b.vendor, b.device_name, b.flash_attn), ('intel', 'Intel(R) Iris(R) Xe Graphics', 'off'))
        self.assertIn('restarting whisper-server with flash attention off', self.server_log_text())

    def test_amd_is_started_once(self):
        b = self.backend(prompt_tokens=7, **using(AMD_VK_WINDOWS))
        self.assertEqual(len(self.argvs()), 1)
        self.assertEqual(b.vendor, 'amd')

    def test_intel_found_only_after_the_load_is_restarted_once(self):
        # A CUDA device listed first prevents the early prediction; "using Vulkan0" names Intel.
        b = self.backend(prompt_tokens=7, device_lines=[CUDA_DEVICE, INTEL_VK_WINDOWS], using='Vulkan0')
        argvs = self.argvs()
        self.assertEqual(len(argvs), 2)
        self.assertIn('-nfa', argvs[1])
        self.assertEqual((b.vendor, b.flash_attn, b.server.device_log.flash_attn), ('intel', 'off', 0))


class TheLogIsReadLate(FakeServerCase):
    """#428: /health can answer before the thread that reads the server's output has seen its lines."""

    LATE_S = 0.5

    def hold_the_readers(self):
        """Each reading thread waits for its server's 200, and then LATE_S longer."""
        answered = threading.Semaphore(0)
        features_of, drain = wcpp._features_of, wcpp.WhisperCppServer._drain

        def ready(reply):
            answered.release()
            return features_of(reply)

        def late(server, *args):
            answered.acquire(timeout=20)
            time.sleep(self.LATE_S)
            drain(server, *args)
        for patch in (mock.patch.object(wcpp, '_features_of', ready),
                      mock.patch.object(wcpp.WhisperCppServer, '_drain', late)):
            patch.start()
            self.addCleanup(patch.stop)

    def server(self, **control):
        said = []
        server = wcpp.WhisperCppServer(self.opts(**control), log=said.append)

        def end():
            server.stop()
            server._reader.join(20)
        self.addCleanup(end)
        return server, said

    def test_intel_is_still_restarted_without_flash_attention(self):
        self.hold_the_readers()
        b = self.backend(prompt_tokens=7, device_lines=[CUDA_DEVICE, INTEL_VK_WINDOWS], using='Vulkan0')
        self.assertEqual([('-nfa' in argv) for argv in self.argvs()], [False, True])
        self.assertEqual((b.vendor, b.flash_attn, b.server.device_log.flash_attn), ('intel', 'off', 0))

    def test_a_started_server_has_its_device_lines(self):
        self.hold_the_readers()
        server, said = self.server(ftype=7, **using(AMD_VK_WINDOWS))
        server.start()
        self.assertEqual((server.device_log.used, server.device_log.ftype), (('Vulkan', 0), 7))
        self.assertEqual(said, [])

    def test_a_server_that_never_names_a_device_starts_after_the_limit(self):
        with mock.patch.object(wcpp, 'DEVICE_LINES_WAIT_S', 0.3):
            b = self.backend(prompt_tokens=7, silent_device=True)
        self.assertEqual(len(self.argvs()), 1)
        self.assertEqual((b.vendor, b.device_name, b.flash_attn), ('other', None, 'auto'))
        self.assertGreaterEqual(b.server.load_s, 0.3)
        self.assertIn('named no device within', self.server_log_text())

    def test_a_server_that_names_its_device_is_not_reported(self):
        for control in (using(AMD_VK_WINDOWS), {'using': 'GPUOpenCL'}, {'no_gpu': True}):
            with self.subTest(control=control):
                b = self.backend(prompt_tokens=7, **control)
                self.assertTrue(b.server.device_log.settled.is_set())
                self.assertNotIn('named no device', self.server_log_text())

    def test_the_end_of_the_output_ends_the_wait(self):
        server, _said = self.server()
        log = wcpp.DeviceLog()
        server._drain(mock.Mock(stdout=io.BytesIO(b'error: something\n')), log, mock.Mock())
        self.assertTrue(log.settled.is_set())
        server._reader = mock.Mock()


class CpuFallback(FakeServerCase):
    def notices(self, b):
        seen = []
        b.set_notifier(lambda title, message: seen.append((title, message)))
        return seen

    def test_death_on_gpu_restarts_on_cpu_and_resends_once(self):
        b = self.backend(prompt_tokens=7, die_times=1, **using(AMD_VK_WINDOWS))
        seen = self.notices(b)
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        argvs = self.argvs()
        self.assertEqual(len(argvs), 2)
        self.assertNotIn('-ng', argvs[0])
        self.assertIn('-ng', argvs[1])
        self.assertEqual(len(self.requests()), 2, 'the dictation is sent again, once')
        self.assertTrue(b.cpu_fallback)
        self.assertEqual((b.vendor, b.device_name), ('cpu', 'CPU'))
        self.assertEqual(seen, [(wcpp.NOTICE_TITLE, wcpp.cpu_fallback_message(self.log_dir))])
        # and it stays on the CPU for the session, without telling the user again
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        b.update_options(dict(b.opts, threads=2))     # a settings change restarts it
        self.assertIn('-ng', self.argvs()[-1])
        self.assertEqual(len(seen), 1)

    def test_server_found_dead_before_the_request(self):
        b = self.backend(prompt_tokens=7, **using(INTEL_VK_WINDOWS))
        b.server.proc.kill()
        b.server.proc.wait()
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        self.assertIn('-ng', self.argvs()[-1])
        self.assertTrue(b.cpu_fallback)

    def test_cpu_also_failing_is_a_clear_error_and_a_notification(self):
        b = self.backend(prompt_tokens=7, die_times=2, **using(AMD_VK_WINDOWS))
        seen = self.notices(b)
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'failed again after a restart on the CPU'):
            b.transcribe(SILENCE)
        self.assertEqual(b.restarts, 1, 'one restart, no loop')
        self.assertEqual([t for t, _ in seen], [wcpp.NOTICE_TITLE, wcpp.failed_title()])

    def test_cpu_that_cannot_start_is_a_clear_error(self):
        b = self.backend(prompt_tokens=7, die_times=1, **using(AMD_VK_WINDOWS))
        seen = self.notices(b)
        b.opts = self.opts(exit_on_start=2, **using(AMD_VK_WINDOWS))
        with self.assertRaisesRegex(wcpp.WhisperCppError, 'could not be restarted'):
            b.transcribe(SILENCE)
        self.assertEqual([t for t, _ in seen], [wcpp.failed_title()])

    def test_death_on_the_cpu_is_a_plain_restart(self):
        b = self.backend({'device': 'cpu'}, prompt_tokens=7, die_times=1)
        seen = self.notices(b)
        self.assertEqual(b.transcribe(SILENCE), ' 第一段 第二段')
        self.assertEqual(seen, [], 'nothing changed for the user: no notification')
        self.assertFalse(b.cpu_fallback)

    def test_notification_text(self):
        with mock.patch.object(wcpp.sys, 'platform', 'win32'), \
                mock.patch.dict(os.environ, {'APPDATA': 'C:\\Users\\x\\AppData\\Roaming'}):
            self.assertEqual(wcpp.cpu_fallback_message('C:\\Users\\x\\AppData\\Roaming\\WhisperNib\\logs'),
                             'GPU 發生錯誤，已改用 CPU（較慢）。請把 %APPDATA%\\WhisperNib\\logs\\whisper-server.log 傳給開發者')
        with mock.patch.object(wcpp.sys, 'platform', 'linux'):
            self.assertIn('/home/x/.config/WhisperWriter/logs', wcpp.cpu_fallback_message('/home/x/.config/WhisperWriter/logs'))


class ShownLogDir(unittest.TestCase):
    """B10 (#44): the log folder a notification names is the folder in use (app_paths), not text."""

    def setUp(self):
        # misc.log_dir, if another test configured one, would hide the folder rule under test
        patch = mock.patch.dict(wcpp.app_paths._configured, {'log_dir': None})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_default_is_the_folder_app_paths_chooses_on_a_fresh_install(self):
        with tempfile.TemporaryDirectory() as appdata:
            environ = {'APPDATA': appdata}
            self.assertEqual(wcpp._shown_log_dir(None, 'win32', environ),
                             '%APPDATA%' + os.sep + 'WhisperNib' + os.sep + 'logs')
            self.assertEqual(wcpp._shown_log_dir(None, 'linux', environ),
                             os.path.join(appdata, 'WhisperNib', 'logs'))

    def test_a_machine_that_already_has_the_old_folder_is_pointed_at_the_old_folder(self):
        with tempfile.TemporaryDirectory() as appdata:
            os.makedirs(os.path.join(appdata, 'WhisperWriter'))
            with open(os.path.join(appdata, 'WhisperWriter', 'config.yaml'), 'w') as f:
                f.write('x: 1\n')
            self.assertEqual(wcpp._shown_log_dir(None, 'win32', {'APPDATA': appdata}),
                             '%APPDATA%' + os.sep + 'WhisperWriter' + os.sep + 'logs')

    def test_it_follows_app_paths_and_not_a_constant(self):
        with mock.patch.object(wcpp.app_paths, 'log_dir', return_value='/elsewhere/logs') as log_dir:
            self.assertEqual(wcpp._shown_log_dir(None, 'linux', {}), '/elsewhere/logs')
        log_dir.assert_called_once()

    def test_a_folder_outside_appdata_is_shown_whole(self):
        with tempfile.TemporaryDirectory() as appdata:
            self.assertEqual(wcpp._shown_log_dir('D:\\logs', 'win32', {'APPDATA': appdata}), 'D:\\logs')

    def test_the_messages_name_the_server_log_in_the_same_folder_and_not_the_whole_folder(self):
        """#540: whispernib.log lies there too and can hold dictated text."""
        with mock.patch.object(wcpp.app_paths, 'log_dir', return_value='/elsewhere/logs'), \
                mock.patch.object(wcpp.sys, 'platform', 'linux'):
            self.assertIn('/elsewhere/logs/whisper-server.log ', wcpp.cpu_fallback_message())
            self.assertIn('/elsewhere/logs/whisper-server.log ', wcpp.failed_message())


class NoQuantRecommendation(FakeServerCase):
    """0.1.4: q8_0 works on Iris Xe (whisper.cpp #3047 is fixed in v1.9.6), so no f16 advice."""

    def test_intel_with_q8_0_raises_no_notification(self):
        b = self.backend(prompt_tokens=7, ftype=7, **using(INTEL_VK_WINDOWS))
        self.assertEqual((b.vendor, b.server.device_log.ftype), ('intel', 7), 'the Intel + q8_0 case')
        self.assertEqual(b.pending_notices, [])
        seen = []
        b.set_notifier(lambda *n: seen.append(n))
        b.update_options(dict(b.opts, threads=2))     # a restart must not raise one either
        b.transcribe(SILENCE)
        self.assertEqual(seen, [])
        self.assertFalse(hasattr(wcpp, 'INTEL_Q8_MESSAGE'))


class ServerLogFile(FakeServerCase):
    def test_rotation(self):
        log = wcpp.ServerLog(self.log_dir, max_bytes=2000, backups=2)
        self.addCleanup(log.close)
        for i in range(200):
            log.server(f'line {i:04d} ' + 'x' * 40)
        files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(self.log_dir, '*')))
        self.assertEqual(files, ['whisper-server.log', 'whisper-server.log.1', 'whisper-server.log.2'])
        for p in glob.glob(os.path.join(self.log_dir, '*')):
            self.assertLessEqual(os.path.getsize(p), 2000 + 100)
        with open(os.path.join(self.log_dir, 'whisper-server.log'), encoding='utf-8') as f:
            self.assertIn('line 0199', f.read(), 'the newest line is in the current file')

    def test_default_sizes(self):
        self.assertEqual((wcpp.LOG_MAX_BYTES, wcpp.LOG_BACKUPS), (2 * 1024 * 1024, 5))

    def test_unwritable_dir_does_not_stop_the_backend(self):
        blocker = os.path.join(self.tmp.name, 'file')
        open(blocker, 'w').close()
        log = wcpp.ServerLog(os.path.join(blocker, 'logs'))
        self.assertIsNone(log.path)
        self.assertIsNotNone(log.error)
        log.server('dropped')   # no exception

    def test_no_dictation_text_in_logs(self):
        marker = '機密聽寫內容XYZZY'
        console = []
        b = self.backend(log=console.append, prompt_tokens=7, reply=f' {marker}\n', print_segments=True,
                         **using(AMD_VK_WINDOWS))
        self.assertEqual(b.transcribe(SILENCE), f' {marker}')
        b.close()
        text = self.server_log_text()
        # positive controls: the file holds the server's own output and the backend's events
        self.assertIn('whisper_init_with_params_no_state: flash attn = 1', text)
        self.assertIn('request 1: 1.0 s audio -> ', text)
        self.assertIn(' chars in ', text)
        self.assertNotIn(marker, text)
        self.assertNotIn('XYZZY', '\n'.join(console))
        self.assertTrue(any('device AMD Radeon RX 9070 XT' in c for c in console))


if __name__ == '__main__':
    unittest.main()
