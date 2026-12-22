# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`bin/whisper-correct` falls back, once, to the pre-0.2.1 socket name when the new socket does
not answer, so a WhisperWriter that is still running after a source update keeps answering
Meta+Q. The real client runs as a child process against throwaway sockets: the new one lives
under a temporary passwd home (the module's own test seam), the legacy bare name resolves under
the child's $TMPDIR. The real socket of the running service is never touched.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_legacy_ipc
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

APP = QApplication.instance() or QApplication(sys.argv)

from wait_support import assert_within  # noqa: E402
from whisperwriter import correction_ipc  # noqa: E402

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


class FakeStat:
    def __init__(self, mode, uid):
        self.st_mode, self.st_uid = mode, uid


class LegacySocketPath(unittest.TestCase):
    """legacy_socket_path: the old name sits in the shared temp dir, so only a real socket owned
    by this uid is ever connected to (socket squatting)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='wwleg')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, f'whisperwriter-{os.getuid()}')

    def path_of(self, **kwargs):
        return correction_ipc.legacy_socket_path(self.tmp, {}, 'linux', **kwargs)

    def test_our_own_socket_is_used_by_absolute_path(self):
        recorder = Recorder(self.path)
        self.addCleanup(recorder.close)
        self.assertEqual(self.path_of(), self.path)

    def test_nothing_there_is_none(self):
        self.assertIsNone(self.path_of())

    def test_a_symlink_is_refused_even_to_our_own_socket(self):
        target = os.path.join(self.tmp, 'target')
        recorder = Recorder(target)
        self.addCleanup(recorder.close)
        os.symlink(target, self.path)
        self.assertIsNone(self.path_of())

    def test_a_regular_file_is_refused(self):
        with open(self.path, 'w'):
            pass
        self.assertIsNone(self.path_of())

    def test_a_socket_of_another_uid_is_refused(self):
        recorder = Recorder(self.path)
        self.addCleanup(recorder.close)
        self.assertEqual(self.path_of(), self.path)             # control: ours is accepted
        self.assertIsNone(self.path_of(getuid=lambda: os.getuid() + 1))
        real = os.lstat(self.path)
        foreign = FakeStat(real.st_mode, os.getuid() + 1)
        self.assertIsNone(self.path_of(lstat=lambda p: foreign))

    def test_windows_is_never_tried(self):
        self.assertIsNone(correction_ipc.legacy_socket_path(
            self.tmp, {'USERNAME': 'bob'}, 'win32', lstat=lambda p: FakeStat(0o140600, 0)))

    def test_an_overridden_name_has_no_legacy(self):
        recorder = Recorder(self.path)
        self.addCleanup(recorder.close)
        self.assertIsNone(correction_ipc.legacy_socket_path(
            self.tmp, {correction_ipc.IPC_NAME_ENV: 'wwtest-x'}, 'linux'))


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
        # No `disconnected -> deleteLater`: the socket is a child of the server and dies with it.
        # A deleteLater that was still queued when the test ended (nothing waits for the client
        # any more) fired in the NEXT test, after the server's own destruction had deleted the
        # socket: "shared QObject was deleted directly", then SIGSEGV (#135, pyside-pitfalls 6).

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

    def flush(self, *recorders):
        """Run the event loop until every connection the client made to these servers has been
        accepted, then return. A client that exits has already connected and written (or never
        did); what is left is the servers' event loop noticing. The proof is a control connection
        of our own: the listen queue is first in, first out, so when it is accepted every earlier
        one has been. Counts below are therefore `connections - 1` for a recorder flushed here."""
        for recorder in recorders:
            before = recorder.connections
            control = QLocalSocket()
            control.connectToServer(recorder.server.fullServerName())
            assert_within(self, lambda: recorder.connections > before,
                          'the server to accept a control connection of the test')
            control.abort()

    def run_client(self, *args):
        env = {k: v for k, v in os.environ.items() if k != correction_ipc.IPC_NAME_ENV}
        env.update(QT_QPA_PLATFORM='offscreen', TMPDIR=self.tmp,
                   WHISPERWRITER_PYTHON=sys.executable,    # the launcher line; HOME may be a throwaway one
                   **{correction_ipc.TEST_PASSWD_HOME_ENV: self.home,
                      correction_ipc.TEST_HOST_ID_ENV: HOST_ID})
        proc = subprocess.Popen([os.path.join(REPO, 'bin', 'whisper-correct'), *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while proc.poll() is None and time.time() < deadline:
            QTest.qWait(20)     # keep the servers' event loop turning while the client runs
        out, err = proc.communicate()
        return proc.returncode, err.decode()

    def test_new_socket_missing_legacy_present_sends_to_legacy(self):
        legacy = self.listen(self.legacy_path)
        code, err = self.run_client('open')
        self.assertEqual((code, err), (0, ''))
        assert_within(self, lambda: legacy.received, 'the legacy server to read the request')
        self.assertEqual(legacy.received, ['open\n'])
        self.assertFalse(os.path.exists(self.new_path))

    def test_both_missing_reports_the_new_path(self):
        code, err = self.run_client()
        self.assertEqual(code, 1)
        self.assertIn('not running', err)
        self.assertIn(self.new_path, err)
        self.assertNotIn(self.legacy_path, err)

    def test_a_symlink_at_the_legacy_path_is_refused(self):
        target = os.path.join(self.tmp, 'squatter')
        squatter = self.listen(target)
        os.symlink(target, self.legacy_path)
        code, err = self.run_client()
        self.assertEqual(code, 1)
        self.assertIn('not running', err)
        self.flush(squatter)          # an absence: whatever the client sent has been accepted by now
        self.assertEqual((squatter.connections - 1, squatter.received), (0, []))

    def test_no_new_name_never_tries_legacy(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader(
            'whisper_correct_under_test', os.path.join(REPO, 'bin', 'whisper-correct'))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        legacy = self.listen(self.legacy_path)
        asked = []
        module.QCoreApplication = lambda argv: None     # one Q(Core)Application per process
        module.ipc_name = lambda: None
        module.legacy_socket_path = lambda temp_dir: asked.append(temp_dir)
        argv, sys.argv = sys.argv, ['whisper-correct']
        try:
            code = module.main()
        finally:
            sys.argv = argv
        self.assertEqual((code, asked), (1, []))
        self.assertEqual(legacy.connections, 0)

    def test_new_present_never_tries_legacy(self):
        new, legacy = self.listen(self.new_path), self.listen(self.legacy_path)
        code, err = self.run_client()
        self.assertEqual((code, err), (0, ''))
        assert_within(self, lambda: new.received, 'the new server to read the request')
        self.assertEqual(new.received, ['toggle\n'])
        self.flush(legacy)            # an absence: the new server answered, so nothing went here
        self.assertEqual((legacy.connections - 1, legacy.received), (0, []))


if __name__ == '__main__':
    unittest.main(verbosity=2)
