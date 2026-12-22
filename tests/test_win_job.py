# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Job Object that kills whisper-server.exe with the app (src/whisperwriter/win_job.py), and its use in
WhisperCppServer.start.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_win_job

kernel32 is a fake; the real behaviour (kill the app, the server dies) is checked by the
Windows MSI workflow's smoke test.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import win_job  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402


class Structures(unittest.TestCase):
    @unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, '64-bit layout')
    def test_extended_limit_information_has_the_x64_size(self):
        # sizeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION) on x64 Windows is 144; a wrong layout
        # makes SetInformationJobObject fail with ERROR_BAD_LENGTH.
        self.assertEqual(ctypes.sizeof(win_job.JOBOBJECT_BASIC_LIMIT_INFORMATION), 64)
        self.assertEqual(ctypes.sizeof(win_job.JOBOBJECT_EXTENDED_LIMIT_INFORMATION), 144)

    def test_kill_on_close_flag(self):
        info = win_job.kill_on_close_limits()
        self.assertEqual(info.BasicLimitInformation.LimitFlags, 0x2000)


class Binding(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(win_job, '_job', None)
        p.start()
        self.addCleanup(p.stop)
        self.k = mock.Mock()
        self.k.CreateJobObjectW.return_value = 0xABC
        self.k.SetInformationJobObject.return_value = 1
        self.k.AssignProcessToJobObject.return_value = 1
        self.proc = mock.Mock(_handle=0x123)

    def test_non_windows_is_a_no_op(self):
        with mock.patch.object(win_job.sys, 'platform', 'linux'):
            self.assertFalse(win_job.bind_to_app(self.proc))

    def test_binds_into_one_shared_kill_on_close_job(self):
        self.assertTrue(win_job.bind_to_app(self.proc, kernel32=self.k))
        self.assertTrue(win_job.bind_to_app(mock.Mock(_handle=0x456), kernel32=self.k))
        self.k.CreateJobObjectW.assert_called_once_with(None, None)
        job, cls, info_ref, size = self.k.SetInformationJobObject.call_args.args
        self.assertEqual((job, cls), (0xABC, 9))
        self.assertEqual(info_ref._obj.BasicLimitInformation.LimitFlags, win_job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        self.assertEqual(size, ctypes.sizeof(win_job.JOBOBJECT_EXTENDED_LIMIT_INFORMATION))
        self.assertEqual([c.args for c in self.k.AssignProcessToJobObject.call_args_list],
                         [(0xABC, 0x123), (0xABC, 0x456)])

    def test_api_failures_raise_oserror(self):
        self.k.AssignProcessToJobObject.return_value = 0
        with self.assertRaises(OSError):
            win_job.bind_to_app(self.proc, kernel32=self.k)
        self.k.CreateJobObjectW.return_value = 0
        with mock.patch.object(win_job, '_job', None), self.assertRaises(OSError):
            win_job.bind_to_app(self.proc, kernel32=self.k)


class ServerUsesTheJob(unittest.TestCase):
    """WhisperCppServer.start binds the child; a failure is logged, never fatal."""

    def opts(self):
        return wcpp.parse_options({'whispercpp': {'server_path': '/opt/ws', 'model_path': '/m/q8.bin'},
                                   'local': {}, 'common': {}})

    def start(self, bind):
        logs = []
        server = wcpp.WhisperCppServer(self.opts(), popen=mock.Mock(), bind=bind, log=logs.append)
        with mock.patch.object(server, '_wait_ready'), mock.patch.object(wcpp.threading, 'Thread'):
            server.start()
        return server, logs

    def test_bound(self):
        bind = mock.Mock(return_value=True)
        server, logs = self.start(bind)
        bind.assert_called_once_with(server.proc)
        self.assertTrue(server.in_job)
        self.assertEqual(logs, [])

    def test_bind_failure_is_reported_and_the_server_still_used(self):
        server, logs = self.start(mock.Mock(side_effect=OSError('AssignProcessToJobObject failed (error 5)')))
        self.assertFalse(server.in_job)
        self.assertIsNotNone(server.proc)
        self.assertIn('outlive a crash', logs[0])


if __name__ == '__main__':
    unittest.main()
