# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#79: whisper-server crashes (0xC0000409) on Windows while loading a model whose path has
non-ASCII characters, because whisper.cpp opens -m / -vm through the ANSI code page. The
backend gives it the file's 8.3 short path instead (whispercpp_backend.process_paths), or
refuses with a clear error when there is none.

The process's working directory is never the model's folder: ggml's backend loader
(GGML_BACKEND_DL) also searches the current directory for ggml-*.dll, and a model folder is
user-writable (Downloads, Desktop). On Windows it is the server's own folder (server_cwd).

Run:  QT_QPA_PLATFORM=offscreen \
          ~/venv/whisper-writer/bin/python -m unittest tests.test_whispercpp_paths

No process is started and no Windows API is called: the platform and the short-path lookup
are injected, and Popen is a mock.
"""
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import whispercpp_backend as wcpp  # noqa: E402

WIN = 'win32'
ZH_DIR = 'C:\\ptest\\中文 資料夾'
MODEL = ZH_DIR + '\\ggml-whisper.bin'
VAD = ZH_DIR + '\\ggml-silero.bin'
OTHER_VAD = 'C:\\其他\\ggml-silero.bin'
ASCII_MODEL = 'C:\\ptest\\a\\ggml-whisper.bin'
ASCII_VAD = 'C:\\ptest\\a\\ggml-silero.bin'
SHORT_MODEL = 'C:\\ptest\\6E2D~1\\GGML-W~1.BIN'
SHORT_VAD = 'C:\\ptest\\6E2D~1\\GGML-S~1.BIN'
SERVER = 'C:\\app\\whisper.cpp\\whisper-server.exe'
SHORT = {MODEL: SHORT_MODEL, VAD: SHORT_VAD, OTHER_VAD: 'C:\\QTHER~1\\GGML-S~1.BIN'}


def short_of(table):
    """A fake GetShortPathNameW: the mapped 8.3 path, or the long name back (8.3 disabled)."""
    return lambda path: table.get(path, path)


class ProcessPaths(unittest.TestCase):
    def test_ascii_paths_are_unchanged(self):
        self.assertEqual(wcpp.process_paths(ASCII_MODEL, ASCII_VAD, WIN), (ASCII_MODEL, ASCII_VAD))
        self.assertEqual(wcpp.process_paths(ASCII_MODEL, None, WIN), (ASCII_MODEL, None))

    def test_non_windows_is_unchanged(self):
        for platform in ('linux', 'darwin'):
            self.assertEqual(wcpp.process_paths('/m/中文/a.bin', '/m/中文/v.bin', platform),
                             ('/m/中文/a.bin', '/m/中文/v.bin'))

    def test_a_non_ascii_path_becomes_its_short_path(self):
        self.assertEqual(wcpp.process_paths(MODEL, VAD, WIN, short_of(SHORT)), (SHORT_MODEL, SHORT_VAD))
        self.assertEqual(wcpp.process_paths(MODEL, None, WIN, short_of(SHORT)), (SHORT_MODEL, None))

    def test_the_arguments_are_never_bare_file_names(self):
        # a bare name would only work from a working directory chosen for it (the #79 first cut)
        for arg in wcpp.process_paths(MODEL, VAD, WIN, short_of(SHORT)):
            self.assertIn('\\', arg)

    def test_only_the_non_ascii_file_is_looked_up(self):
        short = mock.Mock(side_effect=short_of(SHORT))
        self.assertEqual(wcpp.process_paths(MODEL, ASCII_VAD, WIN, short), (SHORT_MODEL, ASCII_VAD))
        self.assertEqual(wcpp.process_paths(ASCII_MODEL, OTHER_VAD, WIN, short),
                         (ASCII_MODEL, 'C:\\QTHER~1\\GGML-S~1.BIN'))
        self.assertEqual([c.args for c in short.call_args_list], [(MODEL,), (OTHER_VAD,)])

    def test_the_short_path_is_not_asked_for_when_it_is_not_needed(self):
        short = mock.Mock()
        wcpp.process_paths(ASCII_MODEL, ASCII_VAD, WIN, short)
        wcpp.process_paths(ASCII_MODEL, None, WIN, short)
        short.assert_not_called()

    def test_without_a_short_path_the_error_names_the_file_not_the_folder(self):
        for short in (short_of({}), lambda path: None):    # 8.3 disabled / the call failed
            for model, vad in ((MODEL, None), (ASCII_MODEL, OTHER_VAD)):
                with self.assertRaises(wcpp.WhisperCppError) as caught:
                    wcpp.process_paths(model, vad, WIN, short)
                text = str(caught.exception)
                self.assertIn('ASCII', text)
                self.assertIn('ggml-', text)
                self.assertNotIn('其他', text)
                self.assertNotIn('中文', text)

    def test_a_short_path_that_is_itself_non_ascii_is_refused(self):
        model = 'C:\\ptest\\中文\\模型.bin'
        with self.assertRaises(wcpp.WhisperCppError):
            wcpp.process_paths(model, None, WIN, short_of({model: 'C:\\ptest\\中文\\MODEL~1.BIN'}))


class ServerCwd(unittest.TestCase):
    def test_windows_uses_the_servers_own_folder(self):
        self.assertEqual(wcpp.server_cwd(SERVER, WIN), 'C:\\app\\whisper.cpp')

    def test_a_non_ascii_server_folder_is_fine(self):
        # the server starts from a Chinese folder (observed); only -m / -vm go through ANSI
        self.assertEqual(wcpp.server_cwd('C:\\程式\\whisper.cpp\\whisper-server.exe', WIN),
                         'C:\\程式\\whisper.cpp')

    def test_elsewhere_the_app_keeps_its_own(self):
        for platform in ('linux', 'darwin'):
            self.assertIsNone(wcpp.server_cwd('/opt/whisper-server', platform))

    def test_a_relative_server_path_gives_no_directory(self):
        self.assertIsNone(wcpp.server_cwd('whisper-server.exe', WIN))


class ServerStart(unittest.TestCase):
    """What WhisperCppServer.start hands to Popen."""

    def opts(self, model, vad=None, server=SERVER):
        return {'server_path': server, 'model_path': model,
                'vad_model_path': vad, 'use_gpu': False, 'flash_attn': 'auto', 'threads': 4,
                'extra_args': []}

    def start(self, opts, platform, short=None):
        spawn = mock.Mock(return_value=mock.Mock())
        logs = []
        self.server_log = mock.Mock()
        server = wcpp.WhisperCppServer(opts, popen=mock.Mock(), spawn=spawn, server_log=self.server_log,
                                       bind=mock.Mock(return_value=False), log=logs.append)
        with mock.patch.object(wcpp.sys, 'platform', platform), \
                mock.patch.object(wcpp, 'windows_short_path', short or short_of(SHORT)), \
                mock.patch.object(server, '_wait_ready'), mock.patch.object(wcpp.threading, 'Thread'):
            server.start()
        return spawn.call_args, logs

    def test_non_ascii_model_path_is_passed_as_its_short_path(self):
        call, logs = self.start(self.opts(MODEL, VAD), WIN)
        cmd = call.args[1]
        self.assertEqual(cmd[cmd.index('-m') + 1], SHORT_MODEL)
        self.assertEqual(cmd[cmd.index('-vm') + 1], SHORT_VAD)
        self.assertEqual(cmd[0], SERVER, 'the server binary is untouched')
        self.assertEqual(len(logs), 1)
        self.assertIn('GGML-W~1.BIN', logs[0])
        self.assertNotIn('中文', logs[0], 'the log line names the file, never the path')
        # the same line reaches whisper-server.log, where the Windows CI arm looks for it
        (event,), _ = self.server_log.event.call_args
        self.assertIn('non-ASCII', event)
        self.assertNotIn('中文', event)

    def test_the_working_directory_is_never_the_models_folder(self):
        for model, vad in ((MODEL, VAD), (MODEL, None), (ASCII_MODEL, ASCII_VAD), (ASCII_MODEL, VAD)):
            with self.subTest(model=model, vad=vad):
                call, _ = self.start(self.opts(model, vad), WIN)
                self.assertEqual(call.kwargs['cwd'], 'C:\\app\\whisper.cpp')
                for folder in (ZH_DIR, 'C:\\ptest\\a'):
                    self.assertNotEqual(call.kwargs['cwd'], folder)

    def test_ascii_model_path_changes_nothing_but_the_explicit_server_folder(self):
        call, logs = self.start(self.opts(ASCII_MODEL, ASCII_VAD), WIN)
        cmd = call.args[1]
        self.assertEqual(cmd[cmd.index('-m') + 1], ASCII_MODEL)
        self.assertEqual(cmd[cmd.index('-vm') + 1], ASCII_VAD)
        self.assertEqual(logs, [])
        self.server_log.event.assert_not_called()

    def test_linux_keeps_a_non_ascii_path_and_the_apps_working_directory(self):
        call, logs = self.start(self.opts('/m/中文/a.bin', '/m/中文/v.bin', server='/opt/whisper-server'), 'linux')
        cmd = call.args[1]
        self.assertEqual(cmd[cmd.index('-m') + 1], '/m/中文/a.bin')
        self.assertEqual(cmd[cmd.index('-vm') + 1], '/m/中文/v.bin')
        self.assertNotIn('cwd', call.kwargs)
        self.assertEqual(logs, [])

    def test_an_unusable_path_fails_the_start_before_a_process_exists(self):
        spawn = mock.Mock()
        server = wcpp.WhisperCppServer(self.opts('C:\\ptest\\中文\\模型.bin'), popen=mock.Mock(), spawn=spawn,
                                       bind=mock.Mock(), log=lambda _m: None)
        with mock.patch.object(wcpp.sys, 'platform', WIN), \
                mock.patch.object(wcpp, 'windows_short_path', short_of({})):
            with self.assertRaises(wcpp.WhisperCppError):
                server.start()
        spawn.assert_not_called()

    def test_the_restart_comparison_ignores_the_workaround(self):
        # update_options compares build_server_command(opts, 0): configured paths, no lookups
        with mock.patch.object(wcpp, 'process_paths', side_effect=AssertionError):
            a = wcpp.build_server_command(self.opts(MODEL, VAD), 0)
            self.assertEqual(a, wcpp.build_server_command(self.opts(MODEL, VAD), 0))
            self.assertEqual(a[a.index('-m') + 1], MODEL)


if __name__ == '__main__':
    unittest.main()
