# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`bin/whisper-correct` falls back, once, to the pre-0.2.1 socket name when the new socket does
not answer, so a WhisperWriter that is still running after a source update keeps answering
Meta+Q. The real client runs as a child process against throwaway sockets: the new one lives
under a temporary passwd home (the module's own test seam), the legacy bare name resolves under
the child's $TMPDIR. The real socket of the running service is never touched.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_correction_legacy_ipc
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

APP = QApplication.instance() or QApplication(sys.argv)

import correction_ipc  # noqa: E402

HOST_ID = 'legacy-ipc-test-host'


class LegacyName(unittest.TestCase):
    def test_linux_is_the_bare_uid_name(self):
        self.assertEqual(correction_ipc.legacy_ipc_name({}, 'linux'),
                         f'whisperwriter-{os.getuid()}')

    def test_windows_is_the_user_name_from_the_environment(self):
        self.assertEqual(correction_ipc.legacy_ipc_name({'USERNAME': 'bob'}, 'win32'),
                         'whisperwriter-bob')
        self.assertEqual(correction_ipc.legacy_ipc_name({}, 'win32'), 'whisperwriter-user')

    def test_the_override_still_names_it_like_the_old_function(self):
        env = {correction_ipc.IPC_NAME_ENV: 'wwtest-x'}
        self.assertEqual(correction_ipc.legacy_ipc_name(env, 'linux'), 'wwtest-x')

    def test_it_is_not_the_new_name(self):
        new = correction_ipc.posix_paths(1000, '/home/u', HOST_ID)[0]
        self.assertNotEqual(correction_ipc.legacy_ipc_name({}, 'linux'), new)


class Recorder(QObject):
    """A QLocalServer that records what each connection sent."""

    def __init__(self, path):
        super().__init__()
        QLocalServer.removeServer(path)
        self.server = QLocalServer(self)
        assert self.server.listen(path), self.server.errorString()
        self.connections = 0
        self.received = []
        self.server.newConnection.connect(self.accept)

    def accept(self):
        sock = self.server.nextPendingConnection()
        self.connections += 1
        sock.readyRead.connect(lambda s=sock: self.received.append(bytes(s.readAll()).decode()))
        sock.disconnected.connect(sock.deleteLater)

    def close(self):
        self.server.close()


class FallbackCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='wwleg')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, 'home')
        os.makedirs(os.path.join(self.home, correction_ipc.APP_DIR))
        self.new_path = correction_ipc.posix_paths(os.getuid(), self.home, HOST_ID)[0]
        # What a bare legacy name resolves to for a client run with TMPDIR=self.tmp.
        self.legacy_path = os.path.join(self.tmp, f'whisperwriter-{os.getuid()}')

    def listen(self, path):
        recorder = Recorder(path)
        self.addCleanup(recorder.close)
        return recorder

    def run_client(self, *args):
        env = {k: v for k, v in os.environ.items() if k != correction_ipc.IPC_NAME_ENV}
        env.update(QT_QPA_PLATFORM='offscreen', TMPDIR=self.tmp,
                   **{correction_ipc.TEST_PASSWD_HOME_ENV: self.home,
                      correction_ipc.TEST_HOST_ID_ENV: HOST_ID})
        proc = subprocess.Popen([os.path.join(REPO, 'bin', 'whisper-correct'), *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while proc.poll() is None and time.time() < deadline:
            QTest.qWait(20)     # keep the servers' event loop turning while the client runs
        QTest.qWait(100)
        out, err = proc.communicate()
        return proc.returncode, err.decode()

    def test_new_socket_missing_legacy_present_sends_to_legacy(self):
        legacy = self.listen(self.legacy_path)
        code, err = self.run_client('open')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(legacy.received, ['open\n'])
        self.assertFalse(os.path.exists(self.new_path))

    def test_both_missing_reports_the_new_path(self):
        code, err = self.run_client()
        self.assertEqual(code, 1)
        self.assertIn('not running', err)
        self.assertIn(self.new_path, err)
        self.assertNotIn(self.legacy_path, err)

    def test_new_present_never_tries_legacy(self):
        new, legacy = self.listen(self.new_path), self.listen(self.legacy_path)
        code, err = self.run_client()
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(new.received, ['toggle\n'])
        self.assertEqual(legacy.connections, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
