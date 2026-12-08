# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#79: whisper-server crashes (0xC0000409) on Windows while loading a model whose path has
non-ASCII characters, because whisper.cpp opens -m / -vm through the ANSI code page. The
backend gives it the file's base name and starts it in the file's folder instead
(whispercpp_backend.process_paths); the 8.3 short path is the fallback.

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


def short_of(table):
    """A fake GetShortPathNameW: the mapped 8.3 path, or the long name back (8.3 disabled)."""
    return lambda path: table.get(path, path)


class ProcessPaths(unittest.TestCase):
    def test_ascii_paths_are_unchanged(self):
        self.assertEqual(wcpp.process_paths(ASCII_MODEL, ASCII_VAD, WIN), (None, ASCII_MODEL, ASCII_VAD))
        self.assertEqual(wcpp.process_paths(ASCII_MODEL, None, WIN), (None, ASCII_MODEL, None))

    def test_non_windows_is_unchanged(self):
        for platform in ('linux', 'darwin'):
            self.assertEqual(wcpp.process_paths('/m/中文/a.bin', '/m/中文/v.bin', platform),
                             (None, '/m/中文/a.bin', '/m/中文/v.bin'))

    def test_non_ascii_folder_becomes_cwd_and_base_name(self):
        self.assertEqual(wcpp.process_paths(MODEL, None, WIN), (ZH_DIR, 'ggml-whisper.bin', None))

    def test_vad_in_the_same_folder_is_a_base_name_too(self):
        self.assertEqual(wcpp.process_paths(MODEL, VAD, WIN), (ZH_DIR, 'ggml-whisper.bin', 'ggml-silero.bin'))

    def test_same_folder_is_compared_the_windows_way(self):
        vad = 'c:/PTEST/中文 資料夾/ggml-silero.bin'    # other case and separators, same folder
        self.assertEqual(wcpp.process_paths(MODEL, vad, WIN), (ZH_DIR, 'ggml-whisper.bin', 'ggml-silero.bin'))

    def test_vad_in_another_non_ascii_folder_uses_the_short_path(self):
        short = short_of({OTHER_VAD: 'C:\\QTHER~1\\GGML-S~1.BIN'})
        self.assertEqual(wcpp.process_paths(MODEL, OTHER_VAD, WIN, short),
                         (ZH_DIR, 'ggml-whisper.bin', 'C:\\QTHER~1\\GGML-S~1.BIN'))

    def test_vad_in_another_non_ascii_folder_without_a_short_path_is_an_error(self):
        for short in (short_of({}), lambda path: None):    # 8.3 disabled / the call failed
            with self.assertRaises(wcpp.WhisperCppError) as caught:
                wcpp.process_paths(MODEL, OTHER_VAD, WIN, short)
            self.assertIn('ggml-silero.bin', str(caught.exception))
            self.assertIn('ASCII', str(caught.exception))
            self.assertNotIn('其他', str(caught.exception), 'the message names the file, not the folder')

    def test_ascii_vad_keeps_its_absolute_path_next_to_a_non_ascii_model(self):
        self.assertEqual(wcpp.process_paths(MODEL, ASCII_VAD, WIN), (ZH_DIR, 'ggml-whisper.bin', ASCII_VAD))

    def test_ascii_model_with_a_non_ascii_vad_folder(self):
        self.assertEqual(wcpp.process_paths(ASCII_MODEL, VAD, WIN),
                         (ZH_DIR, ASCII_MODEL, 'ggml-silero.bin'))

    def test_non_ascii_base_name_falls_back_to_the_short_path(self):
        model = 'C:\\ptest\\中文\\模型.bin'
        short = short_of({model: 'C:\\ptest\\6E2D~1\\B4A1~1.BIN'})
        self.assertEqual(wcpp.process_paths(model, None, WIN, short), (None, 'C:\\ptest\\6E2D~1\\B4A1~1.BIN', None))

    def test_non_ascii_base_name_without_a_short_path_is_an_error(self):
        with self.assertRaises(wcpp.WhisperCppError):
            wcpp.process_paths('C:\\ptest\\中文\\模型.bin', None, WIN, short_of({}))

    def test_a_short_path_that_is_itself_non_ascii_is_refused(self):
        model = 'C:\\ptest\\中文\\模型.bin'
        with self.assertRaises(wcpp.WhisperCppError):
            wcpp.process_paths(model, None, WIN, short_of({model: 'C:\\ptest\\中文\\MODEL~1.BIN'}))

    def test_the_short_path_is_not_asked_for_when_it_is_not_needed(self):
        short = mock.Mock()
        wcpp.process_paths(ASCII_MODEL, ASCII_VAD, WIN, short)
        wcpp.process_paths(MODEL, VAD, WIN, short)
        short.assert_not_called()


class ServerStart(unittest.TestCase):
    """What WhisperCppServer.start hands to Popen."""

    def opts(self, model, vad=None):
        return {'server_path': 'C:\\app\\whisper.cpp\\whisper-server.exe', 'model_path': model,
                'vad_model_path': vad, 'use_gpu': False, 'flash_attn': 'auto', 'threads': 4,
                'extra_args': []}

    def start(self, opts, platform):
        spawn = mock.Mock(return_value=mock.Mock())
        logs = []
        self.server_log = mock.Mock()
        server = wcpp.WhisperCppServer(opts, popen=mock.Mock(), spawn=spawn, server_log=self.server_log,
                                       bind=mock.Mock(return_value=False), log=logs.append)
        with mock.patch.object(wcpp.sys, 'platform', platform), \
                mock.patch.object(server, '_wait_ready'), mock.patch.object(wcpp.threading, 'Thread'):
            server.start()
        return spawn.call_args, logs

    def test_non_ascii_model_path_starts_in_its_folder_with_a_base_name(self):
        call, logs = self.start(self.opts(MODEL, VAD), WIN)
        cmd = call.args[1]
        self.assertEqual(cmd[cmd.index('-m') + 1], 'ggml-whisper.bin')
        self.assertEqual(cmd[cmd.index('-vm') + 1], 'ggml-silero.bin')
        self.assertEqual(cmd[0], 'C:\\app\\whisper.cpp\\whisper-server.exe', 'the server binary is untouched')
        self.assertEqual(call.kwargs['cwd'], ZH_DIR)
        self.assertEqual(len(logs), 1)
        self.assertIn('ggml-whisper.bin', logs[0])
        self.assertNotIn('中文', logs[0], 'the log line names the file, never the path')
        # the same line reaches whisper-server.log, where the Windows CI arm looks for it
        (event,), _ = self.server_log.event.call_args
        self.assertIn('non-ASCII', event)
        self.assertNotIn('中文', event)

    def test_ascii_model_path_changes_nothing(self):
        call, logs = self.start(self.opts(ASCII_MODEL, ASCII_VAD), WIN)
        cmd = call.args[1]
        self.assertEqual(cmd[cmd.index('-m') + 1], ASCII_MODEL)
        self.assertEqual(cmd[cmd.index('-vm') + 1], ASCII_VAD)
        self.assertNotIn('cwd', call.kwargs)
        self.assertEqual(logs, [])
        self.server_log.event.assert_not_called()

    def test_linux_keeps_a_non_ascii_path(self):
        call, logs = self.start(self.opts('/m/中文/a.bin', '/m/中文/v.bin'), 'linux')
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
